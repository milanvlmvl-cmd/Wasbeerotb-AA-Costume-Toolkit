"""Headless Blender tests for P5.6 pre-flight drawer, Select/Fix buttons, heel floor-plane, and rope bone picker."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
pytestmark = pytest.mark.skipif(shutil.which("blender") is None, reason="blender not installed")


def test_p5_6_preflight_heel_and_ropes():
    out = subprocess.run(
        ["blender", "-b", "--factory-startup", "--python", str(HERE / "blender" / "addon_p5_6_checks.py")],
        capture_output=True,
        text=True,
        timeout=120,
    )
    lines = [l for l in out.stdout.splitlines() if l.startswith("AACM_RESULT ")]
    assert lines, out.stdout[-2000:] + out.stderr[-2000:]
    r = json.loads(lines[-1][len("AACM_RESULT "):])

    assert "scene_root_weighted" in r["checks_before"]
    assert "id_below_minimum" in r["checks_before"]
    assert r["sel_res"] == ["FINISHED"] and r["in_edit"] is True
    assert r["selected_verts"] == [0, 1, 2]
    assert r["fix_root"] == ["FINISHED"] and r["fix_id"] == ["FINISHED"]
    assert "scene_root_weighted" not in r["checks_after"]
    assert "id_below_minimum" not in r["checks_after"]
    assert r["item_id_after"] >= 9_000_000
    assert r["plane_z_1"] == pytest.approx(-0.09, abs=1e-3)
    assert r["plane_z_2"] == pytest.approx(-0.05, abs=1e-3)
    assert r["plane_removed"] is True
    assert r["rope_res"] == ["FINISHED"] and r["rope_count"] > 0
    assert r["add_rope"] == ["FINISHED"] and r["rope_vg_active"] == r["picked_rope"]
