"""Headless Blender tests for P5.1 add-on shell."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
pytestmark = pytest.mark.skipif(shutil.which("blender") is None, reason="blender not installed")


def test_p5_1_addon_shell_and_two_way_sync():
    out = subprocess.run(
        ["blender", "-b", "--factory-startup", "--python", str(HERE / "blender" / "addon_p5_1_checks.py")],
        capture_output=True,
        text=True,
        timeout=120,
    )
    lines = [l for l in out.stdout.splitlines() if l.startswith("AACM_RESULT ")]
    assert lines, out.stdout[-2000:] + out.stderr[-2000:]
    r = json.loads(lines[-1][len("AACM_RESULT "):])

    assert r["panel_ok"] is True
    assert r["cli_res"] == ["FINISHED"]
    assert r["cli_status"].startswith("aacm ")
    assert r["new_res"] == ["FINISHED"]
    assert r["disk_description"] == "Custom designer tooltip"
    assert r["disk_item_id"] == 9_000_042
    assert r["disk_non_temperable"] is True
    assert r["reload_res"] == ["FINISHED"]
    assert r["reloaded"] == {"name": "External JSON Edit", "icon_id_m": 9_000_099, "nu_f_heel": 0.045}
    assert r["unregistered_clean"] is True
