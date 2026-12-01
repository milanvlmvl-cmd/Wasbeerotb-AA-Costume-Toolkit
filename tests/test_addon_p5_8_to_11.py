"""Headless Blender + CLI tests for P5.8, P5.9, P5.10, and P5.11."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
REPO_ROOT = HERE.parent
pytestmark = pytest.mark.skipif(shutil.which("blender") is None, reason="blender not installed")


@pytest.fixture(scope="module")
def wf_results():
    out = subprocess.run(
        ["blender", "-b", "--factory-startup", "--python", str(HERE / "blender" / "addon_p5_8_to_11_checks.py")],
        capture_output=True,
        text=True,
        timeout=180,
    )
    lines = [l for l in out.stdout.splitlines() if l.startswith("AACM_RESULT ")]
    assert lines, out.stdout[-2000:] + out.stderr[-2000:]
    return json.loads(lines[-1][len("AACM_RESULT "):])


def test_p5_8_fast_test_status_and_server_guard(wf_results):
    assert wf_results["fast_res"] == ["FINISHED"]
    assert wf_results["fast_has_any_lod"] is False
    assert wf_results["fast_apply_count"] >= 5
    assert wf_results["pak_status_text"] in ("Stock (clean)", "Patched (journal active)")
    assert f"/item add self {wf_results['auto_assigned_id']}" in wf_results["clipboard_cmd"]
    assert "1.2 built" in wf_results["build_progress_msg"]

    # Verify run-server.sh has the single-instance guard
    rs = Path("/home/milanvl/Documents/AAEmu/run-server.sh").read_text(encoding="utf-8")
    assert "Single-instance guard" in rs and "1237|1239" in rs


def test_p5_9_collapsible_ui_and_auto_id(wf_results):
    assert wf_results["collapsed_defaults"] is True
    assert wf_results["auto_assigned_id"] >= 9_000_001


def test_p5_10_start_from_donor_wizard(wf_results):
    assert wf_results["donor_heels_ok"] is True
    assert wf_results["donor_slots_f"] == 3
    assert wf_results["donor_slots_m"] >= 2
    assert wf_results["pf_errors"] == 0


def test_p5_11_half_res_preview_and_icon_snapshot(wf_results):
    assert wf_results["prev_res"] == ["FINISHED"]
    assert wf_results["prev_size"] == [1024, 512]
    assert wf_results["icon_res"] == ["FINISHED"]
    assert wf_results["icon_size"] == [40, 40]
    assert wf_results["gp_icon"] == "textures/icon_f.png"
