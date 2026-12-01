"""P4.3 LOD generation: decimate to ~60% and ~30%, keep slots & weights, write LOD .chr without bone list (D5)."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from aacm import build, config, exportdata, targets
from aacm.chr import SKIN_FRAME, CostumeChr
from aacm.chunks import STREAM_NORMALS, STREAM_TANGENTS, STREAM_TEXCOORDS

DECIMATE_SCRIPT = Path(__file__).resolve().parent / "blender" / "decimate.py"


def export_mesh_from_chr(c: CostumeChr, material_names: list[str] | None = None) -> exportdata.ExportMesh:
    """Convert a compiled LOD0 CostumeChr into an ExportMesh (skin frame), e.g. as input to LOD decimation."""
    if c.bones is None or c.skin_vertices is None or c.ext2int is None:
        raise ValueError("chr must be a LOD0 costume with CompiledBones, IntSkinVertices, and Ext2IntMap")
    sv = c.skin_vertices.verts
    positions = sv["pos"].astype(np.float64)
    weight_bones = sv["bone_ids"].astype(np.int64)
    weights = sv["weights"].astype(np.float64)
    wsum = weights.sum(axis=-1, keepdims=True)
    weights = np.where(wsum > 1e-8, weights / np.maximum(wsum, 1e-8), weights)

    rv_vertex = c.ext2int.map.astype(np.int64)
    n_rv = len(rv_vertex)
    rv_uv = c.stream(STREAM_TEXCOORDS).data.astype(np.float64)
    rv_normal = (c.stream(STREAM_NORMALS).data.astype(np.float64) * SKIN_FRAME)
    rv_normal /= np.maximum(np.linalg.norm(rv_normal, axis=-1, keepdims=True), 1e-12)

    t_stream = c.stream(STREAM_TANGENTS).data
    t_xyz = (t_stream["tangent"][:, :3].astype(np.float64) / 32767.0) * SKIN_FRAME
    t_xyz /= np.maximum(np.linalg.norm(t_xyz, axis=-1, keepdims=True), 1e-12)
    t_sign = np.where(t_stream["tangent"][:, 3] < 0, 1.0, -1.0)
    rv_tangent = np.concatenate([t_xyz, t_sign[:, None]], axis=1)

    indices = c.indices.astype(np.int64).reshape(-1, 3)
    subs = c.subsets.subsets
    # Reorder render vertices and triangles by ascending mat_id so ExportMesh.check() holds
    order_subs = sorted(subs, key=lambda s: int(s["mat_id"]))
    new_rv_idx: list[np.ndarray] = []
    new_tris: list[np.ndarray] = []
    new_rv_mat: list[np.ndarray] = []
    new_tri_mat: list[np.ndarray] = []
    rv_offset = 0
    for s in order_subs:
        mat_id = int(s["mat_id"])
        fv, nv = int(s["first_vert"]), int(s["num_verts"])
        fi, ni = int(s["first_index"]), int(s["num_indices"])
        new_rv_idx.append(np.arange(fv, fv + nv, dtype=np.int64))
        new_rv_mat.append(np.full(nv, mat_id, dtype=np.int64))
        sub_tris = indices[fi // 3 : (fi + ni) // 3] - fv + rv_offset
        new_tris.append(sub_tris)
        new_tri_mat.append(np.full(len(sub_tris), mat_id, dtype=np.int64))
        rv_offset += nv

    rv_perm = np.concatenate(new_rv_idx)
    rv_vertex = rv_vertex[rv_perm]
    rv_uv = rv_uv[rv_perm]
    rv_normal = rv_normal[rv_perm]
    rv_tangent = rv_tangent[rv_perm]
    rv_material = np.concatenate(new_rv_mat)
    indices = np.concatenate(new_tris, axis=0)
    tri_material = np.concatenate(new_tri_mat)
    max_mat = int(subs["mat_id"].max()) if len(subs) else 0

    if material_names is None:
        material_names = [f"mat{i}" for i in range(max_mat + 1)]
    return exportdata.ExportMesh(
        positions=positions,
        weight_bones=weight_bones,
        weights=weights,
        bone_names=list(c.bones.names),
        rv_vertex=rv_vertex,
        rv_uv=rv_uv,
        rv_normal=rv_normal,
        rv_tangent=rv_tangent,
        rv_material=rv_material,
        triangles=indices,
        tri_material=tri_material,
        material_names=list(material_names),
    )


def decimate_via_blender(mesh: exportdata.ExportMesh, ratios: list[float], blender: str = "blender") -> list[exportdata.ExportMesh]:
    """Decimate `mesh` at each ratio in `ratios` in a single headless Blender run."""
    if not ratios:
        return []
    if shutil.which(blender) is None:
        raise RuntimeError(f"Blender binary {blender!r} not found on PATH")
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        in_npz = tmp / "in.npz"
        mesh.save(in_npz)
        out_paths = [tmp / f"lod_{i}.npz" for i in range(len(ratios))]
        args = [f"{r}:{p}" for r, p in zip(ratios, out_paths)]
        cmd = [blender, "-b", "--factory-startup", "--python", str(DECIMATE_SCRIPT), "--", str(in_npz), *args]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=300)
        if proc.returncode != 0:
            raise RuntimeError(f"Blender decimation failed (rc={proc.returncode}):\n{proc.stderr[-2000:] or proc.stdout[-2000:]}")
        return [exportdata.ExportMesh.load(p) for p in out_paths]


def find_lod_donor(target: str, variant: str, donor_code: str, level: int, refs_root: Path | None = None) -> Path | None:
    """Locate a donor _lod{level}.chr in refs/<target>/..., borrowing from another donor if needed (D5)."""
    root = refs_root or config.refs_dir()
    race, gender = variant.split("_", 1)
    v = targets.Variant(race, gender)
    costume_root = root / target / v.folder / "costume"
    preferred = costume_root / f"{variant}_{donor_code}" / f"{variant}_{donor_code}_lod{level}.chr"
    if preferred.is_file():
        return preferred
    # D5 fallback: borrow a LOD donor of the same variant
    if costume_root.is_dir():
        for cand in sorted(costume_root.glob(f"{variant}_*/{variant}_*_lod{level}.chr")):
            return cand
    return None


def generate_lods(
    lod0_mesh: exportdata.ExportMesh,
    lod0_chr: CostumeChr,
    donor_lod1: Path | CostumeChr | None,
    donor_lod2: Path | CostumeChr | None,
    *,
    ratios: tuple[float, float] = (0.60, 0.30),
    custom_lod1: exportdata.ExportMesh | Path | None = None,
    custom_lod2: exportdata.ExportMesh | Path | None = None,
    material_ids: list[int] | None = None,
    mtl_name: str | None = None,
) -> dict[int, tuple[CostumeChr, dict]]:
    """Build LOD1 and LOD2 .chr files (without CompiledBones, D5). Custom LOD meshes override decimation."""
    if lod0_chr.bones is None:
        raise build.BuildError("lod0_chr must carry CompiledBones")
    lod0_bones = list(lod0_chr.bones.names)

    donors = {1: donor_lod1, 2: donor_lod2}
    customs = {1: custom_lod1, 2: custom_lod2}
    ratio_map = {1: ratios[0], 2: ratios[1]}

    need_decimate = [lvl for lvl in (1, 2) if donors[lvl] is not None and customs[lvl] is None]
    decimated: dict[int, exportdata.ExportMesh] = {}
    if need_decimate:
        res_list = decimate_via_blender(lod0_mesh, [ratio_map[lvl] for lvl in need_decimate])
        for lvl, em in zip(need_decimate, res_list):
            decimated[lvl] = em

    out: dict[int, tuple[CostumeChr, dict]] = {}
    for lvl in (1, 2):
        d = donors[lvl]
        if d is None:
            continue
        donor_chr = CostumeChr.read_file(d) if isinstance(d, (str, Path)) else d
        c_override = customs[lvl]
        if c_override is not None:
            em = exportdata.ExportMesh.load(c_override) if isinstance(c_override, (str, Path)) else c_override
            source = "custom"
        else:
            em = decimated[lvl]
            source = f"decimated ({ratio_map[lvl]:.2f})"
        lod_chr, rep = build.build_lod_chr(em, donor_chr, lod0_bones, material_ids=material_ids, mtl_name=mtl_name)
        rep["source"] = source
        out[lvl] = (lod_chr, rep)
    return out
