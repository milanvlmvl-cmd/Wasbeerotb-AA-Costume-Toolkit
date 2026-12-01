import numpy as np
from PIL import Image

from aacm import dds, normalgen as ng, regions

SMALL = dds.MapSpec(64, 32, dds.mip_count_to(64, 32, 8, 4), b"DXT1", dds.CRY_NORMALMAP)


def raised_square(h=32, w=64):
    hm = np.zeros((h, w)); hm[8:24, 16:48] = 1.0
    return hm


def test_height_to_normal_is_y_plus():
    n = ng.height_to_normal(raised_square(), 1.0)
    assert n[8, 32, 1] > 0.1  # top edge of a raised square faces up the image (green up)
    assert n[23, 32, 1] < -0.1
    assert n[16, 16, 0] < -0.1 and n[16, 47, 0] > 0.1  # left edge faces left, right edge faces right
    assert np.allclose(np.linalg.norm(n, axis=-1), 1)


def test_rnm_flat_base_and_flat_detail_are_identities():
    d = ng.height_to_normal(raised_square(), 2.0)
    flat = np.broadcast_to(ng.FLAT, d.shape)
    assert np.allclose(ng.rnm(flat, d), d)
    assert np.allclose(ng.rnm(d, flat), d)


def test_scale_tilt_and_override():
    d = ng.height_to_normal(raised_square(), 2.0)
    assert np.allclose(ng.scale_tilt(d, 0), ng.FLAT)
    mask = np.full(d.shape[:2], 128.0); mask[:, :32] = 0; mask[:, 32:] = 255
    k = ng.override_factor(mask, 1.0)
    assert k[0, 0] == 0 and k[0, 63] == 2
    assert np.allclose(ng.override_factor(mask, 0.0), 1)


def test_bypass_flip_green(tmp_path):
    n = ng.height_to_normal(raised_square(), 2.0)
    Image.fromarray(dds.normals_to_rgb(n)).save(tmp_path / "n.png")
    s = ng.NormalSettings(bypass=ng.BypassLayer(str(tmp_path / "n.png"), flip_green=True))
    r = ng.generate(None, None, s, SMALL)
    assert np.sign(r.normals[8, 32, 1]) == -np.sign(n[8, 32, 1])
    assert dds.read_info(r.dds).width == 64


def test_generate_flattens_unused_and_pads(tmp_path):
    rng = np.random.default_rng(0)
    diffuse = np.clip(128 + rng.normal(0, 40, (32, 64, 3)), 0, 255)
    labels = np.full((32, 64), regions.UNUSED, np.int16); labels[:, :32] = 0
    core = labels >= 0
    rm = regions.RegionMap(regions.dilate_labels(labels, ~core, 2), core,
                           [regions.Slot(0, "cos", "illum", 0)], np.zeros((32, 64), bool), 2)
    Image.fromarray(np.uint8(raised_square() * 255)).save(tmp_path / "h.png")
    s = ng.NormalSettings(height=ng.HeightLayer(path=str(tmp_path / "h.png")), padding=2, seam_fade=0)
    r = ng.generate(diffuse, rm, s, SMALL)
    assert np.allclose(r.normals[:, 40:], ng.FLAT)  # unused, beyond the padding
    assert np.abs(r.normals[:, 32] - r.normals[:, 31]).mean() < 0.02  # padding continues the island edge
    assert not np.allclose(r.normals[:, 32], ng.FLAT)
    assert np.allclose(np.linalg.norm(r.normals, axis=-1), 1)
    assert r.tilt_median > 0
    s.seam_fade = 3
    r = ng.generate(diffuse, rm, s, SMALL)
    assert np.allclose(r.normals[:, 31], ng.FLAT)  # island border (a UV seam) fades to flat
    assert not np.allclose(r.normals[:, 20], ng.FLAT)


def test_tilt_warning():
    w = []
    ng._tilt_warning(0.5, w)
    ng._tilt_warning(0.08, w)
    assert len(w) == 1
