import numpy as np
import pytest

from aacm import exportdata, profiles


def test_target_profiles_variants_and_shaders():
    p12 = profiles.load_profile("1.2")
    p35 = profiles.load_profile("aac35")
    assert len(p12.variants) == 8
    assert len(p35.variants) == 12
    assert "layeredmaterial" not in p12.allowed_shaders()
    assert "layeredmaterial" in p35.allowed_shaders()
    assert "%X2_DYEING_MASK" not in p12.allowed_flags("cloth")
    assert "%X2_DYEING_MASK" in p35.allowed_flags("cloth")


def test_aac_only_bone_remap_table():
    p12 = profiles.load_profile("1.2")
    rm = p12.aac_only_remap("nu_f")
    # Documented AAC-only bones remap to their expected 1.2 ancestors
    assert rm["ropeTail01_01"] == "Bip01 Pelvis"
    assert rm["bone_cover_fl_01"] == "Bip01 L Thigh"
    assert rm["bone_cover_fr_01"] == "Bip01 R Thigh"
    assert rm["ropeAccArm01_01"] == "Bip01 L UpperArm"
    # Every target ancestor is in 1.2 base skeleton
    sk12 = p12.base_skeleton("nu_f")
    assert all(dst in sk12.name_set for dst in rm.values())


def test_remap_mesh_merges_and_renormalises():
    p12 = profiles.load_profile("1.2")
    pos = np.zeros((3, 3), np.float64)
    wb = np.array([[0, 1, 0, 0], [2, 0, 0, 0], [0, 0, 0, 0]], np.int64)
    wt = np.array([[0.4, 0.6, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0]], np.float64)
    m = exportdata.ExportMesh(
        positions=pos,
        weight_bones=wb,
        weights=wt,
        bone_names=["Bip01 Pelvis", "ropeTail01_01", "bone_cover_fl_01"],
        rv_vertex=np.arange(3, dtype=np.int64),
        rv_uv=np.zeros((3, 2)),
        rv_normal=np.tile([0.0, 0.0, 1.0], (3, 1)),
        rv_tangent=np.tile([1.0, 0.0, 0.0, 1.0], (3, 1)),
        rv_material=np.zeros(3, np.int64),
        triangles=np.array([[0, 1, 2]], np.int64),
        tri_material=np.zeros(1, np.int64),
        material_names=["cos"],
    )
    out, rep = p12.remap_mesh(m, "nu_f")
    assert not out.check()
    # Vert 0 merged Bip01 Pelvis (0.4) + ropeTail01_01 -> Bip01 Pelvis (0.6) = 1.0
    assert out.bone_names[out.weight_bones[0, 0]] == "Bip01 Pelvis"
    assert np.isclose(out.weights[0, 0], 1.0) and np.isclose(out.weights[0, 1], 0.0)
    # Vert 1 remapped bone_cover_fl_01 -> Bip01 L Thigh
    assert out.bone_names[out.weight_bones[1, 0]] == "Bip01 L Thigh"
    assert len(rep) == 2
    by_src = {e.source_bone: e for e in rep}
    assert by_src["ropeTail01_01"].target_bone == "Bip01 Pelvis" and by_src["ropeTail01_01"].vertex_count == 1
    assert by_src["bone_cover_fl_01"].target_bone == "Bip01 L Thigh" and by_src["bone_cover_fl_01"].vertex_count == 1

    # Unknown bone raises ValueError
    m_bad = exportdata.ExportMesh(
        positions=pos[:1],
        weight_bones=np.array([[0, 0, 0, 0]], np.int64),
        weights=np.array([[1.0, 0.0, 0.0, 0.0]], np.float64),
        bone_names=["totally_unknown_bone"],
        rv_vertex=np.array([0], np.int64),
        rv_uv=np.zeros((1, 2)),
        rv_normal=np.array([[0.0, 0.0, 1.0]]),
        rv_tangent=np.array([[1.0, 0.0, 0.0, 1.0]]),
        rv_material=np.zeros(1, np.int64),
        triangles=np.zeros((0, 3), np.int64),
        tri_material=np.zeros(0, np.int64),
        material_names=["cos"],
    )
    with pytest.raises(ValueError):
        p12.remap_mesh(m_bad, "nu_f")
