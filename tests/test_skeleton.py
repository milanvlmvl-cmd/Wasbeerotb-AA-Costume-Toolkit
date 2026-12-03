import zlib

import numpy as np
import pytest

from aacm import config
from aacm.chr import CostumeChr
from aacm.chunkfile import ChunkFile
from aacm.chunks import STREAM_BONEMAPPING
from aacm.skeleton import (SkeletonError, add_bones, apply_bone_remap, bone_order, build_records,
                           quantize_weights, set_influences, sync_bone_mapping)

VARIANT = "game/objects/characters/nuian/male"
DONOR = f"{VARIANT}/costume/nu_m_sk_library001/nu_m_sk_library001"


def ref(path: str):
    p = config.refs_dir() / "1.2" / path
    if not p.exists():
        pytest.skip("refs/1.2 not built")
    return p


@pytest.fixture
def donor():
    return CostumeChr.read_file(ref(DONOR + ".chr"))


@pytest.fixture
def base():
    return CostumeChr(ChunkFile.read_file(ref(VARIANT + "/nude/nu_m_base.chr"))).bones


def test_bone_order_rule():
    #        0
    #      1   2
    #     3 4   5
    parents = [None, 0, 0, 1, 1, 2]
    assert bone_order(parents) == [0, 1, 2, 3, 4, 5]
    # Children blocks are written when their parent is visited, depth first.
    parents = [None, 0, 0, 2, 1]  # 1 and 2 under root; 4 under 1; 3 under 2
    assert bone_order(parents) == [0, 1, 2, 4, 3]
    with pytest.raises(SkeletonError):
        bone_order([None, None])


def test_rebuilding_game_bone_lists_is_identical(donor, base):
    for bones in (donor.bones, base):
        records, order = build_records(bones.bones, bones.parents)
        assert order == list(range(len(order)))
        assert records.tobytes() == bones.bones.tobytes()


def test_quantize_weights_sums_to_255():
    w = np.array([[0.6052, 0.1863, 0.1589, 0.0496], [1, 0, 0, 0], [1 / 3, 1 / 3, 1 / 3, 0]])
    q = quantize_weights(w / w.sum(1, keepdims=True))
    assert (q.astype(int).sum(1) == 255).all()
    assert q[1].tolist() == [255, 0, 0, 0]


def test_sync_on_untouched_donor_keeps_mapping(donor):
    old = donor.stream(STREAM_BONEMAPPING).data.copy()
    sync_bone_mapping(donor)
    new = donor.stream(STREAM_BONEMAPPING).data
    weighted = old["weights"] > 0
    assert np.array_equal(old["ids"][weighted], new["ids"][weighted])
    assert np.abs(old["weights"].astype(int) - new["weights"].astype(int)).max() <= 1
    assert donor.check() == []


def test_add_bones_brings_ancestors_with_base_pose(donor, base):
    before = np.array(donor.bones.names)[donor.skin_vertices.verts["bone_ids"]]
    added, remap = add_bones(donor, base, ["ropeRobe03_03"])
    assert added == ["ropeRobe03_01", "ropeRobe03_02", "ropeRobe03_03"]
    names = donor.bones.names
    assert len(names) == 75 and len(remap) == 72
    assert bone_order(donor.bones.parents) == list(range(75))
    assert names[donor.bones.parents[names.index("ropeRobe03_01")]] == "Bip01 Pelvis"
    for n in added:
        i, j = names.index(n), base.names.index(n)
        assert np.array_equal(donor.bones.bones["bone_to_world"][i], base.bones["bone_to_world"][j])
        assert donor.bones.bones["controller_id"][i] == zlib.crc32(n.encode())
    after = np.array(names)[donor.skin_vertices.verts["bone_ids"]]
    weighted = donor.skin_vertices.verts["weights"] > 0
    assert np.array_equal(before[weighted], after[weighted])  # same named bones everywhere
    assert donor.check() == []
    assert add_bones(donor, base, ["ropeRobe03_02"])[0] == []  # already there


def test_add_bones_rejects_unknown_and_lod_files(donor, base):
    with pytest.raises(SkeletonError, match="not in the base"):
        add_bones(donor, base, ["ropeMadeUp01"])
    lod1 = CostumeChr.read_file(ref(DONOR + "_lod1.chr"))
    with pytest.raises(SkeletonError, match="no bone list"):
        add_bones(lod1, base, ["ropeRobe03_01"])


def test_lod_remap_follows_lod0(donor, base):
    lod1 = CostumeChr.read_file(ref(DONOR + "_lod1.chr"))
    old_names = np.array(donor.bones.names)
    before = old_names[lod1.skin_vertices.verts["bone_ids"]]
    _, remap = add_bones(donor, base, ["ropeRobe03_03"])
    apply_bone_remap(lod1, remap)
    after = np.array(donor.bones.names)[lod1.skin_vertices.verts["bone_ids"]]
    weighted = lod1.skin_vertices.verts["weights"] > 0
    assert np.array_equal(before[weighted], after[weighted])
    assert lod1.check() == []


def test_set_influences_normalises_and_updates_mapping(donor, base):
    add_bones(donor, base, ["ropeRobe03_01"])
    rope = donor.bones.names.index("ropeRobe03_01")
    pelvis = donor.bones.names.index("Bip01 Pelvis")
    idx = np.array([0, 1])
    set_influences(donor, idx, np.array([[pelvis, rope, 0, 0]] * 2), np.array([[1.0, 3.0, 0, 0]] * 2))
    v = donor.skin_vertices.verts
    assert v["bone_ids"][0].tolist()[:2] == [rope, pelvis]  # sorted by weight
    assert np.allclose(v["weights"][0], [0.75, 0.25, 0, 0])
    assert donor.check() == []
    with pytest.raises(SkeletonError, match="no weight"):
        set_influences(donor, np.array([2]), np.zeros((1, 4)), np.zeros((1, 4)))


def test_add_bones_rebuilds_compiled_physical_bones():
    import struct

    el_variant = "game/objects/characters/elf/female"
    el_chr = CostumeChr.read_file(ref(f"{el_variant}/costume/el_f_sk_library001/el_f_sk_library001.chr"))
    el_base = CostumeChr(ChunkFile.read_file(ref(f"{el_variant}/nude/el_f_base.chr"))).bones
    assert el_chr.cf.by_type("CompiledPhysicalBones")
    assert el_chr.cf.by_type("CompiledPhysicalProxies")

    pb_before = el_chr.cf.by_type("CompiledPhysicalBones")[0].body
    n_before = len(el_chr.bones.names)
    assert len(pb_before) == 32 + n_before * 152

    # Record existing phys_geom chunk IDs by controller_id
    old_phys_by_cid = {}
    for i in range(n_before):
        off = 32 + i * 152
        _, _, _, cid = struct.unpack_from("<iiiI", pb_before, off)
        old_phys_by_cid[cid] = pb_before[off + 16 : off + 152]

    # Pick a bone present in base but missing from donor
    missing = next(n for n in el_base.names if n not in el_chr.bones.names)
    added, remap = add_bones(el_chr, el_base, [missing])
    assert missing in added
    assert el_chr.check() == []

    pb_after = el_chr.cf.by_type("CompiledPhysicalBones")[0].body
    n_after = len(el_chr.bones.names)
    assert n_after == n_before + len(added)
    assert len(pb_after) == 32 + n_after * 152

    # Verify DFS BoneID/ParentID/ControllerID integrity and preserved physics data
    cb_cids = [int(c) for c in el_chr.bones.bones["controller_id"]]
    cb_parents = el_chr.bones.parents
    cid_to_parent_cid = {
        cb_cids[i]: (cb_cids[cb_parents[i]] if cb_parents[i] is not None else None)
        for i in range(n_after)
    }
    pb_cids = []
    pb_pids = []
    for i in range(n_after):
        off = 32 + i * 152
        bid, pid, _, cid = struct.unpack_from("<iiiI", pb_after, off)
        assert bid == i
        pb_cids.append(cid)
        pb_pids.append(pid)
        tail = pb_after[off + 16 : off + 152]
        if cid in old_phys_by_cid:
            assert tail == old_phys_by_cid[cid]
        else:
            pg, flags = struct.unpack_from("<ii", tail, 32)
            assert (pg, flags) == (-1, -1)
    assert set(pb_cids) == set(cb_cids)
    for i in range(n_after):
        expected_pcid = cid_to_parent_cid[pb_cids[i]]
        actual_pcid = pb_cids[pb_pids[i]] if pb_pids[i] >= 0 else None
        assert actual_pcid == expected_pcid
