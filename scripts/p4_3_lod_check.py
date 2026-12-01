"""P4.3 done check: decimate nu_f and nu_m sk_library001 to ~60% and ~30%, build LOD1/LOD2 .chr without bone list,
verify round-trip check, triangle ratios, and material slot order.
"""

from __future__ import annotations

from pathlib import Path

from aacm import config, lod
from aacm.chr import CostumeChr
from aacm.chunkfile import ChunkFile

CASES = [
    ("nu_f", "nuian/female/costume/nu_f_sk_library001/nu_f_sk_library001"),
    ("nu_m", "nuian/male/costume/nu_m_sk_library001/nu_m_sk_library001"),
]


def main() -> int:
    root = config.refs_dir() / "1.2/game/objects/characters"
    out = Path("out/p4.3")
    out.mkdir(parents=True, exist_ok=True)
    good = True
    for prefix, rel in CASES:
        lod0 = CostumeChr.read_file(root / f"{rel}.chr")
        em = lod.export_mesh_from_chr(lod0)
        n0 = len(em.triangles)
        lod0_slots = sorted(lod0.subsets.subsets["mat_id"])

        built = lod.generate_lods(
            em,
            lod0,
            root / f"{rel}_lod1.chr",
            root / f"{rel}_lod2.chr",
            ratios=(0.60, 0.30),
        )
        for lvl, target_r in ((1, 0.60), (2, 0.30)):
            c, rep = built[lvl]
            raw = c.cf.to_bytes()
            (out / f"{prefix}_lod{lvl}.chr").write_bytes(raw)
            rt = CostumeChr(ChunkFile.read(raw))
            probs = rt.check()
            slots = list(rt.subsets.subsets["mat_id"])
            ratio = rep["triangles"] / n0
            ok = (rt.bones is None) and (not probs) and (slots == lod0_slots) and (abs(ratio - target_r) < 0.15)
            good &= ok
            print(f"{'ok ' if ok else 'BAD'} {prefix} LOD{lvl}: tris {rep['triangles']}/{n0} ({ratio:.1%}), "
                  f"slots {slots} (LOD0 {lod0_slots}), bones={rt.bones}, probs={probs or 'none'}")
    print("P4.3 check:", "PASS" if good else "FAIL")
    return 0 if good else 1


if __name__ == "__main__":
    raise SystemExit(main())
