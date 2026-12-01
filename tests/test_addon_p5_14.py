"""Headless Blender tests for P5.14 Same-Gender Auto-Fit Across Races (D7) + Batch Export."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
pytestmark = pytest.mark.skipif(shutil.which("blender") is None, reason="blender not installed")


def test_p5_14_autofit_same_gender_and_batch_export():
    out = subprocess.run(
        ["blender", "-b", "--factory-startup", "--python", str(HERE / "blender" / "addon_p5_14_checks.py")],
        capture_output=True,
        text=True,
        timeout=180,
    )
    lines = [l for l in out.stdout.splitlines() if l.startswith("AACM_RESULT ")]
    assert lines, out.stdout[-2000:] + out.stderr[-2000:]
    r = json.loads(lines[-1][len("AACM_RESULT "):])

    assert r["load_res"] == ["FINISHED"]
    assert r["export_res"] == ["FINISHED"]

    # Decision D7: cross-gender auto-fit blocked in both Python API and Blender operator
    assert r["d7_api_blocked"] is True, r
    assert r["d7_op_blocked"] is True, r

    # Same-gender auto-fit succeeded
    assert r["autofit_res"] == ["FINISHED"], r

    stats = r["variant_stats"]
    for v in ("nu_f", "el_f", "ha_f", "fe_f"):
        st = stats[v]
        assert st["exists"] is True, (v, st)
        assert st["check_errors"] == [], (v, st["check_errors"])
        assert st["bip01_weight_max"] == 0.0, (v, st)
        assert st["row_mesh"].endswith(f"{v}.npz"), (v, st)
        assert st["row_status"] == "ready", (v, st)

    # Distinct Z-bounds matching race heights: Elf > Nuian > Harani
    assert stats["el_f"]["z_max"] > stats["nu_f"]["z_max"] > stats["ha_f"]["z_max"], stats

    # UVs, topology, and material slots preserved identically
    for v in ("el_f", "ha_f", "fe_f"):
        assert r["uv_preserved"][v] is True, (v, r["uv_preserved"])

    # Batch export succeeded
    assert r["batch_res"] == ["FINISHED"], r

    # aacm validate passes with 0 mesh/skeleton errors
    assert r["mesh_skel_errors"] == [], r["mesh_skel_errors"]
    assert r["validate_ok"] is True, r["validate_issues"]
    assert r["validate_error_count"] == 0, r["validate_issues"]
