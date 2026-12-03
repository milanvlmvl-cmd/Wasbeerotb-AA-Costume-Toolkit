"""Tests for unified Studio UI, bug fixes, standalone bundle, and all 7 improvements."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import zipfile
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
        timeout=180,
    )
    assert proc.returncode == 0, f"blender failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("AACM_RESULT ")), None)
    assert line is not None, f"missing AACM_RESULT:\n{proc.stdout}\n{proc.stderr}"
    data = json.loads(line.split(" ", 1)[1])

    assert data["panels_ok"] is True
    assert data["old_panels_removed"] is True
    assert data["file_handlers_ok"] is True
    assert data["setup_configured"] is True
    assert data["modes_seen"] == ["START", "MODIFY", "SCRATCH", "CLASSIC", "MODIFY"]
    assert data["scan_res"] == ["FINISHED"]
    assert data["parts_count"] >= 2
    assert data["tris_after_hide"] < data["tris_full"]
    assert data["exported_tris"] == data["tris_after_hide"]
    assert data["hidden_persisted"] is True
    assert data["tris_after_switch_back"] == data["tris_after_hide"]
    assert data["tris_restored"] == data["tris_full"]
    assert data["drop_res"] == ["FINISHED"]
    assert "dropped_df.png" in data["dropped_diffuse"]
    assert data["preset_shininess"] == 96.0
    assert data["preset_spec_level"] == pytest.approx(1.8, abs=1e-4)
    assert data["shader_shininess_prop"] == 96.0
    assert data["full_size"] == [2048, 1024]
    assert max(data["thumb_size"]) <= 256
    assert data["xfer_res"] == ["FINISHED"]
    assert data["has_root_vg"] is False
    assert data["multi_flagged"] is True
    assert data["joined_count"] == 1
    assert data["joined_uv_names"] == ["UVMap"]
    assert data["multi_cleared"] is True
    assert data["root_issue_checks"] == ["scene_root_weighted"]
    assert data["root_issues_after"] == []
    assert data["skin_uv_warn_flagged"] is True
    assert data["skin_uv_sel_res"] == ["FINISHED"]
    assert data["skin_uv_selected_match"] is True
    assert data["uv_overlay_red_top_right"] is True
    assert data["donor_projects_distinct"] is True
    assert data["unregistered_clean"] is True


def test_standalone_addon_zip_bundles_aacm(tmp_path):
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    try:
        import package_releases
    finally:
        sys.path.pop(0)

    out_zip = tmp_path / "aa_costume_maker.zip"
    package_releases.build_addon_zip(out_zip)
    extract_dir = tmp_path / "extracted"
    with zipfile.ZipFile(out_zip, "r") as zf:
        zf.extractall(extract_dir)

    addon_root = extract_dir / "aa_costume_maker"
    assert (addon_root / "__init__.py").is_file()
    assert (addon_root / "common.py").is_file()
    assert (addon_root / "_bundled" / "aacm" / "__init__.py").is_file()
    assert not (addon_root / "_bundled" / "aacm" / "viewer").exists()

    # Verify cli_bridge.ensure_aacm_importable() resolves _bundled/aacm with no repo src/ or venv site-packages
    probe = (
        "import importlib.util, sys; "
        "sys.path = [p for p in sys.path if 'site-packages' not in p and 'costume-maker' not in p]; "
        f"spec = importlib.util.spec_from_file_location('cli_bridge', {str(addon_root / 'cli_bridge.py')!r}); "
        "cb = importlib.util.module_from_spec(spec); "
        "sys.modules['cli_bridge'] = cb; "
        "spec.loader.exec_module(cb); "
        "cb.ensure_aacm_importable(); "
        "import aacm, aacm.mtl; "
        "print('OK', aacm.mtl.__file__)"
    )
    res = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
    assert "_bundled" in res.stdout

    if shutil.which("blender") is not None:
        bl_probe = (
            "import sys; "
            f"sys.path.insert(0, {str(extract_dir)!r}); "
            "import aa_costume_maker; "
            "aa_costume_maker.register(); "
            "aa_costume_maker.cli_bridge.ensure_aacm_importable(); "
            "import aacm.dds, aacm.mtl; "
            "aa_costume_maker.unregister(); "
            "print('BLENDER_OK', aacm.dds.__file__)"
        )
        bres = subprocess.run(
            ["blender", "-b", "--factory-startup", "--python-expr", bl_probe],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        assert bres.returncode == 0, bres.stdout + bres.stderr
        assert "BLENDER_OK" in bres.stdout and "_bundled" in bres.stdout
