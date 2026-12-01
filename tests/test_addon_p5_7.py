"""Headless Blender tests for P5.7 Test on 1.2 and Export Release buttons."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
pytestmark = pytest.mark.skipif(shutil.which("blender") is None, reason="blender not installed")


def test_p5_7_test_on_12_and_export_release():
    out = subprocess.run(
        ["blender", "-b", "--factory-startup", "--python", str(HERE / "blender" / "addon_p5_7_checks.py")],
        capture_output=True,
        text=True,
        timeout=240,
    )
    lines = [l for l in out.stdout.splitlines() if l.startswith("AACM_RESULT ")]
    assert lines, out.stdout[-2000:] + out.stderr[-2000:]
    r = json.loads(lines[-1][len("AACM_RESULT "):])

    assert r["pf_errors"] == 0
    assert r["test12_res"] == ["FINISHED"]
    assert r["export_res"] == ["FINISHED"]
    assert r["has_12_apply"] is True
    assert r["has_12_report"] is True
    assert r["has_aac_handoff"] is True
    assert r["item_name"] == "AACM Panel Test"
    assert r["item_desc"] == "Built entirely from the Blender AA Costume N-panel."
    assert r["item_id"] == 9_000_011
    assert r["non_temperable_forbids"] == 1
    assert r["pak_lines_12"] >= 10
