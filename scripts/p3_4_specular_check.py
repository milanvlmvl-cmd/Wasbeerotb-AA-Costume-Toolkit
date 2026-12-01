"""P3.4 done check: generate _sp for sk_library001 (1.2 nu_m, nu_f, fe_m) from diffuse + generated _ddn.

Pass: game format (1024x512 DXT1 8 mips, header and length identical to original), split vs colour packing
per slot matches .mtl GenMask, skin/unused outside padding exactly zero, cavity darkening active, medians
within game range with no warnings under defaults.
Writes out/p3.4/<prefix>_sp.dds and a PNG of level 0.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

from aacm import config, dds, meshdata, normalgen as ng, regions, specgen as sg
from aacm.chr import CostumeChr

DONORS = {
    "nu_m": "nuian/male/costume/nu_m_sk_library001/nu_m_sk_library001",
    "nu_f": "nuian/female/costume/nu_f_sk_library001/nu_f_sk_library001",
    "fe_m": "ferre/male/costume/fe_m_sk_library001/fe_m_sk_library001",
}


def main() -> int:
    root = config.refs_dir() / "1.2" / "game/objects/characters"
    out = Path("out/p3.4")
    out.mkdir(parents=True, exist_ok=True)
    good = True
    for prefix, p in DONORS.items():
        df = dds.read_level0((root / f"{p}_df.dds").read_bytes())
        mesh = meshdata.from_chr(CostumeChr.read_file(root / f"{p}.chr"))
        slots = regions.slots_from_mtl(root / f"{p}.mtl")

        rm_ddn = regions.build(mesh, slots, df.shape[1], df.shape[0])
        ddn = ng.generate(df[..., :3], rm_ddn, ng.NormalSettings())

        rm_sp = regions.build(mesh, slots, dds.SPECULAR.width, dds.SPECULAR.height, padding=sg.DEFAULT_PADDING)
        res = sg.generate(df[..., :3], ddn.normals, rm_sp, sg.SpecularSettings())
        res_nocav = sg.generate(df[..., :3], None, rm_sp, sg.SpecularSettings())

        orig_bytes = (root / f"{p}_sp.dds").read_bytes()
        orig = dds.read_level0(orig_bytes)[..., :3] / 255.0
        same_layout = res.dds[:128] == orig_bytes[:128] and len(res.dds) == len(orig_bytes)
        unused_max = float(res.rgb[~rm_sp.used()].max()) if (~rm_sp.used()).any() else 0.0
        cav_diff = float((res_nocav.rgb[rm_sp.core, 0] - res.rgb[rm_sp.core, 0]).mean())

        mode_ok = True
        slot_summaries = []
        for s in slots:
            m = rm_sp.core & (rm_sp.labels == s.index)
            if not m.any():
                continue
            is_split, use_glossz = sg.slot_mode(s, sg.SpecularSettings().default)
            vals = res.rgb[m]
            orig_med = float(np.median(orig[m, 0] if is_split else ng.luma(orig[m])))
            if is_split:
                if use_glossz and abs(float(np.median(vals[:, 2])) - 0.2) > 1e-3:
                    mode_ok = False
                slot_summaries.append(
                    f"{s.name}[split R={res.medians[s.name]:.3f} (orig {orig_med:.3f}) "
                    f"G={np.median(vals[:, 1]):.2f} B={np.median(vals[:, 2]):.2f}]"
                )
            else:
                if float(np.abs(vals[:, 0] - vals[:, 1]).max()) > 1e-6:
                    mode_ok = False
                slot_summaries.append(f"{s.name}[colour med={res.medians[s.name]:.3f} (orig {orig_med:.3f})]")

        ok = same_layout and mode_ok and unused_max < 1e-9 and cav_diff > 0 and not res.warnings
        good &= ok
        (out / f"{prefix}_sp.dds").write_bytes(res.dds)
        Image.fromarray(np.clip(np.round(res.rgb * 255), 0, 255).astype(np.uint8)).save(out / f"{prefix}_sp.png")
        print(f"{'ok ' if ok else 'BAD'} {prefix}: layout {'same' if same_layout else 'DIFFERS'}, "
              f"unused {unused_max:.1e}, cavity dR={cav_diff:.4f}, "
              f"{', '.join(slot_summaries)}, warnings {res.warnings or 'none'}")
    print("P3.4 check:", "PASS" if good else "FAIL")
    return 0 if good else 1


if __name__ == "__main__":
    raise SystemExit(main())
