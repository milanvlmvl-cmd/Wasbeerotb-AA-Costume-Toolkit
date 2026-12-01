import json
import subprocess
import sys

import pytest

from aacm import __version__, db12, project as proj
from aacm.cli import main


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"aacm {__version__}"


def test_no_command_prints_help(capsys):
    assert main([]) == 0
    assert "usage: aacm" in capsys.readouterr().out


def test_module_entry_point():
    out = subprocess.run(
        [sys.executable, "-m", "aacm", "--version"], capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == f"aacm {__version__}"


def test_project_init_and_validate_json(tmp_path, capsys):
    pdir = tmp_path / "my_costume"
    rc = main([
        "project", "init", str(pdir),
        "--code", "sk_test_init001",
        "--name", "Test Init Costume",
        "--description", "Custom tooltip line",
        "--targets", "1.2",
        "--json",
    ])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    cj = pdir / "costume.json"
    assert cj.is_file()
    assert out["code"] == "sk_test_init001"

    cp = proj.CostumeProject.load(cj)
    assert cp.name == "Test Init Costume"
    assert cp.description == "Custom tooltip line"
    assert cp.non_temperable is True
    assert len(cp.variants) == 8

    # Validate should return 1 (missing meshes/diffuse) and emit valid JSON report
    rc_v = main(["validate", str(cj), "--json"])
    assert rc_v == 1
    rep = json.loads(capsys.readouterr().out)
    assert rep["ok"] is False
    assert rep["counts"]["errors"] > 0


def test_non_temperable_controls_db_rows():
    p_no = proj.CostumeProject(code="sk_nt01", name="No Temp", non_temperable=True)
    r_no = db12.build_rows(p_no, "1.2")
    assert len(r_no["item_cap_scale_forbids"]) == 1
    assert r_no["item_armors"][0]["base_enchantable"] == "f"

    p_yes = proj.CostumeProject(code="sk_nt02", name="Yes Temp", non_temperable=False)
    r_yes = db12.build_rows(p_yes, "1.2")
    assert r_yes["item_cap_scale_forbids"] == []
    assert r_yes["item_armors"][0]["base_enchantable"] == "t"


def test_skeleton_info_json(capsys):
    rc = main(["skeleton-info", "--target", "1.2", "--variant", "nu_f", "--json"])
    assert rc == 0
    info = json.loads(capsys.readouterr().out)
    assert info["variant"] == "nu_f"
    assert info["bone_count"] > 100
    assert info["root"] == "Bip01"
    assert len(info["rope_bones"]) > 0
