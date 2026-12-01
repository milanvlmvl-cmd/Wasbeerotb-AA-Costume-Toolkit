import numpy as np
import pytest
from PIL import Image

from aacm import dds, normalgen as ng, regions, specgen as sg

SMALL = dds.MapSpec(64, 32, dds.mip_count_to(64, 32, 8, 4), b"DXT1", dds.CRY_SRGB)


def test_presets_and_overrides():
    c = sg.preset("cloth")
    assert c.base == 0.04 and c.diffuse_amount == 0.3 and c.shininess == 0.2 and c.tint == 0.0
    l = sg.preset("leather", tint=0.1)
    assert l.base == 0.08 and l.reflection == 0.1 and l.tint == 0.1
    m = sg.preset("metal")
    assert m.base == 0.30 and m.reflection == 0.6 and m.shininess == 0.9
    with pytest.raises(ValueError):
        sg.preset("wood")


def test_slot_mode_respects_d6():
    cloth = regions.Slot(0, "cos2", "cloth", sg.SPLIT_GLOSS_MAP | sg.GLOSSNESS_GLOSSZ)
    assert sg.slot_mode(cloth, sg.preset("cloth", split=True)) == (False, False)

    illum_split_z = regions.Slot(0, "cos", "illum", sg.SPLIT_GLOSS_MAP | sg.GLOSSNESS_GLOSSZ)
    assert sg.slot_mode(illum_split_z, sg.preset("cloth")) == (True, True)

    illum_split = regions.Slot(0, "cos", "illum", sg.SPLIT_GLOSS_MAP)
    assert sg.slot_mode(illum_split, sg.preset("cloth")) == (True, False)

    illum_col = regions.Slot(0, "cos", "illum", 0x100)
    assert sg.slot_mode(illum_col, sg.preset("cloth")) == (False, False)
    assert sg.slot_mode(illum_col, sg.preset("cloth", split=True, use_glossz=True)) == (True, True)


def test_cavity_darkens_concave_valley_not_convex_ridge():
    h, w = 32, 64
    x = np.arange(w)[None, :]
    # Concave valley at x=32: height drops toward x=32
    valley = np.abs(x - 32.0) / 32.0 * np.ones((h, 1))
    n_valley = ng.height_to_normal(valley, 8.0)
    cav_v = sg.cavity_from_normals(n_valley, blur_radius=0.0)
    assert cav_v[16, 32] > 0.2
    assert cav_v[16, 4] < 0.01

    # Convex ridge at x=32: height peaks at x=32
    ridge = -valley
    n_ridge = ng.height_to_normal(ridge, 8.0)
    cav_r = sg.cavity_from_normals(n_ridge, blur_radius=0.0)
    assert cav_r[16, 32] == 0.0


def test_split_and_colour_packing_and_padding():
    diffuse = np.full((32, 64, 3), 128.0)
    labels = np.full((32, 64), regions.UNUSED, np.int16)
    labels[:, :20] = 0  # Illum split
    labels[:, 20:40] = 1  # Cloth colour
    core = labels >= 0
    slots = [
        regions.Slot(0, "cos", "illum", sg.SPLIT_GLOSS_MAP | sg.GLOSSNESS_GLOSSZ),
        regions.Slot(1, "cos2", "cloth", 0x100),
    ]
    rm = regions.RegionMap(regions.dilate_labels(labels, ~core, 2), core, slots, np.zeros((32, 64), bool), 2)
    settings = sg.SpecularSettings(
        regions={
            "cos": sg.preset("leather"),
            "cos2": sg.preset("cloth"),
        },
        padding=2,
    )
    res = sg.generate(diffuse, None, rm, settings, SMALL)
    # Split slot: R = base + diff*0.5, G = 0.1 (leather reflection), B = 0.4 (leather shininess)
    assert np.allclose(res.rgb[16, 10, 1], 0.1, atol=1e-3)
    assert np.allclose(res.rgb[16, 10, 2], 0.4, atol=1e-3)
    assert res.rgb[16, 10, 0] > 0.25
    # Colour slot: grey (R == G == B)
    c_px = res.rgb[16, 30]
    assert np.allclose(c_px[0], c_px[1]) and np.allclose(c_px[1], c_px[2])
    # Unused beyond padding is zero
    assert np.allclose(res.rgb[:, 45:], 0.0)
    # Padded border continues the island value
    assert np.allclose(res.rgb[16, 40], res.rgb[16, 39], atol=1e-3)
    assert dds.read_info(res.dds).width == 64
    assert not res.warnings


def test_tint_and_range_warnings():
    diffuse = np.zeros((32, 64, 3))
    diffuse[..., 0] = 240.0  # bright red
    diffuse[..., 1] = 200.0
    diffuse[..., 2] = 180.0
    settings = sg.SpecularSettings(default=sg.preset("metal", tint=0.5))
    res = sg.generate(diffuse, None, None, settings, SMALL)
    # Metal on bright diffuse exceeds 0.35 median, and tint 0.5 exceeds 0.2 -> 2 warnings
    assert len(res.warnings) == 2
    assert any("median" in w for w in res.warnings)
    assert any("tint" in w for w in res.warnings)
    # Red channel > blue channel due to tint
    assert res.rgb[16, 32, 0] > res.rgb[16, 32, 2]


def test_bypass_rgb_and_split(tmp_path):
    rgb_in = np.full((32, 64, 3), [50, 100, 150], np.uint8)
    p = tmp_path / "sp.png"
    Image.fromarray(rgb_in).save(p)
    res = sg.generate(None, None, None, sg.SpecularSettings(bypass=sg.BypassLayer(path=str(p))), SMALL)
    assert np.allclose(res.rgb[0, 0], [50 / 255, 100 / 255, 150 / 255], atol=1e-2)

    pr, pg, pb = tmp_path / "r.png", tmp_path / "g.png", tmp_path / "b.png"
    Image.fromarray(np.full((32, 64), 30, np.uint8)).save(pr)
    Image.fromarray(np.full((32, 64), 60, np.uint8)).save(pg)
    Image.fromarray(np.full((32, 64), 90, np.uint8)).save(pb)
    b = sg.BypassLayer(spec_path=str(pr), reflection_path=str(pg), shininess_path=str(pb))
    res2 = sg.generate(None, None, None, sg.SpecularSettings(bypass=b), SMALL)
    assert np.allclose(res2.rgb[0, 0], [30 / 255, 60 / 255, 90 / 255], atol=1e-2)


def test_paint_override_modes(tmp_path):
    diffuse = np.full((32, 64, 3), 100.0)
    ov_path = tmp_path / "ov.png"
    Image.fromarray(np.full((32, 64, 3), 128, np.uint8)).save(ov_path)

    base = sg.generate(diffuse, None, None, sg.SpecularSettings(), SMALL).rgb
    add = sg.generate(diffuse, None, None,
                      sg.SpecularSettings(override=sg.OverrideLayer(path=str(ov_path), mode="add", opacity=0.5)),
                      SMALL).rgb
    mul = sg.generate(diffuse, None, None,
                      sg.SpecularSettings(override=sg.OverrideLayer(path=str(ov_path), mode="multiply", opacity=1.0)),
                      SMALL).rgb
    assert (add > base).all()
    assert (mul < base).all()
