"""Machine-local settings, read from aacm.local.json (not in git)."""

from __future__ import annotations

import json
import os
from pathlib import Path

from aacm.pak import REPO_ROOT

CONFIG_PATH = REPO_ROOT / "aacm.local.json"


def _resolve_config_path() -> Path | None:
    env_cfg = os.environ.get("AACM_CONFIG")
    if env_cfg and Path(env_cfg).is_file():
        return Path(env_cfg)
    if CONFIG_PATH.is_file():
        return CONFIG_PATH
    cwd_cfg = Path.cwd() / "aacm.local.json"
    if cwd_cfg.is_file():
        return cwd_cfg
    return None


def load() -> dict:
    cfg = _resolve_config_path()
    if cfg is not None:
        return json.loads(cfg.read_text(encoding="utf-8"))
    return {}


def pak_for(target: str) -> Path | None:
    value = load().get("paks", {}).get(target)
    return Path(value) if value else None


def refs_dir() -> Path:
    return Path(load().get("refs_dir", REPO_ROOT / "refs"))


def db_paths() -> list[Path]:
    raw = load().get("db_paths", [])
    if isinstance(raw, str):
        return [Path(raw)] if raw else []
    return [Path(p) for p in raw if p]


def client_db_path() -> Path | None:
    paths = db_paths()
    for p in paths:
        if p.is_file():
            return p
    return paths[0] if paths else None


def icons_dir() -> Path | None:
    value = load().get("icons_dir")
    return Path(value) if value else None


def paktool() -> Path | None:
    value = load().get("paktool")
    return Path(value) if value else None
