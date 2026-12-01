"""P3.3 done check: generate _ddn for sk_library001 (1.2 nu_m, nu_f, fe_m) from the diffuse alone, defaults.

Pass: game format (2048x1024 DXT1 9 mips, header like the original), decoded length ~1, skin/unused exactly
flat, tilt median inside 0.03-0.3 with no warnings. Prints the original map's tilt for comparison.
Writes out/p3.3/<prefix>_ddn.dds and a PNG of level 0.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

from aacm import config, dds, meshdata, normalgen as ng, regions
from aacm.chr import CostumeChr

DONORS = {
    "nu_m": "nuian/male/costume/nu_m_sk_library001/nu_m_sk_library001",
    "nu_f": "nuian/female/costume/nu_f_sk_library001/nu_f_sk_library001",
    "fe_m": "ferre/male/costume/fe_m_sk_library001/fe_m_sk_library001",
}


def main() -> int:
    root = config.refs_dir() / "1.2" / "game/objects/characters"
    out = Path("out/p3.3")
    out.mkdir(parents=True, exist_ok=True)
    good = True
    for prefix, p in DONORS.items():
        df = dds.read_level0((root / f"{p}_df.dds").read_bytes())
        rm = regions.build(meshdata.from_chr(CostumeChr.read_file(root / f"{p}.chr")),
                           regions.slots_from_mtl(root / f"{p}.mtl"), df.shape[1], df.shape[0])
        res = ng.generate(df[..., :3], rm, ng.NormalSettings())
        orig_bytes = (root / f"{p}_ddn.dds").read_bytes()
        orig = ng.rgb_to_normals(dds.read_level0(orig_bytes))
        back = dds.read_level0(res.dds)[..., :3].astype(np.float64) / 127.5 - 1
        length = np.median(np.linalg.norm(back, axis=-1))
        flat = np.abs(res.normals[~rm.used()] - ng.FLAT).max() if (~rm.used()).any() else 0.0
        same_layout = res.dds[:128] == orig_bytes[:128] and len(res.dds) == len(orig_bytes)
        ok = same_layout and abs(length - 1) < 0.01 and flat < 1e-9 and not res.warnings
        good &= ok
        (out / f"{prefix}_ddn.dds").write_bytes(res.dds)
        Image.fromarray(dds.normals_to_rgb(res.normals)).save(out / f"{prefix}_ddn.png")
        print(f"{'ok ' if ok else 'BAD'} {prefix}: layout {'same' if same_layout else 'DIFFERS'}, decoded length "
              f"{length:.3f}, skin/unused flat {flat:.1e}, tilt median {res.tilt_median:.3f} (original "
              f"{ng.tilt_median(orig, rm.core):.3f}), warnings {res.warnings or 'none'}")
    print("P3.3 check:", "PASS" if good else "FAIL")
    return 0 if good else 1


if __name__ == "__main__":
    raise SystemExit(main())
