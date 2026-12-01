"""Headless Blender tests for the browseable AAClassic Donor Browser and all 8 auto-configure features."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
pytestmark = pytest.mark.skipif(shutil.which("blender") is None, reason="blender not installed")


def test_aaclassic_donor_browser_and_autoconfig():
    out = subprocess.run(
        ["blender", "-b", "--factory-startup", "--python", str(HERE / "blender" / "addon_donors_checks.py")],
        capture_output=True,
        text=True,
        timeout=180,
    )
    lines = [l for l in out.stdout.splitlines() if l.startswith("AACM_RESULT ")]
    assert lines, out.stdout[-2000:] + out.stderr[-2000:]
    r = json.loads(lines[-1][len("AACM_RESULT "):])

    assert r["ref_res"] == ["FINISHED"]
    assert r["donor_count"] >= 200
    assert r["lib_display_name"] != ""
    assert r["has_alice"] is True
    assert r["use_res"] == ["FINISHED"]
    assert r["alice_mesh_set"] is True
    assert r["alice_mtl_set"] is True
    assert r["alice_df_set"] is True
    assert r["alice_slots"] >= 1
    assert any(h > 0.0 for h in r["alice_heels"].values())
    assert r["measured_heel"] > 0.05
    assert r["lib_heels"]["nu_f"] == pytest.approx(0.09, abs=1e-3)
    assert r["lib_heels"]["el_f"] == pytest.approx(0.08, abs=1e-3)
    assert r["lib_heels"]["ha_f"] == pytest.approx(0.05, abs=1e-3)
    assert r["lib_heels"]["fe_f"] == pytest.approx(0.045, abs=1e-3)
    assert r["lib_type_id"] == 1
    assert r["lib_skin_kind"] == 3
    assert r["analyzed_base"] > 0.0
    assert r["alpha_after_cutout"] == 0.5
    assert r["auto_icon_created"] is True
    assert r["auto_mesh_saved"] is True
    assert r["female_only_gender_id"] == 2
    assert r["slug_test"] == "sk_forest_spirit001"
    assert r["load_res"] == ["FINISHED"]
    assert r["verts"] > 500
