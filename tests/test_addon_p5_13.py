"""Headless Blender tests for P5.13 Material-ID Paint Helper & High-Poly Normal Bake."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
pytestmark = pytest.mark.skipif(shutil.which("blender") is None, reason="blender not installed")


def test_p5_13_paint_and_normal_bake():
    out = subprocess.run(
        ["blender", "-b", "--factory-startup", "--python", str(HERE / "blender" / "addon_p5_13_checks.py")],
        capture_output=True,
        text=True,
        timeout=120,
    )
    lines = [l for l in out.stdout.splitlines() if l.startswith("AACM_RESULT ")]
    assert lines, out.stdout[-2000:] + out.stderr[-2000:]
    r = json.loads(lines[-1][len("AACM_RESULT "):])

    # 1. Material-ID map & palette
    assert r["palette_keys"] == ["cloth", "leather", "metal", "gold_trim", "skin_flat"]
    assert r["id_res"] == ["FINISHED"]
    assert r["id_status"] == "Created material ID map (256x128)"
    assert r["id_exists"] is True
    assert r["id_size"] == [256, 128]
    assert r["pal_count"] == 5

    # 2. High-poly normal bake -> textures/baked_f_ddn.png
    assert r["bake_res"] == ["FINISHED"], r
    assert r["bake_exists"] is True
    assert r["bake_bytes"] > 100
    assert r["bake_size"] == [128, 64]
    # Tangent-space normal map must have blue channel > 0.5 average
    assert r["bake_mean_rgb"][2] > 0.5, r["bake_mean_rgb"]

    # 3. costume.json updated with relative bake path
    assert r["cj_bake_path"] == "textures/baked_f_ddn.png"
    assert r["cj_bake_enabled"] is True

    # 4. Cleanup: temporary bake nodes removed and render engine / samples / selection restored
    assert r["nodes_after"] == r["nodes_before"]
    assert r["temp_nodes_remaining"] == []
    assert r["engine_after"] == r["engine_before"]
    assert r["samples_after"] == r["samples_before"]
    assert r["active_after"] == "nu_f_costume"
