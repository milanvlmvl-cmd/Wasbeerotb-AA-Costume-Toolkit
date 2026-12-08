"""Thin subprocess bridge to the `aacm` CLI (design decision D1)."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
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


def _preference_executable() -> str:
    """Blender add-on preference, when this module is running inside Blender."""
    try:
        import bpy
    except Exception:
        return ""
    try:
        addon = bpy.context.preferences.addons.get("aa_costume_maker")
    except Exception:
        return ""
    if addon is None:
        return ""
    return getattr(addon.preferences, "aacm_executable", "") or ""


def resolve_executable(configured: str = "") -> str:
    """Preference (when called from Blender) wins over a blank path, then the usual search."""
    chosen = configured.strip() if configured else ""
    if not chosen:
        chosen = _preference_executable()
    return find_aacm_executable(chosen)


def find_tool_root(configured_exe: str = "", configured_refs: str = "") -> Path:
    """Locate the directory containing `aacm.local.json` and/or repo files.

    An installed `aacm.exe` (the Windows setup lays it next to `aacm.local.json`)
    wins over a developer checkout, so the add-on reads the copied game_pak.
    """
    exe_str = find_aacm_executable(configured_exe) if configured_exe else ""
    exe = Path(exe_str) if exe_str else None
    if exe is not None and exe.is_file():
        resolved = exe.resolve()
        if resolved.parent.name in ("bin", "Scripts") and resolved.parent.parent.name.startswith("."):
            candidate = resolved.parent.parent.parent
        else:
            candidate = resolved.parent
        marker = (
            (candidate / "aacm.local.json").is_file()
            or (candidate / "paktool.exe").is_file()
            or (candidate / "paktool").is_file()
        )
        if marker:
            return candidate
        try:
            resolved.relative_to(DEFAULT_REPO_ROOT.resolve())
        except ValueError:
            return candidate
        if (DEFAULT_REPO_ROOT / "pyproject.toml").is_file() or (DEFAULT_REPO_ROOT / "src" / "aacm").is_dir():
            return DEFAULT_REPO_ROOT
        return candidate
    if (DEFAULT_REPO_ROOT / "pyproject.toml").is_file() or (DEFAULT_REPO_ROOT / "src" / "aacm").is_dir():
        return DEFAULT_REPO_ROOT
    if configured_refs:
        refs_p = Path(configured_refs).expanduser()
        if refs_p.is_dir():
            return refs_p.resolve().parent
    return DEFAULT_REPO_ROOT


def publish_runtime_env(configured_exe: str = "") -> None:
    """Point in-process `aacm` imports at the install folder's `aacm.local.json`."""
    exe = resolve_executable(configured_exe)
    cfg_path = find_local_config_path(exe if exe and Path(exe).is_file() else configured_exe)
    if cfg_path.is_file():
        os.environ.setdefault("AACM_CONFIG", str(cfg_path))


def find_local_config_path(configured_exe: str = "", configured_refs: str = "") -> Path:
    """Resolve `aacm.local.json` from `$AACM_CONFIG` or the discovered tool root."""
    env_cfg = os.environ.get("AACM_CONFIG")
    if env_cfg:
        p = Path(env_cfg).expanduser()
        if p.is_file():
            return p
    return find_tool_root(configured_exe, configured_refs) / "aacm.local.json"


def _read_local_config(configured_exe: str = "", configured_refs: str = "") -> dict[str, Any]:
    cfg_path = find_local_config_path(configured_exe, configured_refs)
    if cfg_path.is_file():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def find_icons_dir(configured_exe: str = "", configured_refs: str = "") -> Path | None:
    """Resolve optional fallback icons directory from `aacm.local.json`."""
    d = _read_local_config(configured_exe, configured_refs)
    if d.get("icons_dir"):
        return Path(d["icons_dir"]).expanduser()
    return None


def find_refs_dir(configured: str = "", configured_exe: str = "") -> Path:
    """Resolve the reference library directory."""
    if configured:
        p = Path(configured).expanduser()
        if p.is_dir():
            return p
    d = _read_local_config(configured_exe, configured)
    if d.get("refs_dir"):
        return Path(d["refs_dir"]).expanduser()
    return find_tool_root(configured_exe, configured) / "refs"


def ensure_aacm_importable(configured_exe: str = "") -> None:
    """Ensure `aacm` is importable inside Blender (repo `src/`, `_bundled/`, or venv `site-packages`)."""
    publish_runtime_env(configured_exe)
    if importlib.util.find_spec("aacm") is not None:
        return

    src = DEFAULT_REPO_ROOT / "src"
    if (src / "aacm").is_dir() and str(src) not in sys.path:
        sys.path.insert(0, str(src))
        return

    bundled = ADDON_DIR / "_bundled"
    if (bundled / "aacm").is_dir() and str(bundled) not in sys.path:
        sys.path.insert(0, str(bundled))
        return

    exe = Path(resolve_executable(configured_exe))
    if exe.is_file() and exe.parent.name in ("bin", "Scripts"):
        venv_root = exe.parent.parent
        candidates: list[Path] = []
        lib_dir = venv_root / "lib"
        if lib_dir.is_dir():
            candidates.extend(sorted(lib_dir.glob("python*/site-packages")))
        win_sp = venv_root / "Lib" / "site-packages"
        if win_sp.is_dir():
            candidates.append(win_sp)
        for sp in candidates:
            if (sp / "aacm").is_dir() and str(sp) not in sys.path:
                sys.path.insert(0, str(sp))
                return


def _subprocess_env(executable: str = "") -> dict[str, str]:
    env = os.environ.copy()
    exe = resolve_executable(executable)
    cfg_path = find_local_config_path(exe if exe and Path(exe).is_file() else executable)
    if cfg_path.is_file() and not env.get("AACM_CONFIG"):
        env["AACM_CONFIG"] = str(cfg_path)
    if cfg_path.is_file() and not env.get("AACM_PAKTOOL"):
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            data = {}
        paktool = data.get("paktool") if isinstance(data, dict) else ""
        if paktool:
            env["AACM_PAKTOOL"] = str(paktool)
    return env


def run_aacm(
    args: list[str],
    *,
    executable: str = "",
    parse_json: bool = False,
    timeout: int = 300,
    cwd: Path | None = None,
) -> CliResult:
    """Run `aacm <args...>` as a subprocess and optionally parse JSON from stdout."""
    exe = resolve_executable(executable)
    work_dir = cwd if cwd else find_tool_root(exe if Path(exe).is_file() else executable)
    proc = subprocess.run(
        [exe, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        cwd=str(work_dir),
        env=_subprocess_env(executable),
    )
    data = None
    if parse_json and proc.stdout.strip():
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError:
            data = None
    return CliResult(proc.returncode, proc.stdout, proc.stderr, data)


def spawn_aacm(
    args: list[str],
    *,
    executable: str = "",
    cwd: Path | None = None,
) -> subprocess.Popen:
    """Launch `aacm <args...>` non-blockingly for modal/background progress."""
    exe = resolve_executable(executable)
    work_dir = cwd if cwd else find_tool_root(exe if Path(exe).is_file() else executable)
    return subprocess.Popen(
        [exe, *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=str(work_dir),
        env=_subprocess_env(executable),
    )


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


def skeleton_info(target: str, variant: str, refs_dir: str = "", donor: str = "", executable: str = "") -> CliResult:
    args = ["skeleton-info", "--target", target, "--variant", variant, "--json"]
    if donor:
        args.extend(["--donor", donor])
    if refs_dir:
        args.extend(["--refs", refs_dir])
    return run_aacm(args, executable=executable, parse_json=True)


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
