import numpy as np
import pytest

from aacm import dds


def smooth(h, w, seed=0):
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:h, 0:w]
    img = np.stack([x * 255 / w, y * 255 / h, (x + y) * 127 / (w + h)], -1) + rng.normal(0, 4, (h, w, 3))
    return np.clip(img, 0, 255).astype(np.uint8)


def rmse(a, b):
    return np.sqrt(((a.astype(float) - b.astype(float)) ** 2).mean())


def test_mip_counts():
    assert dds.mip_count_to(2048, 1024, 8, 4) == 9
    assert dds.mip_count_to(1024, 512, 8, 4) == 8
    assert dds.mip_count_to(48, 48) == 6
    assert dds.DIFFUSE.mips == 9 and dds.SPECULAR.mips == 8 and dds.ICON.mips == 6


def test_bc1_quality_and_four_colour_mode():
    img = smooth(64, 128)
    data = dds.encode_bc1(img)
    back = dds.decode_bc1(data, 128, 64)
    assert rmse(back[..., :3], img) < 5
    assert (back[..., 3] == 255).all()  # never accidentally transparent


def test_bc1_flat_block_stays_opaque():
    img = np.full((8, 8, 3), 77, np.uint8)
    back = dds.decode_bc1(dds.encode_bc1(img), 8, 8)
    assert (back[..., 3] == 255).all()
    assert np.abs(back[..., :3].astype(int) - 77).max() <= 4


def test_bc1_one_bit_alpha_is_exact():
    img = smooth(32, 32, 1)
    alpha = np.full((32, 32), 255, np.uint8)
    alpha[5:19, 3:11] = 0
    alpha[::7, ::5] = 0
    back = dds.decode_bc1(dds.encode_bc1(img, alpha), 32, 32)
    assert ((back[..., 3] >= 128) == (alpha >= 128)).all()
    opaque = alpha >= 128
    assert rmse(back[..., :3][opaque], img[opaque]) < 8


def test_bc3_alpha_and_colour():
    rgba = np.concatenate([smooth(48, 48, 2), np.tile(np.linspace(0, 255, 48), (48, 1))[..., None]], -1).astype(np.uint8)
    back = dds.decode_bc3(dds.encode_bc3(rgba), 48, 48)
    assert rmse(back[..., :3], rgba[..., :3]) < 6
    assert np.abs(back[..., 3].astype(int) - rgba[..., 3]).max() <= 10


def test_writers_layout():
    df = dds.write_diffuse(smooth(1024, 2048))
    info = dds.read_info(df)
    assert (info.width, info.height, info.mips, info.fourcc, info.cry_flags) == (2048, 1024, 9, b"DXT1", dds.CRY_SRGB)
    assert len(df) == 128 + info.data_size + 8 and df.endswith(b"CExtCEnd") and df[124:128] == b"FYRC"
    n = np.zeros((1024, 2048, 3)); n[..., 2] = 1
    assert dds.read_info(dds.write_normal(n)).cry_flags == dds.CRY_NORMALMAP
    sp = dds.write_specular(smooth(512, 1024))
    assert dds.read_info(sp).mips == 8 and len(sp) == 349656
    icon = dds.write_icon(np.zeros((48, 48, 4), np.uint8))
    assert len(icon) == 3248 and dds.read_info(icon).fourcc == b"DXT5" and icon[124:128] == b"\0\0\0\0"
    with pytest.raises(ValueError):
        dds.write_specular(smooth(64, 64))


def test_normal_mips_unit_length_every_level():
    rng = np.random.default_rng(3)
    n = rng.normal(0, 0.3, (64, 32, 3)); n[..., 2] = 1
    n /= np.linalg.norm(n, axis=-1, keepdims=True)
    for level in dds.normal_mips(n, dds.mip_count_to(32, 64)):
        assert np.allclose(np.linalg.norm(level, axis=-1), 1)


def test_downsample_odd_sizes_keeps_mean():
    img = np.random.default_rng(4).random((3, 6, 2))
    small = dds.downsample(img)
    assert small.shape == (1, 3, 2)
    assert np.allclose(small.mean((0, 1)), img.mean((0, 1)))


def test_read_level_walks_mips():
    img = smooth(16, 16)
    data = dds.write_dds(16, 16, 5, b"DXT1", 0, dds.encode_colour_map(img, 5))
    assert dds.read_level(data, 4).shape == (1, 1, 4)
    assert dds.read_level(data, 2).shape == (4, 4, 4)
