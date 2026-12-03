"""Loads CryEngine .chr/.cgf meshes, companion .mtl materials, and DDS/PNG textures into render-ready arrays."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from aacm import config, dds, mtl
from aacm.chr import CostumeChr
from aacm.chunks import (
    STREAM_NORMALS,
    STREAM_POSITIONS,
    STREAM_TANGENTS,
    STREAM_TEXCOORDS,
)
from aacm.refs import normalize_game_path


@dataclass
class TextureAsset:
    """One unique texture referenced by one or more submaterial slots."""

    key: str  # normalized path or identifier
    display_name: str
    map_kind: str  # "Diffuse", "Normalmap", "Specular", etc.
    source_path: Path | None  # resolved on-disk path (usually .dds)
    game_path: str  # path string as written in .mtl
    rgba: np.ndarray | None = None  # (H, W, 4) uint8
    width: int = 0
    height: int = 0
    override_path: Path | None = None  # live-watched PNG/DDS/TGA edited in GIMP
    submaterial_indices: list[int] = field(default_factory=list)


@dataclass
class RenderMaterial:
    index: int
    name: str
    shader: str
    genmask: int
    diffuse_color: tuple[float, float, float] = (1.0, 1.0, 1.0)
    specular_color: tuple[float, float, float] = (1.0, 1.0, 1.0)
    specular_level: float = 1.0
    shininess: float = 32.0
    alpha_test: float = 0.0
    split_specular: bool = False
    is_cut: bool = False
    is_skin: bool = False
    visible: bool = True
    diffuse_key: str | None = None
    normal_key: str | None = None
    specular_key: str | None = None


@dataclass
class RenderSubset:
    first_index: int
    num_indices: int
    mat_id: int


@dataclass
class LoadedModel:
    chr_path: Path
    mtl_path: Path | None
    name: str
    positions: np.ndarray  # (N, 3) float32
    normals: np.ndarray  # (N, 3) float32
    uvs: np.ndarray  # (N, 2) float32
    tangents: np.ndarray  # (N, 4) float32 (xyz + handedness)
    indices: np.ndarray  # (M,) uint32
    subsets: list[RenderSubset]
    materials: list[RenderMaterial]
    textures: dict[str, TextureAsset]
    bbox_min: np.ndarray
    bbox_max: np.ndarray

    @property
    def num_verts(self) -> int:
        return int(len(self.positions))

    @property
    def num_tris(self) -> int:
        return int(len(self.indices) // 3)


def _parse_rgb(val: str | None, default: tuple[float, float, float]) -> tuple[float, float, float]:
    if not val:
        return default
    parts = [p.strip() for p in val.split(",")]
    if len(parts) < 3:
        return default
    try:
        return (float(parts[0]), float(parts[1]), float(parts[2]))
    except ValueError:
        return default


def _parse_float(val: str | None, default: float) -> float:
    if not val:
        return default
    try:
        return float(val)
    except ValueError:
        return default


def decode_image_file(path: Path) -> np.ndarray:
    """Decode a .dds, .png, .tga, .jpg, .bmp, .webp, or .tif into (H, W, 4) uint8 RGBA."""
    suffix = path.suffix.lower()
    if suffix == ".dds":
        raw = path.read_bytes()
        try:
            rgba = dds.read_level0(raw)
            if rgba.ndim == 3 and rgba.shape[2] == 4:
                return np.ascontiguousarray(rgba, dtype=np.uint8)
        except Exception:
            pass
        # Fallback to Pillow for uncompressed/DX10/BC7 DDS files
        with Image.open(path) as im:
            return np.ascontiguousarray(np.array(im.convert("RGBA"), dtype=np.uint8))

    with Image.open(path) as im:
        return np.ascontiguousarray(np.array(im.convert("RGBA"), dtype=np.uint8))


def export_texture_to_file(rgba: np.ndarray, out_path: Path, map_kind: str = "Diffuse") -> Path:
    """Export an (H, W, 4) uint8 RGBA texture to PNG, TGA, BMP, or CryEngine DDS."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    suffix = out_path.suffix.lower()
    if suffix == ".dds":
        h, w = rgba.shape[:2]
        mips = dds.mip_count_to(w, h, 8 if w >= 8 else 1, 4 if h >= 4 else 1)
        kind = map_kind.lower()
        if "normal" in kind:
            n = (rgba[:, :, :3].astype(np.float32) / 127.5) - 1.0
            norm = np.linalg.norm(n, axis=-1, keepdims=True)
            n = np.where(norm > 1e-6, n / np.maximum(norm, 1e-6), np.array([0.0, 0.0, 1.0], dtype=np.float32))
            spec = dds.MapSpec(w, h, mips, b"DXT1", dds.CRY_NORMALMAP)
            out_path.write_bytes(dds.write_normal(n, spec))
        elif "spec" in kind:
            spec = dds.MapSpec(w, h, mips, b"DXT1", dds.CRY_SRGB)
            out_path.write_bytes(dds.write_specular(rgba[:, :, :3], spec))
        else:
            has_alpha = bool(np.any(rgba[:, :, 3] < 250))
            spec = dds.MapSpec(w, h, mips, b"DXT1", dds.CRY_SRGB)
            out_path.write_bytes(dds.write_diffuse(rgba[:, :, :3], rgba[:, :, 3] if has_alpha else None, spec))
        return out_path

    img = Image.fromarray(rgba, mode="RGBA")
    img.save(out_path)
    return out_path


def _find_game_roots(chr_path: Path) -> list[Path]:
    """Return candidate roots that contain a `game/` folder (for resolving .mtl texture paths)."""
    roots: list[Path] = []
    for parent in chr_path.resolve().parents:
        if parent.name.lower() == "game":
            roots.append(parent.parent)
        elif (parent / "game").is_dir():
            roots.append(parent)
            break

    try:
        refs = config.refs_dir()
        for sub in ("aac35", "1.2"):
            cand = refs / sub
            if cand.is_dir() and cand not in roots:
                roots.append(cand)
    except Exception:
        pass
    return roots


def _resolve_texture_path(game_file: str, chr_dir: Path, game_roots: list[Path]) -> Path | None:
    if not game_file:
        return None
    norm = normalize_game_path(game_file)
    # 1. Exact relative path under known game roots (e.g. refs/aac35/game/...)
    for root in game_roots:
        p = root / norm
        if p.is_file():
            return p
    # 2. Same directory as the .chr file (by filename)
    fname = Path(norm).name
    local = chr_dir / fname
    if local.is_file():
        return local
    # 3. Case-insensitive match in chr_dir
    fname_low = fname.lower()
    if chr_dir.is_dir():
        for child in chr_dir.iterdir():
            if child.is_file() and child.name.lower() == fname_low:
                return child
    return None


def _find_companion_mtl(chr_path: Path) -> Path | None:
    direct = chr_path.with_suffix(".mtl")
    if direct.is_file():
        return direct
    stem = chr_path.stem
    for sep in ("_lod", "_h"):
        if sep in stem:
            base = stem.split(sep)[0]
            cand = chr_path.with_name(base + ".mtl")
            if cand.is_file():
                return cand
    # Fallback: single .mtl in same directory
    mtls = sorted(chr_path.parent.glob("*.mtl"))
    return mtls[0] if len(mtls) == 1 else None


def _compute_normals(positions: np.ndarray, indices: np.ndarray) -> np.ndarray:
    tris = indices.reshape(-1, 3)
    p0 = positions[tris[:, 0]]
    p1 = positions[tris[:, 1]]
    p2 = positions[tris[:, 2]]
    fn = np.cross(p1 - p0, p2 - p0)
    nrm = np.zeros_like(positions, dtype=np.float32)
    np.add.at(nrm, tris[:, 0], fn)
    np.add.at(nrm, tris[:, 1], fn)
    np.add.at(nrm, tris[:, 2], fn)
    lens = np.linalg.norm(nrm, axis=1, keepdims=True)
    return np.where(lens > 1e-8, nrm / np.maximum(lens, 1e-8), np.array([0.0, 0.0, 1.0], dtype=np.float32))


def _extract_tangents(
    chr_obj: CostumeChr, positions: np.ndarray, normals: np.ndarray, uvs: np.ndarray, indices: np.ndarray
) -> np.ndarray:
    n = len(positions)
    tan_stream = chr_obj.stream(STREAM_TANGENTS)
    if tan_stream is not None and len(tan_stream.data) == n:
        raw = tan_stream.data
        t = raw["tangent"][:, :3].astype(np.float32) / 32767.0
        b = raw["bitangent"][:, :3].astype(np.float32) / 32767.0
        t_len = np.linalg.norm(t, axis=1, keepdims=True)
        t = np.where(t_len > 1e-6, t / np.maximum(t_len, 1e-6), np.array([1.0, 0.0, 0.0], dtype=np.float32))
        # Handedness: sign of dot(cross(N, T), B)
        cross_nt = np.cross(normals, t)
        w = np.where(np.sum(cross_nt * b, axis=1, keepdims=True) < 0.0, -1.0, 1.0).astype(np.float32)
        return np.concatenate([t, w], axis=1).astype(np.float32)

    # Fallback: compute per-vertex tangents from triangles + UVs
    tris = indices.reshape(-1, 3)
    p0, p1, p2 = positions[tris[:, 0]], positions[tris[:, 1]], positions[tris[:, 2]]
    uv0, uv1, uv2 = uvs[tris[:, 0]], uvs[tris[:, 1]], uvs[tris[:, 2]]
    dp1, dp2 = p1 - p0, p2 - p0
    duv1, duv2 = uv1 - uv0, uv2 - uv0
    det = duv1[:, 0] * duv2[:, 1] - duv1[:, 1] * duv2[:, 0]
    inv_det = np.where(np.abs(det) > 1e-8, 1.0 / np.where(np.abs(det) > 1e-8, det, 1.0), 0.0)
    ft = (dp1 * duv2[:, 1:2] - dp2 * duv1[:, 1:2]) * inv_det[:, None]
    tan_acc = np.zeros((n, 3), dtype=np.float32)
    np.add.at(tan_acc, tris[:, 0], ft)
    np.add.at(tan_acc, tris[:, 1], ft)
    np.add.at(tan_acc, tris[:, 2], ft)
    # Gram-Schmidt orthogonalize against normal
    tan_acc = tan_acc - normals * np.sum(normals * tan_acc, axis=1, keepdims=True)
    lens = np.linalg.norm(tan_acc, axis=1, keepdims=True)
    tan_acc = np.where(lens > 1e-6, tan_acc / np.maximum(lens, 1e-6), np.array([1.0, 0.0, 0.0], dtype=np.float32))
    w = np.ones((n, 1), dtype=np.float32)
    return np.concatenate([tan_acc, w], axis=1).astype(np.float32)


def load_model(chr_path: str | Path) -> LoadedModel:
    """Load a CryEngine .chr model and its companion .mtl + textures."""
    path = Path(chr_path).resolve()
    chr_obj = CostumeChr.read_file(path)

    positions = np.ascontiguousarray(chr_obj.positions, dtype=np.float32)
    indices = np.ascontiguousarray(chr_obj.indices, dtype=np.uint32)

    nrm_stream = chr_obj.stream(STREAM_NORMALS)
    if nrm_stream is not None and len(nrm_stream.data) == len(positions):
        normals = np.ascontiguousarray(nrm_stream.data, dtype=np.float32)
    else:
        normals = _compute_normals(positions, indices)

    uv_stream = chr_obj.stream(STREAM_TEXCOORDS)
    if uv_stream is not None and len(uv_stream.data) == len(positions):
        uvs = np.ascontiguousarray(uv_stream.data, dtype=np.float32)
    else:
        uvs = np.zeros((len(positions), 2), dtype=np.float32)

    tangents = _extract_tangents(chr_obj, positions, normals, uvs, indices)

    subsets: list[RenderSubset] = []
    max_mat_id = -1
    for s in chr_obj.subsets.subsets:
        mat_id = int(s["mat_id"])
        max_mat_id = max(max_mat_id, mat_id)
        subsets.append(RenderSubset(int(s["first_index"]), int(s["num_indices"]), mat_id))

    mtl_path = _find_companion_mtl(path)
    game_roots = _find_game_roots(path)
    textures: dict[str, TextureAsset] = {}
    materials: list[RenderMaterial] = []

    if mtl_path is not None and mtl_path.is_file():
        mf = mtl.parse(mtl_path)
        for idx, sub in enumerate(mf.submaterials):
            shader_low = sub.shader.lower()
            is_cut = shader_low == "cut"
            is_skin = shader_low == "humanskin"
            # Check split specular flag (%SPLIT_GLOSS_MAP is bit 0x8 on Illum in both 1.2 and aac35)
            split_spec = shader_low in ("illum", "metal", "layeredmaterial") and bool(sub.genmask & 0x8)
            rm = RenderMaterial(
                index=idx,
                name=sub.name or f"Material_{idx}",
                shader=sub.shader or "Illum",
                genmask=sub.genmask,
                diffuse_color=_parse_rgb(sub.attrs.get("Diffuse"), (1.0, 1.0, 1.0)),
                specular_color=_parse_rgb(sub.attrs.get("Specular"), (1.0, 1.0, 1.0)),
                specular_level=_parse_float(sub.attrs.get("SpecularLevel"), 1.0),
                shininess=_parse_float(sub.attrs.get("Shininess"), 32.0),
                alpha_test=_parse_float(sub.attrs.get("AlphaTest"), 0.0),
                split_specular=split_spec,
                is_cut=is_cut,
                is_skin=is_skin,
                visible=not is_cut,
            )

            for ts in sub.textures:
                map_low = ts.map.lower()
                if map_low not in ("diffuse", "normalmap", "specular", "bumpmap", "subsurface", "[1] custom", "custom"):
                    continue
                if not ts.file:
                    continue
                resolved = _resolve_texture_path(ts.file, path.parent, game_roots)
                key = str(resolved.resolve()) if resolved else f"missing::{normalize_game_path(ts.file)}"

                if key not in textures:
                    rgba = None
                    w, h = 0, 0
                    if resolved is not None and resolved.is_file():
                        try:
                            rgba = decode_image_file(resolved)
                            h, w = rgba.shape[:2]
                        except Exception:
                            rgba = None
                    textures[key] = TextureAsset(
                        key=key,
                        display_name=Path(ts.file.replace("\\", "/")).name,
                        map_kind=ts.map,
                        source_path=resolved,
                        game_path=ts.file,
                        rgba=rgba,
                        width=w,
                        height=h,
                        submaterial_indices=[idx],
                    )
                else:
                    if idx not in textures[key].submaterial_indices:
                        textures[key].submaterial_indices.append(idx)

                if map_low == "diffuse":
                    rm.diffuse_key = key
                elif map_low in ("normalmap", "bumpmap"):
                    rm.normal_key = key
                elif map_low == "specular":
                    rm.specular_key = key

            materials.append(rm)

    # Ensure there is a RenderMaterial for every mat_id referenced by subsets
    while len(materials) <= max_mat_id:
        idx = len(materials)
        materials.append(RenderMaterial(index=idx, name=f"Material_{idx}", shader="Illum", genmask=0))

    if len(positions):
        bbox_min = positions.min(axis=0).astype(np.float32)
        bbox_max = positions.max(axis=0).astype(np.float32)
    else:
        bbox_min = np.zeros(3, dtype=np.float32)
        bbox_max = np.ones(3, dtype=np.float32)

    return LoadedModel(
        chr_path=path,
        mtl_path=mtl_path,
        name=path.stem,
        positions=positions,
        normals=normals,
        uvs=uvs,
        tangents=tangents,
        indices=indices,
        subsets=subsets,
        materials=materials,
        textures=textures,
        bbox_min=bbox_min,
        bbox_max=bbox_max,
    )


def discover_local_models() -> list[tuple[str, Path]]:
    """Find cached/extracted .chr files in refs/ and out/ for quick browsing."""
    found: list[tuple[str, Path]] = []
    try:
        roots = [config.refs_dir(), config.project_root() / "out"]
    except Exception:
        roots = []

    seen: set[Path] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for p in sorted(root.rglob("*.chr")):
            stem_low = p.stem.lower()
            if "_lod" in stem_low:
                continue
            rp = p.resolve()
            if rp in seen:
                continue
            seen.add(rp)
            try:
                label = str(p.relative_to(root.parent))
            except ValueError:
                label = p.name
            found.append((label, rp))
    return found
