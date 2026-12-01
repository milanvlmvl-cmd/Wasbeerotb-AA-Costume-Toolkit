import shutil

import numpy as np
import pytest

from aacm import build, config, lod
from aacm.chr import CostumeChr
from aacm.chunkfile import ChunkFile


def test_build_lod_chr_custom_override_and_no_bones():
    ref = config.refs_dir() / "1.2/game/objects/characters/nuian/female/costume/nu_f_sk_library001"
    lod0 = CostumeChr.read_file(ref / "nu_f_sk_library001.chr")
    em = lod.export_mesh_from_chr(lod0)
    donor_lod1 = ref / "nu_f_sk_library001_lod1.chr"

    built = lod.generate_lods(em, lod0, donor_lod1, None, custom_lod1=em)
    assert set(built.keys()) == {1}
    c1, rep1 = built[1]
    assert rep1["source"] == "custom"
    assert c1.bones is None
    assert not c1.check()
    # Round-trip through bytes
    rt = CostumeChr(ChunkFile.read(c1.cf.to_bytes()))
    assert rt.bones is None
    assert not rt.check()
    assert list(rt.subsets.subsets["mat_id"]) == sorted(lod0.subsets.subsets["mat_id"])


def test_build_lod_chr_rejects_unknown_bone():
    ref = config.refs_dir() / "1.2/game/objects/characters/nuian/female/costume/nu_f_sk_library001"
    lod0 = CostumeChr.read_file(ref / "nu_f_sk_library001.chr")
    em = lod.export_mesh_from_chr(lod0)
    em.bone_names = ["unknown_bone_xyz"] + em.bone_names[1:]
    em.weight_bones[0, 0] = 0
    em.weights[0] = [1.0, 0.0, 0.0, 0.0]
    donor_lod1 = CostumeChr.read_file(ref / "nu_f_sk_library001_lod1.chr")
    with pytest.raises(build.BuildError, match="not in LOD0"):
        build.build_lod_chr(em, donor_lod1, list(lod0.bones.names))


@pytest.mark.skipif(shutil.which("blender") is None, reason="blender not installed")
def test_decimate_lods_round_trip_and_slot_order():
    ref = config.refs_dir() / "1.2/game/objects/characters/nuian/female/costume/nu_f_sk_library001"
    lod0 = CostumeChr.read_file(ref / "nu_f_sk_library001.chr")
    em = lod.export_mesh_from_chr(lod0)
    n0 = len(em.triangles)

    built = lod.generate_lods(
        em,
        lod0,
        ref / "nu_f_sk_library001_lod1.chr",
        ref / "nu_f_sk_library001_lod2.chr",
        ratios=(0.60, 0.30),
    )
    lod0_slots = sorted(lod0.subsets.subsets["mat_id"])
    for lvl, expected_ratio in ((1, 0.60), (2, 0.30)):
        c, rep = built[lvl]
        assert c.bones is None
        assert not c.check()
        rt = CostumeChr(ChunkFile.read(c.cf.to_bytes()))
        assert not rt.check()
        assert list(rt.subsets.subsets["mat_id"]) == lod0_slots
        actual_ratio = rep["triangles"] / n0
        assert abs(actual_ratio - expected_ratio) < 0.15, f"LOD{lvl} ratio {actual_ratio:.2f} vs {expected_ratio}"
