"""Headless Blender tests for P5.4 material slots, D6 switch, textures, and normal/specular sliders."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
pytestmark = pytest.mark.skipif(shutil.which("blender") is None, reason="blender not installed")


def test_p5_4_materials_and_sliders():
    out = subprocess.run(
        ["blender", "-b", "--factory-startup", "--python", str(HERE / "blender" / "addon_p5_4_checks.py")],
        capture_output=True,
        text=True,
        timeout=120,
    )
    lines = [l for l in out.stdout.splitlines() if l.startswith("AACM_RESULT ")]
    assert lines, out.stdout[-2000:] + out.stderr[-2000:]
    r = json.loads(lines[-1][len("AACM_RESULT "):])

    assert r["load_res"] == ["FINISHED"]
    assert len(r["loaded_slots"]) == 3
    by_name = {s["name"].lower(): s for s in r["loaded_slots"]}
    assert by_name["cos"]["shader"] == "Illum" and by_name["cos"]["split"] is True
    assert by_name["cos2"]["shader"] == "Cloth" and by_name["cos2"]["split"] is False
    assert by_name["skin"]["shader"] == "Humanskin" and by_name["skin"]["is_skin"] is True
    assert r["skin_delete_blocked"] is True
    assert r["cloth_forces_colour"] is True
    assert r["write_res"] == ["FINISHED"]
    written_by_name = {s["name"].lower(): s for s in r["written_subs"]}
    assert written_by_name["cos"]["has_split_bit"] is True and written_by_name["cos"]["has_glossz_bit"] is True
    assert written_by_name["cos2"]["has_split_bit"] is False
    assert r["cos_disk_spec"]["preset"] == "metal"
    assert r["cos_disk_spec"]["base"] == pytest.approx(0.30, abs=1e-3)
    assert r["cos_disk_spec"]["reflection"] == pytest.approx(0.6, abs=1e-3)
    assert r["cos_disk_spec"]["shininess"] == pytest.approx(0.9, abs=1e-3)
    assert r["disk_ddn_fine"] == pytest.approx(0.85, abs=1e-3)
    assert r["disk_cos_nstr"] == pytest.approx(1.4, abs=1e-3)
