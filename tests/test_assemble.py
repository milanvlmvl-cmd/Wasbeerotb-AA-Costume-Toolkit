"""Skin culling and skinning hygiene. No bpy import."""

from __future__ import annotations

import ast
from pathlib import Path

import numpy as np
import pytest

from kitbash.assemble import (
    AssembleError,
    NudeBaseMesh,
    PartMesh,
    RopeChainCollisionError,
    apply_bone_remap,
    assemble,
    audit_rope_chains,
    build_client_bone_remap,
    build_opaque_occluder,
    contract_deletion_mask,
    cull_layered_clothing,
    cull_skin,
    detect_neck_ring,
    nearest_points,
    normalize_influences,
    nude_base_from_arrays,
    purge_root_weights,
    restore_bone_name,
)
from kitbash.recipe import SkinCullingConfig

ROOT = Path(__file__).resolve().parents[1]


def test_module_does_not_import_bpy_or_mathutils():
    source = (ROOT / "kitbash" / "assemble.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in tree.body:
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        for name in names:
            assert name != "bpy" and not name.startswith("bpy.")
            assert name != "mathutils" and not name.startswith("mathutils.")


def _z_quad(z: float, x0: float, x1: float, y0: float, y1: float, uv_bias: float = 0.0):
    positions = np.array(
        [[x0, y0, z], [x1, y0, z], [x1, y1, z], [x0, y1, z]],
        dtype=np.float64,
    )
    faces = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int64)
    loop_uv = np.array(
        [
            [[0.0 + uv_bias, 0.1], [0.2 + uv_bias, 0.1], [0.2 + uv_bias, 0.4]],
            [[0.0 + uv_bias, 0.1], [0.2 + uv_bias, 0.4], [0.0 + uv_bias, 0.3]],
        ],
        dtype=np.float64,
    )
    loop_normal = np.tile(np.array([0.0, 0.0, 1.0], dtype=np.float64), (2, 3, 1))
    vertex_normals = np.tile(np.array([0.0, 0.0, 1.0], dtype=np.float64), (4, 1))
    return positions, faces, loop_uv, loop_normal, vertex_normals


def _stack(quads):
    positions, faces, uvs, normals, vertex_normals = [], [], [], [], []
    offset = 0
    for item in quads:
        pos, fac, uv, loop_n, vert_n = item
        positions.append(pos)
        faces.append(fac + offset)
        uvs.append(uv)
        normals.append(loop_n)
        vertex_normals.append(vert_n)
        offset += len(pos)
    return (
        np.vstack(positions),
        np.vstack(faces),
        np.vstack(uvs),
        np.vstack(normals),
        np.vstack(vertex_normals),
    )


def _weights(vertex_count: int, bone: int = 0, influences: int = 1):
    ids = np.zeros((vertex_count, influences), dtype=np.int64)
    values = np.zeros((vertex_count, influences), dtype=np.float64)
    ids[:, 0] = bone
    values[:, 0] = 1.0
    return ids, values


def _nude(quads, neck_vertices, bone_names=("Bip01 Pelvis",), materials=("Humanskin",)):
    positions, faces, uvs, loop_n, vert_n = _stack(quads)
    ids, values = _weights(len(positions))
    return nude_base_from_arrays(
        positions,
        faces,
        uvs,
        loop_n,
        list(bone_names),
        ids,
        values,
        material_names=list(materials),
        vertex_normals=vert_n,
        neck_vertices=neck_vertices,
    )


def _part(part_id, quad, *, bone_names, slot, layer_order=None, enclosing=None, alpha=False, proxy=False, influences=None):
    positions, faces, uvs, loop_n, vert_n = quad if not isinstance(quad, tuple) else quad
    if isinstance(quad, tuple) and len(quad) == 5 and quad[0].ndim == 2 and quad[1].ndim == 2:
        positions, faces, uvs, loop_n, vert_n = quad
    ids, values = influences if influences is not None else _weights(len(positions))
    return PartMesh(
        positions=positions,
        faces=faces,
        loop_uv=uvs,
        loop_normal=loop_n,
        bone_names=list(bone_names),
        weight_bones=ids,
        weights=values,
        vertex_normals=vert_n,
        material_names=["cos"],
        face_alpha_test=np.ones(len(faces), dtype=bool) if alpha else np.zeros(len(faces), dtype=bool),
        part_id=part_id,
        slot=slot,
        layer_order=layer_order,
        enclosing=enclosing,
        is_physical_proxy=proxy,
    )


def test_nearest_point_sits_above_triangle():
    triangles = np.array([[[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]], dtype=np.float64)
    distance, point = nearest_points(np.array([[0.2, 0.2, 0.3]]), triangles)
    assert distance[0] == pytest.approx(0.3)
    assert point[0] == pytest.approx([0.2, 0.2, 0.0])


def test_safety_contraction_is_inverse_of_region_extend():
    faces = np.array([[0, 1, 2], [1, 3, 2], [3, 4, 2]], dtype=np.int64)
    middle = np.array([False, True, False])
    assert not contract_deletion_mask(faces, middle, rings=1).any()
    assert contract_deletion_mask(faces, middle, rings=0).tolist() == [False, True, False]
    covered = np.array([True, True, True])
    assert contract_deletion_mask(faces, covered, rings=2).tolist() == [True, True, True]


def test_neck_ring_detector_picks_highest_boundary():
    low = _z_quad(0.2, -0.1, 0.1, -0.1, 0.1)
    high = _z_quad(1.8, -0.05, 0.05, -0.05, 0.05)
    positions, faces, _uv, _n, _vn = _stack([low, high])
    mask = detect_neck_ring(positions, faces)
    assert mask.tolist() == [False, False, False, False, True, True, True, True]


def test_skin_culling_keeps_enclosed_neck_and_exact_uvs():
    neck = _z_quad(1.6, -0.05, 0.05, -0.05, 0.05, uv_bias=0.11)
    torso = _z_quad(1.0, -0.05, 0.05, -0.05, 0.05, uv_bias=0.55)
    nude = _nude([neck, torso], neck_vertices=[0, 1, 2, 3])
    clothing = _part(
        "plate",
        _stack([
            _z_quad(1.62, -0.4, 0.4, -0.4, 0.4),
            _z_quad(1.02, -0.4, 0.4, -0.4, 0.4),
        ]),
        bone_names=["Bip01 Spine"],
        slot="ar",
        enclosing=True,
    )
    occluder = build_opaque_occluder([clothing])
    culled = cull_skin(nude, occluder, SkinCullingConfig())
    assert culled.neck_ring.all()
    assert len(culled.faces) == 2
    assert culled.positions == pytest.approx(nude.positions[:4])
    assert culled.loop_uv == pytest.approx(nude.loop_uv[:2])
    assert np.array_equal(culled.loop_uv, nude.loop_uv[:2])
    assert culled.material_names == ["Humanskin"]


def test_alpha_cutout_and_cape_do_not_occlude():
    alpha_q = _z_quad(0.0, -0.05, 0.05, -0.05, 0.05, uv_bias=0.01)
    cape_q = _z_quad(1.0, -0.05, 0.05, -0.05, 0.05, uv_bias=0.02)
    solid_q = _z_quad(2.0, -0.05, 0.05, -0.05, 0.05, uv_bias=0.03)
    neck_q = _z_quad(3.0, -0.05, 0.05, -0.05, 0.05, uv_bias=0.04)
    nude = _nude([alpha_q, cape_q, solid_q, neck_q], neck_vertices=[12, 13, 14, 15])
    alpha = _part("lace", _z_quad(0.02, -0.4, 0.4, -0.4, 0.4), bone_names=["Bip01 Spine"], slot="ar", alpha=True, enclosing=True)
    cape = _part("cape", _z_quad(1.02, -0.4, 0.4, -0.4, 0.4), bone_names=["Bip01 Spine"], slot="cp", enclosing=False)
    plate = _part("plate", _z_quad(2.02, -0.4, 0.4, -0.4, 0.4), bone_names=["Bip01 Spine"], slot="ar", enclosing=True)
    occluder = build_opaque_occluder([alpha, cape, plate], exclude_alpha_test=True)
    assert len(occluder) == 2  # the opaque plate only
    culled = cull_skin(nude, occluder, SkinCullingConfig())
    remaining_z = culled.positions[:, 2]
    assert 2.0 not in np.round(remaining_z, 5).tolist()
    assert set(np.round(remaining_z, 5).tolist()) == {0.0, 1.0, 3.0}
    neck_xyz = culled.positions[culled.neck_ring]
    assert neck_xyz == pytest.approx(nude.positions[12:16])


def test_root_weight_moves_to_nearest_non_root():
    positions = np.array([[0.0, 0.0, 0.0], [2.0, 0.0, 0.0]], dtype=np.float64)
    bone_positions = {
        "Bip01": np.array([0.0, 0.0, 5.0]),
        "Bip01 L Thigh": np.array([0.05, 0.0, 0.0]),
        "Bip01 Pelvis": np.array([2.0, 0.0, 0.0]),
    }
    ids = np.array([[0], [0]], dtype=np.int64)
    values = np.array([[1.0], [1.0]], dtype=np.float64)
    new_ids, new_w, names = purge_root_weights(
        ids,
        values,
        ["Bip01"],
        positions,
        bone_positions,
        valid_bones=set(bone_positions),
    )
    assert new_w.sum(axis=1) == pytest.approx([1.0, 1.0])
    assert names[int(new_ids[0, 0])] == "Bip01 L Thigh"
    assert names[int(new_ids[1, 0])] == "Bip01 Pelvis"
    assert ROOT_WEIGHT_GONE(new_ids, new_w, names)


def ROOT_WEIGHT_GONE(ids, weights, names):
    for vertex in range(len(weights)):
        for slot in range(weights.shape[1]):
            if weights[vertex, slot] > 0 and names[int(ids[vertex, slot])] == "Bip01":
                return False
    return True


def test_four_weight_normalization_drops_fifth_and_sub_threshold():
    ids = np.array(
        [
            [0, 1, 2, 3, 4],
            [0, 1, 2, 3, 0],
        ],
        dtype=np.int64,
    )
    values = np.array(
        [
            [0.40, 0.25, 0.20, 0.10, 0.05],
            [0.70, 0.296, 0.003, 0.001, 0.0],
        ],
        dtype=np.float64,
    )
    out_ids, out_w = normalize_influences(ids, values)
    assert out_w.shape == (2, 4)
    assert out_w.sum(axis=1) == pytest.approx([1.0, 1.0])
    kept = np.array([0.40, 0.25, 0.20, 0.10]) / 0.95
    assert out_w[0] == pytest.approx(kept)
    assert out_ids[0].tolist() == [0, 1, 2, 3]
    second = np.array([0.70, 0.296]) / 0.996
    assert out_w[1, :2] == pytest.approx(second)
    assert out_w[1, 2:] == pytest.approx([0.0, 0.0])
    with pytest.raises(Exception) as raised:
        normalize_influences(np.array([[0, 1]]), np.array([[0.001, 0.002]]))
    assert "S5" in str(raised.value)
    assert "unweighted" in str(raised.value)


def _target_body():
    names = [
        "Bip01",
        "Bip01 Pelvis",
        "Bip01 Spine",
        "Bip01 Neck",
        "Bip01 Head",
        "Bip01 L Thigh",
        "Bip01 L UpperArm",
        "Bip01 L Hand",
        "Bip01 L Finger0",
        "Bip01 L Finger01",
    ]
    parents = {
        "Bip01": None,
        "Bip01 Pelvis": "Bip01",
        "Bip01 Spine": "Bip01 Pelvis",
        "Bip01 Neck": "Bip01 Spine",
        "Bip01 Head": "Bip01 Neck",
        "Bip01 L Thigh": "Bip01 Pelvis",
        "Bip01 L UpperArm": "Bip01 Spine",
        "Bip01 L Hand": "Bip01 L UpperArm",
        "Bip01 L Finger0": "Bip01 L Hand",
        "Bip01 L Finger01": "Bip01 L Finger0",
        "ropeHair16_03": "Bip01 Head",
        "Bip01 L Finger42": "Bip01 L Finger41",
        "Bip01 L Finger41": "Bip01 L Finger4",
        "Bip01 L Finger4": "Bip01 L Hand",
        "Bip01 L Finger02": "Bip01 L Finger0",
    }
    return names, parents


def test_client_12_remaps_documented_bones_and_aaclassic_keeps_them():
    names, parents = _target_body()
    donor = ["bone_cover_fl_01", "ropeTail01_01", "ropeAccArm01_02", "ropeHair16_03"]
    mapping = build_client_bone_remap(
        donor,
        target_client="1.2",
        variant="nu_f",
        target_bone_names=names,
        parents=parents,
    )
    assert mapping["bone_cover_fl_01"] == "Bip01 L Thigh"
    assert mapping["ropeTail01_01"] == "Bip01 Pelvis"
    assert mapping["ropeAccArm01_02"] == "Bip01 L UpperArm"
    assert mapping["ropeHair16_03"] == "Bip01 Head"
    ids = np.arange(4, dtype=np.int64).reshape(4, 1)
    new_ids, new_names = apply_bone_remap(ids, donor, mapping)
    assert [new_names[int(i)] for i in new_ids[:, 0]] == [
        "Bip01 L Thigh",
        "Bip01 Pelvis",
        "Bip01 L UpperArm",
        "Bip01 Head",
    ]
    classic_names = names + ["bone_cover_fl_01", "ropeTail01_01", "ropeAccArm01_02"]
    classic = build_client_bone_remap(
        donor,
        target_client="aaclassic",
        variant="nu_f",
        target_bone_names=classic_names,
        parents=parents,
    )
    assert "bone_cover_fl_01" not in classic
    assert "ropeTail01_01" not in classic
    assert "ropeAccArm01_02" not in classic
    assert classic["ropeHair16_03"] == "Bip01 Head"


def test_finger_collapse_on_nu_f_keeps_legal_finger_bones():
    names, parents = _target_body()
    donor = ["Bip01 L Finger01", "Bip01 L Finger42", "Bip01 L Finger02", "Bip01 L Finger0"]
    mapping = build_client_bone_remap(
        donor,
        target_client="aaclassic",
        variant="nu_f",
        target_bone_names=names,
        parents=parents,
    )
    assert "Bip01 L Finger01" not in mapping
    assert "Bip01 L Finger0" not in mapping
    assert mapping["Bip01 L Finger42"] == "Bip01 L Hand"
    assert mapping["Bip01 L Finger02"] == "Bip01 L Finger0"
    male_names = names + ["Bip01 L Finger4"]
    male_parents = dict(parents)
    male_parents["Bip01 L Finger4"] = "Bip01 L Hand"
    male = build_client_bone_remap(
        ["Bip01 L Finger4", "Bip01 L Finger01"],
        target_client="aaclassic",
        variant="nu_m",
        target_bone_names=male_names,
        parents=male_parents,
    )
    assert "Bip01 L Finger4" not in male
    assert "Bip01 L Finger01" not in male


def test_bone_name_spaces_restored_only_when_they_match():
    target = {"Bip01 L Thigh", "ropeTail01_01", "bone_cover_fl_01"}
    assert restore_bone_name("Bip01_L_Thigh", target) == "Bip01 L Thigh"
    assert restore_bone_name("ropeTail01_01", target) == "ropeTail01_01"
    assert restore_bone_name("bone_cover_fl_01", target) == "bone_cover_fl_01"


def test_layer_priority_insets_buried_sleeve_boundary():
    sleeve_pos = np.array(
        [
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [1.0, 1.0, 0.0],
        ],
        dtype=np.float64,
    )
    sleeve_faces = np.array([[0, 1, 2], [1, 3, 2]], dtype=np.int64)
    loop_n = np.tile(np.array([0.0, 0.0, 1.0]), (2, 3, 1))
    vert_n = np.tile(np.array([0.0, 0.0, 1.0]), (4, 1))
    uv = np.zeros((2, 3, 2), dtype=np.float64)
    ids, values = _weights(4)
    sleeve = PartMesh(
        positions=sleeve_pos,
        faces=sleeve_faces,
        loop_uv=uv,
        loop_normal=loop_n,
        bone_names=["Bip01 L Forearm"],
        weight_bones=ids,
        weights=values,
        vertex_normals=vert_n,
        material_names=["cos"],
        part_id="sleeve",
        slot="ar",
    )
    glove = _part(
        "glove",
        _z_quad(0.02, -0.2, 0.45, -0.2, 1.2),
        bone_names=["Bip01 L Hand"],
        slot="gv",
        enclosing=True,
    )
    culled = cull_layered_clothing([sleeve, glove], SkinCullingConfig(), layer_inset_mm=3.0)
    sleeve_out = culled[0]
    assert len(sleeve_out.faces) == 2
    assert sleeve_out.positions[0, 2] == pytest.approx(-0.003)
    assert sleeve_out.positions[1, 2] == pytest.approx(-0.003)
    assert sleeve_out.positions[2, 2] == pytest.approx(-0.003)
    assert sleeve_out.positions[3, 2] == pytest.approx(0.0)
    assert len(culled[1].faces) == 2


def test_rope_chain_collision_is_reported():
    def panel(part_id, x, bone):
        quad = _z_quad(0.0, x, x + 0.2, 0.0, 0.2)
        return _part(part_id, quad, bone_names=[bone], slot="ar", enclosing=True)

    overlapping = audit_rope_chains([
        panel("skirt_a", 0.0, "ropeSkirt01"),
        panel("skirt_b", 0.1, "ropeSkirt02"),
    ])
    assert len(overlapping) == 1
    assert overlapping[0].chain == "ropeSkirt"
    separate = audit_rope_chains([
        panel("skirt_a", 0.0, "ropeSkirt01"),
        panel("skirt_b", 5.0, "ropeSkirt02"),
    ])
    assert separate == ()
    with pytest.raises(RopeChainCollisionError):
        _assemble_with_parts([
            panel("skirt_a", 0.0, "ropeSkirt01"),
            panel("skirt_b", 0.1, "ropeSkirt02"),
        ])


def test_blocks_dwarf_and_warborn_on_12():
    nude = _nude([_z_quad(1.7, -0.05, 0.05, -0.05, 0.05)], neck_vertices=[0, 1, 2, 3])
    names, parents = _target_body()
    with pytest.raises(AssembleError) as raised:
        assemble(
            nude,
            [],
            target_client="1.2",
            variant="dw_f",
            target_bone_names=names,
            target_bone_parents=parents,
        )
    assert "R2" in str(raised.value)


def _assemble_with_parts(parts, **overrides):
    neck = _z_quad(1.7, -0.05, 0.05, -0.05, 0.05, uv_bias=0.21)
    torso = _z_quad(1.0, -0.05, 0.05, -0.05, 0.05, uv_bias=0.61)
    nude = _nude([neck, torso], neck_vertices=[0, 1, 2, 3])
    names, parents = _target_body()
    names = list(names) + ["ropeSkirt01", "ropeSkirt02", "Bip01 Spine"]
    kwargs = dict(
        target_client="aaclassic",
        variant="nu_f",
        target_bone_names=names,
        target_bone_parents=parents,
    )
    kwargs.update(overrides)
    return assemble(nude, parts, **kwargs)


def test_assemble_omits_proxy_keeps_neck_uvs_and_exports():
    neck = _z_quad(1.7, -0.05, 0.05, -0.05, 0.05, uv_bias=0.21)
    torso = _z_quad(1.0, -0.05, 0.05, -0.05, 0.05, uv_bias=0.61)
    nude = _nude([neck, torso], neck_vertices=[0, 1, 2, 3])
    proxy = _part(
        "ragdoll_proxy",
        _z_quad(1.72, -0.4, 0.4, -0.4, 0.4),
        bone_names=["Bip01 Pelvis"],
        slot="ar",
        enclosing=True,
        proxy=True,
    )
    glove = _part(
        "gloves",
        _z_quad(1.02, -0.4, 0.4, -0.4, 0.4),
        bone_names=["Bip01_L_Thigh"],
        slot="gv",
        enclosing=True,
    )
    names, parents = _target_body()
    assembled = assemble(
        nude,
        [proxy, glove],
        target_client="aaclassic",
        variant="nu_f",
        target_bone_names=names,
        target_bone_parents=parents,
    )
    assert assembled.omitted_proxies == ("ragdoll_proxy",)
    assert "ragdoll_proxy" not in assembled.source_names
    assert assembled.neck_ring[:4].all()
    assert assembled.positions[assembled.neck_ring] == pytest.approx(nude.positions[:4])
    neck_faces = assembled.face_source == assembled.source_names.index(nude.part_id)
    nude_uv = assembled.loop_uv[neck_faces]
    assert nude_uv == pytest.approx(nude.loop_uv[:2])
    assert np.array_equal(nude_uv, nude.loop_uv[:2])
    assert "Bip01 L Thigh" in assembled.bone_names
    assert "Bip01_L_Thigh" not in assembled.bone_names
    assert assembled.weights.sum(axis=1) == pytest.approx(np.ones(len(assembled.positions)))
    assert assembled.weight_bytes.sum(axis=1).tolist() == [255] * len(assembled.positions)
    exported = assembled.to_export_mesh()
    assert exported.check() == []
    assert exported.bone_names == assembled.bone_names
    assert len(exported.triangles) == len(assembled.faces)
