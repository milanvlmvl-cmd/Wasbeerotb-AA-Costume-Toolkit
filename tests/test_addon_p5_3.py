"""Headless Blender tests for P5.3 variant matrix, Load Variant, and Transfer from Master (D7)."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
pytestmark = pytest.mark.skipif(shutil.which("blender") is None, reason="blender not installed")


def test_p5_3_variant_matrix_and_transfer():
    out = subprocess.run(
        ["blender", "-b", "--factory-startup", "--python", str(HERE / "blender" / "addon_p5_3_checks.py")],
        capture_output=True,
        text=True,
        timeout=180,
    )
    lines = [l for l in out.stdout.splitlines() if l.startswith("AACM_RESULT ")]
    assert lines, out.stdout[-2000:] + out.stderr[-2000:]
    r = json.loads(lines[-1][len("AACM_RESULT "):])

    assert r["variant_count"] == 12
    assert r["initial_status"] == "empty"
    assert r["load_nu_f"] == ["FINISHED"]
    assert r["save_nu_f"] == ["FINISHED"]
    assert r["nu_f_status_after"] == "ready"
    assert r["nu_f_npz_exists"] is True
    assert r["cross_gender"] == ["CANCELLED"]
    assert r["same_gender"] == ["FINISHED"]
    assert r["el_vgroup_count"] > 10
    assert r["has_root_in_el"] is False
    assert r["el_has_uv"] is True
    assert r["save_el_f"] == ["FINISHED"]
    assert r["reload_el_f"] == ["FINISHED"]
    assert r["el_status_after"] == "ready"
