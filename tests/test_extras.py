import xml.etree.ElementTree as ET

from aacm import config, extras, mtl


def test_render_cdf_strips_game_prefix():
    xml = extras.render_cdf(
        "game/objects/characters/nuian/female/costume/nu_f_sk_test001/nu_f_sk_test001.chr",
        "game/objects/characters/nuian/female/costume/nu_f_sk_test001/nu_f_sk_test001_v100.mtl",
    )
    root = ET.fromstring(xml)
    assert root.tag == "CharacterDefinition"
    model = root.find("Model")
    assert model is not None
    assert model.get("File") == "objects/characters/nuian/female/costume/nu_f_sk_test001/nu_f_sk_test001.chr"
    assert model.get("Material") == "objects/characters/nuian/female/costume/nu_f_sk_test001/nu_f_sk_test001_v100.mtl"


def test_build_dyeing_12_vs_aac35():
    tpl = mtl.parse(config.refs_dir() / "1.2/game/objects/characters/nuian/female/costume/nu_f_sk_library001/nu_f_sk_library001.mtl")
    b12 = extras.build_dyeing(tpl, "1.2", "nu_f", "sk_test001")
    b35 = extras.build_dyeing(tpl, "aac35", "nu_f", "sk_test001", src_target="1.2")

    mtl12 = mtl.parse(b12.files["game/objects/characters/nuian/female/costume/nu_f_sk_test001/nu_f_sk_test001_dyeing.mtl"].decode())
    mtl35 = mtl.parse(b35.files["game/objects/characters/nuian/female/costume/nu_f_sk_test001/nu_f_sk_test001_dyeing.mtl"].decode())

    # Illum gets Custom dye mask on both 1.2 and aac35
    assert any(t.map == "Custom" for t in mtl12.submaterials[0].textures)
    assert any(t.map == "Custom" for t in mtl35.submaterials[0].textures)
    # Cloth gets Custom dye mask only on aac35, NOT on 1.2
    assert not any(t.map == "Custom" for t in mtl12.submaterials[2].textures)
    assert any(t.map == "Custom" for t in mtl35.submaterials[2].textures)


def test_build_colour_and_hood_variants():
    tpl = mtl.parse(config.refs_dir() / "1.2/game/objects/characters/nuian/female/costume/nu_f_sk_library001/nu_f_sk_library001.mtl")
    cv = extras.build_colour_variant(tpl, "1.2", "el_f", "sk_test001", "v100")
    mtl_key = "game/objects/characters/elf/female/costume/el_f_sk_test001/el_f_sk_test001_v100.mtl"
    cdf_key = "game/objects/characters/elf/female/costume/el_f_sk_test001/el_f_sk_test001_v100.cdf"
    assert mtl_key in cv.files and cdf_key in cv.files
    parsed = mtl.parse(cv.files[mtl_key].decode())
    # Non-skin Diffuse points to shared nu_f v100 diffuse; skin stays elf nude
    assert parsed.submaterials[0].textures[0].file.endswith("nu_f_sk_test001_v100_df.dds")
    assert "el_f_nude_df.dds" in parsed.submaterials[1].textures[0].file

    hv = extras.build_hood_variant("el_f", "sk_test001", b"CHRDATA")
    assert "game/objects/characters/elf/female/costume/el_f_sk_test001/el_f_sk_test001_h.cdf" in hv.files
    assert hv.files["game/objects/characters/elf/female/costume/el_f_sk_test001/el_f_sk_test001_h.chr"] == b"CHRDATA"
