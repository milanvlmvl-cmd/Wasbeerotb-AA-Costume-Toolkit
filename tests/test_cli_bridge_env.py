"""The installed add-on must read aacm.local.json that sits next to aacm.exe."""

import importlib.util
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRIDGE_PATH = ROOT / "addon" / "aa_costume_maker" / "cli_bridge.py"


def _load_bridge():
    spec = importlib.util.spec_from_file_location("aacm_cli_bridge_under_test", BRIDGE_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_installed_executable_config_is_preferred(tmp_path, monkeypatch):
    monkeypatch.delenv("AACM_CONFIG", raising=False)
    monkeypatch.delenv("AACM_PAKTOOL", raising=False)
    exe = tmp_path / "aacm.exe"
    exe.write_bytes(b"")
    copy = tmp_path / "paks" / "aaclassic" / "game_pak"
    cfg = tmp_path / "aacm.local.json"
    cfg.write_text(json.dumps({
        "paks": {"aac35": str(copy).replace("\\", "/")},
        "refs_dir": str(tmp_path / "refs"),
        "paktool": str(tmp_path / "paktool.exe"),
    }), encoding="utf-8")

    bridge = _load_bridge()
    assert bridge.find_tool_root(str(exe)) == tmp_path.resolve()
    bridge.publish_runtime_env(str(exe))
    assert os.environ["AACM_CONFIG"] == str(cfg.resolve())


def test_blender_setup_script_parses():
    script = ROOT / "tools" / "setup" / "setup_blender_addon.py"
    compile(script.read_text(encoding="utf-8"), str(script), "exec")
