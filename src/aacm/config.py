"""Machine-local settings, read from aacm.local.json at the repository root (not in git)."""

from __future__ import annotations

import json
from pathlib import Path

from aacm.pak import REPO_ROOT

CONFIG_PATH = REPO_ROOT / "aacm.local.json"


def load() -> dict:
    if CONFIG_PATH.exists():
        return json.loads(CONFIG_PATH.read_text())
    return {}


def pak_for(target: str) -> Path | None:
    value = load().get("paks", {}).get(target)
    return Path(value) if value else None


def refs_dir() -> Path:
    return Path(load().get("refs_dir", REPO_ROOT / "refs"))
