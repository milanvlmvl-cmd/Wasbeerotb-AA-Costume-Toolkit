from pathlib import Path

from aacm import config, package, pak, project as proj


def _mini_project(refs: Path) -> proj.CostumeProject:
    nu_f = refs / "1.2/game/objects/characters/nuian/female/costume/nu_f_sk_library001"
    return proj.CostumeProject(
        code="sk_pkgtest001",
        name="Package Test Costume",
        description="End-to-end packaging test.",
        targets=["1.2", "aac35"],
        lods=proj.LodConfig(enabled=False),  # fast unit test without Blender
        genders={
            "f": proj.GenderConfig(
                diffuse=str(nu_f / "nu_f_sk_library001_df.dds"),
                template_mtl=str(nu_f / "nu_f_sk_library001.mtl"),
            )
        },
        variants={
            "nu_f": proj.VariantConfig(mesh=str(nu_f / "nu_f_sk_library001.chr"), heel_offset_height=0.09),
        },
    )


def test_build_release_patch_synthetic_pak_and_stage_aac(tmp_path):
    refs = config.refs_dir()
    p = _mini_project(refs)

    # 1.2 release + patch into synthetic pak + restore
    rel12 = package.build_release(p, "1.2", tmp_path / "rel12")
    assert len(rel12.pak_files) == 5  # .chr, .mtl, _df, _ddn, _sp
    assert (rel12.out_dir / "db/insert.sql").is_file()
    assert (rel12.out_dir / "db/rows.json").is_file()
    assert (rel12.out_dir / "report.md").is_file()
    assert rel12.db_rows["item_armors"][0]["base_enchantable"] == "f"
    # Verify root MtlName chunk inside built .chr points to the new costume stem, not the donor
    from aacm.chr import CostumeChr
    built_chr = CostumeChr.read_file(rel12.pak_files["game/objects/characters/nuian/female/costume/nu_f_sk_pkgtest001/nu_f_sk_pkgtest001.chr"])
    root_mtl_names = [
        ch.body[8:136].split(b"\x00", 1)[0].decode("utf-8")
        for ch in built_chr.cf.by_type("MtlName")
        if ch.version == 0x800 and len(ch.body) >= 136 and (int.from_bytes(ch.body[:4], "little") & 0x01)
    ]
    assert root_mtl_names and set(root_mtl_names) == {"nu_f_sk_pkgtest001"}

    synth_pak = tmp_path / "test.pak"
    pk = pak.Pak.create(synth_pak)
    orig_bytes = synth_pak.read_bytes()
    status = package.patch_12_pak(rel12, synth_pak)
    assert "journal" in status
    # Every file re-extracts byte-identical
    for pak_p, local_p in rel12.pak_files.items():
        assert pk.read(pak_p) == local_p.read_bytes()
    pk.restore()
    assert synth_pak.read_bytes() == orig_bytes

    # AAClassic handoff folder
    rel35 = package.build_release(p, "aac35", tmp_path / "rel35")
    handoff = package.package_aaclassic_folder(rel35, tmp_path / "aac_handoff")
    assert (handoff / "game/objects/characters/nuian/female/costume/nu_f_sk_pkgtest001/nu_f_sk_pkgtest001.chr").is_file()
    assert (handoff / "game/objects/characters/nuian/female/costume/nu_f_sk_pkgtest001/nu_f_sk_pkgtest001.mtl").is_file()
    assert (handoff / "db/rows.json").is_file()
    assert (handoff / "db/items.csv").is_file()
    assert (handoff / "report.md").is_file()
