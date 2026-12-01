"""Builds the P1.6 test files: nu_m_sk_library001 with the base skeleton's ropeRobe03 chain added (the donor lacks
it) and the lower back-centre of the robe blended onto that chain, in LOD0, LOD1 and LOD2.

If bone extension works, the back of the robe swings on its own when the character runs instead of following
the calves.

    .venv/bin/python scripts/p1_6_rope_test.py            # writes out/p1.6/*.chr
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

from aacm import config
from aacm.chr import CostumeChr
from aacm.chunkfile import ChunkFile
from aacm.skeleton import add_bones, apply_bone_remap, bone_positions, set_influences

VARIANT = "game/objects/characters/nuian/male"
DONOR = f"{VARIANT}/costume/nu_m_sk_library001/nu_m_sk_library001"
CHAIN = ["ropeRobe03_01", "ropeRobe03_02", "ropeRobe03_03"]
SKIN_MAT_ID = 1  # the Humanskin submaterial in nu_m_sk_library001.mtl


def region_weight(p: np.ndarray) -> np.ndarray:
    """0..1 per skin vertex: the lower back-centre of the robe (skin frame faces -Y, so y > 0 is the back)."""
    x, y, z = p[:, 0], p[:, 1], p[:, 2]
    height = np.clip((0.95 - z) / 0.20, 0, 1)
    centre = np.clip((0.15 - np.abs(x)) / 0.05, 0, 1)
    back = np.clip((y - 0.02) / 0.04, 0, 1)
    return height * centre * back


def robe_only(chr_: CostumeChr) -> np.ndarray:
    """Skin vertices used only by non-skin subsets (so the body under the robe is never touched)."""
    e = chr_.ext2int.map.astype(np.int64)
    used_by_skin = np.zeros(len(chr_.skin_vertices.verts), bool)
    used_by_other = np.zeros_like(used_by_skin)
    for s in chr_.subsets.subsets:
        idx = e[int(s["first_vert"]) : int(s["first_vert"] + s["num_verts"])]
        (used_by_skin if int(s["mat_id"]) == SKIN_MAT_ID else used_by_other)[idx] = True
    return used_by_other & ~used_by_skin


def blend_to_chain(chr_: CostumeChr, chain_ids: list[int], chain_z: list[float]) -> int:
    verts = chr_.skin_vertices.verts
    t = region_weight(verts["pos"].astype(np.float64)) * robe_only(chr_)
    sel = np.nonzero(t > 0)[0]
    ids = np.zeros((len(sel), 4), np.int64)
    ws = np.zeros((len(sel), 4), np.float64)
    for row, vi in enumerate(sel):
        z = float(verts["pos"][vi, 2])
        link = chain_ids[0]
        for cid, cz in zip(chain_ids, chain_z):
            if cz >= z:
                link = cid
        infl: dict[int, float] = {}
        for b, w in zip(verts["bone_ids"][vi], verts["weights"][vi]):
            if w > 0:
                infl[int(b)] = infl.get(int(b), 0.0) + float(w) * (1 - t[vi])
        infl[link] = infl.get(link, 0.0) + float(t[vi])
        top = sorted(infl.items(), key=lambda kv: -kv[1])[:4]
        for slot, (b, w) in enumerate(top):
            ids[row, slot], ws[row, slot] = b, w
    set_influences(chr_, sel, ids, ws)
    return len(sel)


def main() -> int:
    refs = config.refs_dir() / "1.2"
    out = Path("out/p1.6")
    out.mkdir(parents=True, exist_ok=True)
    base = CostumeChr(ChunkFile.read_file(refs / VARIANT / "nude/nu_m_base.chr")).bones

    lod0 = CostumeChr.read_file(refs / f"{DONOR}.chr")
    added, remap = add_bones(lod0, base, [CHAIN[-1]])
    names = lod0.bones.names
    chain_ids = [names.index(n) for n in CHAIN]
    chain_z = [float(z) for z in bone_positions(lod0.bones)[chain_ids, 2]]
    print(f"added {added}; chain heights {[round(z, 3) for z in chain_z]}")

    files = {"": lod0}
    for lod in ("_lod1", "_lod2"):
        c = CostumeChr.read_file(refs / f"{DONOR}{lod}.chr")
        apply_bone_remap(c, remap)
        files[lod] = c

    for lod, c in files.items():
        n = blend_to_chain(c, chain_ids, chain_z)
        problems = c.check()
        if problems:
            print(f"{lod or '_lod0'}: {problems}", file=sys.stderr)
            return 1
        path = out / f"nu_m_sk_library001{lod}.chr"
        c.write_file(path)
        back = CostumeChr.read_file(path)
        assert back.check() == []
        print(f"{path}: {n} skin vertices blended onto {CHAIN[0][:-3]}, check OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
