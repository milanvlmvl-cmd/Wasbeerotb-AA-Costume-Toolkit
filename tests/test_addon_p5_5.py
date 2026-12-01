"""Headless Blender tests for P5.5 ArcheAge viewport preview shader."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
pytestmark = pytest.mark.skipif(shutil.which("blender") is None, reason="blender not installed")


def test_p5_5_archeage_preview_shader():
    out = subprocess.run(
        ["blender", "-b", "--factory-startup", "--python", str(HERE / "blender" / "addon_p5_5_checks.py")],
        capture_output=True,
        text=True,
        timeout=180,
    )
    lines = [l for l in out.stdout.splitlines() if l.startswith("AACM_RESULT ")]
    assert lines, out.stdout[-2000:] + out.stderr[-2000:]
    r = json.loads(lines[-1][len("AACM_RESULT "):])

    assert r["apply_res"] == ["FINISHED"]
    assert r["preview_pngs_exist"] is True

    cos = r["mats"]["cos"]
    assert cos["is_preview"] is True
    assert cos["mode"] == "split"
    assert cos["has_split_node"] is True
    assert cos["has_blinn_roughness"] is True
    assert cos["spec_colorspace"] == "sRGB"
    assert cos["ddn_colorspace"] == "Non-Color"
    assert cos["normal_space"] == "TANGENT"

    cos2 = r["mats"]["cos2"]
    assert cos2["is_preview"] is True
    assert cos2["mode"] == "colour"
    assert cos2["has_split_node"] is False
    assert cos2["has_colour_luma"] is True
    assert cos2["spec_colorspace"] == "sRGB"

    skin_mats = [v for v in r["mats"].values() if v["locked_skin"]]
    assert len(skin_mats) >= 1
    assert all(not s["is_preview"] for s in skin_mats)
