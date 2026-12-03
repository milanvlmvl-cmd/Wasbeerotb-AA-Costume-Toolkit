"""Synthetic tests for kitbash.atlas_bake.

Images and DDS blobs here are generated in memory. They are not game assets.
This module must not import bpy.
"""

from __future__ import annotations

import struct
import sys

from pathlib import Path

import numpy as np
import pytest

from aacm.dds import CRY_NORMALMAP, CRY_SRGB, MapSpec, mip_count_to, normal_mips, normals_to_rgb, read_info
from kitbash.atlas_bake import (
    FLAT_NORMAL_RGB,
    GUTTER_PX,
    GUTTER_UV,
    SPEC_LUMA_P95_MAX,
    AtlasBakeError,
    DonorRaster,
    SourceIsland,
    apply_island_uv,
    audit_specular,
    bake_atlas_numpy,
    destination_tbn,
    dilate_color,
    downsample_normals,
    donor_image_choice,
    encode_atlas_dds,
    equalize_texel_density,
    finish_normal_map,
    invert_island_uv,
    island_pixel_rect,
    mip_chain_sizes,
    pack_split_tile,
    pixels_per_source_texel,
    remap_specular,
    renormalize,
    texel_density,
    threshold_cutout,
    two_pass_reencode_normals,
    unit_normal_mips,
    validate_cage,
)
from kitbash.ir import IslandTransform, PartSelector
from kitbash.recipe import PartEntry


def test_import_does_not_import_bpy():
    import inspect
    import kitbash.atlas_bake as atlas_bake

    assert "bpy" not in sys.modules
    assert "import bpy" in inspect.getsource(atlas_bake._import_bpy)
    assert atlas_bake.ATLAS_WIDTH == 2048
    assert atlas_bake.ATLAS_HEIGHT == 1024
    assert atlas_bake.SPECULAR_WIDTH == 1024
    assert atlas_bake.SPECULAR_HEIGHT == 512
    assert atlas_bake.GUTTER_UV == pytest.approx(16 / 1024)
    assert GUTTER_UV == pytest.approx(0.015625)
    settings = atlas_bake.normal_bake_settings()
    assert settings["cage_extrusion"] == pytest.approx(0.001)
    assert settings["max_ray_distance"] == pytest.approx(0.002)
    assert settings["pass1_space"] == "OBJECT"
    assert settings["pass2_space"] == "TANGENT"
    assert settings["normal_axes"] == ("POS_X", "POS_Y", "POS_Z")
    assert settings["colorspace"] == "Non-Color"
    assert settings["float_buffer"] is True
    diffuse = atlas_bake.diffuse_bake_settings()
    assert diffuse["colorspace"] == "sRGB"
    assert diffuse["alpha_cutoff"] == pytest.approx(0.5)
    assert diffuse["width"] == 2048 and diffuse["mips"] == 9
    specular = atlas_bake.specular_bake_settings()
    assert specular["width"] == 1024 and specular["height"] == 512 and specular["mips"] == 8


def test_square_island_pixel_aspect_on_2to1_sheet():
    """A square 256×256 px patch stays square in pixels on a 2048×1024 sheet.

    UV is the 1:2 rectangle the roadmap requires (dU=0.125, dV=0.250).
    scale_v / scale_u is 2, which is the pixel-aspect compensation. Equal
    pixels-per-texel on U and V is the non-stretch condition.
    """
    island = SourceIsland(
        island_id=1,
        donor_part_id="panel",
        src_bounds=(0.0, 0.0, 1.0, 1.0),
        surface_area=float(256 * 256),
        src_width=256,
        src_height=256,
        source_kind="costume",
    )
    manifest = pack_split_tile([island])
    assert (manifest.width, manifest.height) == (2048, 1024)
    assert (manifest.specular_width, manifest.specular_height) == (1024, 512)
    placed = manifest.islands[0]
    _x, _y, width, height = island_pixel_rect(placed, manifest.width, manifest.height)
    assert (width, height) == (256, 256)
    du = width / manifest.width
    dv = height / manifest.height
    assert du == pytest.approx(0.125)
    assert dv == pytest.approx(0.250)
    assert dv == pytest.approx(2 * du)
    assert placed.scale_v / placed.scale_u == pytest.approx(2.0)
    along_u, along_v = pixels_per_source_texel(placed, manifest.width, manifest.height, 256, 256)
    assert along_u == pytest.approx(along_v)
    assert along_u == pytest.approx(1.0)


def test_gutter_is_16px_between_islands():
    islands = [
        SourceIsland(1, "a", (0, 0, 1, 1), 64 * 64, 64, 64, shader="Illum", source_kind="armor_part"),
        SourceIsland(2, "b", (0, 0, 1, 1), 64 * 64, 64, 64, shader="Illum", source_kind="costume"),
    ]
    manifest = pack_split_tile(islands)
    rects = [island_pixel_rect(item, manifest.width, manifest.height) for item in manifest.islands]
    assert len(rects) == 2
    assert _chebyshev_gap(rects[0], rects[1]) >= GUTTER_PX
    for rect in rects:
        assert rect[2] == 64 and rect[3] == 64
    # Preferred tiles: Illum stays on the left half, Cloth on the right half.
    cloth = SourceIsland(3, "c", (0, 0, 1, 1), 32 * 32, 32, 32, shader="Cloth")
    illum = SourceIsland(4, "d", (0, 0, 1, 1), 32 * 32, 32, 32, shader="Illum")
    split = pack_split_tile([cloth, illum])
    by_id = {item.island_id: item for item in split.islands}
    assert by_id[4].tile == "left"
    assert by_id[3].tile == "right"
    left = island_pixel_rect(by_id[4], split.width, split.height)
    right = island_pixel_rect(by_id[3], split.width, split.height)
    assert left[0] + left[2] <= split.width // 2
    assert right[0] >= split.width // 2


def test_rotation_preserves_texel_aspect_and_gutter():
    """A non-square island that only fits after a 90° turn keeps one texel square."""
    tall = SourceIsland(
        1, "sleeve", (0, 0, 1, 1), float(64 * 96), 64, 96, shader="Illum", source_kind="armor_part"
    )
    wide = SourceIsland(
        2, "hem", (0, 0, 1, 1), float(40 * 20), 40, 20, shader="Illum", source_kind="costume"
    )
    manifest = pack_split_tile([tall, wide], atlas_width=256, atlas_height=128, gutter_px=16)
    by_id = {item.island_id: item for item in manifest.islands}
    assert by_id[2].rot90 == 1
    along_u, along_v = pixels_per_source_texel(by_id[2], manifest.width, manifest.height, 40, 20)
    assert along_u == pytest.approx(1.0)
    assert along_v == pytest.approx(1.0)
    rects = [island_pixel_rect(item, manifest.width, manifest.height) for item in manifest.islands]
    assert _chebyshev_gap(rects[0], rects[1]) >= 16
    # Rotated footprint is the source pixel box swapped: 20 × 40.
    hem = island_pixel_rect(by_id[2], manifest.width, manifest.height)
    assert (hem[2], hem[3]) == (20, 40)


def test_texel_density_equalizes_parts_and_costume_with_priority():
    # Same 3D area, different source sheets: a 512² parts map vs a costume crop
    # that covers the same 512×512 texels. Metric density matches, so the scale is 1
    # before priority.
    parts_island = SourceIsland(
        1, "chest", (0, 0, 1, 1), 1.0, 512, 512, source_kind="armor_part", texel_density_scale=1.0
    )
    costume_island = SourceIsland(
        2, "skirt", (0, 0, 0.25, 0.5), 1.0, 2048, 1024, source_kind="costume", texel_density_scale=1.0
    )
    assert texel_density(1.0, parts_island.src_bounds, 512, 512) == pytest.approx(
        texel_density(1.0, costume_island.src_bounds, 2048, 1024)
    )
    # Different densities: priority is a linear multiplier on top of the median target.
    dense = SourceIsland(1, "chest", (0, 0, 0.5, 0.5), 1.0, 1024, 1024, source_kind="armor_part")
    sparse = SourceIsland(2, "sole", (0, 0, 0.25, 0.25), 1.0, 1024, 1024, source_kind="costume")
    # pixel area 512² vs 256², densities 512 and 256, median 384.
    assert texel_density(1.0, dense.src_bounds, 1024, 1024) == pytest.approx(512)
    assert texel_density(1.0, sparse.src_bounds, 1024, 1024) == pytest.approx(256)
    plain = equalize_texel_density([dense, sparse])
    by_id = {item.island_id: item for item in plain}
    assert by_id[1].linear_scale == pytest.approx(384 / 512)
    assert by_id[2].linear_scale == pytest.approx(384 / 256)
    assert by_id[1].current_density * by_id[1].linear_scale == pytest.approx(by_id[1].target_density)
    assert by_id[2].current_density * by_id[2].linear_scale == pytest.approx(by_id[2].target_density)

    boosted = equalize_texel_density([dense, sparse], scales=[1.0, 1.2])
    boosted_by = {item.island_id: item for item in boosted}
    assert boosted_by[2].priority == pytest.approx(1.2)
    assert boosted_by[2].linear_scale == pytest.approx((384 / 256) * 1.2)
    assert boosted_by[1].linear_scale == pytest.approx(384 / 512)

    part = PartEntry(
        id="chest",
        source_type="armor_part",
        asset="ar",
        selector=PartSelector(kind="all"),
        texel_density_scale=1.2,
    )
    from_parts = equalize_texel_density([dense, sparse], parts=[part])
    from_by = {item.island_id: item for item in from_parts}
    assert from_by[1].priority == pytest.approx(1.2)
    assert from_by[2].priority == pytest.approx(1.0)


def test_affine_round_trip_within_1e_6():
    base = dict(
        island_id=7,
        donor_part_id="seam",
        src_bounds=(0.0, 0.0, 1.0, 1.0),
        tx=0.1,
        ty=0.2,
        scale_u=0.2,
        scale_v=0.4,
        tile="left",
    )
    rot0 = IslandTransform(**base, rot90=0)
    assert apply_island_uv(0.0, 0.0, rot0) == pytest.approx((0.1, 0.2))
    assert apply_island_uv(1.0, 1.0, rot0) == pytest.approx((0.3, 0.6))
    assert apply_island_uv(0.25, 0.5, rot0) == pytest.approx((0.15, 0.4))
    rot1 = IslandTransform(**base, rot90=1)
    assert apply_island_uv(0.0, 0.0, rot1) == pytest.approx((0.3, 0.2))
    assert apply_island_uv(0.0, 1.0, rot1) == pytest.approx((0.1, 0.2))
    assert apply_island_uv(1.0, 0.0, rot1) == pytest.approx((0.3, 0.6))
    assert apply_island_uv(1.0, 1.0, rot1) == pytest.approx((0.1, 0.6))

    rng = np.random.default_rng(4)
    for rot in (0, 1, 2, 3):
        island = IslandTransform(
            island_id=rot,
            donor_part_id="p",
            src_bounds=(0.1, 0.2, 0.6, 0.9),
            tx=0.05,
            ty=-0.02,
            scale_u=0.37,
            scale_v=-0.21 if rot == 2 else 0.21,
            rot90=rot,
            tile="right" if rot % 2 else "left",
        )
        u = rng.uniform(0.1, 0.6, size=32)
        v = rng.uniform(0.2, 0.9, size=32)
        au, av = apply_island_uv(u, v, island)
        su, sv = invert_island_uv(au, av, island)
        assert np.max(np.abs(su - u)) < 1e-6
        assert np.max(np.abs(sv - v)) < 1e-6

    packed = pack_split_tile(
        [
            SourceIsland(1, "a", (0.2, 0.1, 0.8, 0.9), 100.0, 128, 64, shader="Illum"),
            SourceIsland(2, "b", (0.0, 0.0, 1.0, 0.5), 80.0, 64, 128, shader="Cloth"),
        ]
    )
    for island in packed.islands:
        u0, v0, u1, v1 = island.src_bounds
        u = rng.uniform(u0, u1, size=16)
        v = rng.uniform(v0, v1, size=16)
        au, av = apply_island_uv(u, v, island)
        su, sv = invert_island_uv(au, av, island)
        assert np.max(np.abs(np.stack([su, sv]) - np.stack([u, v]))) < 1e-6


def test_mip_chain_dimensions():
    diffuse = mip_chain_sizes(2048, 1024)
    assert len(diffuse) == 9
    assert diffuse[0] == (2048, 1024)
    assert diffuse[-1] == (8, 4)
    assert len(diffuse) == mip_count_to(2048, 1024, 8, 4)
    specular = mip_chain_sizes(1024, 512)
    assert len(specular) == 8
    assert specular[0] == (1024, 512)
    assert specular[-1] == (8, 4)
    assert [level[0] for level in diffuse] == [2048, 1024, 512, 256, 128, 64, 32, 16, 8]
    assert [level[1] for level in diffuse] == [1024, 512, 256, 128, 64, 32, 16, 8, 4]


def test_plus_minus_30_degree_normals_renormalize_every_mip():
    angle = np.deg2rad(30.0)
    sine, cosine = np.sin(angle), np.cos(angle)
    pair = np.zeros((2, 2, 3), dtype=np.float64)
    pair[..., 2] = cosine
    pair[..., 0] = sine
    pair[:, 1, 0] *= -1.0
    raw = downsample_normals(pair)
    # Box filter cancels the ±X tilt and leaves length cos(30°) ≈ 0.866.
    assert np.linalg.norm(raw[0, 0]) == pytest.approx(cosine, abs=1e-6)
    assert abs(np.linalg.norm(raw[0, 0]) - 0.8660) < 1e-3

    levels = unit_normal_mips(pair, 2)
    for level in levels:
        error = np.max(np.abs(np.linalg.norm(level, axis=-1) - 1.0))
        assert error < 1e-3
    assert levels[1][0, 0, 2] == pytest.approx(1.0, abs=1e-6)

    wide = np.zeros((16, 32, 3), dtype=np.float64)
    wide[..., 2] = cosine
    wide[..., 0] = sine
    wide[:, 1::2, 0] *= -1.0
    chain = unit_normal_mips(wide, mip_count_to(32, 16, 8, 4))
    assert [level.shape[:2] for level in chain] == [(16, 32), (8, 16), (4, 8)]
    for level in chain:
        assert np.max(np.abs(np.linalg.norm(level, axis=-1) - 1.0)) < 1e-3
    # Same filter the DDS writer uses, after our level-0 renormalize.
    reference = [renormalize(level) for level in normal_mips(renormalize(wide), len(chain))]
    for got, expect in zip(chain, reference):
        assert np.allclose(got, expect, atol=1e-6)


def test_two_pass_is_not_identity_under_rotation_and_respects_ray():
    eye = np.eye(3)
    tilt = np.array([np.sin(np.deg2rad(30.0)), 0.0, np.cos(np.deg2rad(30.0))])
    upright = two_pass_reencode_normals(tilt, eye, 0)
    turned = two_pass_reencode_normals(tilt, eye, 1)
    assert upright.object_space.dtype == np.float32
    assert np.allclose(upright.object_space, turned.object_space, atol=1e-6)
    assert np.allclose(upright.tangent, tilt, atol=1e-6)
    assert not np.allclose(upright.tangent, turned.tangent, atol=1e-3)
    expect = np.array([0.0, np.sin(np.deg2rad(30.0)), np.cos(np.deg2rad(30.0))])
    assert np.allclose(turned.tangent, expect, atol=1e-5)
    rebuilt = destination_tbn(eye, 1) @ turned.tangent
    assert np.allclose(rebuilt, turned.object_space, atol=1e-5)

    y_tilt = renormalize(np.array([0.0, 0.5, 0.8]))
    flipped = two_pass_reencode_normals(y_tilt, eye, 0, invert_normal_y=True)
    assert flipped.object_space[1] == pytest.approx(-y_tilt[1], abs=1e-5)
    assert flipped.tangent[1] == pytest.approx(-y_tilt[1], abs=1e-5)

    missed = two_pass_reencode_normals(tilt, eye, 0, ray_distance=0.003)
    assert np.allclose(missed.tangent, [0.0, 0.0, 1.0])
    assert np.allclose(missed.object_space, [0.0, 0.0, 1.0])
    edge = two_pass_reencode_normals(tilt, eye, 0, ray_distance=0.002)
    assert np.allclose(edge.tangent, tilt, atol=1e-5)
    with pytest.raises(AtlasBakeError):
        validate_cage(0.002, 0.002)


def test_alpha_cutout_and_specular_rules():
    # Float coverage is 0–1. Integer coverage is 0–255 (128 and above is opaque).
    out = threshold_cutout(np.array([0.0, 0.49, 0.5, 1.0]))
    assert list(out) == [0, 0, 255, 255]
    as_bytes = threshold_cutout(np.array([0, 127, 128, 255], dtype=np.uint8))
    assert list(as_bytes) == [0, 0, 255, 255]

    split = np.zeros((2, 2, 3), dtype=np.float64)
    split[..., 0] = 0.2
    split[..., 1] = 0.9
    split[..., 2] = 0.1
    colour = remap_specular(split, "Illum", "Cloth")
    assert np.allclose(colour, 0.2)
    assert np.allclose(remap_specular(split, "Illum", "Illum"), split)
    assert np.allclose(remap_specular(split, "Illum", None), split)

    dark = np.full((8, 8, 3), 0.06)
    assert audit_specular(dark) == []
    bright = np.full((8, 8, 3), 0.8)
    warnings = audit_specular(bright)
    assert any(item.startswith("T9") for item in warnings)
    assert any(item.startswith("T10") for item in warnings)
    assert SPEC_LUMA_P95_MAX == pytest.approx(0.35)

    rng = np.random.default_rng(1)
    decorrelated = np.zeros((32, 32, 3))
    decorrelated[..., 0] = rng.random((32, 32)) * 0.05
    decorrelated[..., 1] = rng.random((32, 32)) * 0.05
    decorrelated[..., 2] = decorrelated[..., 0]
    corr_warnings = audit_specular(decorrelated, colour_specular=True)
    assert any(item.startswith("T11") for item in corr_warnings)
    assert not any(item.startswith("T9") or item.startswith("T10") for item in corr_warnings)
    # Split-spec is allowed to disagree in R and G; luma here stays near the stock median.
    assert audit_specular(decorrelated, colour_specular=False) == []


def test_dilation_padding_and_flat_skin_fill():
    image = np.zeros((48, 48, 3), dtype=np.uint8)
    image[20, 20] = (7, 8, 9)
    coverage = np.zeros((48, 48), dtype=bool)
    coverage[20, 20] = True
    dilated, occupied = dilate_color(image, coverage, 16)
    assert tuple(dilated[20, 20]) == (7, 8, 9)
    assert occupied[20, 20 + 16]
    assert tuple(dilated[20, 20 + 16]) == (7, 8, 9)
    assert not occupied[20, 20 + 17]

    skin = np.zeros((48, 48), dtype=bool)
    skin[20, 22] = True
    tilt = np.array([0.0, np.sin(np.deg2rad(30.0)), np.cos(np.deg2rad(30.0))])
    normal = np.zeros((48, 48, 3), dtype=np.float64)
    normal[..., 2] = 1.0
    normal[20, 20] = tilt
    finished = finish_normal_map(normal, coverage, skin=skin, padding=12)
    assert np.allclose(finished[20, 20], renormalize(tilt), atol=1e-6)
    assert np.allclose(finished[20, 22], [0.0, 0.0, 1.0], atol=1e-6)
    assert tuple(normals_to_rgb(finished[20:21, 22:23])[0, 0]) == FLAT_NORMAL_RGB
    assert np.max(np.abs(np.linalg.norm(finished, axis=-1) - 1.0)) < 1e-3
    # 13 px past the content is outside a 12 px pad.
    assert np.allclose(finished[20, 20 + 13], [0.0, 0.0, 1.0], atol=1e-6)
    with pytest.raises(AtlasBakeError):
        finish_normal_map(normal, coverage, padding=11)


def test_numpy_bake_samples_uv_alpha_and_rotation(caplog):
    """Synthetic donor rasters. Not decoded game DDS."""
    donor_df = np.array([[10, 20], [30, 40]], dtype=np.uint8)
    donor_df = np.stack([donor_df, donor_df, donor_df], axis=-1)
    donor_a = np.array([[0.2, 0.5], [0.49, 1.0]], dtype=np.float64)
    island = SourceIsland(
        1, "patch", (0, 0, 1, 1), 4.0, 2, 2, shader="Illum", source_kind="costume"
    )
    manifest = pack_split_tile([island], atlas_width=64, atlas_height=32, gutter_px=16)
    tilt = np.array([np.sin(np.deg2rad(30.0)), 0.0, np.cos(np.deg2rad(30.0))])
    spec = np.full((2, 2, 3), 15, dtype=np.uint8)  # ~0.059, near the stock median
    baked = bake_atlas_numpy(
        manifest,
        {
            1: DonorRaster(
                diffuse=donor_df,
                alpha=donor_a,
                specular=spec,
                normal=np.broadcast_to(tilt, (2, 2, 3)).copy(),
                src_shader="Illum",
            )
        },
        padding_px=16,
    )
    placed = manifest.islands[0]
    x, y, w, h = island_pixel_rect(placed, manifest.width, manifest.height)
    assert (x, y, w, h) == (0, 0, 2, 2)
    row_bottom = manifest.height - 1 - y
    row_top = row_bottom - 1
    assert int(baked.diffuse[row_bottom, 0, 0]) == 30
    assert int(baked.diffuse[row_bottom, 1, 0]) == 40
    assert int(baked.diffuse[row_top, 0, 0]) == 10
    assert int(baked.diffuse[row_top, 1, 0]) == 20
    assert int(baked.alpha[row_bottom, 0]) == 0
    assert int(baked.alpha[row_bottom, 1]) == 255
    assert int(baked.alpha[row_top, 0]) == 0
    assert int(baked.alpha[row_top, 1]) == 255
    # 16 px pad copies the edge; 17 px does not.
    assert int(baked.diffuse[row_bottom, 1 + 16, 0]) == 40
    assert int(baked.diffuse[row_bottom, 1 + 17, 0]) == 0
    assert np.allclose(baked.normal[row_bottom, 0], tilt, atol=1e-5)
    assert tuple(normals_to_rgb(baked.normal[:1, -1:])[0, 0]) == FLAT_NORMAL_RGB
    assert baked.warnings == ()

    # Forced 90° island: baked tangent must follow the two-pass, not a raw copy.
    tall = SourceIsland(1, "sleeve", (0, 0, 1, 1), float(64 * 96), 64, 96, shader="Illum")
    wide = SourceIsland(2, "hem", (0, 0, 1, 1), float(40 * 20), 40, 20, shader="Illum")
    turned = pack_split_tile([tall, wide], atlas_width=256, atlas_height=128, gutter_px=16)
    hem = next(item for item in turned.islands if item.island_id == 2)
    assert hem.rot90 == 1
    blank = np.zeros((4, 4, 3), dtype=np.uint8)
    hem_normal = np.broadcast_to(tilt, (4, 4, 3)).copy()
    with caplog.at_level("WARNING"):
        baked_turn = bake_atlas_numpy(
            turned,
            {
                1: DonorRaster(diffuse=blank, normal=None),
                2: DonorRaster(
                    diffuse=blank,
                    normal=hem_normal,
                    specular=np.full((4, 4, 3), 0.9),
                    src_shader="Illum",
                    dst_shader="Cloth",
                ),
            },
            padding_px=12,
        )
    hx, hy, hw, hh = island_pixel_rect(hem, turned.width, turned.height)
    # Pixel center of the hem rect, one texel in from the corner.
    col = hx
    row = turned.height - 1 - hy
    expect = two_pass_reencode_normals(tilt, np.eye(3), hem.rot90).tangent
    assert np.allclose(baked_turn.normal[row, col], expect, atol=1e-4)
    assert not np.allclose(baked_turn.normal[row, col], tilt, atol=1e-2)
    assert hw == 20 and hh == 40
    assert any(item.startswith("T9") for item in baked_turn.warnings)
    assert any(item.startswith("T10") for item in baked_turn.warnings)
    # Remap wrote grey, so the colour-spec correlation warning stays quiet.
    assert not any(item.startswith("T11") for item in baked_turn.warnings)
    assert any("T9" in rec.message for rec in caplog.records)


def test_synthetic_dds_header_stamps():
    """Tiny synthetic BC1, not a game texture. Production defaults stay 2048×1024 / 1024×512."""
    diffuse = np.zeros((16, 32, 3), dtype=np.uint8)
    diffuse[..., 1] = 40
    alpha = np.full((16, 32), 255, dtype=np.uint8)
    alpha[0, 0] = 0
    normal = np.zeros((16, 32, 3), dtype=np.float64)
    normal[..., 2] = 1.0
    normal[0, :, 0] = np.sin(np.deg2rad(30.0))
    normal[0, :, 2] = np.cos(np.deg2rad(30.0))
    specular = np.full((8, 16, 3), 12, dtype=np.uint8)
    blobs = encode_atlas_dds(
        diffuse,
        alpha,
        specular,
        normal,
        diffuse_spec=MapSpec(32, 16, 3, b"DXT1", CRY_SRGB),
        normal_spec=MapSpec(32, 16, 3, b"DXT1", CRY_NORMALMAP),
        specular_spec=MapSpec(16, 8, 2, b"DXT1", CRY_SRGB),
    )
    ddn = blobs["ddn"]
    assert ddn[36] == 0x40
    assert struct.unpack_from("<I", ddn, 36)[0] == 0x40
    assert ddn[124:128] == b"FYRC"
    assert ddn.endswith(b"CExtCEnd")
    info = read_info(ddn)
    assert (info.width, info.height, info.mips, info.fourcc, info.cry_flags) == (32, 16, 3, b"DXT1", 0x40)
    assert len(ddn) == 128 + info.data_size + 8

    for key, flag in (("df", CRY_SRGB), ("sp", CRY_SRGB)):
        blob = blobs[key]
        assert blob[124:128] == b"FYRC"
        assert blob.endswith(b"CExtCEnd")
        assert struct.unpack_from("<I", blob, 36)[0] == flag
        assert read_info(blob).fourcc == b"DXT1"


def test_cycles_bake_target_is_not_the_sampled_image():
    text = (Path(__file__).resolve().parents[1] / "kitbash" / "atlas_bake.py").read_text(encoding="utf-8")
    emit = text.split("def _prepare_emit_targets", 1)[1].split("def _prepare_normal_pass", 1)[0]
    assert "kitbash_bake_target" in emit
    assert "nodes.active = bake" in emit
    assert "tex.image = image" not in emit
    normal = text.split("def _prepare_normal_pass", 1)[1].split("def _set_normal_bake", 1)[0]
    assert "kitbash_object_src" in normal
    assert "kitbash_ddn_src" not in normal
    assert "nodes.active = bake" in normal


def test_donor_image_choice_keeps_each_map_and_ignores_bake_outputs():
    nodes = (
        ("kitbash_src_df", "nu_f_sk_coat_df.dds"),
        ("spec_node", "nu_f_sk_coat_sp.dds"),
        ("normal_node", "nu_f_sk_coat_ddn.dds"),
        ("kitbash_object_src", "kitbash_ddn_object"),
        ("kitbash_bake_target", "kitbash_df"),
        ("leftover", "kitbash_sp"),
    )
    assert donor_image_choice(nodes, "color") == "kitbash_src_df"
    assert donor_image_choice(nodes, "alpha") == "kitbash_src_df"
    assert donor_image_choice(nodes, "specular") == "spec_node"
    assert donor_image_choice(nodes, "normal") == "normal_node"
    with pytest.raises(AtlasBakeError, match="no donor image"):
        donor_image_choice((("only", "nu_f_sk_coat_df.dds"),), "specular")
    with pytest.raises(AtlasBakeError, match="more than one"):
        donor_image_choice(
            (("a", "one_df.dds"), ("b", "two_df.dds")),
            "color",
        )
    # Blender uniquifies datablocks (kitbash_df.001) and a path-like name still
    # has to stay a bake output, not a donor that happens to end in _df.
    with pytest.raises(AtlasBakeError, match="no donor image"):
        donor_image_choice(
            (("copy", "kitbash_df.001"), ("path", r"C:\tmp\kitbash_sp.dds")),
            "color",
        )
    assert donor_image_choice(
        (("copy", "kitbash_df.001"), ("real", "nu_f_sk_coat_df.dds")),
        "color",
    ) == "real"


def _chebyshev_gap(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> int:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    gap_x = max(ax - (bx + bw), bx - (ax + aw))
    gap_y = max(ay - (by + bh), by - (ay + ah))
    return max(gap_x, gap_y)
