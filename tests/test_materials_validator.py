"""Materials consolidation and the kitbash preflight gate. Synthetic fixtures only."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import replace

import pytest

from aacm.mtl import SubMaterial, TextureSlot, dumps

from kitbash.materials import (
    AAC_ONLY_GENMASK_BITS,
    TESSELLATION_12,
    TESSELLATION_AAC,
    MaterialsError,
    consolidate_materials,
    costume_texture_path,
    sanitize_genmask,
)
from kitbash.recipe import parse_recipe
from kitbash.validator import (
    RULE_COVERAGE,
    BakeReport,
    DatabaseReport,
    MapInfo,
    MaterialReport,
    MaterialSlotInfo,
    MeshReport,
    TextureSet,
    preflight,
)

_REQUIRED_RULES = {
    "F1", "F2", "F3", "F4", "F5", "F6",
    "S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9", "S10",
    "M1", "M2", "M3", "M4", "M6", "M7", "M10", "M11", "M12",
    "A1", "A2", "A3", "A5", "A6", "A7", "A8", "A9",
    "T1", "T2", "T3", "T4", "T5", "T6", "T9", "T10", "T11",
    "R1", "R2", "R3", "R5",
    "D1", "D2", "D3", "D4", "D6", "D7", "D8", "D9",
}

_FERRE_SKIN_XML = """<Material MtlFlags="524544" SpecularLevel="1">
 <SubMaterials>
  <Material Name="skin" MtlFlags="524288" Shader="Humanskin" GenMask="11">
   <Textures>
    <Texture Map="Diffuse" File="stock/ferre_skin.dds" sRGB="2"/>
   </Textures>
  </Material>
  <Material Name="fur" MtlFlags="524288" Shader="Humanskin" GenMask="22">
   <RecursiveData Keep="verbatim"/>
   <Textures>
    <Texture Map="Diffuse" File="stock/ferre_fur.dds" sRGB="2"/>
   </Textures>
  </Material>
 </SubMaterials>
</Material>
"""

_LAYERED_XML = """<Material MtlFlags="524544" SpecularLevel="1">
 <SubMaterials>
  <Material Name="layer" MtlFlags="524544" Shader="Layeredmaterial" GenMask="8000000000000020">
   <RecursiveData Keep="yes"/>
   <Textures>
    <Texture Map="Diffuse" File="donor_df.dds" sRGB="2"/>
   </Textures>
  </Material>
 </SubMaterials>
</Material>
"""


def _metadata():
    return {
        "heel_source": "boots",
        "detail_source": None,
        "item_id": 9_000_001,
        "armor_asset_id": 9_000_010,
        "icon_id_f": 9_000_011,
        "icon_id_m": 9_000_012,
        "item_asset_id_start": 9_000_013,
    }


def _recipe(**overrides):
    data = {
        "costume_code": "sk_kitbash001",
        "name": "Kitbash Test",
        "description": "A synthetic kitbash.",
        "target_client": "1.2",
        "genders": ["f"],
        "variants": ["nu_f"],
        "parts": [
            {
                "id": "chest",
                "source_type": "armor_part",
                "asset": "parts/ar/metal/plate.cdf",
                "selector": "all",
                "slot": "ar",
            }
        ],
        "metadata": _metadata(),
    }
    data.update(overrides)
    return parse_recipe(data)


def _sheet(gender: str, code: str = "sk_kitbash001") -> TextureSet:
    folder = "female" if gender == "f" else "male"

    def _map(width: int, height: int, mips: int, srgb: bool, suffix: str) -> MapInfo:
        return MapInfo(
            width=width,
            height=height,
            mips=mips,
            fourcc="DXT1",
            srgb=srgb,
            path=f"nuian/{folder}/costume/{code}_{suffix}.dds",
            alpha_one_bit=True,
            mips_renormalized=True,
            median_luma=0.06,
            p95_luma=0.20,
            rg_correlation=0.97,
            tint=0.0,
            cry_flags=0x800 if srgb else 0x40,
        )

    return TextureSet(
        diffuse=_map(2048, 1024, 9, True, "df"),
        normal=_map(2048, 1024, 9, False, "ddn"),
        specular=_map(1024, 512, 8, True, "sp"),
    )


def _textures_for(slot_name: str, gender: str, code: str = "sk_kitbash001") -> tuple[tuple[str, str], ...]:
    folder = "female" if gender == "f" else "male"
    base = f"nuian/{folder}/costume/{code}"
    return (
        ("Diffuse", f"{base}_df.dds"),
        ("Normalmap", f"{base}_ddn.dds"),
        ("Specular", f"{base}_sp.dds"),
    )


def _mesh(variant: str, code: str = "sk_kitbash001", **overrides) -> MeshReport:
    race, gender = variant.split("_")
    race_folder = {
        "nu": "nuian", "el": "elf", "ha": "hariharan", "fe": "ferre", "dw": "dwarf", "wa": "warborn",
    }[race]
    gender_folder = "female" if gender == "f" else "male"
    stem = f"characters/{race_folder}/{gender_folder}/costume/{variant}_{code}/{variant}_{code}"
    skin_slots = 2 if variant in ("fe_f", "fe_m") else 1
    values = dict(
        triangle_count=8_000,
        post_split_vertex_count=1_000,
        material_slot_count=2 + skin_slots,
        bone_names=("Bip01", "Bip01 Pelvis"),
        used_bone_names=("Bip01 Pelvis",),
        max_influences=4,
        unweighted_vertices=0,
        nonunit_weight_vertices=0,
        sub_004_influences=0,
        root_weighted_vertices=0,
        weights_by_index_only=False,
        bind_pose_max_delta_m=0.0,
        rope_conflicts=(),
        base_bone_names=("Bip01", "Bip01 Pelvis"),
        inward_face_count=0,
        flipped_uv_count=0,
        file_version=0x745,
        bone_chunk_version=0x801,
        skin_chunk_version=0x801,
        mtl_name=f"{variant}_{code}",
        chr_path=f"game/objects/{stem}.chr",
        mtl_path=f"game/objects/{stem}.mtl",
        uv_signature=f"uv-{gender}",
        includes_nude_base=True,
        single_mesh=True,
        skin_tri_count=12,
        heel_offset_height=0.0,
        sole_z=0.0,
        alpha_cutout_excluded_from_bvh=True,
    )
    values.update(overrides)
    return MeshReport(**values)


def _slots(variant: str, code: str = "sk_kitbash001") -> tuple[MaterialSlotInfo, ...]:
    gender = variant.rsplit("_", 1)[-1]
    tex = _textures_for("cos", gender, code)
    skin = [
        MaterialSlotInfo("skin", "Humanskin", 0x11, textures=(("Diffuse", "stock/skin.dds"),), is_skin=True),
    ]
    if variant in ("fe_f", "fe_m"):
        skin.append(
            MaterialSlotInfo("fur", "Humanskin", 0x22, textures=(("Diffuse", "stock/fur.dds"),), is_skin=True)
        )
    return (
        MaterialSlotInfo("cos", "Illum", 0x8 | 0x800000000, textures=tex),
        *skin,
        MaterialSlotInfo("cos2", "Cloth", 0, textures=tex),
    )


def _material(variant: str, code: str = "sk_kitbash001") -> MaterialReport:
    return MaterialReport(slots=_slots(variant, code), attrs_preserved=True)


def _database(spec, **overrides):
    meta = spec.metadata
    values = dict(
        item_id=meta.item_id,
        armor_asset_id=meta.armor_asset_id,
        icon_id_f=meta.icon_id_f,
        icon_id_m=meta.icon_id_m,
        item_asset_id_start=meta.item_asset_id_start,
        category_id=10,
        slot_type_id=31,
        type_id=5,
        skin_kind_id=3,
        char_gender_id=spec.char_gender_id,
        model_ids={variant: {"nu_f": 11, "nu_m": 10, "dw_m": 14, "wa_f": 25}[variant] for variant in spec.variants},
        detail_by_variant={variant: 0xE000 for variant in spec.variants},
        heel_by_variant={variant: 0.0 for variant in spec.variants},
        deletes_before_insert=spec.target_client == "1.2",
        writes_server_sqlite=spec.target_client == "1.2",
        writes_client_sqlite=spec.target_client == "1.2",
        neutral_json=spec.target_client == "aaclassic",
        neutral_csv=spec.target_client == "aaclassic",
        icon_width=48,
        icon_height=48,
        icon_fourcc="DXT5",
        icon_mips=6,
        localized_name=spec.name or "Kitbash Test",
        localized_description=spec.description or "A synthetic kitbash.",
        temper_forbidden=True,
    )
    values.update(overrides)
    return DatabaseReport(**values)


def _passing(spec):
    genders = spec.genders
    return preflight(
        spec,
        meshes={variant: _mesh(variant, spec.costume_code) for variant in spec.variants},
        materials={variant: _material(variant, spec.costume_code) for variant in spec.variants},
        textures={gender: _sheet(gender, spec.costume_code) for gender in genders},
        bakes={
            gender: BakeReport(
                two_pass_normals=True,
                mikkt_tangents_in_chr=True,
                normal_polarity="y_plus",
                y_minus_corrected=False,
                aspect_distorted=False,
            )
            for gender in genders
        },
        database=_database(spec),
    )


def _rules(report, rule: str, level: str = "error"):
    pool = report.errors if level == "error" else report.warnings
    return [issue for issue in pool if issue.rule == rule]


def test_rule_coverage_lists_every_gated_rule():
    assert set(RULE_COVERAGE) == _REQUIRED_RULES
    for rule_id, fn in RULE_COVERAGE.items():
        assert callable(fn), rule_id
        assert fn.__name__ == RULE_COVERAGE[rule_id].__name__


def test_clean_preflight_passes():
    report = _passing(_recipe())
    assert report.ok, [(issue.rule, issue.message) for issue in report.errors]
    assert report.warnings == ()


def test_ferre_expands_to_skin_and_fur():
    illum = SubMaterial(
        "hard",
        "Illum",
        0x8,
        attrs={"MtlFlags": "524544"},
        textures=[TextureSlot("Diffuse", "donor_df.dds", {"sRGB": "2"}, {})],
    )
    cloth = SubMaterial("soft", "Cloth", 0, attrs={"MtlFlags": "11"})
    for variant, gender in (("fe_f", "female"), ("fe_m", "male")):
        built = consolidate_materials(
            [illum, cloth],
            target_client="aaclassic",
            variant=variant,
            costume_code="sk_ferre001",
            skin_tri_count=40,
            skin_block=_FERRE_SKIN_XML,
        )
        assert built.slot_names == ("cos", "skin", "fur", "cos2")
        skin, fur = built.submaterials[1], built.submaterials[2]
        assert skin.shader == "Humanskin"
        assert fur.shader == "Humanskin"
        assert skin.attrs["MtlFlags"] == "524288"
        assert fur.attrs["MtlFlags"] == "524288"
        assert skin.textures[0].file == "stock/ferre_skin.dds"
        assert fur.textures[0].file == "stock/ferre_fur.dds"
        assert fur.textures[0].attrs["sRGB"] == "2"
        assert fur.leading_children[0].tag == "RecursiveData"
        assert fur.leading_children[0].attrib["Keep"] == "verbatim"
        xml = dumps(built.material)
        assert "RecursiveData" in xml
        assert 'sRGB="2"' in xml
        assert built.submaterials[0].textures[0].file == costume_texture_path(gender, "sk_ferre001", "df")
    # The caller's donor object is not rewritten.
    assert illum.shader == "Illum"
    assert illum.genmask == 0x8


def test_genmask_bits_stripped_on_12_and_kept_on_aaclassic():
    cases = {
        "Illum": "cos",
        "Cloth": "cos2",
        "Metal": "metal",
    }
    for shader, slot_name in cases.items():
        for bit in AAC_ONLY_GENMASK_BITS[shader.lower()]:
            donor = SubMaterial(
                "piece",
                shader,
                bit | TESSELLATION_AAC | 0x8,
                attrs={"MtlFlags": "524544"},
                textures=[
                    TextureSlot("Diffuse", "old.dds", {"sRGB": "2"}, {}),
                    TextureSlot("Custom", "dye.dds", {}, {}),
                ],
            )
            on_12 = consolidate_materials(
                [donor],
                target_client="1.2",
                variant="nu_f",
                costume_code="sk_bits",
                skin_tri_count=0,
            )
            slot = next(sub for sub in on_12.submaterials if sub.name == slot_name)
            assert slot.genmask & bit == 0, (shader, hex(bit), hex(slot.genmask))
            assert slot.genmask & TESSELLATION_AAC == 0
            assert slot.genmask & TESSELLATION_12 == TESSELLATION_12
            if shader != "Illum":
                assert all(tex.map.lower() != "custom" for tex in slot.textures)
            else:
                assert any(tex.map.lower() == "custom" for tex in slot.textures)
            assert sanitize_genmask(bit | TESSELLATION_AAC | 0x8, shader, "1.2") & bit == 0

            on_aac = consolidate_materials(
                [donor],
                target_client="aaclassic",
                variant="nu_f",
                costume_code="sk_bits",
                skin_tri_count=0,
            )
            kept = next(sub for sub in on_aac.submaterials if sub.name == slot_name)
            assert kept.genmask & bit == bit
            assert kept.genmask & TESSELLATION_AAC == TESSELLATION_AAC
            assert kept.genmask & TESSELLATION_12 == 0
            if shader == "Cloth":
                assert any(tex.map.lower() == "custom" for tex in kept.textures)
            # Direct bit helper agrees for the AAClassic side too.
            raw = sanitize_genmask(bit | TESSELLATION_AAC, shader, "aaclassic")
            assert raw & bit == bit
            assert raw & TESSELLATION_AAC == TESSELLATION_AAC


def test_slot_count_mismatch_is_an_error():
    spec = _recipe()
    mesh = _mesh("nu_f", material_slot_count=4)
    material = _material("nu_f")
    assert len(material.slots) == 3
    report = preflight(spec, meshes={"nu_f": mesh}, materials={"nu_f": material})
    assert _rules(report, "M10")
    assert _rules(report, "A1")
    assert any("4" in issue.message and "3" in issue.message for issue in _rules(report, "M10"))


def test_post_split_vertex_limit():
    spec = _recipe()
    ok = preflight(spec, meshes={"nu_f": _mesh("nu_f", post_split_vertex_count=65_535)})
    bad = preflight(spec, meshes={"nu_f": _mesh("nu_f", post_split_vertex_count=65_536)})
    assert _rules(ok, "M4") == []
    assert _rules(bad, "M4")
    assert any(issue.scope == "nu_f" for issue in _rules(bad, "M4"))


def test_dwarf_and_warborn_blocked_on_12_only():
    blocked = replace(_recipe(), variants=("nu_f", "dw_m", "wa_f"))
    report = preflight(blocked)
    scopes = {issue.scope for issue in _rules(report, "R2")}
    assert scopes == {"dw_m", "wa_f"}

    classic = _recipe(target_client="aaclassic", genders=["f", "m"], variants=["dw_m", "wa_f"])
    classic_report = preflight(classic)
    assert _rules(classic_report, "R2") == []


def test_layeredmaterial_downgraded_to_illum_on_12():
    built = consolidate_materials(
        _LAYERED_XML,
        target_client="1.2",
        variant="nu_f",
        costume_code="sk_layer",
        skin_tri_count=0,
    )
    shaders = [sub.shader for sub in built.submaterials]
    assert "Layeredmaterial" not in shaders
    cos = built.submaterials[0]
    assert cos.name == "cos"
    assert cos.shader == "Illum"
    assert cos.attrs["MtlFlags"] == "524544"
    assert cos.genmask & 0x20 == 0
    assert cos.genmask & TESSELLATION_AAC == 0
    assert cos.genmask & TESSELLATION_12 == TESSELLATION_12
    assert cos.textures[0].attrs["sRGB"] == "2"
    assert cos.textures[0].file == costume_texture_path("female", "sk_layer", "df")
    assert cos.leading_children[0].tag == "RecursiveData"
    xml = dumps(built.material)
    assert "Layeredmaterial" not in xml
    assert "RecursiveData" in xml
    assert 'sRGB="2"' in xml
    assert built.material.attrs["MtlFlags"] == "524544"

    kept = consolidate_materials(
        _LAYERED_XML,
        target_client="aaclassic",
        variant="nu_f",
        costume_code="sk_layer",
        skin_tri_count=0,
    )
    layered = next(sub for sub in kept.submaterials if sub.shader == "Layeredmaterial")
    assert layered.genmask & TESSELLATION_AAC == TESSELLATION_AAC
    assert layered.genmask & 0x20 == 0x20


def test_skin_slot_omitted_when_no_skin_tris_survive():
    donor = SubMaterial("hard", "Illum", 0x8, attrs={"MtlFlags": "524544"})
    built = consolidate_materials(
        [donor],
        target_client="1.2",
        variant="fe_f",
        costume_code="sk_covered",
        skin_tri_count=0,
        skin_block=_FERRE_SKIN_XML,
    )
    assert built.slot_names == ("cos", "cos2")
    assert all(sub.shader.lower() != "humanskin" for sub in built.submaterials)
    assert all(sub.name.lower() not in {"skin", "fur"} for sub in built.submaterials)


def test_missing_stock_skin_block_is_an_error():
    donor = SubMaterial("hard", "Illum", 0x8)
    with pytest.raises(MaterialsError, match="invent"):
        consolidate_materials(
            [donor],
            target_client="1.2",
            variant="nu_f",
            costume_code="sk_skin",
            skin_tri_count=8,
            skin_block=None,
            refs_root="synthetic/refs",
        )


def test_should_thresholds_warn_without_failing_the_build():
    spec = _recipe()
    base = _passing(spec)
    assert base.ok

    over_band = _mesh("nu_f", triangle_count=9_501)
    band = preflight(spec, meshes={"nu_f": over_band})
    band_msgs = [issue.message for issue in _rules(band, "M5", "warning")]
    assert len(band_msgs) == 1
    assert "9,500" in band_msgs[0]
    assert _rules(band, "M5") == []

    over_cap = _mesh("nu_f", triangle_count=12_001)
    cap = preflight(spec, meshes={"nu_f": over_cap})
    cap_msgs = [issue.message for issue in _rules(cap, "M5", "warning")]
    assert any("9,500" in message for message in cap_msgs)
    assert any("12,000" in message for message in cap_msgs)

    at_limits = _mesh("nu_f", triangle_count=9_500)
    assert _rules(preflight(spec, meshes={"nu_f": at_limits}), "M5", "warning") == []

    neck = _mesh("nu_f", neck_drift_mm=0.51)
    neck_report = preflight(spec, meshes={"nu_f": neck})
    assert _rules(neck_report, "M8", "warning")
    assert _rules(preflight(spec, meshes={"nu_f": _mesh("nu_f", neck_drift_mm=0.5)}), "M8", "warning") == []

    tiny = _mesh("nu_f", sub_004_influences=2)
    tiny_report = preflight(spec, meshes={"nu_f": tiny})
    assert _rules(tiny_report, "S6", "warning")
    assert _rules(tiny_report, "S6") == []

    bright = replace(
        _sheet("f"),
        specular=replace(_sheet("f").specular, median_luma=0.40, p95_luma=0.50, rg_correlation=0.80, tint=0.25),
    )
    bright_report = preflight(spec, textures={"f": bright})
    assert _rules(bright_report, "T9", "warning")
    assert _rules(bright_report, "T10", "warning")
    assert _rules(bright_report, "T9") == []
    assert _rules(bright_report, "T10") == []


def test_zero_skin_tris_with_a_skin_slot_is_rule_a3():
    spec = _recipe()
    report = preflight(
        spec,
        meshes={"nu_f": _mesh("nu_f", skin_tri_count=0)},
        materials={"nu_f": _material("nu_f")},
    )
    assert _rules(report, "A3")
    assert _rules(report, "A4") == []


def test_texture_paths_use_nuian_gender_folder():
    assert costume_texture_path("fe_f", "sk_kitbash001", "ddn") == "nuian/female/costume/sk_kitbash001_ddn.dds"
    assert costume_texture_path("m", "sk_kitbash001", "sp") == "nuian/male/costume/sk_kitbash001_sp.dds"


def test_recursive_data_element_roundtrip_is_the_element_we_passed():
    """Guard the synthetic XML fixture itself: RecursiveData is a real element, not a comment."""
    root = ET.fromstring(_FERRE_SKIN_XML)
    assert root.find("./SubMaterials/Material[@Name='fur']/RecursiveData") is not None
