"""2:1 atlas packing and headless bake math for kitbash costumes.

Pure NumPy. Importing this module does not import ``bpy``. The Cycles orchestrator
(:func:`bake_atlas_cycles`) imports Blender only when it is called. Tests use
:func:`bake_atlas_numpy`, which applies the same resolution, colour-space, and
channel rules to already-rasterized images.

Rules enforced here
-------------------
* Metric texel density, including ``PartEntry.texel_density_scale`` (mixed parts/ and costume/).
* Split-tile 2×1024 packing on a 2048×1024 sheet, 16 px gutters, distortion-free 90° turns.
* T2 hard 1-bit diffuse alpha (threshold 0.5).
* T4 per-donor ``invert_normal_y`` before the object-space pass.
* T5 two-pass tangent → 32-bit object → atlas tangent (+X/+Y/+Z, cage 0.001 / ray 0.002).
* T6 unit-length normal at every mip, including after the box filter.
* T8 unused and skin ``_ddn`` texels filled with flat (128, 128, 255).
* T9–T11 specular luma / R–G audit and split-spec vs colour-spec remap. Warnings are returned.
* T12 12–16 px island dilation.
* T13 CryEngine DDS stamps via :mod:`aacm.dds` (``write_diffuse`` / ``write_normal`` / ``write_specular``).

No machine paths. This module does not read or write game asset files.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Mapping, Sequence

import numpy as np

from aacm.dds import (
    DIFFUSE,
    NORMAL,
    SPECULAR,
    MapSpec,
    downsample,
    mip_count_to,
    normal_mips,
    write_diffuse,
    write_normal,
    write_specular,
)
from kitbash.ir import AtlasTransformManifest, IslandTransform

logger = logging.getLogger("kitbash.atlas_bake")

# Production sheet. Specular is half in each axis (8 mips vs 9) and stays that way
# unless a caller passes an explicit MapSpec for a synthetic encode.
ATLAS_WIDTH = DIFFUSE.width
ATLAS_HEIGHT = DIFFUSE.height
SPECULAR_WIDTH = SPECULAR.width
SPECULAR_HEIGHT = SPECULAR.height
DIFFUSE_MIPS = DIFFUSE.mips
NORMAL_MIPS = NORMAL.mips
SPECULAR_MIPS = SPECULAR.mips

GUTTER_PX = 16
GUTTER_UV = 16 / 1024  # 0.015625 — exact 16 px on a 1024 tile, both axes
PADDING_MIN = 12
PADDING_MAX = 16
DEFAULT_PADDING = 16

ALPHA_CUTOUT = 0.5
CAGE_EXTRUSION_M = 0.001
MAX_RAY_DISTANCE_M = 0.002

# (0, 0, 1) through the same 8-bit mapping as aacm.dds.normals_to_rgb.
FLAT_NORMAL = (0.0, 0.0, 1.0)
FLAT_NORMAL_RGB = (128, 128, 255)

# Stock _sp baselines (Rules T9–T11). Median is a norm, not a hard ceiling at 0.06;
# a map is "bright" once the median is more than double that, or p95 reaches 0.35.
SPEC_LUMA_MEDIAN_REF = 0.06
SPEC_LUMA_MEDIAN_MAX = 0.12
SPEC_LUMA_P95_MAX = 0.35
SPEC_RG_CORR_MIN = 0.90

_ILLUM = "Illum"
_CLOTH = "Cloth"


class AtlasBakeError(ValueError):
    """Packing, density, or bake-contract violation."""


@dataclass(frozen=True)
class SourceIsland:
    """One donor UV island measured in its own texture and in square metres.

    ``surface_area`` is the 3D area of the triangles that use the island.
    ``src_width`` / ``src_height`` are the donor texture size in pixels.
    ``shader`` is ``Illum`` (left / split-spec tile), ``Cloth`` (right / colour-spec
    tile), or ``None`` (whichever tile has more free area).
    ``texel_density_scale`` is the recipe priority (1.2 on a chest motif, 0.75 on a sole).
    ``source_kind`` is ``armor_part`` or ``costume`` when the caller knows; density
    math treats both the same.
    """

    island_id: int
    donor_part_id: str
    src_bounds: tuple[float, float, float, float]
    surface_area: float
    src_width: int
    src_height: int
    shader: str | None = None
    texel_density_scale: float = 1.0
    source_kind: str | None = None

    def __post_init__(self) -> None:
        if len(self.src_bounds) != 4:
            raise AtlasBakeError("src_bounds must be (u0, v0, u1, v1)")
        u0, v0, u1, v1 = self.src_bounds
        if u1 <= u0 or v1 <= v0:
            raise AtlasBakeError(f"island {self.island_id} src_bounds must have positive area")
        if self.src_width < 1 or self.src_height < 1:
            raise AtlasBakeError(f"island {self.island_id} source texture size must be positive")
        if self.surface_area <= 0:
            raise AtlasBakeError(f"island {self.island_id} surface_area must be positive")
        if self.texel_density_scale <= 0:
            raise AtlasBakeError(f"island {self.island_id} texel_density_scale must be positive")
        if self.shader not in (None, _ILLUM, _CLOTH, "Humanskin", "Metal", "Glass", "Cut", "Layeredmaterial"):
            raise AtlasBakeError(f"island {self.island_id} shader {self.shader!r} is not a known class")


@dataclass(frozen=True)
class DensityAdjustment:
    """Linear scale that brings one island onto the shared texel density."""

    island_id: int
    current_density: float
    target_density: float
    priority: float
    linear_scale: float


@dataclass(frozen=True)
class DonorRaster:
    """Already-rasterized donor images for the numpy stand-in. Synthetic in tests.

    ``diffuse`` and ``specular`` are sRGB (uint8 0–255 or float 0–1), the values an
    EMIT bake of an sRGB Image Texture would write. ``alpha`` is linear coverage
    (float 0–1 or uint8). ``normal`` is an OpenGL Y+ tangent-space unit vector,
    Non-Color linear. ``src_tbn`` columns are T, B, N in object space.
    """

    diffuse: np.ndarray
    alpha: np.ndarray | None = None
    specular: np.ndarray | None = None
    normal: np.ndarray | None = None
    src_shader: str | None = None
    dst_shader: str | None = None
    src_tbn: np.ndarray | None = None
    invert_normal_y: bool = False
    ray_distance: float = 0.0


@dataclass(frozen=True)
class AtlasImages:
    """Baked sheets before or after DDS encode. Normals stay float unit vectors."""

    diffuse: np.ndarray
    alpha: np.ndarray
    specular: np.ndarray
    normal: np.ndarray
    warnings: tuple[str, ...]
    manifest: AtlasTransformManifest


@dataclass(frozen=True)
class TwoPassNormals:
    """Pass-1 object-space buffer (float32) and pass-2 atlas tangent normals."""

    tangent: np.ndarray
    object_space: np.ndarray


def texel_density(
    surface_area: float,
    src_bounds: tuple[float, float, float, float],
    src_width: int,
    src_height: int,
) -> float:
    """Texels per world-unit: ``sqrt(source_pixel_area / surface_area)``.

    A parts/ island on a small per-slot sheet and a costume/ island on a 2048×1024
    sheet are comparable because both are measured in source pixels, not in raw UV.
    """
    u0, v0, u1, v1 = src_bounds
    pixel_w = abs(u1 - u0) * float(src_width)
    pixel_h = abs(v1 - v0) * float(src_height)
    if surface_area <= 0 or pixel_w <= 0 or pixel_h <= 0:
        raise AtlasBakeError("texel density needs positive area and a positive UV box")
    return float(np.sqrt((pixel_w * pixel_h) / float(surface_area)))


def resolve_texel_scales(
    islands: Sequence[SourceIsland],
    scales: Sequence[float] | None = None,
    parts: Sequence[object] | None = None,
) -> list[float]:
    """Priority multipliers aligned with ``islands``.

    ``scales`` is a parallel list (so callers need not import the recipe).
    ``parts`` is a list of objects with ``id`` and ``texel_density_scale``
    (a :class:`kitbash.recipe.PartEntry` satisfies that). Part ids match
    ``SourceIsland.donor_part_id``. An explicit ``scales`` list wins.
    """
    if scales is not None:
        if len(scales) != len(islands):
            raise AtlasBakeError(
                f"texel scales length {len(scales)} does not match {len(islands)} islands"
            )
        out = []
        for isl, scale in zip(islands, scales):
            if isinstance(scale, bool) or not isinstance(scale, (int, float)) or float(scale) <= 0:
                raise AtlasBakeError(f"island {isl.island_id} texel scale must be a positive number")
            out.append(float(scale))
        return out
    by_id: dict[str, float] = {}
    if parts is not None:
        for part in parts:
            by_id[str(part.id)] = float(part.texel_density_scale)
    resolved = []
    for isl in islands:
        if isl.donor_part_id in by_id:
            priority = by_id[isl.donor_part_id]
        else:
            priority = float(isl.texel_density_scale)
        if priority <= 0:
            raise AtlasBakeError(f"island {isl.island_id} texel_density_scale must be positive")
        resolved.append(priority)
    return resolved


def equalize_texel_density(
    islands: Sequence[SourceIsland],
    scales: Sequence[float] | None = None,
    parts: Sequence[object] | None = None,
    *,
    target_density: float | None = None,
) -> tuple[DensityAdjustment, ...]:
    """Linear scales so every island lands on ``target * priority``.

    The default target is the median of the measured densities (before priority),
    so a priority of 1.0 keeps an average island at its current size and 1.2
    gives a chest motif 20% more texels along each edge. Parts and costume
    islands share one target.
    """
    if not islands:
        raise AtlasBakeError("equalize_texel_density needs at least one island")
    priorities = resolve_texel_scales(islands, scales, parts)
    current = [
        texel_density(isl.surface_area, isl.src_bounds, isl.src_width, isl.src_height)
        for isl in islands
    ]
    target = float(np.median(np.asarray(current, dtype=np.float64))) if target_density is None else float(target_density)
    if target <= 0:
        raise AtlasBakeError("target texel density must be positive")
    return tuple(
        DensityAdjustment(
            island_id=isl.island_id,
            current_density=dens,
            target_density=target,
            priority=priority,
            linear_scale=(target * priority) / dens,
        )
        for isl, dens, priority in zip(islands, current, priorities)
    )


def mip_chain_sizes(width: int, height: int, *, min_w: int = 8, min_h: int = 4) -> list[tuple[int, int]]:
    """``(width, height)`` of each mip. 2048×1024 → 9 levels ending 8×4; 1024×512 → 8."""
    count = mip_count_to(width, height, min_w, min_h)
    sizes: list[tuple[int, int]] = []
    w, h = width, height
    for _ in range(count):
        sizes.append((w, h))
        w, h = max(1, w // 2), max(1, h // 2)
    return sizes


def pixels_per_source_texel(
    island: IslandTransform,
    atlas_width: int,
    atlas_height: int,
    src_width: int,
    src_height: int,
) -> tuple[float, float]:
    """Atlas pixels covered by one source texel along source U and source V.

    On a 2:1 sheet these two numbers match when the island is not stretched,
    including after a 90° turn (the axes swap, the texel stays square).
    """
    if island.rot90 in (0, 2):
        along_u = abs(island.scale_u) * atlas_width / float(src_width)
        along_v = abs(island.scale_v) * atlas_height / float(src_height)
    else:
        along_u = abs(island.scale_v) * atlas_height / float(src_width)
        along_v = abs(island.scale_u) * atlas_width / float(src_height)
    return along_u, along_v


def apply_island_uv(u, v, island: IslandTransform):
    """Map a source UV through the island's 2D affine (translate, scale, rot90)."""
    u_arr = np.asarray(u, dtype=np.float64)
    v_arr = np.asarray(v, dtype=np.float64)
    scalar = np.ndim(u_arr) == 0 and np.ndim(v_arr) == 0
    u0, v0, u1, v1 = island.src_bounds
    x = u_arr - u0
    y = v_arr - v0
    w = u1 - u0
    h = v1 - v0
    xr, yr = _rotate_local(x, y, w, h, island.rot90)
    au = island.tx + island.scale_u * xr
    av = island.ty + island.scale_v * yr
    if scalar:
        return float(au), float(av)
    return au, av


def invert_island_uv(u, v, island: IslandTransform):
    """Inverse of :func:`apply_island_uv`. Round-trips inside the source box."""
    u_arr = np.asarray(u, dtype=np.float64)
    v_arr = np.asarray(v, dtype=np.float64)
    scalar = np.ndim(u_arr) == 0 and np.ndim(v_arr) == 0
    u0, v0, u1, v1 = island.src_bounds
    w = u1 - u0
    h = v1 - v0
    xr = (u_arr - island.tx) / island.scale_u
    yr = (v_arr - island.ty) / island.scale_v
    x, y = _unrotate_local(xr, yr, w, h, island.rot90)
    su = u0 + x
    sv = v0 + y
    if scalar:
        return float(su), float(sv)
    return su, sv


def island_pixel_rect(island: IslandTransform, atlas_width: int, atlas_height: int) -> tuple[int, int, int, int]:
    """Content rectangle ``(x, y, w, h)`` in atlas pixels. Origin is the UV origin (bottom-left)."""
    u0, v0, u1, v1 = island.src_bounds
    corners_u, corners_v = apply_island_uv(
        np.array([u0, u1, u0, u1], dtype=np.float64),
        np.array([v0, v0, v1, v1], dtype=np.float64),
        island,
    )
    x0 = float(np.min(corners_u)) * atlas_width
    x1 = float(np.max(corners_u)) * atlas_width
    y0 = float(np.min(corners_v)) * atlas_height
    y1 = float(np.max(corners_v)) * atlas_height
    return (
        int(round(x0)),
        int(round(y0)),
        int(round(x1 - x0)),
        int(round(y1 - y0)),
    )


def pack_split_tile(
    islands: Sequence[SourceIsland],
    scales: Sequence[float] | None = None,
    parts: Sequence[object] | None = None,
    *,
    atlas_width: int = ATLAS_WIDTH,
    atlas_height: int = ATLAS_HEIGHT,
    gutter_px: int = GUTTER_PX,
    master_variant: str = "nu_f",
    target_client: str = "1.2",
    target_density: float | None = None,
) -> AtlasTransformManifest:
    """Pack islands into two square tiles and record the atlas affine.

    Left tile (Illum split-spec) maps ``u -> u * 0.5``. Right tile (Cloth
    colour-spec) maps ``u -> 0.5 + u * 0.5``. Each tile is packed in integer
    pixels with a ``gutter_px`` gap so a 90° turn cannot stretch texels. Overflow
    from the preferred tile moves to the other tile. A uniform fit scale shrinks
    every island together when the equalized sizes do not fit, so priority ratios
    stay put.

    Defaults are the production 2048×1024 sheet (specular 1024×512).
    """
    if not islands:
        raise AtlasBakeError("pack_split_tile needs at least one island")
    if atlas_width != 2 * atlas_height:
        raise AtlasBakeError(
            f"atlas must be 2:1, got {atlas_width}x{atlas_height} (width must be twice height)"
        )
    if atlas_height < 1 or gutter_px < 0 or gutter_px >= atlas_height:
        raise AtlasBakeError(f"gutter {gutter_px}px does not fit a {atlas_height}px tile")
    ids = [isl.island_id for isl in islands]
    if len(ids) != len(set(ids)):
        raise AtlasBakeError(f"duplicate island ids: {ids}")

    adjustments = equalize_texel_density(islands, scales, parts, target_density=target_density)
    linear = [adj.linear_scale for adj in adjustments]
    tile = atlas_height
    packed = None
    m = 1.0
    for _ in range(32):
        sizes = [_pixel_size(isl, scale * m) for isl, scale in zip(islands, linear)]
        if _sizes_fit_tile(sizes, gutter_px, tile):
            packed = _pack_with_overflow(islands, sizes, gutter_px, tile)
            if packed is not None:
                break
        m *= 0.8
    if packed is None:
        raise AtlasBakeError(
            "islands do not fit on the 2:1 split-tile atlas even after shrinking "
            f"(tile {tile}px, gutter {gutter_px}px)"
        )
    placed, tiles_of = packed
    built: list[IslandTransform] = []
    for index, isl in enumerate(islands):
        px, py, pw, ph, rot = placed[index]
        au0, av0, au1, av1 = _tile_pixels_to_atlas(px, py, pw, ph, tiles_of[index], tile, atlas_width)
        built.append(
            _transform_from_rect(
                isl,
                rot90=rot,
                au0=au0,
                av0=av0,
                au1=au1,
                av1=av1,
                tile=tiles_of[index],
            )
        )
    built.sort(key=lambda item: item.island_id)
    return AtlasTransformManifest(
        master_variant=master_variant,
        target_client=target_client,  # type: ignore[arg-type]
        islands=tuple(built),
        width=atlas_width,
        height=atlas_height,
        specular_width=atlas_width // 2,
        specular_height=atlas_height // 2,
    )


def threshold_cutout(alpha: np.ndarray, cutoff: float = ALPHA_CUTOUT) -> np.ndarray:
    """Rule T2. Linear coverage at or above ``cutoff`` (0.5) becomes 255, else 0.

    Float arrays are 0–1. Integer arrays are 0–255. The result is the hard 1-bit
    mask ``encode_bc1`` consumes (opaque at >= 128).
    """
    raw = np.asarray(alpha)
    if np.issubdtype(raw.dtype, np.integer):
        values = raw.astype(np.float64) / 255.0
    else:
        values = raw.astype(np.float64)
    return np.where(values >= cutoff, np.uint8(255), np.uint8(0))


def remap_specular(rgb: np.ndarray, src_shader: str | None, dst_shader: str | None) -> np.ndarray:
    """Rule T11. Remap channels when a recipe overrides the donor shader class.

    Illum split-spec stores intensity in R. Overriding that donor to Cloth
    (colour-spec) writes ``(R, R, R)``. Cloth overridden to Illum writes grey
    ``(luma, luma, luma)`` so the split sheet does not inherit a bright blue
    shininess channel. Matching classes are copied unchanged.
    """
    image = _as_rgb_float(rgb)
    if dst_shader is None or dst_shader == src_shader:
        return image
    if src_shader == _ILLUM and dst_shader == _CLOTH:
        red = image[..., 0:1]
        return np.repeat(red, 3, axis=-1)
    if src_shader == _CLOTH and dst_shader == _ILLUM:
        luma = _luma(image)[..., None]
        return np.repeat(luma, 3, axis=-1)
    return image


def audit_specular(
    rgb: np.ndarray,
    mask: np.ndarray | None = None,
    *,
    colour_specular: bool = False,
    check_luma: bool = True,
    check_correlation: bool | None = None,
) -> list[str]:
    """Rules T9–T11. Return warning strings; never silent on a bright spec.

    Statistics use covered texels only, so empty gutters do not hide a hot island.
    Colour-spec regions (Cloth, or a split map remapped to grey) also have to stay
    near-grey in R and G. Each warning is logged. ``check_correlation`` defaults
    to ``colour_specular``.
    """
    image = _as_rgb_float(rgb)
    if mask is None:
        covered = np.ones(image.shape[:2], dtype=bool)
    else:
        covered = np.asarray(mask, dtype=bool)
        if covered.shape != image.shape[:2]:
            raise AtlasBakeError(
                f"specular mask shape {covered.shape} does not match image {image.shape[:2]}"
            )
    if not np.any(covered):
        return []
    if check_correlation is None:
        check_correlation = colour_specular
    samples = image[covered]
    warnings: list[str] = []
    if check_luma:
        luma = _luma(samples)
        median = float(np.median(luma))
        p95 = float(np.quantile(luma, 0.95))
        if median > SPEC_LUMA_MEDIAN_MAX:
            warnings.append(
                "T9: specular median luma "
                f"{median:.3f} is above the stock norm ~{SPEC_LUMA_MEDIAN_REF:.2f} "
                f"(warn above {SPEC_LUMA_MEDIAN_MAX:.2f})"
            )
        if p95 >= SPEC_LUMA_P95_MAX:
            warnings.append(
                "T10: specular 95th percentile luma "
                f"{p95:.3f} is not < {SPEC_LUMA_P95_MAX:.2f}"
            )
    if check_correlation:
        red = samples[..., 0]
        green = samples[..., 1]
        corr = _rg_correlation(red, green)
        if corr < SPEC_RG_CORR_MIN:
            warnings.append(
                "T11: colour-specular R/G correlation "
                f"{corr:.3f} is below the stock near-grey norm ~0.96 "
                f"(warn below {SPEC_RG_CORR_MIN:.2f})"
            )
    for message in warnings:
        logger.warning("%s", message)
    return warnings


def renormalize(normals: np.ndarray) -> np.ndarray:
    """Per-pixel unit vectors. Zero-length texels become flat +Z."""
    n = np.asarray(normals, dtype=np.float64)
    length = np.linalg.norm(n, axis=-1, keepdims=True)
    flat = np.zeros_like(n)
    flat[..., 2] = 1.0
    safe = length > 1e-8
    return np.where(safe, n / np.maximum(length, 1e-8), flat)


def unit_normal_mips(normals: np.ndarray, count: int) -> list[np.ndarray]:
    """Rule T6. Every mip, including level 0, is renormalized after the box filter.

    Lower levels go through :func:`aacm.dds.normal_mips` (the same filter
    ``write_normal`` uses) and are renormalized again so a short average cannot
    survive. A ±30° pair box-filters to length cos(30°) ≈ 0.866 before this step.
    """
    if count < 1:
        raise AtlasBakeError("mip count must be positive")
    top = renormalize(normals)
    return [renormalize(level) for level in normal_mips(top, count)]


def downsample_normals(normals: np.ndarray) -> np.ndarray:
    """One box-filter step with no renormalize, for measuring the T6 shorten."""
    return downsample(np.asarray(normals, dtype=np.float64))


def destination_tbn(src_tbn: np.ndarray, rot90: int) -> np.ndarray:
    """Object-space TBN of the atlas UV after ``rot90`` quarter-turns (Rule T5).

    Columns are T, B, N. The Jacobian of the island affine is:

    * 0: T, B stay
    * 1: T' = −B, B' = T
    * 2: T' = −T, B' = −B
    * 3: T' = B, B' = −T

    N is unchanged, and each turn keeps a right-handed frame.
    """
    basis = np.asarray(src_tbn, dtype=np.float64)
    if basis.shape[-2:] != (3, 3):
        raise AtlasBakeError(f"src_tbn must be (..., 3, 3), got {basis.shape}")
    if rot90 not in (0, 1, 2, 3):
        raise AtlasBakeError(f"rot90 must be 0..3, got {rot90}")
    tangent = basis[..., 0]
    bitangent = basis[..., 1]
    normal = basis[..., 2]
    if rot90 == 0:
        td, bd = tangent, bitangent
    elif rot90 == 1:
        td, bd = -bitangent, tangent
    elif rot90 == 2:
        td, bd = -tangent, -bitangent
    else:
        td, bd = bitangent, -tangent
    out = np.stack([td, bd, normal], axis=-1)
    length = np.linalg.norm(out, axis=-2, keepdims=True)
    return out / np.maximum(length, 1e-8)


def two_pass_reencode_normals(
    n_tangent: np.ndarray,
    src_tbn: np.ndarray,
    rot90: int,
    *,
    invert_normal_y: bool = False,
    ray_distance: float | np.ndarray = 0.0,
    cage_extrusion: float = CAGE_EXTRUSION_M,
    max_ray_distance: float = MAX_RAY_DISTANCE_M,
) -> TwoPassNormals:
    """Tangent → float32 object space → atlas tangent.

    Rule T4 flips Y before pass 1 (the vector form of ``1 - G``). Rule T5's cage
    is ``cage_extrusion=0.001`` and ``max_ray_distance=0.002``. A sample whose
    ``ray_distance`` is greater than ``max_ray_distance`` misses and becomes a
    flat +Z normal; a coincident surface (distance 0) hits. Pass 2 reads the
    float32 object buffer, so that intermediate is not discarded.
    """
    validate_cage(cage_extrusion, max_ray_distance)
    src = np.asarray(n_tangent, dtype=np.float64)
    if src.shape[-1] != 3:
        raise AtlasBakeError(f"tangent normals must end in 3 components, got {src.shape}")
    if invert_normal_y:
        src = src.copy()
        src[..., 1] *= -1.0
    src = renormalize(src)
    tbn = np.asarray(src_tbn, dtype=np.float64)
    obj64 = _tbn_mul(tbn, src)
    obj32 = np.ascontiguousarray(obj64.astype(np.float32))
    dst = destination_tbn(tbn, rot90)
    tangent = renormalize(_tbn_solve(dst, obj32.astype(np.float64)))
    distance = np.asarray(ray_distance, dtype=np.float64)
    miss = distance > max_ray_distance
    if np.any(miss):
        flat_t = np.zeros_like(tangent)
        flat_t[..., 2] = 1.0
        flat_o = np.zeros(obj32.shape, dtype=np.float32)
        flat_o[..., 2] = np.float32(1.0)
        miss_t = np.broadcast_to(miss, tangent.shape[:-1])
        tangent = np.where(miss_t[..., None], flat_t, tangent)
        obj32 = np.where(miss_t[..., None], flat_o, obj32)
    return TwoPassNormals(tangent=tangent, object_space=obj32)


def validate_cage(cage_extrusion: float = CAGE_EXTRUSION_M, max_ray_distance: float = MAX_RAY_DISTANCE_M) -> None:
    """Stock two-pass cage: extrusion 0.001 m inside a 0.002 m ray."""
    if cage_extrusion < 0 or max_ray_distance <= 0:
        raise AtlasBakeError("cage_extrusion must be >= 0 and max_ray_distance must be > 0")
    if cage_extrusion >= max_ray_distance:
        raise AtlasBakeError(
            "cage_extrusion must be smaller than max_ray_distance "
            f"(got {cage_extrusion} and {max_ray_distance}; stock is 0.001 and 0.002)"
        )


def dilate_color(
    image: np.ndarray,
    coverage: np.ndarray,
    padding: int,
    blocked: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Copy island texels outward by ``padding`` pixels (8-connected).

    Content is never overwritten. ``blocked`` texels (skin) are not written and
    do not spread. Returns the dilated image and the occupied mask.
    """
    if padding < 0:
        raise AtlasBakeError("padding must be non-negative")
    out = np.array(image, copy=True)
    occ = np.asarray(coverage, dtype=bool).copy()
    if occ.shape != out.shape[:2]:
        raise AtlasBakeError(f"coverage shape {occ.shape} does not match image {out.shape[:2]}")
    wall = None if blocked is None else np.asarray(blocked, dtype=bool)
    if wall is not None and wall.shape != occ.shape:
        raise AtlasBakeError(f"blocked mask shape {wall.shape} does not match image {occ.shape}")
    if wall is not None:
        occ &= ~wall
    shifts = ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1))
    for _ in range(padding):
        claimed = np.zeros(occ.shape, dtype=bool)
        updated = out.copy()
        grew = False
        for dy, dx in shifts:
            src_mask = _shift_bool(occ, dy, dx)
            take = src_mask & ~occ & ~claimed
            if wall is not None:
                take &= ~wall
            if not np.any(take):
                continue
            updated[take] = _shift_color(out, dy, dx)[take]
            claimed |= take
            grew = True
        if not grew:
            break
        out = updated
        occ |= claimed
    return out, occ


def finish_normal_map(
    normal: np.ndarray,
    coverage: np.ndarray,
    *,
    skin: np.ndarray | None = None,
    padding: int = DEFAULT_PADDING,
) -> np.ndarray:
    """T12 dilate, T8 flat fill, T6 renormalize.

    ``padding`` is 12–16 px. Skin and any texel the dilation does not reach
    become ``(0, 0, 1)``, which encodes as (128, 128, 255).
    """
    _check_padding(padding)
    n = np.array(normal, dtype=np.float64, copy=True)
    if n.ndim != 3 or n.shape[-1] != 3:
        raise AtlasBakeError(f"normal map must be (H, W, 3), got {n.shape}")
    cov = np.asarray(coverage, dtype=bool).copy()
    if skin is not None:
        wall = np.asarray(skin, dtype=bool)
        cov &= ~wall
        n[wall] = FLAT_NORMAL
    else:
        wall = None
    n[~cov] = FLAT_NORMAL
    dilated, occupied = dilate_color(n, cov, padding, blocked=wall)
    dilated[~occupied] = FLAT_NORMAL
    return renormalize(dilated)


def flat_normal_rgb(shape: tuple[int, ...]) -> np.ndarray:
    """uint8 image of (128, 128, 255), the T8 storage colour."""
    rgb = np.empty(shape + (3,), dtype=np.uint8)
    rgb[..., 0] = FLAT_NORMAL_RGB[0]
    rgb[..., 1] = FLAT_NORMAL_RGB[1]
    rgb[..., 2] = FLAT_NORMAL_RGB[2]
    return rgb


def bake_atlas_numpy(
    manifest: AtlasTransformManifest,
    donors: Mapping[int, DonorRaster],
    *,
    skin_mask: np.ndarray | None = None,
    padding_px: int = DEFAULT_PADDING,
    cage_extrusion: float = CAGE_EXTRUSION_M,
    max_ray_distance: float = MAX_RAY_DISTANCE_M,
) -> AtlasImages:
    """Raster stand-in for the Cycles bake. Does not import ``bpy``.

    Diffuse is sRGB at ``manifest`` size (production 2048×1024). Alpha is a
    separate linear coverage pass thresholded at 0.5 (T2). Specular is sRGB at
    half resolution (1024×512), with T11 remap and T9–T11 warnings. Normals are
    Non-Color linear: T4 invert, then T5 two-pass, then T12 dilation and T8 fill.
    """
    _check_padding(padding_px)
    validate_cage(cage_extrusion, max_ray_distance)
    width, height = manifest.width, manifest.height
    sw, sh = manifest.specular_width, manifest.specular_height
    diffuse = np.zeros((height, width, 3), dtype=np.float64)
    alpha = np.zeros((height, width), dtype=np.float64)
    specular = np.zeros((sh, sw, 3), dtype=np.float64)
    normal = np.zeros((height, width, 3), dtype=np.float64)
    normal[..., 2] = 1.0
    cov_df = np.zeros((height, width), dtype=bool)
    cov_sp = np.zeros((sh, sw), dtype=bool)
    colour_spec = np.zeros((sh, sw), dtype=bool)
    had_spec = np.zeros((sh, sw), dtype=bool)

    by_id = {item.island_id: item for item in manifest.islands}
    if set(donors) != set(by_id):
        missing = sorted(set(by_id) - set(donors))
        extra = sorted(set(donors) - set(by_id))
        raise AtlasBakeError(f"donor rasters must match manifest islands, missing {missing}, extra {extra}")

    for island_id, donor in donors.items():
        island = by_id[island_id]
        _raster_island(
            island,
            donor,
            diffuse,
            alpha,
            specular,
            normal,
            cov_df,
            cov_sp,
            colour_spec,
            had_spec,
            cage_extrusion=cage_extrusion,
            max_ray_distance=max_ray_distance,
        )

    skin = None if skin_mask is None else np.asarray(skin_mask, dtype=bool)
    if skin is not None and skin.shape != (height, width):
        raise AtlasBakeError(f"skin mask must be {(height, width)}, got {skin.shape}")
    skin_sp = None if skin is None else _resize_mask(skin, sh, sw)

    # Threshold the linear alpha pass before dilation so the gutter copies the 1-bit cut.
    alpha_bit = threshold_cutout(alpha)
    # Content that failed the cut stays in the colour gutter logic via coverage of samples,
    # but transparent texels still occupy the island. Dilation uses geometric coverage.
    if skin is not None:
        cov_df = cov_df & ~skin
        diffuse[skin] = 0
        alpha_bit = alpha_bit.copy()
        alpha_bit[skin] = 0
    diffuse, _ = dilate_color(diffuse, cov_df, padding_px, blocked=skin)
    alpha_bit, _ = dilate_color(alpha_bit, cov_df, padding_px, blocked=skin)
    spec_pad = max(1, padding_px // 2) if (sw, sh) != (width, height) else padding_px
    # Half-res gutter is the same UV margin: 16 px on 2048 is 8 px on 1024.
    if skin_sp is not None:
        cov_sp = cov_sp & ~skin_sp
        colour_spec = colour_spec & ~skin_sp
        had_spec = had_spec & ~skin_sp
        specular[skin_sp] = 0
    specular, _ = dilate_color(specular, cov_sp, spec_pad, blocked=skin_sp)

    normal_cov = cov_df
    finished = finish_normal_map(normal, normal_cov, skin=skin, padding=padding_px)

    warnings: list[str] = []
    # Luma over every island that supplied a specular map (split and colour together).
    if np.any(had_spec):
        warnings.extend(audit_specular(specular, had_spec, check_luma=True, check_correlation=False))
    if np.any(colour_spec):
        warnings.extend(
            audit_specular(specular, colour_spec, check_luma=False, check_correlation=True)
        )

    df_u8 = _float_to_srgb_u8(diffuse)
    sp_u8 = _float_to_srgb_u8(specular)
    return AtlasImages(
        diffuse=df_u8,
        alpha=np.asarray(alpha_bit, dtype=np.uint8),
        specular=sp_u8,
        normal=finished,
        warnings=tuple(warnings),
        manifest=manifest,
    )


def encode_atlas_dds(
    diffuse: np.ndarray,
    alpha: np.ndarray | None,
    specular: np.ndarray,
    normal: np.ndarray,
    *,
    diffuse_spec: MapSpec | None = None,
    normal_spec: MapSpec | None = None,
    specular_spec: MapSpec | None = None,
) -> dict[str, bytes]:
    """BC1 sheets with CryEngine stamps (Rule T13).

    Defaults are production sizes: ``_df`` / ``_ddn`` 2048×1024 × 9 mips,
    ``_sp`` 1024×512 × 8 mips. Pass a :class:`aacm.dds.MapSpec` to encode a
    smaller synthetic image in tests. Level-0 normals are unit length before
    :func:`aacm.dds.write_normal`, which renormalizes every lower mip inside
    ``encode_normal_map`` and stamps flag 0x40, ``FYRC``, and ``CExtCEnd``
    through :func:`aacm.dds.write_dds`. Diffuse and specular go through
    :func:`aacm.dds.write_diffuse` and :func:`aacm.dds.write_specular`
    (sRGB flag 0x800, same trailer).
    """
    df_spec = DIFFUSE if diffuse_spec is None else diffuse_spec
    n_spec = NORMAL if normal_spec is None else normal_spec
    sp_spec = SPECULAR if specular_spec is None else specular_spec
    # Level 0 is unit-length here. write_normal -> encode_normal_map -> normal_mips
    # renormalizes every lower mip before BC1 (Rule T6) and write_dds stamps T13.
    return {
        "df": write_diffuse(np.asarray(diffuse), None if alpha is None else np.asarray(alpha), df_spec),
        "ddn": write_normal(renormalize(normal), n_spec),
        "sp": write_specular(np.asarray(specular), sp_spec),
    }


def diffuse_bake_settings(
    width: int = ATLAS_WIDTH,
    height: int = ATLAS_HEIGHT,
    margin_px: int = GUTTER_PX,
) -> dict[str, object]:
    """Cycles ``_df`` contract (Rule T2). Shared by the Blender function and tests."""
    return {
        "width": width,
        "height": height,
        "colorspace": "sRGB",
        "alpha_colorspace": "Non-Color",
        "mips": mip_count_to(width, height, 8, 4),
        "margin_px": margin_px,
        "alpha_cutoff": ALPHA_CUTOUT,
        "bake_type": "EMIT",
        "engine": "CYCLES",
    }


def specular_bake_settings(
    width: int = SPECULAR_WIDTH,
    height: int = SPECULAR_HEIGHT,
    margin_px: int = GUTTER_PX // 2,
) -> dict[str, object]:
    """Cycles ``_sp`` contract (Rules T9–T11)."""
    return {
        "width": width,
        "height": height,
        "colorspace": "sRGB",
        "mips": mip_count_to(width, height, 8, 4),
        "margin_px": margin_px,
        "bake_type": "EMIT",
        "engine": "CYCLES",
        "luma_median_ref": SPEC_LUMA_MEDIAN_REF,
        "luma_p95_max": SPEC_LUMA_P95_MAX,
    }


def normal_bake_settings(
    width: int = ATLAS_WIDTH,
    height: int = ATLAS_HEIGHT,
    *,
    cage_extrusion: float = CAGE_EXTRUSION_M,
    max_ray_distance: float = MAX_RAY_DISTANCE_M,
) -> dict[str, object]:
    """Cycles ``_ddn`` two-pass contract (Rules T4, T5, T6)."""
    validate_cage(cage_extrusion, max_ray_distance)
    return {
        "width": width,
        "height": height,
        "colorspace": "Non-Color",
        "float_buffer": True,
        "mips": mip_count_to(width, height, 8, 4),
        "pass1_space": "OBJECT",
        "pass2_space": "TANGENT",
        "normal_axes": ("POS_X", "POS_Y", "POS_Z"),
        "cage_extrusion": cage_extrusion,
        "max_ray_distance": max_ray_distance,
        "bake_type": "NORMAL",
        "engine": "CYCLES",
    }


def bake_atlas_cycles(
    source_obj: object,
    target_obj: object,
    manifest: AtlasTransformManifest,
    donors_by_material: Mapping[str, DonorRaster] | None = None,
    *,
    skin_mask: np.ndarray | None = None,
    padding_px: int = DEFAULT_PADDING,
    cage_extrusion: float = CAGE_EXTRUSION_M,
    max_ray_distance: float = MAX_RAY_DISTANCE_M,
) -> AtlasImages:
    """Headless Cycles bake. Imports ``bpy`` only when called.

    ``source_obj`` carries UV layer ``UV_Source`` and the donor materials.
    ``target_obj`` is a duplicate whose only UV layer is ``UV_Atlas``, so the
    tangent basis is the atlas (Rule T5). The five steps are:

    1. T4 — honour ``invert_normal_y`` on the normal image before the bake.
    2. T2 — EMIT ``_df`` into an sRGB 2048×1024 image, then a linear EMIT of
       alpha, thresholded at 0.5.
    3. T9–T11 — EMIT ``_sp`` into an sRGB 1024×512 image, remap when
       ``dst_shader`` is set, and audit luma.
    4. T5 — NORMAL bake, object space, into a 32-bit float buffer; then
       selected-to-active NORMAL bake, tangent space, +X/+Y/+Z,
       ``cage_extrusion=0.001``, ``max_ray_distance=0.002``.
    5. The numpy post path (T6, T8, T12) dilates, fills, and renormalizes.

    ``donors_by_material`` is optional metadata (shader class, invert flag) keyed
    by Blender material name. Pixel colours come from the bake, not from it.
    """
    bpy = _import_bpy()
    df_cfg = diffuse_bake_settings(manifest.width, manifest.height)
    sp_cfg = specular_bake_settings(manifest.specular_width, manifest.specular_height)
    n_cfg = normal_bake_settings(
        manifest.width,
        manifest.height,
        cage_extrusion=cage_extrusion,
        max_ray_distance=max_ray_distance,
    )
    _check_padding(padding_px)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.render.bake.margin = int(df_cfg["margin_px"])
    scene.render.bake.use_clear = True

    df_img = _new_image(bpy, "kitbash_df", manifest.width, manifest.height, float_buffer=False)
    _set_colorspace(df_img, "sRGB")
    a_img = _new_image(bpy, "kitbash_df_alpha", manifest.width, manifest.height, float_buffer=True)
    _set_colorspace(a_img, "Non-Color")
    sp_img = _new_image(bpy, "kitbash_sp", manifest.specular_width, manifest.specular_height, float_buffer=False)
    _set_colorspace(sp_img, "sRGB")
    obj_img = _new_image(bpy, "kitbash_ddn_object", manifest.width, manifest.height, float_buffer=True)
    _set_colorspace(obj_img, "Non-Color")
    tan_img = _new_image(bpy, "kitbash_ddn", manifest.width, manifest.height, float_buffer=True)
    _set_colorspace(tan_img, "Non-Color")

    _prepare_emit_targets(bpy, source_obj, df_img, kind="color")
    _select_only(bpy, source_obj)
    bpy.ops.object.bake(type="EMIT")
    diffuse = _image_rgb(df_img)

    _prepare_emit_targets(bpy, source_obj, a_img, kind="alpha")
    _select_only(bpy, source_obj)
    bpy.ops.object.bake(type="EMIT")
    alpha = threshold_cutout(_image_rgb(a_img)[..., 0])

    _prepare_emit_targets(bpy, source_obj, sp_img, kind="specular")
    _select_only(bpy, source_obj)
    scene.render.bake.margin = int(sp_cfg["margin_px"])
    bpy.ops.object.bake(type="EMIT")
    specular = _image_rgb(sp_img)
    specular = _apply_cycles_shader_overrides(specular, source_obj, donors_by_material)

    # Pass 1: tangent (UV_Source) → 32-bit object space, on the source.
    _prepare_normal_pass(bpy, source_obj, obj_img, space="OBJECT", donors_by_material=donors_by_material)
    _select_only(bpy, source_obj)
    _set_normal_bake(scene, n_cfg, selected_to_active=False)
    bpy.ops.object.bake(type="NORMAL")

    # Pass 2: object → tangent of UV_Atlas only, selected (source) to active (target).
    _prepare_normal_pass(bpy, source_obj, obj_img, space="OBJECT", donors_by_material=donors_by_material, from_object_buffer=True)
    _assign_bake_target(bpy, target_obj, tan_img)
    _select_pair(bpy, source_obj, target_obj)
    _set_normal_bake(scene, n_cfg, selected_to_active=True)
    bpy.ops.object.bake(type="NORMAL")
    normal = _image_normal(tan_img)

    # Island rects are the only content. Everything else, including skin, is the
    # T8 flat fill after the T12 pad. Specular statistics use the same rects so
    # empty texels cannot hide a bright island.
    coverage = _coverage_from_manifest(manifest, manifest.width, manifest.height)
    spec_coverage = _coverage_from_manifest(manifest, manifest.specular_width, manifest.specular_height)
    finished = finish_normal_map(normal, coverage, skin=skin_mask, padding=padding_px)
    warnings = audit_specular(specular, spec_coverage, check_luma=True, check_correlation=False)
    return AtlasImages(
        diffuse=_float_to_srgb_u8(diffuse),
        alpha=np.asarray(alpha, dtype=np.uint8),
        specular=_float_to_srgb_u8(specular),
        normal=finished,
        warnings=tuple(warnings),
        manifest=manifest,
    )


# --- packing internals ------------------------------------------------------------------------------------


def _pixel_size(island: SourceIsland, linear_scale: float) -> tuple[int, int]:
    u0, v0, u1, v1 = island.src_bounds
    pw = int(round(abs(u1 - u0) * island.src_width * linear_scale))
    ph = int(round(abs(v1 - v0) * island.src_height * linear_scale))
    return max(pw, 1), max(ph, 1)


def _sizes_fit_tile(sizes: Sequence[tuple[int, int]], gutter: int, tile: int) -> bool:
    limit = tile - gutter
    if limit < 1:
        return False
    return all(max(w, h) <= limit for w, h in sizes)


def _pack_with_overflow(
    islands: Sequence[SourceIsland],
    sizes: Sequence[tuple[int, int]],
    gutter: int,
    tile: int,
) -> tuple[dict[int, tuple[int, int, int, int, int]], dict[int, str]] | None:
    left, right = _assign_tiles(islands, sizes)
    seen: set[tuple[tuple[int, ...], tuple[int, ...]]] = set()
    for _ in range(len(islands) + 2):
        key = (tuple(sorted(left)), tuple(sorted(right)))
        if key in seen:
            return None
        seen.add(key)
        placed_left = _maxrects(left, sizes, gutter, tile)
        placed_right = _maxrects(right, sizes, gutter, tile)
        if placed_left is not None and placed_right is not None:
            placed: dict[int, tuple[int, int, int, int, int]] = {}
            tiles: dict[int, str] = {}
            placed.update(placed_left)
            placed.update(placed_right)
            for index in left:
                tiles[index] = "left"
            for index in right:
                tiles[index] = "right"
            return placed, tiles
        if placed_left is None and left:
            victim = min(left, key=lambda i: sizes[i][0] * sizes[i][1])
            left = [i for i in left if i != victim]
            right = [*right, victim]
            continue
        if placed_right is None and right:
            victim = min(right, key=lambda i: sizes[i][0] * sizes[i][1])
            right = [i for i in right if i != victim]
            left = [*left, victim]
            continue
        return None
    return None


def _assign_tiles(
    islands: Sequence[SourceIsland],
    sizes: Sequence[tuple[int, int]],
) -> tuple[list[int], list[int]]:
    left: list[int] = []
    right: list[int] = []
    flex: list[int] = []
    for index, island in enumerate(islands):
        if island.shader == _ILLUM:
            left.append(index)
        elif island.shader == _CLOTH:
            right.append(index)
        else:
            flex.append(index)

    def area(ids: Sequence[int]) -> int:
        return sum(sizes[i][0] * sizes[i][1] for i in ids)

    for index in sorted(flex, key=lambda i: sizes[i][0] * sizes[i][1], reverse=True):
        if area(left) <= area(right):
            left.append(index)
        else:
            right.append(index)
    return left, right


def _maxrects(
    indices: Sequence[int],
    sizes: Sequence[tuple[int, int]],
    gutter: int,
    tile: int,
) -> dict[int, tuple[int, int, int, int, int]] | None:
    """Return ``index -> (x, y, width, height, rot90)`` content rects, or None."""
    if not indices:
        return {}
    free = [(0, 0, tile, tile)]
    placed: dict[int, tuple[int, int, int, int, int]] = {}
    order = sorted(indices, key=lambda i: max(sizes[i]), reverse=True)
    for index in order:
        spot = _find_spot(free, sizes[index][0], sizes[index][1], gutter)
        if spot is None:
            return None
        x, y, rot, cw, ch, ew, eh = spot
        placed[index] = (x, y, cw, ch, rot)
        free = _consume(free, (x, y, ew, eh))
    return placed


def _find_spot(
    free: Sequence[tuple[int, int, int, int]],
    width: int,
    height: int,
    gutter: int,
) -> tuple[int, int, int, int, int, int, int] | None:
    """Best short-side fit. rot 0 wins a tie so squares do not spin."""
    best: tuple | None = None
    for rot, cw, ch in ((0, width, height), (1, height, width)):
        ew, eh = cw + gutter, ch + gutter
        for fx, fy, fw, fh in free:
            if ew <= fw and eh <= fh:
                short = min(fw - ew, fh - eh)
                long = max(fw - ew, fh - eh)
                score = (short, long, rot, fy, fx)
                if best is None or score < best[0]:
                    best = (score, fx, fy, rot, cw, ch, ew, eh)
    if best is None:
        return None
    _, fx, fy, rot, cw, ch, ew, eh = best
    return fx, fy, rot, cw, ch, ew, eh


def _consume(
    free: Sequence[tuple[int, int, int, int]],
    placed: tuple[int, int, int, int],
) -> list[tuple[int, int, int, int]]:
    px, py, pw, ph = placed
    born: list[tuple[int, int, int, int]] = []
    for fx, fy, fw, fh in free:
        if not _rects_overlap(fx, fy, fw, fh, px, py, pw, ph):
            born.append((fx, fy, fw, fh))
            continue
        if px > fx:
            born.append((fx, fy, px - fx, fh))
        if px + pw < fx + fw:
            born.append((px + pw, fy, fx + fw - (px + pw), fh))
        if py > fy:
            born.append((fx, fy, fw, py - fy))
        if py + ph < fy + fh:
            born.append((fx, py + ph, fw, fy + fh - (py + ph)))
    return _prune_free(born)


def _prune_free(rects: Sequence[tuple[int, int, int, int]]) -> list[tuple[int, int, int, int]]:
    kept: list[tuple[int, int, int, int]] = []
    usable = [r for r in rects if r[2] > 0 and r[3] > 0]
    for i, rect in enumerate(usable):
        drop = False
        for j, other in enumerate(usable):
            if i == j:
                continue
            if _rect_contains(other, rect) and (not _rect_contains(rect, other) or j < i):
                drop = True
                break
        if not drop:
            kept.append(rect)
    return kept


def _rects_overlap(ax, ay, aw, ah, bx, by, bw, bh) -> bool:
    return ax < bx + bw and ax + aw > bx and ay < by + bh and ay + ah > by


def _rect_contains(outer: tuple[int, int, int, int], inner: tuple[int, int, int, int]) -> bool:
    ox, oy, ow, oh = outer
    ix, iy, iw, ih = inner
    return ix >= ox and iy >= oy and ix + iw <= ox + ow and iy + ih <= oy + oh


def _tile_pixels_to_atlas(px, py, pw, ph, tile: str, tile_size: int, atlas_width: int):
    """Left ``u * 0.5``, right ``0.5 + u * 0.5``. V is shared with the square tile."""
    tu0 = px / tile_size
    tv0 = py / tile_size
    tu1 = (px + pw) / tile_size
    tv1 = (py + ph) / tile_size
    if tile == "left":
        au0, au1 = tu0 * 0.5, tu1 * 0.5
    elif tile == "right":
        au0, au1 = 0.5 + tu0 * 0.5, 0.5 + tu1 * 0.5
    else:
        raise AtlasBakeError(f"tile must be left or right, got {tile!r}")
    # tile_size == atlas height, and atlas width is 2 * tile_size, so
    # tu * 0.5 == px / atlas_width. V maps 1:1.
    _ = atlas_width
    return au0, tv0, au1, tv1


def _transform_from_rect(island: SourceIsland, *, rot90: int, au0, av0, au1, av1, tile: str) -> IslandTransform:
    u0, v0, u1, v1 = island.src_bounds
    sw = u1 - u0
    sh = v1 - v0
    if rot90 % 2 == 0:
        scale_u = (au1 - au0) / sw
        scale_v = (av1 - av0) / sh
    else:
        scale_u = (au1 - au0) / sh
        scale_v = (av1 - av0) / sw
    return IslandTransform(
        island_id=island.island_id,
        donor_part_id=island.donor_part_id,
        src_bounds=island.src_bounds,
        tx=float(au0),
        ty=float(av0),
        scale_u=float(scale_u),
        scale_v=float(scale_v),
        rot90=int(rot90),
        tile=tile,  # type: ignore[arg-type]
    )


def _rotate_local(x, y, w, h, rot90: int):
    if rot90 == 0:
        return x, y
    if rot90 == 1:
        return h - y, x
    if rot90 == 2:
        return w - x, h - y
    if rot90 == 3:
        return y, w - x
    raise AtlasBakeError(f"rot90 must be 0..3, got {rot90}")


def _unrotate_local(xr, yr, w, h, rot90: int):
    if rot90 == 0:
        return xr, yr
    if rot90 == 1:
        return yr, h - xr
    if rot90 == 2:
        return w - xr, h - yr
    if rot90 == 3:
        return w - yr, xr
    raise AtlasBakeError(f"rot90 must be 0..3, got {rot90}")


# --- sampling / bake internals ----------------------------------------------------------------------------


def _raster_island(
    island: IslandTransform,
    donor: DonorRaster,
    diffuse,
    alpha,
    specular,
    normal,
    cov_df,
    cov_sp,
    colour_spec,
    had_spec,
    *,
    cage_extrusion: float,
    max_ray_distance: float,
) -> None:
    rect = island_pixel_rect(island, diffuse.shape[1], diffuse.shape[0])
    _splat_color(island, donor, rect, diffuse, alpha, cov_df)
    _splat_spec(island, donor, specular, cov_sp, colour_spec, had_spec)
    _splat_normal(
        island,
        donor,
        rect,
        normal,
        cage_extrusion=cage_extrusion,
        max_ray_distance=max_ray_distance,
    )


def _splat_color(island, donor, rect, diffuse, alpha, cov_df) -> None:
    x, y, w, h = rect
    if w < 1 or h < 1:
        return
    rows, cols = _pixel_grid(x, y, w, h, diffuse.shape[1], diffuse.shape[0])
    u, v = _grid_uv(cols, rows, diffuse.shape[1], diffuse.shape[0])
    su, sv = invert_island_uv(u, v, island)
    nu, nv = _normalize_bounds(su, sv, island.src_bounds)
    diffuse[rows, cols] = _sample_nearest(_as_rgb_float(donor.diffuse), nu, nv)
    if donor.alpha is None:
        alpha[rows, cols] = 1.0
    else:
        alpha[rows, cols] = _as_unit(_sample_nearest(np.asarray(donor.alpha), nu, nv))
    cov_df[rows, cols] = True


def _splat_spec(island, donor, specular, cov_sp, colour_spec, had_spec) -> None:
    if donor.specular is None:
        return
    height, width = specular.shape[:2]
    rect = island_pixel_rect(island, width, height)
    x, y, w, h = rect
    if w < 1 or h < 1:
        # Sub-texel on the half-res sheet still owns the nearest spec pixel.
        x = min(width - 1, int(np.floor((island.tx + island.scale_u * 0) * width)))
        y = min(height - 1, int(np.floor(island.ty * height)))
        w, h = 1, 1
    rows, cols = _pixel_grid(x, y, w, h, width, height)
    u, v = _grid_uv(cols, rows, width, height)
    su, sv = invert_island_uv(u, v, island)
    nu, nv = _normalize_bounds(su, sv, island.src_bounds)
    sampled = _sample_nearest(_as_rgb_float(donor.specular), nu, nv)
    remapped = remap_specular(sampled, donor.src_shader, donor.dst_shader)
    specular[rows, cols] = remapped
    cov_sp[rows, cols] = True
    had_spec[rows, cols] = True
    dst = donor.dst_shader or donor.src_shader
    if dst == _CLOTH or (donor.dst_shader == _CLOTH):
        colour_spec[rows, cols] = True
    elif donor.src_shader == _CLOTH and donor.dst_shader is None:
        colour_spec[rows, cols] = True


def _splat_normal(island, donor, rect, normal, *, cage_extrusion, max_ray_distance) -> None:
    x, y, w, h = rect
    if w < 1 or h < 1:
        return
    rows, cols = _pixel_grid(x, y, w, h, normal.shape[1], normal.shape[0])
    if donor.normal is None:
        sampled = np.zeros(rows.shape + (3,), dtype=np.float64)
        sampled[..., 2] = 1.0
    else:
        u, v = _grid_uv(cols, rows, normal.shape[1], normal.shape[0])
        su, sv = invert_island_uv(u, v, island)
        nu, nv = _normalize_bounds(su, sv, island.src_bounds)
        sampled = _sample_nearest(np.asarray(donor.normal, dtype=np.float64), nu, nv)
    tbn = np.eye(3) if donor.src_tbn is None else np.asarray(donor.src_tbn, dtype=np.float64)
    encoded = two_pass_reencode_normals(
        sampled,
        tbn,
        island.rot90,
        invert_normal_y=donor.invert_normal_y,
        ray_distance=donor.ray_distance,
        cage_extrusion=cage_extrusion,
        max_ray_distance=max_ray_distance,
    )
    normal[rows, cols] = encoded.tangent


def _coverage_from_manifest(manifest: AtlasTransformManifest, width: int, height: int) -> np.ndarray:
    coverage = np.zeros((height, width), dtype=bool)
    for island in manifest.islands:
        x, y, w, h = island_pixel_rect(island, width, height)
        if w < 1 or h < 1:
            continue
        rows, cols = _pixel_grid(x, y, w, h, width, height)
        coverage[rows, cols] = True
    return coverage


def _pixel_grid(x, y, w, h, atlas_w, atlas_h):
    """Image rows/cols for a bottom-left UV rectangle. Row 0 is the top of the image."""
    x1 = min(atlas_w, x + w)
    y1 = min(atlas_h, y + h)
    x0 = max(0, x)
    y0 = max(0, y)
    cols = np.arange(x0, x1)
    # UV y0 is the bottom edge. Image row (atlas_h - y1) is the top of the rect.
    row_top = atlas_h - y1
    row_bot = atlas_h - y0
    rows_1d = np.arange(max(0, row_top), min(atlas_h, row_bot))
    rr, cc = np.meshgrid(rows_1d, cols, indexing="ij")
    return rr, cc


def _grid_uv(cols, rows, width, height):
    u = (cols.astype(np.float64) + 0.5) / float(width)
    v = 1.0 - (rows.astype(np.float64) + 0.5) / float(height)
    return u, v


def _normalize_bounds(u, v, bounds):
    u0, v0, u1, v1 = bounds
    return (u - u0) / (u1 - u0), (v - v0) / (v1 - v0)


def _sample_nearest(image: np.ndarray, su, sv):
    """Nearest sample. ``sv`` 0 is the bottom of the image (UV convention)."""
    img = np.asarray(image)
    if img.ndim == 2:
        height, width = img.shape
        channels = None
    else:
        height, width = img.shape[:2]
        channels = img.shape[2]
    x = np.clip(np.rint(np.asarray(su, dtype=np.float64) * width - 0.5), 0, width - 1).astype(np.int64)
    y = np.clip(np.rint((1.0 - np.asarray(sv, dtype=np.float64)) * height - 0.5), 0, height - 1).astype(np.int64)
    if channels is None:
        return img[y, x]
    return img[y, x]


def _resize_mask(mask: np.ndarray, height: int, width: int) -> np.ndarray:
    src_h, src_w = mask.shape
    ys = np.linspace(0, src_h - 1, height)
    xs = np.linspace(0, src_w - 1, width)
    yi = np.rint(ys).astype(np.int64)
    xi = np.rint(xs).astype(np.int64)
    return np.asarray(mask, dtype=bool)[yi][:, xi]


def _as_rgb_float(rgb: np.ndarray) -> np.ndarray:
    image = np.asarray(rgb)
    if image.ndim == 1 and image.shape[0] == 3:
        image = image.reshape(1, 1, 3)
    if image.shape[-1] != 3:
        raise AtlasBakeError(f"RGB image must end in 3 channels, got {image.shape}")
    out = image.astype(np.float64)
    if np.issubdtype(image.dtype, np.integer):
        out = out / 255.0
    return out


def _as_unit(values: np.ndarray) -> np.ndarray:
    raw = np.asarray(values)
    if np.issubdtype(raw.dtype, np.integer):
        return raw.astype(np.float64) / 255.0
    return raw.astype(np.float64)


def _float_to_srgb_u8(image: np.ndarray) -> np.ndarray:
    return np.clip(np.round(np.asarray(image, dtype=np.float64) * 255.0), 0, 255).astype(np.uint8)


def _luma(rgb: np.ndarray) -> np.ndarray:
    image = np.asarray(rgb, dtype=np.float64)
    return 0.2126 * image[..., 0] + 0.7152 * image[..., 1] + 0.0722 * image[..., 2]


def _rg_correlation(red: np.ndarray, green: np.ndarray) -> float:
    r = np.asarray(red, dtype=np.float64).reshape(-1)
    g = np.asarray(green, dtype=np.float64).reshape(-1)
    if r.size < 2:
        return 1.0 if abs(float(r.mean()) - float(g.mean())) <= 0.05 else 0.0
    r_std = float(r.std())
    g_std = float(g.std())
    if r_std < 1e-8 and g_std < 1e-8:
        return 1.0 if abs(float(r.mean()) - float(g.mean())) <= 0.05 else 0.0
    if r_std < 1e-8 or g_std < 1e-8:
        return 0.0
    return float(np.corrcoef(r, g)[0, 1])


def _align_tbn(tbn: np.ndarray, normal: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Broadcast a single TBN across a grid of normals, or accept a matching batch."""
    vec = np.asarray(normal, dtype=np.float64)
    basis = np.asarray(tbn, dtype=np.float64)
    target = vec.shape[:-1] + (3, 3)
    return np.broadcast_to(basis, target), vec


def _tbn_mul(tbn: np.ndarray, normal: np.ndarray) -> np.ndarray:
    basis, vec = _align_tbn(tbn, normal)
    return np.einsum("...ij,...j->...i", basis, vec)


def _tbn_solve(tbn: np.ndarray, obj: np.ndarray) -> np.ndarray:
    # Force ``b`` to (..., 3, 1). A leading batch axis of length 3 makes
    # ``linalg.solve`` read a plain (..., 3) vector as a matrix.
    basis, vec = _align_tbn(tbn, obj)
    solved = np.linalg.solve(basis.reshape(-1, 3, 3), vec.reshape(-1, 3, 1))
    return solved.reshape(vec.shape)


def _shift_bool(mask: np.ndarray, dy: int, dx: int) -> np.ndarray:
    out = np.roll(mask, (dy, dx), axis=(0, 1))
    if dy > 0:
        out[:dy, :] = False
    elif dy < 0:
        out[dy:, :] = False
    if dx > 0:
        out[:, :dx] = False
    elif dx < 0:
        out[:, dx:] = False
    return out


def _shift_color(image: np.ndarray, dy: int, dx: int) -> np.ndarray:
    return np.roll(image, (dy, dx), axis=(0, 1))


def _check_padding(padding: int) -> None:
    if padding < PADDING_MIN or padding > PADDING_MAX:
        raise AtlasBakeError(f"island padding must be {PADDING_MIN}..{PADDING_MAX} px (Rule T12), got {padding}")


# --- Cycles (imported only by bake_atlas_cycles) ----------------------------------------------------------


def _import_bpy():
    try:
        import bpy
    except ImportError as exc:
        raise AtlasBakeError(
            "bake_atlas_cycles needs Blender (bpy). Use bake_atlas_numpy for the raster stand-in."
        ) from exc
    return bpy


def _new_image(bpy, name: str, width: int, height: int, *, float_buffer: bool):
    if name in bpy.data.images:
        bpy.data.images.remove(bpy.data.images[name])
    return bpy.data.images.new(name, width=width, height=height, alpha=True, float_buffer=float_buffer)


def _set_colorspace(image, name: str) -> None:
    try:
        image.colorspace_settings.name = name
    except TypeError:
        image.colorspace_settings.name = "sRGB" if name == "sRGB" else "Non-Color"


def _image_rgb(image) -> np.ndarray:
    width, height = image.size
    flat = np.array(image.pixels[:], dtype=np.float64).reshape(height, width, 4)
    # Blender stores the bottom row first.
    flat = flat[::-1]
    return flat[..., :3]


def _image_normal(image) -> np.ndarray:
    """Bake result is 0–1 RGB. Decode to a linear vector and renormalize."""
    rgb = _image_rgb(image)
    return renormalize(rgb * 2.0 - 1.0)


def _active_uv(obj, name: str) -> None:
    mesh = obj.data
    if name not in mesh.uv_layers:
        mesh.uv_layers.new(name=name)
    mesh.uv_layers[name].active = True
    mesh.uv_layers[name].active_render = True


def _select_only(bpy, obj) -> None:
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def _select_pair(bpy, source, target) -> None:
    bpy.ops.object.select_all(action="DESELECT")
    source.select_set(True)
    target.select_set(True)
    bpy.context.view_layer.objects.active = target


def _assign_bake_target(bpy, obj, image) -> None:
    mat = obj.active_material
    if mat is None:
        mat = bpy.data.materials.new(name=f"{obj.name}_atlas")
        obj.data.materials.append(mat)
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    tex = nodes.get("kitbash_bake_target")
    if tex is None:
        tex = nodes.new("ShaderNodeTexImage")
        tex.name = "kitbash_bake_target"
    tex.image = image
    nodes.active = tex


# Image datablocks created by bake_atlas_cycles. They are outputs, never donors.
_BAKE_OUTPUT_IMAGES = frozenset({
    "kitbash_df",
    "kitbash_df_alpha",
    "kitbash_sp",
    "kitbash_ddn",
    "kitbash_ddn_object",
})
_DONOR_NODE = {
    "color": "kitbash_src_df",
    "alpha": "kitbash_src_df",
    "specular": "kitbash_src_sp",
    "normal": "kitbash_src_ddn",
}
_DONOR_SUFFIX = {
    "color": ("_df",),
    "alpha": ("_df",),
    "specular": ("_sp",),
    "normal": ("_ddn",),
}


def donor_image_choice(nodes: Sequence[tuple[str, str | None]], kind: str) -> str:
    """Return the shader-node name that holds the donor map for ``kind``.

    ``nodes`` is ``(node_name, image_name)``. Bake-output images and the
    object-space buffer are never donors. There is no "first image texture"
    fallback: a missing or ambiguous map raises :class:`AtlasBakeError`.
    """

    if kind not in _DONOR_NODE:
        raise AtlasBakeError(f"unknown donor map kind {kind!r}")
    preferred = _DONOR_NODE[kind]
    by_name = {name: image for name, image in nodes}
    preferred_image = by_name.get(preferred)
    if preferred_image and not _is_bake_output_image(preferred_image):
        return preferred
    matches: list[str] = []
    for name, image in nodes:
        if name == preferred or name in ("kitbash_bake_target", "kitbash_object_src"):
            continue
        if not image or _is_bake_output_image(image):
            continue
        stem = _image_stem(image)
        if any(stem.endswith(suffix) for suffix in _DONOR_SUFFIX[kind]):
            matches.append(name)
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise AtlasBakeError(
            f"{kind} bake matches more than one donor image node: {matches}; "
            f"name the intended node {preferred}"
        )
    raise AtlasBakeError(
        f"no donor image for the {kind} bake; expected node {preferred} "
        f"or an image whose name ends with {_DONOR_SUFFIX[kind]}"
    )


def _image_stem(image: str) -> str:
    """Filename stem with a file extension and Blender's ``.001`` suffix removed."""

    base = image.replace("\\", "/").rsplit("/", 1)[-1].lower()
    changed = True
    while changed:
        changed = False
        stem, dot, suffix = base.rpartition(".")
        if dot and (suffix.isdigit() or (suffix.isalpha() and 1 <= len(suffix) <= 4)):
            base = stem
            changed = True
    return base


def _is_bake_output_image(image: str) -> bool:
    """True for our bake datablocks, including ``kitbash_df.001`` and ``kitbash_df.dds``."""

    if image in _BAKE_OUTPUT_IMAGES or image.lower() in _BAKE_OUTPUT_IMAGES:
        return True
    stem = _image_stem(image)
    return stem in _BAKE_OUTPUT_IMAGES or stem.startswith("kitbash_")


def _donor_image_node(nodes, kind: str):
    """Image node that holds the donor map for ``kind``. Never a bake output."""

    pairs = []
    for node in nodes:
        if getattr(node, "bl_idname", "") != "ShaderNodeTexImage":
            continue
        image = getattr(node, "image", None)
        pairs.append((node.name, None if image is None else getattr(image, "name", None)))
    return nodes[donor_image_choice(pairs, kind)]


def _prepare_emit_targets(bpy, source, image, *, kind: str) -> None:
    """EMIT the donor image on UV_Source into a separate, unconnected bake target.

    ``image`` is the empty sheet Cycles writes. It is assigned only to
    ``kitbash_bake_target``, which is the active node and is not the Emission
    colour. Sampling that empty sheet is what made the bake blank.
    """
    _active_uv(source, "UV_Source")
    for slot in source.material_slots:
        mat = slot.material
        if mat is None:
            continue
        mat.use_nodes = True
        tree = mat.node_tree
        nodes = tree.nodes
        links = tree.links
        out = _ensure_node(nodes, "ShaderNodeOutputMaterial", "kitbash_out")
        emit = _ensure_node(nodes, "ShaderNodeEmission", "kitbash_emit")
        tex = _donor_image_node(nodes, kind)
        if tex is None or getattr(tex, "image", None) is None:
            raise AtlasBakeError(
                f"material {mat.name!r} has no donor image for the {kind} bake; "
                "refusing to sample the empty bake target"
            )
        uv = _ensure_node(nodes, "ShaderNodeUVMap", "kitbash_uv_source")
        uv.uv_map = "UV_Source"
        links.new(uv.outputs["UV"], tex.inputs["Vector"])
        if kind == "alpha":
            links.new(tex.outputs["Alpha"], emit.inputs["Color"])
        else:
            links.new(tex.outputs["Color"], emit.inputs["Color"])
        links.new(emit.outputs["Emission"], out.inputs["Surface"])
        bake = _ensure_node(nodes, "ShaderNodeTexImage", "kitbash_bake_target")
        bake.image = image
        nodes.active = bake


def _prepare_normal_pass(bpy, source, image, *, space: str, donors_by_material, from_object_buffer: bool = False) -> None:
    """Wire UV_Source → normal map → Principled, and select ``image`` as the bake target.

    Pass 1 (``from_object_buffer`` false) samples the donor ``_ddn`` in tangent
    space. Pass 2 samples the float object-space buffer in object space. Y is
    inverted here when the donor metadata says so (Rule T4), before the bake.
    """
    for slot in source.material_slots:
        mat = slot.material
        if mat is None:
            continue
        mat.use_nodes = True
        nodes = mat.node_tree.nodes
        links = mat.node_tree.links
        principled = _ensure_node(nodes, "ShaderNodeBsdfPrincipled", "kitbash_principled")
        out = _ensure_node(nodes, "ShaderNodeOutputMaterial", "kitbash_out")
        nmap = _ensure_node(nodes, "ShaderNodeNormalMap", "kitbash_nmap")
        if from_object_buffer:
            # Separate from kitbash_src_ddn so a later pass 1 still reads the donor.
            tex = _ensure_node(nodes, "ShaderNodeTexImage", "kitbash_object_src")
        else:
            tex = _donor_image_node(nodes, "normal")
        uv = _ensure_node(nodes, "ShaderNodeUVMap", "kitbash_uv_source")
        uv.uv_map = "UV_Source"
        if from_object_buffer:
            tex.image = image
        elif getattr(tex, "image", None) is None:
            raise AtlasBakeError(
                f"material {mat.name!r} has no donor normal image; "
                "refusing to sample the empty object-space target"
            )
        try:
            tex.image.colorspace_settings.name = "Non-Color"
        except (TypeError, AttributeError):
            pass
        nmap.space = "OBJECT" if space == "OBJECT" and from_object_buffer else "TANGENT"
        nmap.uv_map = "UV_Source"
        links.new(uv.outputs["UV"], tex.inputs["Vector"])
        color = tex.outputs["Color"]
        meta = None if donors_by_material is None else donors_by_material.get(mat.name)
        if meta is not None and meta.invert_normal_y and not from_object_buffer:
            invert = _ensure_node(nodes, "ShaderNodeInvert", "kitbash_invert_y")
            sep = _ensure_node(nodes, "ShaderNodeSeparateColor", "kitbash_sep")
            comb = _ensure_node(nodes, "ShaderNodeCombineColor", "kitbash_comb")
            links.new(color, sep.inputs["Color"])
            links.new(sep.outputs["Green"], invert.inputs["Color"])
            links.new(sep.outputs["Red"], comb.inputs["Red"])
            links.new(invert.outputs["Color"], comb.inputs["Green"])
            links.new(sep.outputs["Blue"], comb.inputs["Blue"])
            color = comb.outputs["Color"]
        links.new(color, nmap.inputs["Color"])
        links.new(nmap.outputs["Normal"], principled.inputs["Normal"])
        links.new(principled.outputs["BSDF"], out.inputs["Surface"])
        if from_object_buffer:
            # Pass 2 writes onto the active object. Its bake target is assigned
            # separately; this node must keep sampling the object-space buffer.
            nodes.active = tex
        else:
            bake = _ensure_node(nodes, "ShaderNodeTexImage", "kitbash_bake_target")
            bake.image = image
            nodes.active = bake


def _set_normal_bake(scene, cfg: Mapping[str, object], *, selected_to_active: bool) -> None:
    bake = scene.render.bake
    bake.normal_space = str(cfg["pass1_space"] if not selected_to_active else cfg["pass2_space"])
    axes = cfg["normal_axes"]
    bake.normal_r, bake.normal_g, bake.normal_b = axes
    bake.use_selected_to_active = selected_to_active
    bake.use_cage = selected_to_active
    bake.cage_extrusion = float(cfg["cage_extrusion"])
    bake.max_ray_distance = float(cfg["max_ray_distance"])


def _apply_cycles_shader_overrides(specular, source_obj, donors_by_material):
    """Per-material overrides are applied by the numpy remap when metadata is present.

    The EMIT bake has already mixed every material into one sheet, so a single
    global override is the Blender-side hook. Mixed classes should be baked
    through :func:`bake_atlas_numpy` per island, which knows each island's rect.
    """
    if not donors_by_material:
        return specular
    flags = {(d.src_shader, d.dst_shader) for d in donors_by_material.values()}
    if len(flags) == 1:
        src, dst = next(iter(flags))
        return remap_specular(specular, src, dst)
    _ = source_obj
    return specular


def _ensure_node(nodes, bl_idname: str, name: str):
    node = nodes.get(name)
    if node is None or node.bl_idname != bl_idname:
        if node is not None:
            nodes.remove(node)
        node = nodes.new(bl_idname)
        node.name = name
    return node
