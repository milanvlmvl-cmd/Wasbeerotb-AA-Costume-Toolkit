"""Headless Blender tests for P5.12 Pose Test Library."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
pytestmark = pytest.mark.skipif(shutil.which("blender") is None, reason="blender not installed")


def test_p5_12_pose_test_library():
    out = subprocess.run(
        ["blender", "-b", "--factory-startup", "--python", str(HERE / "blender" / "addon_p5_12_checks.py")],
        capture_output=True,
        text=True,
        timeout=120,
    )
    lines = [l for l in out.stdout.splitlines() if l.startswith("AACM_RESULT ")]
    assert lines, out.stdout[-2000:] + out.stderr[-2000:]
    r = json.loads(lines[-1][len("AACM_RESULT "):])

    assert r["scaffold_res"] == ["FINISHED"]
    assert r["presets_tuple"] == ["BIND", "RUN", "SIT", "ARMS_UP", "ROPE_SWING"]
    assert r["arm_locked_before"] is True
    assert r["arm_locked_after"] is True

    for preset in ("RUN", "SIT", "ARMS_UP", "ROPE_SWING"):
        p = r["presets"][preset]
        assert p["op_res"] == ["FINISHED"], (preset, p)
        assert p["status"] == f"Pose: {preset}", (preset, p)
        assert p["arm_still_locked"] is True, (preset, p)
        assert p["max_bone_rot_deg"] > 10.0, (preset, p)

    # (a) Evaluated mesh vertices actually move under RUN
    assert r["run_eval_max_delta"] > 0.05, r

    # (b) export_object STILL exports exact bind-pose positions while posed in RUN
    assert r["run_export_max_diff"] < 1e-5, r

    # ROPE_SWING deflects rope* bones by ~25 deg
    rope = r["presets"]["ROPE_SWING"]
    assert rope["rope_bone_count"] > 0, rope
    assert rope["rope_bones_at_25deg"] == rope["rope_bone_count"], rope

    # (c) BIND restores zero rotation on all pose bones and returns mesh to bind pose
    assert r["bind_res"] == ["FINISHED"]
    assert r["bind_status"] == "Pose: BIND"
    assert r["bind_max_rot"] < 1e-6, r
    assert r["bind_eval_restore_diff"] < 1e-5, r
