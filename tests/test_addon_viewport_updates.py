"""Regression tests for live viewport updates (gender switch, fallback, shader params, heel plane)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "tests" / "blender" / "addon_viewport_updates_checks.py"


@pytest.mark.skipif(shutil.which("blender") is None, reason="blender not installed")
def test_addon_viewport_updates():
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

    # Female loaded initially
    assert data["f_mesh_name"] == "nu_f_costume"
    assert data["f_arm_name"] == "nu_f_skeleton"
    assert data["f_plane_z"] == -0.09
    assert data["f_parts_count"] >= 2

    # Switched to Male -> model, skeleton, active_variant_index, parts, and heel plane all updated
    assert data["m_variant"] == "nu_m"
    assert data["m_idx_prefix"] == "nu_m"
    assert data["m_mesh_name"] == "nu_m_costume"
    assert data["m_mesh_variant"] == "nu_m"
    assert data["m_arm_name"] == "nu_m_skeleton"
    assert data["m_verts"] != data["f_verts"]
    assert data["m_plane_z"] == -0.03
    assert data["m_parts_count"] >= 1

    # Switched back to Female
    assert data["f2_variant"] == "nu_f"
    assert data["f2_mesh_name"] == "nu_f_costume"
    assert data["f2_plane_z"] == -0.09

    # Female-only donor -> switching to Male falls back to nu_m reference body, switching back restores nu_f costume
    assert data["m_missing_arm"] == "nu_m_skeleton"
    assert data["m_missing_has_costume"] is False
    assert data["m_missing_nude_visible"] is True
    assert data["m_missing_parts"] == 0
    assert data["f3_restored_costume"] == "nu_f_costume"

    # Diffuse & shader parameters update material live
    assert data["diffuse_applied"] is True
    assert data["backface_after_ds_true"] is False
    assert data["backface_after_ds_false"] is True
    assert data["shininess_prop_on_mat"] == 128.0
