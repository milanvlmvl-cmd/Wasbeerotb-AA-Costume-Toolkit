"""Editing a costume's bone list and skin weights.

Rules measured on the game files (1.2 and AAClassic):
- CompiledBones order: root first; each bone's children are stored as one contiguous block, written when the
  bone is visited, then each child is visited in turn ("children block, then recurse").
- parent_offset / child_offset are relative indices; num_children counts the block; leaves have offset 0.
- controller_id is the CRC32 of the exact (case-sensitive) bone name.
- A costume's bind pose equals the base skeleton's for every shared bone except a small `Bip01 Spine`
  offset, so bones added from `<r>_<g>_base.chr` keep the base pose.
- The bone-mapping stream stores, per render vertex, subset-local bone ids (indices into the subset's
  bone list) and the skin weights rounded to bytes that sum to 255.
"""

from __future__ import annotations

import struct
import zlib

import numpy as np

from aacm.chr import CostumeChr
from aacm.chunks import BONE_DTYPE, STREAM_BONEMAPPING, CompiledBones

MAX_SUBSET_BONES = 128
MAX_INFLUENCES = 4
_PB_HEADER_SIZE = 32
_PB_ENTITY_SIZE = 152  # BoneID(4) + ParentID(4) + nChildren(4) + ControllerID(4) + prop(32) + BONE_PHYSICS(104)
_PB_EMPTY_PROP = b"\x00" * 32
_PB_EMPTY_PHYS = struct.pack("<ii", -1, -1) + b"\x00" * 96
_BLOCKED_REMAP_CHUNKS = ("BonesBoxes", "CompiledMorphTargets")


class SkeletonError(ValueError):
    pass


def children_of(parents: list[int | None]) -> dict[int, list[int]]:
    kids: dict[int, list[int]] = {i: [] for i in range(len(parents))}
    for i, p in enumerate(parents):
        if p is not None:
            kids[p].append(i)
    return kids


def bone_order(parents: list[int | None]) -> list[int]:
    """Indices in the game's storage order. Siblings keep their relative order (by index)."""
    roots = [i for i, p in enumerate(parents) if p is None]
    if len(roots) != 1:
        raise SkeletonError(f"expected one root bone, found {len(roots)}")
    kids = children_of(parents)
    order = [roots[0]]

    def visit(i: int) -> None:
        order.extend(kids[i])
        for k in kids[i]:
            visit(k)

    visit(roots[0])
    if len(order) != len(parents):
        raise SkeletonError("bone hierarchy has a cycle or unreachable bones")
    return order


def build_records(records: np.ndarray, parents: list[int | None]) -> tuple[np.ndarray, list[int]]:
    """Records in storage order with parent/child offsets recomputed. Returns (records, order)."""
    order = bone_order(parents)
    new_index = {old: new for new, old in enumerate(order)}
    kids = children_of(parents)
    out = records[order].copy()
    for new, old in enumerate(order):
        p = parents[old]
        out["parent_offset"][new] = new_index[p] - new if p is not None else 0
        block = [new_index[k] for k in kids[old]]
        if block and block != list(range(block[0], block[0] + len(block))):
            raise SkeletonError("children are not contiguous")  # cannot happen with bone_order
        out["num_children"][new] = len(block)
        out["child_offset"][new] = block[0] - new if block else 0
    return out, order


def name_bytes(name: str) -> np.ndarray:
    raw = name.encode("latin-1")
    if len(raw) >= 48:
        raise SkeletonError(f"bone name too long: {name}")
    return np.frombuffer(raw.ljust(48, b"\0"), dtype="u1")


def _rebuild_physical_bones(chr_: CostumeChr) -> None:
    """Rebuild CompiledPhysicalBones (v0x800) in DFS order after CompiledBones changes.

    Existing bones keep their exact prop[32] and BONE_PHYSICS (including nPhysGeom chunk IDs referencing
    CompiledPhysicalProxies, which are keyed by ChunkID rather than CompiledBones index). Newly added bones
    receive an empty BONE_PHYSICS entry (nPhysGeom=-1, flags=-1).
    """
    pb_chunks = chr_.cf.by_type("CompiledPhysicalBones")
    if not pb_chunks or chr_.bones is None:
        return
    bones = chr_.bones
    parents = bones.parents
    kids = children_of(parents)
    cids = [int(c) for c in bones.bones["controller_id"]]
    roots = [i for i, p in enumerate(parents) if p is None]
    if len(roots) != 1:
        raise SkeletonError(f"expected one root bone, found {len(roots)}")

    # Pre-order DFS traversal matching CryEngine's BONE_ENTITY storage order
    dfs_order: list[int] = []

    def _dfs(i: int) -> None:
        dfs_order.append(i)
        for k in kids[i]:
            _dfs(k)

    _dfs(roots[0])
    dfs_index = {cb_idx: dfs_idx for dfs_idx, cb_idx in enumerate(dfs_order)}

    for ch in pb_chunks:
        body = ch.body
        if len(body) < _PB_HEADER_SIZE or (len(body) - _PB_HEADER_SIZE) % _PB_ENTITY_SIZE != 0:
            raise SkeletonError(f"CompiledPhysicalBones has unexpected size {len(body)}")
        hdr = body[:_PB_HEADER_SIZE]
        n_old = (len(body) - _PB_HEADER_SIZE) // _PB_ENTITY_SIZE
        existing: dict[int, tuple[bytes, bytes]] = {}
        for i in range(n_old):
            off = _PB_HEADER_SIZE + i * _PB_ENTITY_SIZE
            _, _, _, cid = struct.unpack_from("<iiiI", body, off)
            existing[cid] = (body[off + 16 : off + 48], body[off + 48 : off + _PB_ENTITY_SIZE])

        out = bytearray(hdr)
        for dfs_idx, cb_idx in enumerate(dfs_order):
            p_cb = parents[cb_idx]
            p_dfs = dfs_index[p_cb] if p_cb is not None else -1
            cid = cids[cb_idx]
            prop, phys = existing.get(cid, (_PB_EMPTY_PROP, _PB_EMPTY_PHYS))
            out.extend(struct.pack("<iiiI", dfs_idx, p_dfs, len(kids[cb_idx]), cid))
            out.extend(prop)
            out.extend(phys)
        ch.body = bytes(out)


def add_bones(chr_: CostumeChr, base: CompiledBones, names: list[str]) -> tuple[list[str], np.ndarray]:
    """Adds bones (and any missing ancestors) from the base skeleton to a LOD0 .chr.

    Returns (names added, remap) where remap[old bone index] = new index. Bone ids in this file's skin data
    are renumbered; LOD1/LOD2 files index LOD0's bone list too, so pass `remap` to `apply_bone_remap` for them.
    """
    bones = chr_.bones
    if bones is None:
        raise SkeletonError("this .chr has no bone list (LOD files don't); add bones to LOD0")
    for blocked in _BLOCKED_REMAP_CHUNKS:
        if chr_.cf.by_type(blocked):
            raise SkeletonError(f"{blocked} refers to bone indices; renumbering it is not supported yet")

    have = bones.names
    base_names, base_parents = base.names, base.parents
    wanted: list[str] = []
    for name in names:
        if name not in base_names:
            raise SkeletonError(f"{name} is not in the base skeleton")
        chain = []
        i = base_names.index(name)
        while i is not None and base_names[i] not in have and base_names[i] not in wanted:
            chain.append(base_names[i])
            i = base_parents[i]
        wanted.extend(reversed(chain))
    if not wanted:
        return [], np.arange(len(have))

    combined_names = have + wanted
    records = np.concatenate([bones.bones, base.bones[[base_names.index(n) for n in wanted]]])
    parents = list(bones.parents)
    for n in wanted:
        p = base_parents[base_names.index(n)]
        parents.append(combined_names.index(base_names[p]) if p is not None else None)
    for i, n in enumerate(wanted, start=len(have)):
        if records["controller_id"][i] != zlib.crc32(n.encode("latin-1")):
            raise SkeletonError(f"base bone {n} has an unexpected controller id")

    new_records, order = build_records(records, parents)
    remap = np.zeros(len(order), dtype=np.int64)
    remap[order] = np.arange(len(order))
    bones.bones = new_records
    remap = remap[: len(have)]  # old (pre-add) index -> new index
    apply_bone_remap(chr_, remap)
    _rebuild_physical_bones(chr_)
    return wanted, remap


def apply_bone_remap(chr_: CostumeChr, remap: np.ndarray) -> None:
    """Renumbers bone ids in a .chr's skin data (skin vertices and subset bone lists).

    Use it on LOD1/LOD2 files after `add_bones` changed LOD0's bone order: LOD files have no bone list of
    their own and index LOD0's (measured: 99% / 94% of LOD vertices match LOD0's bones that way).
    """
    for blocked in _BLOCKED_REMAP_CHUNKS:
        if chr_.cf.by_type(blocked):
            raise SkeletonError(f"{blocked} refers to bone indices; renumbering it is not supported yet")
    sv = chr_.skin_vertices
    sv.verts["bone_ids"] = remap[sv.verts["bone_ids"].astype(np.int64)].astype("<u2")
    lists = chr_.subsets.bone_ids
    if lists is not None:
        for s in range(len(lists)):
            n = int(lists["count"][s])
            lists["ids"][s][:n] = remap[lists["ids"][s][:n].astype(np.int64)]


def set_influences(chr_: CostumeChr, int_indices: np.ndarray, bone_ids: np.ndarray, weights: np.ndarray) -> None:
    """Sets up to 4 (bone, weight) pairs on skin vertices, sorted by weight and normalised, then rebuilds the
    bone-mapping stream and subset bone lists so every chunk agrees."""
    w = np.asarray(weights, dtype=np.float64).copy()
    ids = np.asarray(bone_ids, dtype=np.int64).copy()
    if w.shape != (len(int_indices), MAX_INFLUENCES) or ids.shape != w.shape:
        raise SkeletonError("need 4 bone ids and 4 weights per vertex")
    total = w.sum(1, keepdims=True)
    if (total <= 0).any():
        raise SkeletonError("a vertex would have no weight")
    w /= total
    order = np.argsort(-w, axis=1, kind="stable")
    w = np.take_along_axis(w, order, 1)
    ids = np.take_along_axis(ids, order, 1)
    ids[w == 0] = 0
    verts = chr_.skin_vertices.verts
    verts["bone_ids"][int_indices] = ids
    verts["weights"][int_indices] = w.astype(np.float32)
    sync_bone_mapping(chr_)


def quantize_weights(w: np.ndarray) -> np.ndarray:
    """Float weights (n, 4) summing to 1 -> bytes summing to exactly 255 (largest remainder)."""
    scaled = w * 255.0
    q = np.floor(scaled).astype(np.int64)
    short = 255 - q.sum(1)
    rema = scaled - q
    for i in np.nonzero(short)[0]:
        for slot in np.argsort(-rema[i], kind="stable")[: short[i]]:
            q[i, slot] += 1
    return q.astype("u1")


def sync_bone_mapping(chr_: CostumeChr) -> None:
    """Regenerates the bone-mapping stream (and subset bone lists) from the skin vertices."""
    bm_stream = chr_.stream(STREAM_BONEMAPPING)
    lists = chr_.subsets.bone_ids
    if bm_stream is None or lists is None:
        raise SkeletonError("no bone-mapping stream or subset bone lists to update")
    e = chr_.ext2int.map.astype(np.int64)
    verts = chr_.skin_vertices.verts
    gids = verts["bone_ids"][e].astype(np.int64)
    gw = verts["weights"][e].astype(np.float64)
    quant = quantize_weights(gw)
    local = np.zeros(gids.shape, dtype=np.int64)
    for s, sub in enumerate(chr_.subsets.subsets):
        first, n = int(sub["first_vert"]), int(sub["num_verts"])
        count = int(lists["count"][s])
        known = {int(b): i for i, b in enumerate(lists["ids"][s][:count])}
        for v in range(first, first + n):
            for slot in range(MAX_INFLUENCES):
                if quant[v, slot] == 0 and gw[v, slot] == 0:
                    continue
                g = int(gids[v, slot])
                if g not in known:
                    if count >= MAX_SUBSET_BONES:
                        raise SkeletonError(f"subset {s} would use more than {MAX_SUBSET_BONES} bones")
                    lists["ids"][s][count] = g
                    known[g] = count
                    count += 1
                local[v, slot] = known[g]
        lists["count"][s] = count
    data = bm_stream.data
    if local.max(initial=0) > np.iinfo(data["ids"].dtype).max:
        raise SkeletonError("subset-local bone id does not fit the bone-mapping stream")
    data["ids"] = local.astype(data["ids"].dtype)
    data["weights"] = quant


def bone_positions(bones: CompiledBones) -> np.ndarray:
    """World position of every bone in the bind pose (skin frame)."""
    return bones.bones["bone_to_world"][:, :, 3].astype(np.float64)


__all__ = [
    "BONE_DTYPE", "SkeletonError", "add_bones", "apply_bone_remap", "bone_order", "build_records", "bone_positions",
    "quantize_weights", "set_influences", "sync_bone_mapping",
]
