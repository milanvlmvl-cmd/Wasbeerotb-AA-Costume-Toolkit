"""P3.6 in-game look check: generate _ddn, _sp, and .mtl for 1.2 nu_m_sk_library001 into out/p3.6/.

Writes:
  out/p3.6/nu_m_sk_library001_ddn.dds  (from normalgen, defaults)
  out/p3.6/nu_m_sk_library001_sp.dds   (from specgen, defaults + cavity from generated _ddn)
  out/p3.6/nu_m_sk_library001.mtl      (from mtl.generate)
  out/p3.6/apply.txt                   (paktool apply list with absolute paths)
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image
import numpy as np

from aacm import config, dds, meshdata, mtl, normalgen as ng, regions, specgen as sg
from aacm.chr import CostumeChr

PAK_DIR = "game/objects/characters/nuian/male/costume/nu_m_sk_library001"
BASE = "nu_m_sk_library001"


def main() -> int:
    src_dir = config.refs_dir() / "1.2" / PAK_DIR
    out = Path("out/p3.6").resolve()
    out.mkdir(parents=True, exist_ok=True)

    df = dds.read_level0((src_dir / f"{BASE}_df.dds").read_bytes())
    mesh = meshdata.from_chr(CostumeChr.read_file(src_dir / f"{BASE}.chr"))
    slots = regions.slots_from_mtl(src_dir / f"{BASE}.mtl")

    rm_ddn = regions.build(mesh, slots, df.shape[1], df.shape[0])
    ddn = ng.generate(df[..., :3], rm_ddn, ng.NormalSettings())

    rm_sp = regions.build(mesh, slots, dds.SPECULAR.width, dds.SPECULAR.height, padding=sg.DEFAULT_PADDING)
    sp = sg.generate(df[..., :3], ddn.normals, rm_sp, sg.SpecularSettings())

    mat_res = mtl.generate(mtl.parse(src_dir / f"{BASE}.mtl"), "1.2", "nu_m")

    ddn_path = out / f"{BASE}_ddn.dds"
    sp_path = out / f"{BASE}_sp.dds"
    mtl_path = out / f"{BASE}.mtl"
    ddn_path.write_bytes(ddn.dds)
    sp_path.write_bytes(sp.dds)
    mtl_path.write_text(mat_res.xml, encoding="utf-8")

    Image.fromarray(dds.normals_to_rgb(ddn.normals)).save(out / f"{BASE}_ddn.png")
    Image.fromarray(np.clip(np.round(sp.rgb * 255), 0, 255).astype(np.uint8)).save(out / f"{BASE}_sp.png")

    entries = [
        (f"{PAK_DIR}/{BASE}_ddn.dds", ddn_path),
        (f"{PAK_DIR}/{BASE}_sp.dds", sp_path),
        (f"{PAK_DIR}/{BASE}.mtl", mtl_path),
    ]
    list_path = out / "apply.txt"
    list_path.write_text("".join(f"{pak_p}\t{local_p.resolve()}\n" for pak_p, local_p in entries), encoding="utf-8")

    print(f"Generated _ddn: {len(ddn.dds)} bytes, tilt median {ddn.tilt_median:.3f}, warnings={ddn.warnings or 'none'}")
    print(f"Generated _sp:  {len(sp.dds)} bytes, medians={sp.medians}, warnings={sp.warnings or 'none'}")
    print(f"Generated .mtl: {len(mat_res.xml)} chars, semantic equal={mtl.xml_equal(mat_res.xml, src_dir / f'{BASE}.mtl')}, warnings={mat_res.warnings or 'none'}")
    print(f"List file: {list_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
