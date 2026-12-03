"""Builds a costume .chr from an ExportMesh by patching a known-good donor (pathway B).

Kept from the donor: the file layout, SourceInfo/SceneProps/Timing/MtlName/Node/ExportFlags chunks, the bone list
(extended with base-skeleton bones when the mesh needs them) and any physics chunks.
Replaced: the skin vertices, Ext2IntMap, IntFaces, every render stream, the subsets and the mesh header.

Encodings (measured on the game files):
- Render streams are the skin frame rotated 180 deg about Z (positions, normals, tangents).
- Tangent stream: tangent = unit dP/du, bitangent = unit dP/dv with v running down the image, both as int16
  * 32767; the 4th value of both is the handedness sign(n . (t x b)) * 32767. From Blender's MikkTSpace
  (tangent T, sign s, bitangent s * (N x T) pointing up the image) that is: t = T, b = -s (N x T), w = -s.
- Subset centre = bounding-box centre, radius = half the bounding-box diagonal (render frame).
"""

from __future__ import annotations

import numpy as np

from aacm.chr import SKIN_FRAME, CostumeChr
from aacm.chunks import (SKIN_VERTEX_DTYPE, STREAM_BONEMAPPING, STREAM_COLORS, STREAM_INDICES, STREAM_NORMALS,
                         STREAM_POSITIONS, STREAM_TANGENTS, STREAM_TEXCOORDS, STREAM_DTYPES, SUBSET_BONE_IDS_DTYPE,
                         SUBSET_DTYPE, CompiledBones)
from aacm.exportdata import ExportMesh
from aacm.skeleton import add_bones, sync_bone_mapping

WHITE = 0xFFFFFFFF


class BuildError(ValueError):
    pass


def encode_tangents(normal: np.ndarray, tangent4: np.ndarray) -> np.ndarray:
    """Skin-frame normal + MikkTSpace tangent (xyz, sign) -> the .chr tangent stream (render frame)."""
    n = normal.astype(np.float64)
    t = tangent4[:, :3].astype(np.float64)
    s = np.where(tangent4[:, 3] < 0, -1.0, 1.0)
    b = -s[:, None] * np.cross(n, t)
    t_r, b_r = t * SKIN_FRAME, b * SKIN_FRAME

    def unit(x):
        length = np.linalg.norm(x, axis=1, keepdims=True)
        return np.where(length > 1e-12, x / np.where(length > 1e-12, length, 1), [1.0, 0.0, 0.0])

    w = (-s * 32767).astype(np.int16)
    out = np.zeros(len(n), STREAM_DTYPES[(STREAM_TANGENTS, 16)])
    out["tangent"][:, :3] = np.round(unit(t_r) * 32767).astype(np.int16)
    out["bitangent"][:, :3] = np.round(unit(b_r) * 32767).astype(np.int16)
    out["tangent"][:, 3] = w
    out["bitangent"][:, 3] = w
    return out


def _write_mesh_chunks(
    mesh: ExportMesh,
    donor: CostumeChr,
    bone_ids: np.ndarray,
    material_ids: list[int] | None,
) -> tuple[int, int, int, int]:
    """Write skin vertices, Ext2IntMap, IntFaces, render streams, subsets, mesh header and bone mapping."""
    V, R, F = len(mesh.positions), len(mesh.rv_vertex), len(mesh.triangles)

    # Skin data
    sv = np.zeros(V, SKIN_VERTEX_DTYPE)
    sv["pos"] = mesh.positions.astype(np.float32)
    sv["bone_ids"] = bone_ids.astype("<u2")
    sv["weights"] = mesh.weights.astype(np.float32)
    sv["color"] = WHITE
    donor.skin_vertices.verts = sv
    donor.ext2int.map = mesh.rv_vertex.astype("<u2")
    donor.int_faces.faces = mesh.rv_vertex[mesh.triangles].astype("<u2")

    # Render streams
    pos_r = (mesh.positions[mesh.rv_vertex] * SKIN_FRAME).astype(np.float32)
    nlen = np.linalg.norm(mesh.rv_normal, axis=1, keepdims=True)
    normal = np.where(nlen > 1e-12, mesh.rv_normal / np.where(nlen > 1e-12, nlen, 1.0), [0.0, 0.0, 1.0])
    data = {
        STREAM_POSITIONS: pos_r,
        STREAM_NORMALS: (normal * SKIN_FRAME).astype(np.float32),
        STREAM_TEXCOORDS: mesh.rv_uv.astype(np.float32),
        STREAM_INDICES: mesh.triangles.ravel().astype("<u2"),
        STREAM_TANGENTS: encode_tangents(normal, mesh.rv_tangent),
        STREAM_BONEMAPPING: None,  # filled by sync_bone_mapping
        STREAM_COLORS: np.full((R, 4), 255, "u1"),
    }
    for t, cid in enumerate(donor.mesh.stream_chunk_ids):
        if cid <= 0:
            continue
        stream = donor.cf.get(cid).parsed
        if t not in data:
            raise BuildError(f"donor has a {stream.name} stream the builder does not know how to fill")
        if t == STREAM_BONEMAPPING:
            stream.data = np.zeros(R, stream.data.dtype)
        else:
            stream.data = data[t].astype(stream.data.dtype) if stream.data.dtype.names is None else data[t]
    for needed in (STREAM_POSITIONS, STREAM_NORMALS, STREAM_TEXCOORDS, STREAM_INDICES, STREAM_TANGENTS, STREAM_BONEMAPPING):
        if donor.mesh.stream_chunk_ids[needed] <= 0:
            raise BuildError(f"donor has no stream of type {needed}")

    # Subsets: one per material, in order
    slots = material_ids or list(range(int(mesh.tri_material.max()) + 1))
    mats = np.unique(mesh.tri_material)
    subs = np.zeros(len(mats), SUBSET_DTYPE)
    for k, slot in enumerate(mats):
        tris = np.nonzero(mesh.tri_material == slot)[0]
        rvs = np.nonzero(mesh.rv_material == slot)[0]
        vs = pos_r[rvs].astype(np.float64)
        lo, hi = vs.min(0), vs.max(0)
        subs[k] = (3 * int(tris[0]), 3 * len(tris), int(rvs[0]), len(rvs), int(slots[slot]),
                   float(np.linalg.norm(hi - lo) / 2), ((lo + hi) / 2).astype(np.float32))
    ms = donor.subsets
    ms.subsets = subs
    ms.flags = (ms.flags | ms.HAS_BONE_IDS) & ~ms.HAS_DECOMPRESSION_MATRIX
    ms.decompression = b""
    ms.bone_ids = np.zeros(len(subs), SUBSET_BONE_IDS_DTYPE)

    m = donor.mesh
    m.num_verts, m.num_indices, m.num_subsets = R, 3 * F, len(subs)
    m.bbox_min = [float(x) for x in pos_r.min(0)]
    m.bbox_max = [float(x) for x in pos_r.max(0)]

    sync_bone_mapping(donor)
    problems = donor.check()
    if problems:
        raise BuildError(f"built file breaks the rules: {problems}")
    return V, R, F, len(subs)


def set_mtl_name(chr_obj: CostumeChr, mtl_name: str) -> int:
    """Rewrite the root MtlName (v0x800, MTL_NAME_MULTI flag 0x01) chunk so CryEngine loads `<mtl_name>.mtl`.

    Returns the number of root MtlName chunks updated.
    """
    encoded = mtl_name.encode("utf-8")
    if len(encoded) >= 128:
        raise BuildError(f"MtlName {mtl_name!r} exceeds 127 bytes")
    padded = encoded.ljust(128, b"\x00")
    updated = 0
    for ch in chr_obj.cf.by_type("MtlName"):
        if ch.version == 0x800 and len(ch.body) >= 136:
            flags = int.from_bytes(ch.body[:4], "little")
            if flags & 0x01:  # MTL_NAME_MULTI (root material referencing the .mtl file)
                ch.body = ch.body[:8] + padded + ch.body[136:]
                updated += 1
    return updated


def _check_donor_structure(donor: CostumeChr) -> list[str]:
    """Validate only the structural donor chunks kept/patched by `_write_mesh_chunks`.

    Some stock CryEngine .chr files ship with minor vertex rounding drift between skin vertices and
    the render stream (> 2e-5m); because `_write_mesh_chunks` replaces all vertices, streams,
    Ext2IntMap, and IntFaces from `ExportMesh`, donor geometry drift is harmless while missing
    structural chunks or streams must still fail fast.
    """
    problems: list[str] = []
    if donor.mesh is None:
        return ["donor has no Mesh chunk"]
    if donor.subsets is None:
        problems.append("donor has no MeshSubsets chunk")
    if donor.skin_vertices is None or donor.ext2int is None or donor.int_faces is None:
        problems.append("donor is missing skinning chunks (SkinningInfo / Ext2IntMap / IntFaces)")

    needed = (STREAM_POSITIONS, STREAM_NORMALS, STREAM_TEXCOORDS, STREAM_INDICES, STREAM_TANGENTS, STREAM_BONEMAPPING)
    for t, cid in enumerate(donor.mesh.stream_chunk_ids):
        if cid > 0:
            s = donor.cf.get(cid).parsed
            if s.stream_type != t:
                problems.append(f"stream slot {t} holds a type {s.stream_type} stream")
    for t in needed:
        if donor.mesh.stream_chunk_ids[t] <= 0:
            problems.append(f"donor has no stream of type {t}")
    return problems


def build_chr(mesh: ExportMesh, donor: CostumeChr, base: CompiledBones | None = None,
              material_ids: list[int] | None = None, mtl_name: str | None = None) -> tuple[CostumeChr, dict]:
    """Patches `donor` (modified in place and returned) with `mesh`. Returns (chr, report).

    `material_ids[slot]` is the .mtl submaterial index of Blender material slot `slot` (default: same index).
    Bones the mesh weights to but the donor lacks are added from `base`; without `base` that is an error.
    """
    problems = mesh.check()
    if problems:
        raise BuildError("; ".join(problems))
    if donor.bones is None:
        raise BuildError("the donor must be a LOD0 .chr with a bone list")
    donor_problems = _check_donor_structure(donor)
    if donor_problems:
        raise BuildError(f"the donor breaks the file rules: {donor_problems}")
    V, R = len(mesh.positions), len(mesh.rv_vertex)
    if V > 65535 or R > 65535:
        raise BuildError(f"{max(V, R)} vertices; the 16-bit limit is 65,535")

    # Bones: every weighted bone must exist by name in the donor (adding it from the base skeleton if needed).
    used = sorted({mesh.bone_names[int(b)] for b, w in zip(mesh.weight_bones.ravel(), mesh.weights.ravel()) if w > 0})
    missing = [n for n in used if n not in donor.bones.names]
    added: list[str] = []
    remap = np.arange(len(donor.bones.names))
    if missing:
        if base is None:
            raise BuildError(f"bones not in the donor and no base skeleton given: {missing}")
        unknown = [n for n in missing if n not in base.names]
        if unknown:
            raise BuildError(f"bones not in the base skeleton: {unknown}")
        added, remap = add_bones(donor, base, missing)
    index_of = {n: i for i, n in enumerate(donor.bones.names)}
    to_donor = np.array([index_of.get(n, 0) for n in mesh.bone_names], np.int64)
    bone_ids = np.where(mesh.weights > 0, to_donor[mesh.weight_bones], 0)

    V, R, F, n_subs = _write_mesh_chunks(mesh, donor, bone_ids, material_ids)
    if mtl_name:
        set_mtl_name(donor, mtl_name)
    report = {"welded_vertices": V, "render_vertices": R, "triangles": F, "subsets": n_subs,
              "bones_added": added, "bones_used": len(used), "bone_remap_changed": bool((remap != np.arange(len(remap))).any())}
    return donor, report


def build_lod_chr(mesh: ExportMesh, donor_lod: CostumeChr, lod0_bone_names: list[str],
                  material_ids: list[int] | None = None, mtl_name: str | None = None) -> tuple[CostumeChr, dict]:
    """Patches a LOD1/LOD2 donor (no CompiledBones chunk, decision D5) using LOD0's bone list."""
    problems = mesh.check()
    if problems:
        raise BuildError("; ".join(problems))
    if donor_lod.bones is not None:
        raise BuildError("LOD donor must not carry a CompiledBones chunk (decision D5)")
    donor_problems = _check_donor_structure(donor_lod)
    if donor_problems:
        raise BuildError(f"the LOD donor breaks the file rules: {donor_problems}")
    V, R = len(mesh.positions), len(mesh.rv_vertex)
    if V > 65535 or R > 65535:
        raise BuildError(f"{max(V, R)} vertices; the 16-bit limit is 65,535")

    used = sorted({mesh.bone_names[int(b)] for b, w in zip(mesh.weight_bones.ravel(), mesh.weights.ravel()) if w > 0})
    index_of = {n: i for i, n in enumerate(lod0_bone_names)}
    missing = [n for n in used if n not in index_of]
    if missing:
        raise BuildError(f"LOD mesh references bones not in LOD0's skeleton: {missing}")
    to_lod0 = np.array([index_of.get(n, 0) for n in mesh.bone_names], np.int64)
    bone_ids = np.where(mesh.weights > 0, to_lod0[mesh.weight_bones], 0)

    V, R, F, n_subs = _write_mesh_chunks(mesh, donor_lod, bone_ids, material_ids)
    if mtl_name:
        set_mtl_name(donor_lod, mtl_name)
    report = {"welded_vertices": V, "render_vertices": R, "triangles": F, "subsets": n_subs,
              "bones_used": len(used)}
    return donor_lod, report
