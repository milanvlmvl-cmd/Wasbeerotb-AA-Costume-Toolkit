"""P4.6 done check: build a 1.2 release (patched into a synthetic pak, verified, restored) and an AAClassic
handoff folder (exact pak paths + neutral JSON/CSV DB rows).
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from aacm import config, package, pak, project as proj


def main() -> int:
    refs = config.refs_dir()
    nu_f = refs / "1.2/game/objects/characters/nuian/female/costume/nu_f_sk_library001"
    nu_m = refs / "1.2/game/objects/characters/nuian/male/costume/nu_m_sk_library001"

    p = proj.CostumeProject(
        code="sk_pkgcheck001",
        name="Package Check Costume",
        description="P4.6 automated check.",
        lods=proj.LodConfig(enabled=False),
        genders={
            "f": proj.GenderConfig(diffuse=str(nu_f / "nu_f_sk_library001_df.dds"), template_mtl=str(nu_f / "nu_f_sk_library001.mtl")),
            "m": proj.GenderConfig(diffuse=str(nu_m / "nu_m_sk_library001_df.dds"), template_mtl=str(nu_m / "nu_m_sk_library001.mtl")),
        },
        variants={
            "nu_f": proj.VariantConfig(mesh=str(nu_f / "nu_f_sk_library001.chr"), heel_offset_height=0.09),
            "nu_m": proj.VariantConfig(mesh=str(nu_m / "nu_m_sk_library001.chr"), heel_offset_height=0.03),
        },
    )

    out = Path("out/p4.6").resolve()
    rel12 = package.build_release(p, "1.2", out / "1.2")
    rel35 = package.build_release(p, "aac35", out / "aac35")
    handoff = package.package_aaclassic_folder(rel35, out / "aac_handoff")

    with tempfile.TemporaryDirectory() as td:
        synth = Path(td) / "game_pak"
        pk = pak.Pak.create(synth)
        orig = synth.read_bytes()
        package.patch_12_pak(rel12, synth)
        reextract_ok = all(pk.read(k) == v.read_bytes() for k, v in rel12.pak_files.items())
        pk.restore()
        restore_ok = synth.read_bytes() == orig

    handoff_ok = (
        (handoff / "db/rows.json").is_file()
        and (handoff / "db/items.csv").is_file()
        and (handoff / "report.md").is_file()
        and all((handoff / k).is_file() for k in rel35.pak_files)
    )
    ok = reextract_ok and restore_ok and handoff_ok
    print(f"1.2 release: {len(rel12.pak_files)} pak files, re-extract={'OK' if reextract_ok else 'BAD'}, restore={'OK' if restore_ok else 'BAD'}")
    print(f"aac handoff: {len(rel35.pak_files)} pak files + neutral JSON/CSV DB rows, staged={'OK' if handoff_ok else 'BAD'}")
    print("P4.6 check:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
