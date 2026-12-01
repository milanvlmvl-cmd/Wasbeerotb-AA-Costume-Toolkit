"""Thin subprocess bridge to the `aacm` CLI (design decision D1)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Default repo root inferred from addon/aa_costume_maker/cli_bridge.py
ADDON_DIR = Path(__file__).resolve().parent
DEFAULT_REPO_ROOT = ADDON_DIR.parent.parent


@dataclass(frozen=True)
class CliResult:
    returncode: int
    stdout: str
    stderr: str
    data: Any = None

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def find_aacm_executable(configured: str = "") -> str:
    """Resolve the `aacm` CLI executable: explicit preference -> repo .venv/bin/aacm -> PATH."""
    if configured:
        p = Path(configured).expanduser()
        if p.is_file():
            return str(p)
    env_bin = os.environ.get("AACM_BIN")
    if env_bin and Path(env_bin).is_file():
        return env_bin
    for venv_bin in (
        DEFAULT_REPO_ROOT / ".venv" / "bin" / "aacm",
        DEFAULT_REPO_ROOT / ".venv" / "Scripts" / "aacm.exe",
    ):
        if venv_bin.is_file():
            return str(venv_bin)
    found = shutil.which("aacm")
    if found:
        return found
    return "aacm"


def find_icons_dir() -> Path | None:
    """Resolve optional fallback icons directory from aacm.local.json."""
    local_cfg = DEFAULT_REPO_ROOT / "aacm.local.json"
    if local_cfg.is_file():
        try:
            d = json.loads(local_cfg.read_text(encoding="utf-8"))
            if d.get("icons_dir"):
                return Path(d["icons_dir"])
        except Exception:
            pass
    return None


def find_refs_dir(configured: str = "") -> Path:
    """Resolve the reference library directory."""
    if configured:
        p = Path(configured).expanduser()
        if p.is_dir():
            return p
    local_cfg = DEFAULT_REPO_ROOT / "aacm.local.json"
    if local_cfg.is_file():
        try:
            d = json.loads(local_cfg.read_text(encoding="utf-8"))
            if d.get("refs_dir"):
                return Path(d["refs_dir"])
        except Exception:
            pass
    return DEFAULT_REPO_ROOT / "refs"


def ensure_aacm_importable() -> None:
    """Ensure repo src/ is on sys.path for Blender-native helpers (importer/exporter)."""
    import sys

    src = str(DEFAULT_REPO_ROOT / "src")
    if (DEFAULT_REPO_ROOT / "src" / "aacm").is_dir() and src not in sys.path:
        sys.path.insert(0, src)


def run_aacm(
    args: list[str],
    *,
    executable: str = "",
    parse_json: bool = False,
    timeout: int = 300,
    cwd: Path | None = None,
) -> CliResult:
    """Run `aacm <args...>` as a subprocess and optionally parse JSON from stdout."""
    exe = find_aacm_executable(executable)
    cmd = [exe, *args]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        cwd=str(cwd) if cwd else str(DEFAULT_REPO_ROOT),
    )
    data = None
    if parse_json and proc.stdout.strip():
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError:
            data = None
    return CliResult(proc.returncode, proc.stdout, proc.stderr, data)


def get_version(executable: str = "") -> str:
    res = run_aacm(["--version"], executable=executable, timeout=15)
    return (res.stdout or res.stderr).strip() if res.ok else f"error: {res.stderr.strip()}"


def project_init(
    project_dir: str | Path,
    code: str,
    name: str,
    description: str = "",
    targets: list[str] | None = None,
    donor: str = "sk_library001",
    executable: str = "",
) -> CliResult:
    t_arg = ",".join(targets or ["1.2", "aac35"])
    return run_aacm(
        [
            "project", "init", str(project_dir),
            "--code", code,
            "--name", name,
            "--description", description,
            "--targets", t_arg,
            "--donor", donor,
            "--json",
        ],
        executable=executable,
        parse_json=True,
    )


def validate_project(costume_json: str | Path, refs_dir: str = "", executable: str = "") -> CliResult:
    args = ["validate", str(costume_json), "--json"]
    if refs_dir:
        args.extend(["--refs", refs_dir])
    return run_aacm(args, executable=executable, parse_json=True)


def skeleton_info(target: str, variant: str, refs_dir: str = "", executable: str = "") -> CliResult:
    args = ["skeleton-info", "--target", target, "--variant", variant, "--json"]
    if refs_dir:
        args.extend(["--refs", refs_dir])
    return run_aacm(args, executable=executable, parse_json=True)


def build_release(
    costume_json: str | Path,
    target: str,
    out_dir: str | Path,
    *,
    no_lods: bool = False,
    refs_dir: str = "",
    executable: str = "",
) -> CliResult:
    args = ["release", str(costume_json), "--target", target, "--out", str(out_dir), "--json"]
    if no_lods:
        args.append("--no-lods")
    if refs_dir:
        args.extend(["--refs", refs_dir])
    return run_aacm(args, executable=executable, parse_json=True, timeout=600)


def patch_12(
    release_dir: str | Path,
    *,
    apply_db: bool = True,
    pak_path: str = "",
    db_paths: list[str] | None = None,
    executable: str = "",
) -> CliResult:
    args = ["patch-12", str(release_dir), "--json"]
    if apply_db:
        args.append("--apply-db")
    if pak_path:
        args.extend(["--pak", pak_path])
    for d in db_paths or []:
        args.extend(["--db", d])
    return run_aacm(args, executable=executable, parse_json=True, timeout=600)


def restore_12(
    *,
    restore_db: bool = True,
    pak_path: str = "",
    db_paths: list[str] | None = None,
    executable: str = "",
) -> CliResult:
    args = ["restore-12", "--json"]
    if restore_db:
        args.append("--restore-db")
    if pak_path:
        args.extend(["--pak", pak_path])
    for d in db_paths or []:
        args.extend(["--db", d])
    return run_aacm(args, executable=executable, parse_json=True, timeout=600)


def export_aac(release_dir: str | Path, dest_dir: str | Path, *, executable: str = "") -> CliResult:
    return run_aacm(
        ["export-aac", str(release_dir), "--dest", str(dest_dir), "--json"],
        executable=executable,
        parse_json=True,
        timeout=300,
    )


def preview_maps(
    costume_json: str | Path,
    gender: str,
    out_dir: str | Path,
    *,
    variant: str = "",
    scale: float = 1.0,
    refs_dir: str = "",
    executable: str = "",
) -> CliResult:
    args = ["preview-maps", str(costume_json), "--gender", gender, "--out", str(out_dir), "--scale", str(scale), "--json"]
    if variant:
        args.extend(["--variant", variant])
    if refs_dir:
        args.extend(["--refs", refs_dir])
    return run_aacm(args, executable=executable, parse_json=True, timeout=300)


def pak_status(*, pak_path: str = "", executable: str = "") -> CliResult:
    args = ["pak-status", "--json"]
    if pak_path:
        args.extend(["--pak", pak_path])
    return run_aacm(args, executable=executable, parse_json=True, timeout=30)


def next_id(*, db_path: str = "", executable: str = "") -> CliResult:
    args = ["next-id", "--json"]
    if db_path:
        args.extend(["--db", db_path])
    return run_aacm(args, executable=executable, parse_json=True, timeout=15)


def donors_list(
    target: str = "aac35",
    *,
    refresh: bool = False,
    refs_dir: str = "",
    executable: str = "",
) -> CliResult:
    args = ["donors", "list", "--target", target, "--json"]
    if refresh:
        args.append("--refresh")
    if refs_dir:
        args.extend(["--refs", refs_dir])
    return run_aacm(args, executable=executable, parse_json=True, timeout=60)


def donors_extract(
    code: str,
    target: str = "aac35",
    *,
    refs_dir: str = "",
    executable: str = "",
) -> CliResult:
    args = ["donors", "extract", code, "--target", target, "--json"]
    if refs_dir:
        args.extend(["--refs", refs_dir])
    return run_aacm(args, executable=executable, parse_json=True, timeout=120)


def donors_heels(
    code: str,
    target: str = "aac35",
    *,
    refs_dir: str = "",
    executable: str = "",
) -> CliResult:
    args = ["donors", "heels", code, "--target", target, "--json"]
    if refs_dir:
        args.extend(["--refs", refs_dir])
    return run_aacm(args, executable=executable, parse_json=True, timeout=30)


def donors_metadata(
    code: str,
    target: str = "aac35",
    *,
    refs_dir: str = "",
    executable: str = "",
) -> CliResult:
    args = ["donors", "metadata", code, "--target", target, "--json"]
    if refs_dir:
        args.extend(["--refs", refs_dir])
    return run_aacm(args, executable=executable, parse_json=True, timeout=60)


def spawn_aacm(
    args: list[str],
    *,
    executable: str = "",
    cwd: Path | None = None,
) -> subprocess.Popen:
    """Launch `aacm <args...>` non-blockingly for modal progress operators."""
    exe = find_aacm_executable(executable)
    return subprocess.Popen(
        [exe, *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=str(cwd) if cwd else str(DEFAULT_REPO_ROOT),
    )
