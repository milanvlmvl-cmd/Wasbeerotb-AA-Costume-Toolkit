import numpy as np
import pytest

from aacm import config
from aacm.build import BuildError, build_chr, encode_tangents
from aacm.chr import SKIN_FRAME, CostumeChr
from aacm.chunkfile import ChunkFile
from aacm.chunks import STREAM_NORMALS, STREAM_TANGENTS, STREAM_TEXCOORDS
from aacm.exportdata import ExportMesh, clean_weights, split_corners

VARIANT = "game/objects/characters/nuian/male"
DONOR = f"{VARIANT}/costume/nu_m_sk_library001/nu_m_sk_library001.chr"


def ref(path):
    p = config.refs_dir() / "1.2" / path
    if not p.exists():
        pytest.skip("refs/1.2 not built")
    return p


def export_from_chr(c: CostumeChr) -> ExportMesh:
    """What a perfect Blender export of `c` would contain (no Blender needed)."""
    sv, e = c.skin_vertices.verts, c.ext2int.map.astype(np.int64)
    t = c.stream(STREAM_TANGENTS).data
    tan = t["tangent"][:, :3] / 32767.0 * SKIN_FRAME
    sign = -np.sign(t["tangent"][:, 3]).astype(np.float64)
    rv_mat = np.zeros(len(e), np.int64)
    tri_mat = np.zeros(len(c.indices) // 3, np.int64)
    for s in c.subsets.subsets:
        rv_mat[s["first_vert"]: s["first_vert"] + s["num_verts"]] = s["mat_id"]
        tri_mat[s["first_index"] // 3: (s["first_index"] + s["num_indices"]) // 3] = s["mat_id"]
    order = np.argsort(tri_mat, kind="stable")
    return ExportMesh(
        positions=sv["pos"].astype(np.float64), weight_bones=sv["bone_ids"].astype(np.int64),
        weights=sv["weights"].astype(np.float64), bone_names=c.bones.names, rv_vertex=e,
        rv_uv=c.stream(STREAM_TEXCOORDS).data.astype(np.float64),
        rv_normal=c.stream(STREAM_NORMALS).data.astype(np.float64) * SKIN_FRAME,
        rv_tangent=np.concatenate([tan, sign[:, None]], 1), rv_material=rv_mat,
        triangles=c.indices.astype(np.int64).reshape(-1, 3)[order], tri_material=tri_mat[order],
        material_names=["cos", "skin"],
    )


def test_split_corners_groups_by_material_then_first_use():
    v = np.array([0, 1, 2, 0, 1, 3])
    uv = np.zeros((6, 2)); n = np.zeros((6, 3)); t = np.zeros((6, 4))
    mat = np.array([1, 1, 1, 0, 0, 0])
    rv, first = split_corners(v, uv, n, t, mat)
    assert rv.tolist() == [3, 4, 5, 0, 1, 2]  # material 0 first
    assert first.tolist() == [3, 4, 5, 0, 1, 2]


def test_clean_weights_prunes_and_raises():
    ids, w, dropped = clean_weights(np.array([[1, 2, 3, 4, 5]]), np.array([[0.5, 0.2, 0.1, 0.1, 0.1]]))
    assert ids[0].tolist() == [1, 2, 3, 4] and np.isclose(w.sum(), 1) and np.isclose(dropped[0], 0.1)
    with pytest.raises(ValueError, match="no bone weight"):
        clean_weights(np.array([[1, 0, 0, 0]]), np.array([[0.001, 0, 0, 0]]))


def test_tangent_encoding_round_trips_game_data():
    c = CostumeChr.read_file(ref(DONOR))
    m = export_from_chr(c)
    enc = encode_tangents(m.rv_normal, m.rv_tangent)
    orig = c.stream(STREAM_TANGENTS).data
    assert np.array_equal(enc["tangent"][:, 3], orig["tangent"][:, 3])
    assert np.abs(enc["tangent"].astype(int) - orig["tangent"].astype(int)).max() <= 1
    # The bitangent is rebuilt from n x t; the game's is mostly but not always exactly that.
    b_dot = (enc["bitangent"][:, :3].astype(float) * orig["bitangent"][:, :3]).sum(1) / 32767 ** 2
    assert np.median(b_dot) > 0.99


def test_rebuild_donor_from_its_own_data():
    c = CostumeChr.read_file(ref(DONOR))
    m = export_from_chr(c)
    built, report = build_chr(m, CostumeChr.read_file(ref(DONOR)))
    back = CostumeChr(ChunkFile.read(built.to_bytes()))
    assert back.check() == []
    assert np.array_equal(back.skin_vertices.verts["pos"], c.skin_vertices.verts["pos"])
    assert np.allclose(back.positions, c.positions, atol=2e-5)  # the game stores both copies with float rounding
    assert np.array_equal(back.stream(STREAM_TEXCOORDS).data, c.stream(STREAM_TEXCOORDS).data)
    assert np.allclose(back.stream(STREAM_NORMALS).data, c.stream(STREAM_NORMALS).data, atol=1e-6)
    assert report["bones_added"] == []


def test_build_adds_missing_bones_from_base():
    c = CostumeChr.read_file(ref(DONOR))
    m = export_from_chr(c)
    m.bone_names = list(m.bone_names) + ["ropeCloak02_02"]
    m.weight_bones[0] = [len(m.bone_names) - 1, 0, 0, 0]
    m.weights[0] = [1, 0, 0, 0]
    with pytest.raises(BuildError, match="no base skeleton"):
        build_chr(m, CostumeChr.read_file(ref(DONOR)))
    base = CostumeChr(ChunkFile.read_file(ref(f"{VARIANT}/nude/nu_m_base.chr"))).bones
    built, report = build_chr(m, CostumeChr.read_file(ref(DONOR)), base)
    assert report["bones_added"] == ["ropeCloak02_01", "ropeCloak02_02"]
    names = built.bones.names
    assert names[built.skin_vertices.verts["bone_ids"][0, 0]] == "ropeCloak02_02"
    assert built.check() == []


def test_build_rejects_too_many_vertices():
    c = CostumeChr.read_file(ref(DONOR))
    m = export_from_chr(c)
    m.rv_vertex = np.zeros(70000, np.int64)
    with pytest.raises(BuildError, match="65,535"):
        build_chr(m, CostumeChr.read_file(ref(DONOR)))
