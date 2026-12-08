"""Ingest: LBS bind-pose identity and Mode A/B/C selectors. No bpy import."""

from __future__ import annotations

import ast
import inspect
import sys
from pathlib import Path

import numpy as np
import pytest

from aacm.chunkfile import NAME_TO_TYPE, Chunk, ChunkFile
from aacm.chunks import (
    BONE_DTYPE,
    SKIN_VERTEX_DTYPE,
    STREAM_INDICES,
    STREAM_NORMALS,
    STREAM_POSITIONS,
    STREAM_TEXCOORDS,
    SUBSET_DTYPE,
    CompiledBones,
    DataStream,
    Ext2IntMap,
    IntSkinVertices,
    Mesh,
    MeshSubsets,
)
from aacm.chr import SKIN_FRAME

from kitbash.ir import PartSelector
from kitbash.recipe import KitbashSpec, MetadataAuthority, PartEntry, SkinCullingConfig

from kitbash.ingest import (
    IngestError,
    IngestMesh,
    affine_4x4,
    animated_world,
    ingest,
    ingest_mesh,
    island_ids_of_faces,
    normalize_bind_pose,
    plane_keep_mask,
    resolve_donor,
    select_bones,
    select_islands,
    select_mask_file,
    select_plane,
    strip_humanskin,
)


def _rx90() -> np.ndarray:
    return np.array([[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]], dtype=np.float64)


def _bone(rotation: np.ndarray, translation: np.ndarray) -> np.ndarray:
    matrix = np.zeros((3, 4), dtype=np.float64)
    matrix[:, :3] = rotation
    matrix[:, 3] = translation
    return matrix


def _mesh(
    positions,
    faces,
    bone_names,
    weight_bones,
    weights,
    *,
    materials=None,
    shaders=None,
    face_material=None,
    normals=None,
    uvs=None,
) -> IngestMesh:
    pos = np.asarray(positions, dtype=np.float64)
    tris = np.asarray(faces, dtype=np.int64)
    count = len(tris)
    if face_material is None:
        face_material = np.zeros(count, dtype=np.int64)
    if uvs is None:
        uvs = np.zeros((count, 3, 2), dtype=np.float64)
    if normals is None:
        normals = np.zeros((count, 3, 3), dtype=np.float64)
        normals[..., 2] = 1.0
    return IngestMesh(
        positions=pos,
        faces=tris,
        face_material=np.asarray(face_material, dtype=np.int64),
        loop_uv=np.asarray(uvs, dtype=np.float64),
        loop_normal=np.asarray(normals, dtype=np.float64),
        bone_names=list(bone_names),
        weight_bones=np.asarray(weight_bones, dtype=np.int64),
        weights=np.asarray(weights, dtype=np.float64),
        material_names=list(materials or ["cos"]),
        material_shaders=list(shaders or ["Illum"]),
    )


def _rigid(vcount: int, bone: int) -> tuple[np.ndarray, np.ndarray]:
    ids = np.zeros((vcount, 4), dtype=np.int64)
    weights = np.zeros((vcount, 4), dtype=np.float64)
    ids[:, 0] = bone
    weights[:, 0] = 1.0
    return ids, weights


def _part(pid: str, source_type: str, selector: PartSelector, **extra) -> PartEntry:
    return PartEntry(id=pid, source_type=source_type, asset=extra.pop("asset", "donor.chr"), selector=selector, **extra)


def _spec(parts, mode="A", client="1.2", variants=("nu_f",)) -> KitbashSpec:
    return KitbashSpec(
        costume_code="sk_ingesttest",
        target_client=client,  # type: ignore[arg-type]
        genders=("f",),
        char_gender_id=2,
        parts=tuple(parts),
        skin_culling=SkinCullingConfig(),
        metadata=MetadataAuthority(
            heel_source=None,
            detail_source=None,
            item_id=9_000_001,
            armor_asset_id=9_000_001,
            icon_id_f=9_000_001,
            icon_id_m=9_000_002,
            item_asset_id_start=9_000_003,
        ),
        mode=mode,
        variants=tuple(variants),
    )


def test_module_does_not_import_bpy():
    import kitbash.ingest as ingest_mod

    assert "bpy" not in sys.modules
    assert "bmesh" not in sys.modules
    tree = ast.parse(inspect.getsource(ingest_mod))
    for node in tree.body:
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        assert not any(name == "bpy" or name.startswith("bpy.") or name == "bmesh" for name in names)
    guard_src = inspect.getsource(ingest_mod._import_bpy_bmesh)
    assert "import bpy" in guard_src and "import bmesh" in guard_src
    bisect_src = inspect.getsource(ingest_mod.bisect_plane_bmesh)
    island_src = inspect.getsource(ingest_mod.island_ids_bmesh)
    assert "_import_bpy_bmesh" in bisect_src and "bmesh.ops.bisect_plane" in bisect_src
    assert "_import_bpy_bmesh" in island_src


def test_lbs_rotated_knee_matches_base_and_animation_identity():
    """Donor calf is rotated 90° about X. Normalization returns the base-pose vertex.

    Bone order is reversed between donor and base so the match is by name (S8),
    not by index. A later animation matrix agrees within 1e-6.
    """
    pelvis_t = np.array([0.0, -0.05, 0.9])
    calf_t = np.array([0.0, -0.1, 0.4])
    pelvis = _bone(np.eye(3), pelvis_t)
    base_calf = _bone(np.eye(3), calf_t)
    donor_calf = _bone(_rx90(), calf_t)
    # Donor lists the rotated calf first; the base lists the pelvis first.
    donor_names = ["Bip01 L Calf", "Bip01 Pelvis"]
    base_names = ["Bip01 Pelvis", "Bip01 L Calf"]
    donor_m = np.stack([donor_calf, pelvis])
    base_m = np.stack([pelvis, base_calf])

    local = np.array(
        [
            [0.0, 0.0, 0.30],
            [0.02, 0.0, 0.30],
            [0.0, 0.02, 0.30],
        ]
    )
    donor_pos = local @ _rx90().T + calf_t
    base_pos = local + calf_t
    faces = np.array([[0, 1, 2]])
    ids, weights = _rigid(3, 0)  # donor index 0 is the calf
    normals = np.zeros((1, 3, 3), dtype=np.float64)
    normals[..., 1] = 1.0  # (0, 1, 0), bent with the knee

    result = normalize_bind_pose(
        donor_pos, normals, faces, ids, weights, donor_names, donor_m, base_names, base_m
    )
    assert np.linalg.norm(result.positions - base_pos, axis=1).max() < 1e-6
    # Inverse-transpose of R_base @ inv(R_donor) = Rx^T rotates the normal to -Z.
    assert np.allclose(result.normals[0], np.array([0.0, 0.0, -1.0]), atol=1e-6)

    angle = 0.3
    animation = np.eye(4)
    animation[0, 0] = np.cos(angle)
    animation[0, 2] = np.sin(angle)
    animation[2, 0] = -np.sin(angle)
    animation[2, 2] = np.cos(angle)
    for vertex in range(3):
        from_base = animated_world(base_calf, animation, result.positions[vertex])
        from_donor = animated_world(donor_calf, animation, donor_pos[vertex])
        assert np.linalg.norm(from_base - from_donor) < 1e-6

    mesh = _mesh(donor_pos, faces, donor_names, ids, weights, normals=normals)
    part = _part("knee", "costume", PartSelector(kind="all"))
    ingested = ingest_mesh(
        mesh,
        part,
        mode="B",
        target_client="1.2",
        variant="nu_f",
        donor_matrices=donor_m,
        base_names=base_names,
        base_matrices=base_m,
        source_chr="donor.chr",
    )
    assert ingested.ir.bind_normalized is True
    assert ingested.ir.mode == "B"
    assert ingested.skin_frame_applied is False
    assert np.linalg.norm(ingested.mesh.positions - base_pos, axis=1).max() < 1e-6
    # bone_to_world column 3 is the translation; the 4x4 puts it in the last column.
    promoted = affine_4x4(donor_calf)
    assert promoted.shape == (4, 4)
    assert np.allclose(promoted[:3, 3], calf_t)
    assert np.allclose(promoted[3], [0, 0, 0, 1])


def test_unmatched_bone_fails_and_names_keep_spaces():
    donor_names = ["Bip01 Pelvis", "Bip01 L Calf"]
    base_names = ["Bip01 Pelvis"]
    eye = _bone(np.eye(3), np.zeros(3))
    donor_m = np.stack([eye, eye])
    base_m = np.stack([eye])
    ids, weights = _rigid(3, 1)
    positions = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    faces = np.array([[0, 1, 2]])
    with pytest.raises(IngestError, match="Bip01 L Calf"):
        normalize_bind_pose(
            positions,
            np.zeros((1, 3, 3)),
            faces,
            ids,
            weights,
            donor_names,
            donor_m,
            base_names,
            base_m,
        )

    spaced_ids, spaced_w = _rigid(3, 0)
    mesh = _mesh(positions, faces, ["Bip01 L Calf"], spaced_ids, spaced_w)
    with pytest.raises(IngestError, match="Bip01_L_Calf"):
        select_bones(mesh, ("Bip01_L_Calf",))
    with pytest.raises(IngestError, match="Bip01  L Calf"):
        select_bones(mesh, ("Bip01  L Calf",))
    kept = select_bones(mesh, ("Bip01 L Calf",))
    assert len(kept.faces) == 1

    underscored = _mesh(positions, faces, ["Bip01_L_Calf"], spaced_ids, spaced_w)
    restored = select_bones(underscored, ("Bip01 L Calf",))
    assert len(restored.faces) == 1


def test_skin_frame_applied_once_and_uniform_y_offset():
    pelvis_t = np.array([0.0, -0.2, 0.9])
    spine_t = np.array([0.0, -0.05, 1.2])
    base_names = ["Bip01 Pelvis", "Bip01 Spine"]
    base_m = np.stack([_bone(np.eye(3), pelvis_t), _bone(np.eye(3), spine_t)])
    sign = np.array([-1.0, -1.0, 1.0])
    # Render-frame donor: 180° about Z on axes, translation, and vertices.
    donor_m = base_m.copy()
    donor_m[:, 0, :] *= -1.0
    donor_m[:, 1, :] *= -1.0
    local = np.array([[0.0, 0.0, 0.1], [0.05, 0.0, 0.1], [0.0, 0.05, 0.1]])
    base_pos = local + pelvis_t
    donor_pos = base_pos * sign
    ids, weights = _rigid(3, 0)
    faces = np.array([[0, 1, 2]])
    part = _part("body", "armor_part", PartSelector(kind="all"), slot="ar")
    flipped = ingest_mesh(
        _mesh(donor_pos, faces, base_names, ids, weights),
        part,
        mode="A",
        target_client="1.2",
        variant="nu_f",
        donor_matrices=donor_m,
        base_names=base_names,
        base_matrices=base_m,
        source_chr="flipped.chr",
    )
    assert flipped.skin_frame_applied is True
    assert np.linalg.norm(flipped.mesh.positions - base_pos, axis=1).max() < 1e-6
    # A second 180° Z would send the vertex back to the render frame.
    assert np.linalg.norm(flipped.mesh.positions - donor_pos, axis=1).max() > 0.1

    already = ingest_mesh(
        _mesh(base_pos, faces, base_names, ids, weights),
        part,
        mode="A",
        target_client="1.2",
        variant="nu_f",
        donor_matrices=base_m,
        base_names=base_names,
        base_matrices=base_m,
        source_chr="skin.chr",
    )
    assert already.skin_frame_applied is False
    assert already.y_offset_m == pytest.approx(0.0)
    assert np.linalg.norm(already.mesh.positions - base_pos, axis=1).max() < 1e-6

    y_shift = 0.03
    shifted_m = base_m.copy()
    shifted_m[:, 1, 3] += y_shift
    shifted_pos = base_pos.copy()
    shifted_pos[:, 1] += y_shift
    shifted = ingest_mesh(
        _mesh(shifted_pos, faces, base_names, ids, weights),
        part,
        mode="A",
        target_client="aaclassic",
        variant="nu_f",
        donor_matrices=shifted_m,
        base_names=base_names,
        base_matrices=base_m,
        source_chr="shifted.chr",
    )
    assert shifted.skin_frame_applied is False
    assert shifted.y_offset_m == pytest.approx(y_shift)
    assert np.linalg.norm(shifted.mesh.positions - base_pos, axis=1).max() < 1e-6
    assert shifted.ir.target_client == "aaclassic"


def test_mode_a_keeps_armor_and_mode_b_strips_and_slices():
    positions = np.array(
        [
            [0.0, 0.0, 0.2],
            [0.2, 0.0, 0.2],
            [0.0, 0.2, 0.2],
            [0.0, 0.0, 1.4],
            [0.2, 0.0, 1.4],
            [0.0, 0.2, 1.4],
            [1.5, 0.0, 0.4],
            [1.7, 0.0, 0.4],
            [1.5, 0.2, 0.4],
        ]
    )
    faces = np.array([[0, 1, 2], [3, 4, 5], [6, 7, 8]])
    ids, weights = _rigid(len(positions), 0)
    # Face 2 is Humanskin. Mode A armor keeps it; Mode B costume drops it before island ids.
    mesh = _mesh(
        positions,
        faces,
        ["Bip01 Pelvis"],
        ids,
        weights,
        materials=["cos", "skin"],
        shaders=["Illum", "Humanskin"],
        face_material=np.array([0, 0, 1]),
    )
    base = np.stack([_bone(np.eye(3), np.array([0.0, -0.05, 0.9]))])
    armor = ingest_mesh(
        mesh,
        _part("chest", "armor_part", PartSelector(kind="all"), slot="ar", layer_order=20),
        mode="A",
        target_client="1.2",
        variant="nu_f",
        donor_matrices=base,
        base_names=["Bip01 Pelvis"],
        base_matrices=base,
        source_chr="parts/ar/plate.chr",
    )
    assert armor.ir.mode == "A"
    assert armor.ir.source_type == "armor_part"
    assert armor.ir.triangle_count == 3
    assert "Humanskin" in armor.ir.material_slots or "skin" in armor.ir.material_slots

    costume = ingest_mesh(
        mesh,
        _part("skirt", "costume", PartSelector(kind="by_islands", island_ids=(1,))),
        mode="B",
        target_client="1.2",
        variant="nu_f",
        donor_matrices=base,
        base_names=["Bip01 Pelvis"],
        base_matrices=base,
        source_chr="costume/nu_f_sk_src.chr",
    )
    assert costume.ir.mode == "B"
    assert costume.ir.material_slots == ("cos",)
    assert costume.ir.triangle_count == 1
    # After the skin island is removed, island 0 is the low cloth shell and island 1 is the high one.
    assert costume.mesh.positions[:, 2].min() > 1.0

    raw_ids = island_ids_of_faces(faces)
    assert len(set(raw_ids.tolist())) == 3
    low = select_islands(mesh, island_ids=(0,))
    assert low.positions[:, 2].max() < 0.5


def test_humanskin_and_ferre_fur_strip():
    positions = np.array(
        [
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.0, 0.0, 1.0],
            [1.0, 0.0, 1.0],
            [0.0, 1.0, 1.0],
            [0.0, 0.0, 2.0],
            [1.0, 0.0, 2.0],
            [0.0, 1.0, 2.0],
        ]
    )
    faces = np.array([[0, 1, 2], [3, 4, 5], [6, 7, 8]])
    ids, weights = _rigid(9, 0)
    mesh = _mesh(
        positions,
        faces,
        ["Bip01 Pelvis"],
        ids,
        weights,
        materials=["cos", "skin", "fur"],
        shaders=["Cloth", "Humanskin", "Fur"],
        face_material=np.array([0, 1, 2]),
    )
    nu = strip_humanskin(mesh, race="nu")
    assert set(nu.material_shaders) == {"Cloth", "Fur"}
    fe = strip_humanskin(mesh, race="fe")
    assert fe.material_shaders == ["Cloth"]
    assert len(fe.faces) == 1
    trim = _mesh(
        positions[:3],
        faces[:1],
        ["Bip01 Pelvis"],
        ids[:3],
        weights[:3],
        materials=["furtrim"],
        shaders=["Cloth"],
        face_material=np.array([0]),
    )
    kept = strip_humanskin(trim, race="fe")
    assert kept.material_names == ["furtrim"]
    assert len(kept.faces) == 1


def test_by_bones_dominant_group():
    # Two shells: calf-rigid triangle and a spine triangle, plus a 0.4/0.6 blend that is not calf-dominant.
    positions = np.array(
        [
            [0.0, 0.0, 0.3],
            [0.1, 0.0, 0.3],
            [0.0, 0.1, 0.3],
            [0.0, 0.0, 1.2],
            [0.1, 0.0, 1.2],
            [0.0, 0.1, 1.2],
            [0.4, 0.0, 0.6],
            [0.5, 0.0, 0.6],
            [0.4, 0.1, 0.6],
        ]
    )
    faces = np.array([[0, 1, 2], [3, 4, 5], [6, 7, 8]])
    weight_bones = np.zeros((9, 4), dtype=np.int64)
    weights = np.zeros((9, 4), dtype=np.float64)
    weight_bones[:3, 0] = 0
    weights[:3, 0] = 1.0
    weight_bones[3:6, 0] = 1
    weights[3:6, 0] = 1.0
    weight_bones[6:, 0] = 0
    weight_bones[6:, 1] = 1
    weights[6:, 0] = 0.4
    weights[6:, 1] = 0.6
    mesh = _mesh(
        positions,
        faces,
        ["Bip01 L Calf", "Bip01 Spine"],
        weight_bones,
        weights,
    )
    kept = select_bones(mesh, ("Bip01 L Calf",))
    assert len(kept.faces) == 1
    assert kept.positions[:, 2].max() < 0.5
    # The 0.4/0.6 vertex is not calf-dominant, but the union of both groups covers every face.
    both = select_bones(mesh, ("Bip01 L Calf", "Bip01 Spine"))
    assert len(both.faces) == 3


def test_by_plane_follows_joint_not_world_z():
    positive = np.array([[0.0, 0.3, 0.5], [0.1, 0.3, 0.5], [0.0, 0.4, 0.5]])
    negative = np.array([[0.0, -0.3, 0.5], [0.1, -0.3, 0.5], [0.0, -0.4, 0.5]])
    points = np.vstack([positive, negative])
    low_joint = np.array([0.0, 0.0, 1.0])
    high_joint = np.array([0.0, 0.5, 1.0])
    normal = (0.0, 1.0, 0.0)
    low_mask = plane_keep_mask(points, low_joint, normal, 0.0)
    high_mask = plane_keep_mask(points, high_joint, normal, 0.0)
    assert low_mask.tolist() == [True, True, True, False, False, False]
    # The same world-Z values are on both shells. Moving the joint in Y drops the shell
    # that a world-Z plane through z=1 would not distinguish.
    assert high_mask.tolist() == [False, False, False, False, False, False]
    assert plane_keep_mask(np.array([[0.0, -0.01, 9.0]]), low_joint, normal, -0.02)[0]

    faces = np.array([[0, 1, 2], [3, 4, 5]])
    ids, weights = _rigid(6, 0)
    mesh = _mesh(points, faces, ["Bip01 Pelvis", "Bip01 Spine"], ids, weights)
    kept = select_plane(mesh, low_joint, normal, 0.0)
    assert len(kept.faces) == 1
    assert kept.positions[:, 1].min() > 0.0
    with pytest.raises(IngestError, match="every triangle"):
        select_plane(mesh, high_joint, normal, 0.0)

    # Crossing triangle is clipped rather than kept whole.
    crossing = _mesh(
        np.array([[0.0, -1.0, 0.0], [0.0, 1.0, 0.0], [1.0, 1.0, 0.0]]),
        np.array([[0, 1, 2]]),
        ["Bip01 Spine"],
        *_rigid(3, 0),
    )
    clipped = select_plane(crossing, np.zeros(3), normal, 0.0)
    assert len(clipped.faces) >= 1
    assert clipped.positions[:, 1].min() >= -1e-6
    assert clipped.positions[:, 1].max() > 0.5

    pelvis = _bone(np.eye(3), np.array([0.0, -0.2, 0.9]))
    # Donor spine is 5 m off in Y. The cut must use the base joint (y=0), not that donor joint
    # and not world Z (both shells share z=0.5, and the base spine sits at z=1).
    donor_spine = _bone(np.eye(3), np.array([0.0, 5.0, 1.0]))
    base_spine = _bone(np.eye(3), np.array([0.0, 0.0, 1.0]))
    ingested = ingest_mesh(
        mesh,
        _part(
            "hem",
            "costume",
            PartSelector(kind="by_plane", plane_anchor_bone="Bip01 Spine", plane_normal=(0.0, 1.0, 0.0)),
        ),
        mode="B",
        target_client="1.2",
        variant="el_f",
        donor_matrices=np.stack([pelvis, donor_spine]),
        base_names=["Bip01 Pelvis", "Bip01 Spine"],
        base_matrices=np.stack([pelvis, base_spine]),
        source_chr="costume/el_f_sk_src.chr",
    )
    assert ingested.ir.triangle_count == 1
    assert ingested.mesh.positions[:, 1].min() > 0.0
    assert ingested.skin_frame_applied is False


def test_mask_file_and_hybrid_mode_c():
    positions = np.array(
        [
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [2.0, 0.0, 0.0],
            [3.0, 0.0, 0.0],
            [2.0, 1.0, 0.0],
        ]
    )
    faces = np.array([[0, 1, 2], [3, 4, 5]])
    ids, weights = _rigid(6, 0)
    bone = _bone(np.eye(3), np.array([0.0, -0.1, 0.8]))
    armor_mesh = _mesh(
        positions,
        faces,
        ["Bip01 Pelvis"],
        ids,
        weights,
        materials=["plate", "skin"],
        shaders=["Metal", "Humanskin"],
        face_material=np.array([0, 1]),
    )
    costume_positions = np.array(
        [
            [0.0, 0.2, 1.0],
            [0.1, 0.2, 1.0],
            [0.0, 0.3, 1.0],
            [0.0, -0.2, 0.4],
            [0.1, -0.2, 0.4],
            [0.0, -0.3, 0.4],
            [0.0, 0.0, 0.2],
            [0.1, 0.0, 0.2],
            [0.0, 0.1, 0.2],
        ]
    )
    costume_faces = np.array([[0, 1, 2], [3, 4, 5], [6, 7, 8]])
    c_ids, c_w = _rigid(9, 0)
    costume_mesh = _mesh(
        costume_positions,
        costume_faces,
        ["Bip01 Spine"],
        c_ids,
        c_w,
        materials=["cos", "skin"],
        shaders=["Illum", "Humanskin"],
        face_material=np.array([0, 0, 1]),
    )
    base_spine = _bone(np.eye(3), np.array([0.0, 0.0, 1.1]))
    armor = ingest_mesh(
        armor_mesh,
        _part("gauntlet", "armor_part", PartSelector(kind="all"), slot="gv", layer_order=30),
        mode="C",
        target_client="1.2",
        variant="nu_f",
        donor_matrices=np.stack([bone]),
        base_names=["Bip01 Pelvis"],
        base_matrices=np.stack([bone]),
        source_chr="parts/gv/metal/gauntlet.chr",
    )
    costume = ingest_mesh(
        costume_mesh,
        _part(
            "bodice",
            "costume",
            PartSelector(kind="by_plane", plane_anchor_bone="Bip01 Spine", plane_normal=(0.0, 1.0, 0.0)),
        ),
        mode="C",
        target_client="1.2",
        variant="nu_f",
        donor_matrices=np.stack([base_spine]),
        base_names=["Bip01 Spine"],
        base_matrices=np.stack([base_spine]),
        source_chr="costume/nu_f_sk_bodice.chr",
    )
    assert armor.ir.mode == "C" and costume.ir.mode == "C"
    assert armor.ir.source_type == "armor_part" and costume.ir.source_type == "costume"
    assert "Humanskin" in armor.mesh.material_shaders or "skin" in armor.ir.material_slots
    assert costume.ir.material_slots == ("cos",)
    assert costume.mesh.positions[:, 1].min() > 0.0
    assert costume.ir.triangle_count == 1


def test_mask_file_vertex_list(tmp_path: Path):
    positions = np.array(
        [
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [2.0, 0.0, 0.0],
            [3.0, 0.0, 0.0],
            [2.0, 1.0, 0.0],
        ]
    )
    faces = np.array([[0, 1, 2], [3, 4, 5]])
    ids, weights = _rigid(6, 0)
    mesh = _mesh(positions, faces, ["Bip01 Pelvis"], ids, weights)
    mask = tmp_path / "keep.txt"
    mask.write_text("0\n1\n2\n", encoding="utf-8")
    kept = select_mask_file(mesh, str(mask))
    assert len(kept.faces) == 1
    assert kept.positions[:, 0].max() < 1.5
    missing = tmp_path / "absent.txt"
    with pytest.raises(IngestError, match="does not exist"):
        select_mask_file(mesh, str(missing))


def _write_mtl(path: Path, name: str, shader: str) -> None:
    path.write_text(
        "<Material><SubMaterials>"
        f'<Material Name="{name}" Shader="{shader}"/>'
        "</SubMaterials></Material>\n",
        encoding="utf-8",
    )


def _write_triangle_chr(path: Path, *, mtl_name: str, skin: np.ndarray, bone_matrices: dict[str, np.ndarray]) -> None:
    """Minimal 0x745 chr: one triangle, skin frame already applied on the skin chunk."""
    names = list(bone_matrices)
    matrices = np.stack([bone_matrices[n] for n in names])
    skin = np.asarray(skin, dtype=np.float64)
    render = skin * np.asarray(SKIN_FRAME, dtype=np.float64)
    vcount = len(skin)
    bones = np.zeros(len(names), dtype=BONE_DTYPE)
    for i, name in enumerate(names):
        raw = name.encode("latin-1")
        bones["name"][i][: len(raw)] = np.frombuffer(raw, dtype=np.uint8)
        bones["bone_to_world"][i] = matrices[i].astype(np.float32)
    bone_chunk = Chunk(
        NAME_TO_TYPE["CompiledBones"], 0x801, 2, b"", parsed=CompiledBones(b"\x00" * 32, bones)
    )
    positions = DataStream(0, STREAM_POSITIONS, 12, b"\x00" * 8, render.astype(np.float32))
    normals = np.zeros((vcount, 3), dtype=np.float32)
    normals[:, 1] = 1.0  # render +Y -> skin -Y inside from_chr
    normal_stream = DataStream(0, STREAM_NORMALS, 12, b"\x00" * 8, normals)
    uvs = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]], dtype=np.float32)
    uv_stream = DataStream(0, STREAM_TEXCOORDS, 8, b"\x00" * 8, uvs)
    indices = np.array([0, 1, 2], dtype="<u2")
    index_stream = DataStream(0, STREAM_INDICES, 2, b"\x00" * 8, indices)
    pos_chunk = Chunk(NAME_TO_TYPE["DataStream"], 0x800, 3, b"", parsed=positions)
    nrm_chunk = Chunk(NAME_TO_TYPE["DataStream"], 0x800, 4, b"", parsed=normal_stream)
    uv_chunk = Chunk(NAME_TO_TYPE["DataStream"], 0x800, 5, b"", parsed=uv_stream)
    idx_chunk = Chunk(NAME_TO_TYPE["DataStream"], 0x800, 6, b"", parsed=index_stream)
    subs = np.zeros(1, dtype=SUBSET_DTYPE)
    center = ((render.min(0) + render.max(0)) / 2).astype(np.float32)
    radius = float(np.linalg.norm(render.max(0) - render.min(0)) / 2)
    subs[0] = (0, 3, 0, vcount, 0, radius, center)
    subset_chunk = Chunk(
        NAME_TO_TYPE["MeshSubsets"],
        0x800,
        7,
        b"",
        parsed=MeshSubsets(0, b"\x00" * 8, subs, b"", None, b""),
    )
    stream_ids = [0] * 16
    stream_ids[STREAM_POSITIONS] = 3
    stream_ids[STREAM_NORMALS] = 4
    stream_ids[STREAM_TEXCOORDS] = 5
    stream_ids[STREAM_INDICES] = 6
    mesh = Mesh(
        0,
        0,
        vcount,
        3,
        1,
        7,
        0,
        stream_ids,
        [0, 0, 0, 0],
        [float(x) for x in render.min(0)],
        [float(x) for x in render.max(0)],
        b"",
    )
    mesh_chunk = Chunk(NAME_TO_TYPE["Mesh"], 0x800, 8, b"", parsed=mesh)
    verts = np.zeros(vcount, dtype=SKIN_VERTEX_DTYPE)
    verts["pos"] = skin.astype(np.float32)
    verts["bone_ids"][:, 0] = 0
    verts["weights"][:, 0] = 1.0
    skin_chunk = Chunk(
        NAME_TO_TYPE["CompiledIntSkinVertices"],
        0x801,
        9,
        b"",
        parsed=IntSkinVertices(b"\x00" * 32, verts),
    )
    ext_chunk = Chunk(
        NAME_TO_TYPE["CompiledExt2IntMap"],
        0x800,
        10,
        b"",
        parsed=Ext2IntMap(np.arange(vcount, dtype="<u2")),
    )
    encoded = mtl_name.encode("utf-8")
    mtl_body = (1).to_bytes(4, "little") + (0).to_bytes(4, "little") + encoded.ljust(128, b"\x00")
    mtl_chunk = Chunk(NAME_TO_TYPE["MtlName"], 0x800, 1, mtl_body)
    chunks = [
        mtl_chunk,
        bone_chunk,
        pos_chunk,
        nrm_chunk,
        uv_chunk,
        idx_chunk,
        subset_chunk,
        mesh_chunk,
        skin_chunk,
        ext_chunk,
    ]
    cf = ChunkFile(chunks=chunks, file_order=[c.id for c in chunks])
    path.parent.mkdir(parents=True, exist_ok=True)
    cf.write_file(path)


def _write_base(path: Path, matrices: dict[str, np.ndarray]) -> None:
    names = list(matrices)
    bones = np.zeros(len(names), dtype=BONE_DTYPE)
    for i, name in enumerate(names):
        raw = name.encode("latin-1")
        bones["name"][i][: len(raw)] = np.frombuffer(raw, dtype=np.uint8)
        bones["bone_to_world"][i] = matrices[name].astype(np.float32)
    chunk = Chunk(
        NAME_TO_TYPE["CompiledBones"], 0x801, 1, b"", parsed=CompiledBones(b"\x00" * 32, bones)
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    ChunkFile(chunks=[chunk], file_order=[1]).write_file(path)


def test_mode_a_cdf_material_beats_mtl_name_and_missing_donor_fails(tmp_path: Path):
    root = tmp_path / "client"
    bone = _bone(np.eye(3), np.array([0.0, -0.05, 0.9]))
    skin = np.array(
        [
            [-0.20, -0.40, 1.00],
            [-0.30, -0.40, 1.00],
            [-0.20, -0.50, 1.10],
        ]
    )
    part_dir = root / "game" / "objects" / "characters" / "nuian" / "female" / "parts" / "ar" / "cloth"
    _write_triangle_chr(
        part_dir / "plate.chr",
        mtl_name="internal_wrong.mtl",
        skin=skin,
        bone_matrices={"Bip01 Pelvis": bone},
    )
    _write_mtl(part_dir / "internal_wrong.mtl", "wrong", "Illum")
    _write_mtl(part_dir / "plate.mtl", "stem", "Cloth")
    _write_mtl(part_dir / "recolor.mtl", "cos", "Metal")
    (part_dir / "plate.cdf").write_text(
        '<CharacterDefinition><Model File="plate.chr" Material="recolor.mtl"/></CharacterDefinition>\n',
        encoding="utf-8",
    )
    _write_base(
        root / "game" / "objects" / "characters" / "nuian" / "female" / "nude" / "nu_f_base.chr",
        {"Bip01 Pelvis": bone},
    )
    resolved = resolve_donor("parts/ar/cloth/plate.cdf", client_root=root, variant="nu_f")
    assert resolved.mtl_from_cdf is True
    assert resolved.chr_mtl_name == "internal_wrong.mtl"
    assert resolved.mtl_path is not None and resolved.mtl_path.endswith("recolor.mtl")
    assert resolved.chr_path.endswith("plate.chr")

    spec = _spec(
        [
            _part(
                "chest",
                "armor_part",
                PartSelector(kind="all"),
                asset="parts/ar/cloth/plate.cdf",
                slot="ar",
                layer_order=20,
            )
        ]
    )
    parts = ingest(spec, client_root=root, variant="nu_f")
    assert len(parts) == 1
    got = parts[0]
    assert got.ir.mode == "A"
    assert got.ir.source_mtl is not None and got.ir.source_mtl.endswith("recolor.mtl")
    assert got.ir.material_slots == ("cos",)
    assert got.ir.bind_normalized is True
    assert got.ir.triangle_count == 1
    assert got.skin_frame_applied is False
    # from_chr returns the skin chunk, which is already 180° about Z. Ingest must not flip it.
    assert np.allclose(got.mesh.positions, skin, atol=1e-5)
    assert np.allclose(got.mesh.loop_normal[:, :, 1], -1.0, atol=1e-5)
    assert got.ir.uv_bounds == (0.0, 0.0, 1.0, 1.0)

    with pytest.raises(IngestError, match="not found"):
        resolve_donor("parts/ar/cloth/missing.cdf", client_root=root, variant="nu_f")
    bare = tmp_path / "empty"
    bare.mkdir()
    with pytest.raises(IngestError, match="fabricat"):
        ingest(spec, client_root=bare, variant="nu_f")
    no_base = tmp_path / "nobase"
    part_only = no_base / "game" / "objects" / "characters" / "nuian" / "female" / "parts" / "ar" / "cloth"
    part_only.mkdir(parents=True)
    (part_only / "plate.cdf").write_text(
        '<CharacterDefinition><Model File="plate.chr" Material="recolor.mtl"/></CharacterDefinition>\n',
        encoding="utf-8",
    )
    (part_only / "plate.chr").write_bytes((part_dir / "plate.chr").read_bytes())
    (part_only / "recolor.mtl").write_text((part_dir / "recolor.mtl").read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(IngestError, match="nu_f_base.chr"):
        ingest(spec, client_root=no_base, variant="nu_f")
