"""Propagation: UV replay, master refit, LOD collapse, metadata handoff."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from kitbash.ingest import IngestMesh, IngestedPart
from kitbash.ir import AtlasTransformManifest, IslandTransform, NormalizedPartIR, PartSelector
from kitbash.propagate import (
    PropagateError,
    build_lods,
    database_handoff,
    decimate_lod,
    generate_icon,
    heel_and_detail,
    mtl_name_for,
    plan_variant,
    propagate,
    refit_weights_by_bone_name,
    replay_loop_uv,
    uv_parity_delta,
)
from kitbash.recipe import load_recipe, parse_recipe


def _spec(client="1.2"):
    return parse_recipe(
        {
            "costume_code": "sk_kitbash001",
            "name": "Kitbash",
            "target_client": client,
            "genders": ["f", "m"],
            "parts": [
                {
                    "id": "boots",
                    "source_type": "armor_part",
                    "asset": "parts/bo/boots.cdf",
                    "selector": "all",
                    "slot": "bo",
                }
            ],
            "metadata": {
                "heel_source": "boots",
                "detail_source": "boots",
                "item_id": 9_000_010,
                "armor_asset_id": 9_000_011,
                "icon_id_f": 9_000_012,
                "icon_id_m": 9_000_013,
                "item_asset_id_start": 9_000_014,
                "heel_offset_height": 0.04,
                "detail_fallback": 0xE000,
            },
        }
    )


def _mesh(uv_shift=0.0, bones=("Bip01 Pelvis", "Bip01 L Thigh")):
    loop_uv = np.array(
        [[[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]]],
        dtype=np.float64,
    )
    loop_uv[..., 0] += uv_shift
    return IngestMesh(
        positions=np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64),
        faces=np.array([[0, 1, 2]], dtype=np.int64),
        face_material=np.array([0], dtype=np.int64),
        loop_uv=loop_uv,
        loop_normal=np.array([[[0.0, 0.0, 1.0], [0.0, 0.0, 1.0], [0.0, 0.0, 1.0]]], dtype=np.float64),
        bone_names=list(bones),
        weight_bones=np.array([[0, 1, 0, 0], [0, 1, 0, 0], [1, 0, 0, 0]], dtype=np.int64),
        weights=np.array([[1.0, 0.0, 0.0, 0.0], [0.5, 0.5, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0]], dtype=np.float64),
        material_names=["cos"],
    )


def _part(spec, mesh, variant="nu_f"):
    return IngestedPart(
        ir=NormalizedPartIR(
            part_id="boots",
            source_type="armor_part",
            mode="A",
            target_client=spec.target_client,
            variant=variant,
            source_chr="boots.chr",
            selector=PartSelector(kind="all"),
            bind_normalized=True,
            heel_offset_height=0.05,
            detail_mask=0xE000,
            uv_bounds=(0.0, 0.0, 1.0, 1.0),
            triangle_count=1,
        ),
        mesh=mesh,
    )


def _manifest(client="1.2"):
    return AtlasTransformManifest(
        master_variant="nu_f",
        target_client=client,
        islands=(
            IslandTransform(
                island_id=0,
                donor_part_id="boots",
                src_bounds=(0.0, 0.0, 1.0, 1.0),
                tx=0.1,
                ty=0.2,
                scale_u=0.4,
                scale_v=0.4,
                rot90=0,
                tile="left",
            ),
        ),
    )


def test_native_replay_matches_affine_and_refits_missing_race(tmp_path: Path):
    spec = _spec("1.2")
    manifest = _manifest()
    master = _part(spec, _mesh())
    parts = {variant: None for variant in spec.variants}
    parts["nu_f"] = (master, master)
    result = propagate(spec, parts, manifest, neutral_dir=tmp_path / "handoff")
    plans = {plan.variant: plan for plan in result.plans}
    assert len(plans) == 8
    assert plans["nu_f"].strategy == "native_uv_replay"
    assert plans["nu_f"].visual_inspection is False
    nu = next(item for item in result.results if item.variant == "nu_f")
    assert nu.triangle_count == 2
    assert int(result.lods["nu_f"][0].neck_ring.shape[0]) >= 1
    assert plans["fe_m"].strategy == "master_refit"
    assert plans["fe_m"].visual_inspection is True
    replayed = replay_loop_uv(master.mesh.loop_uv, "boots", manifest)
    assert replayed[0, 0, 0] == pytest.approx(0.1)
    assert replayed[0, 0, 1] == pytest.approx(0.2)
    assert result.heel_offset_height == pytest.approx(0.05)
    assert result.mesh_offset_z == pytest.approx(-0.05)
    assert result.detail_mask == 0xE000
    assert "DELETE FROM items" in result.sql
    assert "INSERT INTO items" in result.sql
    assert result.sql.index("DELETE FROM items") < result.sql.index("INSERT INTO items")
    assert result.rows["item_cap_scale_forbids"]
    assert (tmp_path / "handoff" / "rows.json").is_file()
    assert (tmp_path / "handoff" / "item_cap_scale_forbids.csv").is_file()
    for level in result.lods["nu_f"]:
        assert level.mtl_name == mtl_name_for("nu_f", spec.costume_code, level.level)


def test_divergent_uv_uses_refit_and_keeps_bone_names():
    spec = _spec("1.2")
    shifted = _part(spec, _mesh(uv_shift=0.2))
    plan = plan_variant(
        "nu_f",
        target_client="1.2",
        parts=(shifted,),
        manifest=_manifest(),
        tolerance=1e-4,
    )
    assert plan.strategy == "master_refit"
    assert plan.visual_inspection is True
    rebound = refit_weights_by_bone_name(
        _mesh(),
        ["Bip01", "Bip01 Pelvis", "Bip01 L Thigh"],
    )
    assert rebound.bone_names[int(rebound.weight_bones[0, 0])] == "Bip01 Pelvis"
    with pytest.raises(PropagateError, match="absent"):
        refit_weights_by_bone_name(_mesh(), ["Bip01 Pelvis"])


def test_aaclassic_plans_twelve_variants_and_blocks_dwarf_on_12():
    spec = _spec("aaclassic")
    assert len(spec.variants) == 12
    manifest = _manifest("aaclassic")
    plans = [
        plan_variant(variant, target_client="aaclassic", parts=None, manifest=manifest)
        for variant in spec.variants
    ]
    assert len(plans) == 12
    assert {plan.strategy for plan in plans} == {"master_refit"}
    with pytest.raises(PropagateError, match="R2"):
        plan_variant("dw_f", target_client="1.2", parts=None, manifest=_manifest())


def test_lod_keeps_neck_seam_and_material_boundary():
    quads = 10
    span = quads + 1
    positions = np.array(
        [[index, 0.0, 0.0] for index in range(span)] + [[index, 1.0, 0.0] for index in range(span)],
        dtype=np.float64,
    )
    faces = []
    uv = []
    mats = []
    for quad in range(quads):
        a, b = quad, quad + 1
        c, d = quad + span, quad + 1 + span
        faces.append([a, b, c])
        faces.append([b, d, c])
        block = np.array(
            [[[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]], [[1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]],
            dtype=np.float64,
        )
        block[..., 0] += quad
        if quad == quads - 1:
            block[..., 0] += 3.0
        uv.append(block)
        mats.extend([1 if quad == 0 else 0, 1 if quad == 0 else 0])
    faces_a = np.array(faces, dtype=np.int64)
    uv_a = np.concatenate(uv, axis=0)
    mats_a = np.array(mats, dtype=np.int64)
    neck = np.zeros(len(positions), dtype=bool)
    neck[0] = True
    neck[7] = True
    bones = np.zeros((len(positions), 4), dtype=np.int64)
    weights = np.zeros((len(positions), 4), dtype=np.float64)
    weights[:, 0] = 1.0
    original = len(faces_a)
    lod1, lod2 = build_lods(
        positions,
        faces_a,
        uv_a,
        mats_a,
        neck,
        bones,
        weights,
        ["Bip01 Pelvis"],
        variant="nu_f",
        costume_code="sk_kitbash001",
    )
    assert lod1.triangle_count <= int(round(original * 0.60))
    assert lod2.triangle_count <= int(round(original * 0.30))
    assert lod1.triangle_count < original
    assert lod2.triangle_count <= lod1.triangle_count
    assert int(lod1.neck_ring.sum()) == 2
    assert int(lod2.neck_ring.sum()) == 2
    assert set(lod1.bone_names) <= {"Bip01 Pelvis"}
    assert set(lod2.bone_names) <= {"Bip01 Pelvis"}
    assert lod1.mtl_name == lod2.mtl_name == "nu_f_sk_kitbash001"
    assert len(set(lod1.face_material.tolist())) == 2
    assert uv_parity_delta(uv_a, _manifest(), "missing") == float("inf")


def test_icon_is_48_and_missing_sqlite_is_loud(tmp_path: Path):
    rgb = np.zeros((96, 96, 3), dtype=np.uint8)
    rgb[..., 0] = 255
    blob = generate_icon(rgb)
    assert blob.startswith(b"DDS ")
    odd = np.zeros((50, 64, 3), dtype=np.uint8)
    odd[..., 1] = 200
    from kitbash.propagate import icon_rgba_from_diffuse

    icon = icon_rgba_from_diffuse(odd)
    assert icon.shape == (48, 48, 4)
    assert int(icon[..., 1].mean()) > 100
    spec = _spec()
    with pytest.raises(PropagateError, match="does not exist"):
        database_handoff(
            spec,
            heel_offset_height=0.02,
            detail_mask=0xE000,
            sqlite_path=tmp_path / "missing.sqlite3",
        )


def test_heel_uses_recipe_when_the_donor_has_no_measurement():
    spec = _spec()
    part = _part(spec, _mesh())
    heel, mesh_z, detail = heel_and_detail((part,), spec)
    assert heel == pytest.approx(0.05)
    assert mesh_z == pytest.approx(-heel)
    assert detail == 0xE000
    recipe_only = IngestedPart(
        ir=NormalizedPartIR(
            part_id="other",
            source_type="armor_part",
            mode="A",
            target_client="1.2",
            variant="nu_f",
            source_chr="x.chr",
            selector=PartSelector(kind="all"),
            bind_normalized=True,
        ),
        mesh=_mesh(),
    )
    heel, mesh_z, _detail = heel_and_detail((recipe_only,), spec)
    assert heel == pytest.approx(0.04)
    assert mesh_z == pytest.approx(-0.04)


def test_examples_parse_and_cli_refuses_a_blind_swap(tmp_path: Path):
    from kitbash.cli import main, recipe_yaml_from_records

    root = Path(__file__).resolve().parents[1] / "examples" / "kitbash"
    loaded = [load_recipe(path) for path in sorted(root.glob("*.yaml"))]
    assert [spec.mode for spec in loaded] == ["A", "B", "C"]
    text = recipe_yaml_from_records(
        costume_code="sk_from_blender",
        target_client="1.2",
        genders=("f",),
        parts=(
            {
                "id": "sleeve",
                "source_type": "costume",
                "asset": "sk_library001",
                "selector": {"kind": "by_bones", "bones": ["Bip01 L UpperArm"]},
                "slot": "ar",
            },
        ),
        metadata={
            "heel_source": None,
            "detail_source": None,
            "item_id": 9_000_100,
            "armor_asset_id": 9_000_101,
            "icon_id_f": 9_000_102,
            "icon_id_m": 9_000_103,
            "item_asset_id_start": 9_000_104,
            "heel_offset_height": 0.0,
        },
    )
    recipe_path = tmp_path / "cut.yaml"
    recipe_path.write_text(text, encoding="utf-8")
    assert load_recipe(recipe_path).mode == "B"
    assert main(["validate", "--recipe", str(recipe_path)]) == 1
    assert main(["swap-test", "--recipe", str(recipe_path)]) == 2
    assert main(["build", "--recipe", str(recipe_path), "--out", str(tmp_path / "out")]) == 2
    assert main(["profile"]) == 2


def test_build_uses_kitbash_root_env(tmp_path: Path, monkeypatch):
    from kitbash.cli import main

    root = tmp_path / "unpack"
    root.mkdir()
    monkeypatch.setenv("KITBASH_ROOT_12", str(root))
    recipe = tmp_path / "recipe.yaml"
    recipe.write_text(
        (Path(__file__).resolve().parents[1] / "examples" / "kitbash" / "mode_a_armor.yaml").read_text(
            encoding="utf-8"
        ),
        encoding="utf-8",
    )
    # The root exists, so this is an ingest failure (1), not the missing-root exit (2).
    assert main(["build", "--recipe", str(recipe), "--out", str(tmp_path / "out")]) == 1


def test_decimate_rejects_a_ratio_that_would_hide_failure():
    positions = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    faces = np.array([[0, 1, 2]])
    uv = np.zeros((1, 3, 2))
    with pytest.raises(PropagateError):
        decimate_lod(
            positions,
            faces,
            uv,
            np.array([0]),
            np.array([False, False, False]),
            np.zeros((3, 4), dtype=np.int64),
            np.array([[1, 0, 0, 0]] * 3, dtype=np.float64),
            ["Bip01 Pelvis"],
            ratio=0.0,
            level=1,
            mtl_name="nu_f_sk_kitbash001",
        )
