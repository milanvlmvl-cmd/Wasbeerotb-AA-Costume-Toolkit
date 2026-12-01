"""Tests for Studio UI overhaul: auto-config, FileHandlers, SH Studio Mesh Parts, two-mode panels."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "tests" / "blender" / "addon_studio_ui_checks.py"


@pytest.mark.skipif(shutil.which("blender") is None, reason="blender not installed")
def test_studio_ui_overhaul():
    proc = subprocess.run(
        ["blender", "-b", "--factory-startup", "--python", str(SCRIPT)],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert proc.returncode == 0, f"blender failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("AACM_RESULT ")), None)
    assert line is not None, f"missing AACM_RESULT:\n{proc.stdout}\n{proc.stderr}"
    data = json.loads(line.split(" ", 1)[1])

    assert data["panels_ok"] is True
    assert data["file_handlers_ok"] is True
    assert data["setup_configured"] is True
    assert data["modes_seen"] == ["START", "MODIFY", "SCRATCH", "CLASSIC", "MODIFY"]
    assert data["scan_res"] == ["FINISHED"]
    assert data["parts_count"] >= 2
    assert data["tris_after_hide"] < data["tris_full"]
    assert data["exported_tris"] == data["tris_after_hide"]
    assert data["tris_restored"] == data["tris_full"]
    assert data["drop_res"] == ["FINISHED"]
    assert "dropped_df.png" in data["dropped_diffuse"]
    assert data["xfer_res"] == ["FINISHED"]
    assert data["has_root_vg"] is False
    assert data["unregistered_clean"] is True
