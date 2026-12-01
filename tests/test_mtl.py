import pytest

from aacm import config, mtl


def test_ext_parse_and_tessellation_translation():
    illum12 = mtl.load_shader_flags("1.2", "illum")
    illum35 = mtl.load_shader_flags("aac35", "illum")
    assert illum12 is not None and illum35 is not None
    assert illum12.name_to_mask["%TESSELLATION"] == 0x8000
    assert illum35.name_to_mask["%TESSELLATION"] == 0x8000000000000000

    # aac35 dw_f cos GenMask <-> 1.2 nu_f cos GenMask
    gm12, w1 = mtl.translate_genmask(0x800000280100089C, "aac35", "1.2", "Illum")
    assert gm12 == 0x280100889C and not w1
    gm35, w2 = mtl.translate_genmask(0x280100889C, "1.2", "aac35", "Illum")
    assert gm35 == 0x800000280100089C and not w2


def test_d9_layeredmaterial_and_cloth_dye_mask():
    lm_table = mtl.load_shader_flags("aac35", "layeredmaterial")
    cloth35 = mtl.load_shader_flags("aac35", "cloth")
    assert lm_table is not None and cloth35 is not None
    dye_bit = cloth35.name_to_mask[mtl.CLOTH_DYE_MASK]

    tpl = mtl.MaterialFile(
        submaterials=[
            mtl.SubMaterial("base", "Layeredmaterial", 0),
            mtl.SubMaterial("skin", "Humanskin", 0),
            mtl.SubMaterial(
                "cape",
                "Cloth",
                0x100 | dye_bit,
                textures=[
                    mtl.TextureSlot("Diffuse", "game/test_df.dds"),
                    mtl.TextureSlot("Custom", "game/test_mask.dds"),
                ],
            ),
        ]
    )

    res = mtl.generate(tpl, "1.2", "nu_f", src_target="aac35", strict=False)
    assert res.material.submaterials[0].shader == "Illum"
    assert res.material.submaterials[1].is_skin
    cape = res.material.submaterials[2]
    assert cape.genmask == 0x100
    assert [t.map for t in cape.textures] == ["Diffuse"]
    assert len(res.warnings) == 3  # Layeredmaterial, %X2_DYEING_MASK, Custom texture

    with pytest.raises(mtl.MtlTranslationError):
        mtl.generate(tpl, "1.2", "nu_f", src_target="aac35", strict=True)


def test_d6_set_specular_mode():
    illum = mtl.SubMaterial("cos", "Illum", 0x100)
    mtl.set_specular_mode(illum, True, glossz=True, target="1.2")
    assert illum.genmask & 0x8 and illum.genmask & 0x800000000
    mtl.set_specular_mode(illum, False, target="1.2")
    assert not (illum.genmask & 0x8) and not (illum.genmask & 0x800000000)

    cloth = mtl.SubMaterial("cos2", "Cloth", 0x100)
    with pytest.raises(ValueError):
        mtl.set_specular_mode(cloth, True, target="1.2")


def test_d10_optional_skin_and_ferre_double_skin():
    no_skin = mtl.MaterialFile(submaterials=[mtl.SubMaterial("cos", "Illum", 0x280100889C)])
    res = mtl.generate(no_skin, "1.2", "fe_f")
    assert len(res.material.submaterials) == 1

    with_skin = mtl.MaterialFile(
        submaterials=[
            mtl.SubMaterial("cos", "Illum", 0x280100889C, textures=[mtl.TextureSlot("Diffuse", "old.dds")]),
            mtl.SubMaterial("skin", "Humanskin", 0),
        ]
    )
    res_fe = mtl.generate(with_skin, "1.2", "fe_f", textures={"Diffuse": "new_df.dds"})
    assert len(res_fe.material.submaterials) == 3  # cos + 2 Ferre female skin/fur slots
    assert res_fe.material.submaterials[0].textures[0].file == "new_df.dds"
    assert all(s.is_skin for s in res_fe.material.submaterials[1:])
    assert "nude" in res_fe.material.submaterials[1].textures[0].file


def test_cross_variant_single_template_matches_originals():
    root = config.refs_dir() / "1.2" / "game/objects/characters"
    nu_f = mtl.parse(root / "nuian/female/costume/nu_f_sk_library001/nu_f_sk_library001.mtl")
    for variant, rel in [
        ("el_f", "elf/female/costume/el_f_sk_library001/el_f_sk_library001.mtl"),
        ("ha_f", "hariharan/female/costume/ha_f_sk_library001/ha_f_sk_library001.mtl"),
        ("fe_f", "ferre/female/costume/fe_f_sk_library001/fe_f_sk_library001.mtl"),
    ]:
        res = mtl.generate(nu_f, "1.2", variant)
        assert mtl.xml_equal(res.xml, root / rel), mtl.xml_diff(res.xml, root / rel)


def test_xml_equal_ignores_attribute_order_and_formatting():
    a = '<Material B="2" A="1"><SubMaterials><Material Name="x" Shader="Illum" GenMask="0"><Textures><Texture Map="Diffuse" File="a.dds"><TexMod/></Texture></Textures></Material></SubMaterials></Material>'
    b = '<Material A="1" B="2">\n <SubMaterials>\n  <Material Shader="Illum" Name="x" GenMask="0">\n   <Textures>\n    <Texture File="a.dds" Map="Diffuse">\n     <TexMod />\n    </Texture>\n   </Textures>\n  </Material>\n </SubMaterials>\n</Material>\n'
    assert mtl.xml_equal(a, b)
    c = a.replace('GenMask="0"', 'GenMask="8"')
    assert not mtl.xml_equal(a, c)
