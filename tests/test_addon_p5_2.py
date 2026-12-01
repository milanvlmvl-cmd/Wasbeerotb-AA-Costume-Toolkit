"""Headless Blender tests for P5.2 scene scaffolding and locks."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
pytestmark = pytest.mark.skipif(shutil.which("blender") is None, reason="blender not installed")


def test_p5_2_scene_scaffolding_and_locks():
    out = subprocess.run(
        ["blender", "-b", "--factory-startup", "--python", str(HERE / "blender" / "addon_p5_2_checks.py")],
        capture_output=True,
        text=True,
        timeout=120,
    )
    lines = [l for l in out.stdout.splitlines() if l.startswith("AACM_RESULT ")]
    assert lines, out.stdout[-2000:] + out.stderr[-2000:]
    r = json.loads(lines[-1][len("AACM_RESULT "):])

    assert r["scaffold_res"] == ["FINISHED"]
    assert r["arm_locked"] is True
    assert r["root_deform_off"] is True
    assert r["nude_locked"] is True
    assert r["bone_count"] > 100
    assert r["enforce_res"] == ["FINISHED"]
    assert r["root_vg_removed"] is True
    assert r["arm_relocked"] is True
    assert r["locked_skin_mat_count"] >= 1
    assert r["locked_skin_slot_count"] >= 1
