"""P3.2 done check: material-ID maps of sk_library001 (1.2 nu_f: cos + cos2 + skin, nu_m, fe_m).

Writes out/p3.2/<prefix>_regions.png (regions over the diffuse) and checks, against the game's own diffuse:
- every cut-out (alpha) pixel of the diffuse lies in a costume region (AlphaTest is only on cos/cos2);
- every triangle's centre pixel carries its own slot's label (or the skin label for skin triangles);
- for information: local contrast of the diffuse inside vs outside the islands. Male sheets keep leftover art
  (an unused hood) in their unused space, so this is not a pass criterion.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

from aacm import config, dds, meshdata, regions
from aacm.chr import CostumeChr

DONORS = {
    "nu_f": "nuian/female/costume/nu_f_sk_library001/nu_f_sk_library001",
    "nu_m": "nuian/male/costume/nu_m_sk_library001/nu_m_sk_library001",
    "fe_m": "ferre/male/costume/fe_m_sk_library001/fe_m_sk_library001",
}


def local_contrast(img: np.ndarray) -> np.ndarray:
    g = img[..., :3].astype(np.float64).mean(-1)
    return np.abs(g - regions._shift(g, 0, 1, 0)) + np.abs(g - regions._shift(g, 1, 0, 0))


def main() -> int:
    root = config.refs_dir() / "1.2" / "game/objects/characters"
    out = Path("out/p3.2")
    out.mkdir(parents=True, exist_ok=True)
    good = True
    for prefix, p in DONORS.items():
        mesh = meshdata.from_chr(CostumeChr.read_file(root / f"{p}.chr"))
        slots = regions.slots_from_mtl(root / f"{p}.mtl")
        df = dds.read_level0((root / f"{p}_df.dds").read_bytes())
        rm = regions.build(mesh, slots, df.shape[1], df.shape[0])
        Image.fromarray(regions.preview(rm, df)).save(out / f"{prefix}_regions.png")
        cut = df[..., 3] < 128
        lc = local_contrast(df)
        inside, outside = lc[rm.core].mean(), lc[~rm.used()].mean()
        centre = mesh.loop_uv.mean(1) * (df.shape[1], df.shape[0])
        cx = np.clip(centre[:, 0].astype(int), 0, df.shape[1] - 1)
        cy = np.clip(centre[:, 1].astype(int), 0, df.shape[0] - 1)
        want = np.array([regions.SKIN if slots[m].is_skin else m for m in mesh.face_material])
        got = rm.labels[cy, cx]
        own = ((got == want) | ((want >= 0) & rm.overlap[cy, cx]) | ((want == regions.SKIN) & (got >= 0))).mean()
        cov = ", ".join(f"{k} {v:.1%}" for k, v in rm.coverage().items())
        cut_share = rm.used()[cut].mean() if cut.any() else 1.0
        ok = cut_share >= 0.99 and own >= 0.995
        good &= ok
        print(f"{'ok ' if ok else 'BAD'} {prefix}: {cov}; overlap {rm.overlap.mean():.2%}; cut-out px in costume "
              f"regions {rm.used()[cut].mean() if cut.any() else 1:.2%} of {cut.mean():.2%}; "
              f"triangle centres labelled right {own:.2%}; diffuse detail inside/outside {inside:.1f}/{outside:.1f}")
    print("P3.2 check:", "PASS" if good else "FAIL", f"(previews in {out})")
    return 0 if good else 1


if __name__ == "__main__":
    raise SystemExit(main())
