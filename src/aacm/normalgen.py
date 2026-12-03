"""Normal map (_ddn) generator: layers -> RNM blend -> per-region strength -> padding -> DXT1 with renormalised mips.

Layers (each can be switched off), combined in this order with a reoriented normal blend (RNM):
  bake     a tangent-space normal map baked in Blender (high poly -> game mesh), strength
  height   a painted height map: strength, blur, invert
  diffuse  detail from the diffuse's luma, frequency split into fine / medium / large bands (weak defaults:
           real maps correlate only 0.31 with their diffuse), blur, contrast, invert, ignore colour edges
  override a "flatten / boost" mask: 128 = neutral, 0 = flat, 255 = twice the tilt; opacity
A bypass map (the designer's own _ddn, any convention) skips all of that: it is only validated, optionally
green-flipped and rescaled, then encoded.

Convention: tangent space, Y+ (green = up the image, Blender's default); n = rgb * 2 - 1, unit length, blue
correct (the DXT1 path in the shader uses all three channels).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

from aacm import dds, regions

FLAT = np.array([0.0, 0.0, 1.0])
TILT_RANGE = (0.03, 0.3)


# --- Settings (all sliders; saved in costume.json) --------------------------------------------------------

@dataclass
class BakeLayer:
    enabled: bool = True
    path: str | None = None  # tangent-space normal map, Y+
    strength: float = 1.0


@dataclass
class HeightLayer:
    enabled: bool = True
    path: str | None = None  # greyscale, white = high
    strength: float = 4.0  # slope multiplier: height 0..1, per pixel at 2048 wide
    blur: float = 0.0
    invert: bool = False


@dataclass
class DiffuseDetailLayer:
    enabled: bool = True
    fine: float = 0.6  # weight of the fine band (stitching, weave)
    medium: float = 0.3
    large: float = 0.0
    blur: float = 0.5  # pre-blur radius in pixels (removes encoder noise)
    contrast: float = 1.0
    invert: bool = False
    ignore_colour_edges: float = 0.7  # 0..1: how much to suppress edges that are colour changes (prints)
    strength: float = 1.8


@dataclass
class OverrideLayer:
    enabled: bool = True
    path: str | None = None
    opacity: float = 1.0


@dataclass
class BypassLayer:
    path: str | None = None
    flip_green: bool = False  # set for DirectX (Y-) maps
    strength: float = 1.0


@dataclass
class NormalSettings:
    bypass: BypassLayer = field(default_factory=BypassLayer)
    bake: BakeLayer = field(default_factory=BakeLayer)
    height: HeightLayer = field(default_factory=HeightLayer)
    diffuse: DiffuseDetailLayer = field(default_factory=DiffuseDetailLayer)
    override: OverrideLayer = field(default_factory=OverrideLayer)
    region_strength: dict[str, float] = field(default_factory=dict)  # slot name -> multiplier (default 1)
    padding: int = regions.DEFAULT_PADDING
    seam_fade: int = 3  # pixels over which tilt fades to flat at island borders (UV seams); 0 = off


@dataclass
class NormalResult:
    normals: np.ndarray  # (H, W, 3) unit, level 0
    dds: bytes
    tilt_median: float
    warnings: list[str]
    report: list[str]


# --- Image helpers ----------------------------------------------------------------------------------------

def load_image(path: str | Path, size: tuple[int, int] | None = None, mode: str = "RGB") -> np.ndarray:
    """PNG/TGA/... via Pillow or a game DDS; resized (bicubic, per channel in float) to `size` = (W, H)."""
    path = Path(path)
    if path.suffix.lower() == ".dds":
        px = dds.read_level0(path.read_bytes())
        arr = px[..., :3] if mode == "RGB" else (px[..., :3].mean(-1) if mode == "L" else px)
        arr = arr.astype(np.float64)
    else:
        img = Image.open(path)
        arr = np.asarray(img.convert(mode if mode != "L" else "L"), dtype=np.float64)
    return resize(arr, size) if size and arr.shape[1::-1] != tuple(size) else arr


def resize(arr: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    chans = arr[..., None] if arr.ndim == 2 else arr
    out = np.stack([np.asarray(Image.fromarray(chans[..., c].astype(np.float32), "F").resize(size, Image.BICUBIC))
                    for c in range(chans.shape[-1])], -1).astype(np.float64)
    return out[..., 0] if arr.ndim == 2 else out


def blur(img: np.ndarray, radius: float) -> np.ndarray:
    """Approximate Gaussian (sigma ~ radius) by three box blurs, edge-clamped; (H, W[, C])."""
    if radius <= 0:
        return img
    r = max(1, int(round(radius * 0.9)))
    out = img.astype(np.float64)
    for _ in range(3):
        for axis in (0, 1):
            pad = [(0, 0)] * out.ndim
            pad[axis] = (r + 1, r)
            p = np.pad(out, pad, mode="edge")
            c = np.cumsum(p, axis=axis)
            n = out.shape[axis]
            hi = np.take(c, np.arange(2 * r + 1, 2 * r + 1 + n), axis=axis)
            lo = np.take(c, np.arange(0, n), axis=axis)
            out = (hi - lo) / (2 * r + 1)
    return out


def luma(rgb: np.ndarray) -> np.ndarray:
    return rgb[..., :3] @ np.array([0.2126, 0.7152, 0.0722])


def normalize(n: np.ndarray) -> np.ndarray:
    return n / np.maximum(np.linalg.norm(n, axis=-1, keepdims=True), 1e-12)


def rgb_to_normals(rgb: np.ndarray) -> np.ndarray:
    return normalize(rgb[..., :3].astype(np.float64) / 127.5 - 1)


# --- Building blocks --------------------------------------------------------------------------------------

def height_to_normal(h: np.ndarray, strength: float) -> np.ndarray:
    """Height (H, W), any scale -> unit normals, Y+. Scharr gradients; `strength` scales the slope.

    Tangent = +u (right), bitangent = up the image (-row): n = (-dH/dx, +dH/drow, 1)."""
    p = np.pad(h, 1, mode="edge")
    gx = (3 * (p[:-2, 2:] - p[:-2, :-2]) + 10 * (p[1:-1, 2:] - p[1:-1, :-2]) + 3 * (p[2:, 2:] - p[2:, :-2])) / 32
    gy = (3 * (p[2:, :-2] - p[:-2, :-2]) + 10 * (p[2:, 1:-1] - p[:-2, 1:-1]) + 3 * (p[2:, 2:] - p[:-2, 2:])) / 32
    return normalize(np.stack([-strength * gx, strength * gy, np.ones_like(h)], -1))


def rnm(base: np.ndarray, detail: np.ndarray) -> np.ndarray:
    """Reoriented normal mapping: `detail` applied on top of `base` (both unit, tangent space)."""
    t = base + np.array([0.0, 0.0, 1.0])
    u = detail * np.array([-1.0, -1.0, 1.0])
    r = t * (np.sum(t * u, -1, keepdims=True) / np.maximum(t[..., 2:3], 1e-12)) - u
    return normalize(r)


def scale_tilt(n: np.ndarray, k) -> np.ndarray:
    """Multiply the XY tilt by k (scalar or (H, W)) and renormalise; k = 0 gives flat."""
    k = np.asarray(k, dtype=np.float64)
    if k.ndim == 2:
        k = k[..., None]
    out = n.copy()
    out[..., :2] *= k
    return normalize(out)


def diffuse_height(rgb: np.ndarray, s: DiffuseDetailLayer) -> np.ndarray:
    """Frequency-split pseudo height from the diffuse (0-255 RGB), roughly unit-scaled."""
    y = blur(luma(rgb) / 255.0, s.blur)
    b1, b2, b3 = blur(y, 2), blur(y, 8), blur(y, 32)
    h = s.fine * (y - b1) + s.medium * (b1 - b2) + s.large * (b2 - b3)
    h = np.sign(h) * np.abs(h * 8) ** (1 / max(s.contrast, 1e-3)) / 8
    return -h if s.invert else h


def colour_edge_weight(rgb: np.ndarray, amount: float) -> np.ndarray:
    """1 where edges are mostly brightness (folds, stitching), down to 1-amount where they are hue changes."""
    if amount <= 0:
        return np.ones(rgb.shape[:2])
    c = rgb[..., :3] / 255.0 - (luma(rgb) / 255.0)[..., None]  # chroma
    gy, gx = np.gradient(blur(c, 1), axis=(0, 1))
    chroma_edge = np.sqrt((gx ** 2 + gy ** 2).sum(-1))
    ly, lx = np.gradient(blur(luma(rgb) / 255.0, 1))
    luma_edge = np.sqrt(lx ** 2 + ly ** 2)
    ratio = chroma_edge / (chroma_edge + luma_edge + 1e-4)
    return 1 - amount * blur(np.clip(ratio * 2, 0, 1), 2)


def override_factor(mask: np.ndarray, opacity: float) -> np.ndarray:
    """Grey mask 0..255: 128 neutral (1), 0 flat (0), 255 boost (2); blended by opacity."""
    k = np.where(mask <= 128, mask / 128.0, 1 + (mask - 128) / 127.0)
    return 1 + opacity * (k - 1)


def tilt_median(n: np.ndarray, where: np.ndarray) -> float:
    xy = np.linalg.norm(n[..., :2][where], axis=-1)
    return float(np.median(xy)) if xy.size else 0.0


# --- Generator --------------------------------------------------------------------------------------------

def _resolve_opt_path(p: str | None, base_dir: Path | None) -> Path | None:
    """Resolve an optional asset path against `base_dir` when relative."""
    if not p:
        return None
    path = Path(p)
    return path if path.is_absolute() or base_dir is None else (base_dir / path)


def generate(diffuse: np.ndarray, rm: regions.RegionMap | None, settings: NormalSettings,
             spec: dds.MapSpec = dds.NORMAL, base_dir: Path | None = None) -> NormalResult:
    """diffuse: (H, W, 3) 0-255 at the map size; rm: region map at the same size (None = all used)."""
    size = (spec.width, spec.height)
    h, w = spec.height, spec.width
    report, warnings = [], []
    used = rm.used() if rm is not None else np.ones((h, w), bool)
    core = rm.core if rm is not None else used

    bypass_p = _resolve_opt_path(settings.bypass.path, base_dir)
    if bypass_p is not None:
        b = settings.bypass
        n = rgb_to_normals(load_image(bypass_p, size))
        if b.flip_green:
            n[..., 1] *= -1
        n = scale_tilt(n, b.strength)
        report.append(f"bypass: {b.path} (flip green {b.flip_green}, strength {b.strength})")
        tm = tilt_median(n, core)
        _tilt_warning(tm, warnings)
        return NormalResult(n, dds.write_normal(n, spec), tm, warnings, report)

    n = np.broadcast_to(FLAT, (h, w, 3)).copy()
    s = settings
    bake_p = _resolve_opt_path(s.bake.path, base_dir) if s.bake.enabled else None
    if bake_p is not None:
        n = rnm(n, scale_tilt(rgb_to_normals(load_image(bake_p, size)), s.bake.strength))
        report.append(f"bake: {s.bake.path} x{s.bake.strength}")
    height_p = _resolve_opt_path(s.height.path, base_dir) if s.height.enabled else None
    if height_p is not None:
        hh = blur(load_image(height_p, size, "L") / 255.0, s.height.blur)
        n = rnm(n, height_to_normal(-hh if s.height.invert else hh, s.height.strength * w / 2048))
        report.append(f"height: {s.height.path} x{s.height.strength}")
    if s.diffuse.enabled and diffuse is not None:
        # Continue the islands' own colours outwards first, so island borders don't read as folds.
        src = diffuse.astype(np.float64)
        if rm is not None:  # source: islands minus their 1-px rasterised rim (often background colour)
            src = regions.fill_holes(src, regions.edge_distance(core, 1) > 1)
        hd = diffuse_height(src, s.diffuse)
        dn = height_to_normal(hd, s.diffuse.strength * w / 2048 * 32)
        dn = scale_tilt(dn, colour_edge_weight(src, s.diffuse.ignore_colour_edges))
        n = rnm(n, dn)
        report.append(f"diffuse detail: fine {s.diffuse.fine}, medium {s.diffuse.medium}, large {s.diffuse.large}, "
                      f"strength {s.diffuse.strength}")
    override_p = _resolve_opt_path(s.override.path, base_dir) if s.override.enabled else None
    if override_p is not None:
        n = scale_tilt(n, override_factor(load_image(override_p, size, "L"), s.override.opacity))
        report.append(f"override: {s.override.path} opacity {s.override.opacity}")

    # Per region: strength multiplier per slot, flat where the sheet isn't sampled (skin, unused).
    k = np.zeros((h, w))
    if rm is not None:
        for slot in rm.slots:
            if slot.name.startswith("id:"):
                kind = slot.name[3:]
                strength = s.region_strength.get(slot.name, s.region_strength.get(kind, 1.0))
            else:
                strength = s.region_strength.get(slot.name, 1.0)
            k[rm.labels == slot.index] = strength
        report.append("flattened: skin (nude texture) and unused areas")
        if s.seam_fade > 0:
            k *= np.clip((regions.edge_distance(core, s.seam_fade) - 1) / s.seam_fade, 0, 1) * core + ~core
            report.append(f"seam fade: {s.seam_fade} px")
    else:
        k[:] = 1.0
    n = scale_tilt(n, k)
    # Padding: islands' own values extended outwards, flat beyond.
    if rm is not None:
        n = normalize(regions.pad_image(n, core, s.padding, fill=FLAT))
    tm = tilt_median(n, core)
    _tilt_warning(tm, warnings)
    return NormalResult(n, dds.write_normal(n, spec), tm, warnings, report)


def _tilt_warning(tm: float, warnings: list[str]) -> None:
    lo, hi = TILT_RANGE
    if not lo <= tm <= hi:
        warnings.append(f"median tilt {tm:.3f} is outside the game's usual {lo}-{hi} (real maps: median 0.08)")
