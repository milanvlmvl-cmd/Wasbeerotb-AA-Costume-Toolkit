"""P4.7 Tier B gate: rebuild sk_library001 from extracted sources entirely through aacm as a new item (id 9000001)
for all 8 1.2 variants, patch the 1.2 game_pak (journaled), and apply DB rows (with .aacm-bak backups) to the
1.2 server and client compact.sqlite3 files.
"""

from __future__ import annotations

from pathlib import Path

from aacm import config, db12, package, project as proj, targets

HEELS = {
    "nu_f": 0.09, "el_f": 0.08, "ha_f": 0.05, "fe_f": 0.045,
    "nu_m": 0.03, "el_m": 0.03, "ha_m": 0.03, "fe_m": 0.0,
}

ICONS_DIR = Path("/home/milanvl/Documents/AAEmu/work/extracted/witchcraft_disciple/game/ui/icon/costume_set")
DB_PATHS = [
    Path("/home/milanvl/Documents/AAEmu/server/.client_files/ArcheAge 1.2 (r208022) for AAEmu/game/db/compact.sqlite3"),
    Path("/home/milanvl/Documents/AAEmu/server/AAEmu.Game/Data/compact.sqlite3"),
    Path("/home/milanvl/Documents/AAEmu/server/AAEmu.Game/bin/Debug/net10.0/Data/compact.sqlite3"),
]


def main() -> int:
    refs12 = config.refs_dir() / "1.2"
    nu_f_dir = refs12 / "game/objects/characters/nuian/female/costume/nu_f_sk_library001"
    nu_m_dir = refs12 / "game/objects/characters/nuian/male/costume/nu_m_sk_library001"

    variants = {}
    for v in targets.get_target("1.2").variants:
        chr_p = refs12 / v.folder / "costume" / f"{v.prefix}_sk_library001" / f"{v.prefix}_sk_library001.chr"
        variants[v.prefix] = proj.VariantConfig(
            mesh=str(chr_p),
            donor="sk_library001",
            heel_offset_height=HEELS[v.prefix],
            detail=0xE000,
            enabled=True,
        )

    p = proj.CostumeProject(
        code="sk_aacm_test001",
        name="AACM Witchcraft Test",
        description="Tier B test costume rebuilt from extracted sources through aacm.",
        targets=["1.2"],
        ids=proj.IdsConfig(
            item_id=9_000_001,
            armor_asset_id=9_000_001,
            icon_id_f=9_000_001,
            icon_id_m=9_000_002,
            item_asset_id_start=9_000_001,
        ),
        lods=proj.LodConfig(enabled=True, lod1_ratio=0.60, lod2_ratio=0.30),
        genders={
            "f": proj.GenderConfig(
                diffuse=str(nu_f_dir / "nu_f_sk_library001_df.dds"),
                icon=str(ICONS_DIR / "nu_f_sk_library001.dds"),
                template_mtl=str(nu_f_dir / "nu_f_sk_library001.mtl"),
            ),
            "m": proj.GenderConfig(
                diffuse=str(nu_m_dir / "nu_m_sk_library001_df.dds"),
                icon=str(ICONS_DIR / "nu_m_sk_library001.dds"),
                template_mtl=str(nu_m_dir / "nu_m_sk_library001.mtl"),
            ),
        },
        variants=variants,
    )

    out = Path("out/p4.7").resolve()
    out.mkdir(parents=True, exist_ok=True)
    p.save(out / "costume.json")

    print("Building 1.2 release (all 8 variants, LOD0/1/2, _df/_ddn/_sp, icons, .mtl, DB)...")
    rel = package.build_release(p, "1.2", out / "1.2")
    print(f"Built {len(rel.pak_files)} pak files in {rel.out_dir}")
    print(f"Report: {rel.out_dir / 'report.md'}")

    pak_path = config.pak_for("1.2")
    assert pak_path is not None and pak_path.is_file()
    status = package.patch_12_pak(rel, pak_path)
    print(f"Patched 1.2 pak: {status}")

    for db_p in DB_PATHS:
        if db_p.is_file():
            bak = db12.apply_sqlite(db_p, rel.db_rows, backup=True)
            print(f"Applied DB rows to {db_p} (backup: {bak})")
        else:
            print(f"SKIP missing DB: {db_p}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
