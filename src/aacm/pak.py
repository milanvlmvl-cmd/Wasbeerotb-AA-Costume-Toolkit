"""Thin wrapper around the C# `paktool` (AAEmu's AAPak library) for reading and patching game_pak files.

Every write goes through paktool's journal, so `Pak.restore()` puts the pak back byte for byte.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PAKTOOL = REPO_ROOT / "tools" / "paktool" / "bin" / "Release" / "paktool"


class PakToolError(RuntimeError):
    """paktool failed; the message is its stderr."""


def paktool_path() -> Path:
    """The paktool binary: $AACM_PAKTOOL -> aacm.local.json -> repo build -> PATH."""
    env_val = os.environ.get("AACM_PAKTOOL")
    if env_val:
        return Path(env_val)
    try:
        from aacm import config
        cfg_pt = config.paktool()
        if cfg_pt is not None:
            return cfg_pt
    except Exception:
        pass
    if os.name == "nt":
        win_default = DEFAULT_PAKTOOL.with_suffix(".exe")
        if win_default.is_file():
            return win_default
    if DEFAULT_PAKTOOL.is_file():
        return DEFAULT_PAKTOOL
    import shutil
    found = shutil.which("paktool")
    if found:
        return Path(found)
    return DEFAULT_PAKTOOL.with_suffix(".exe") if os.name == "nt" else DEFAULT_PAKTOOL


@dataclass(frozen=True)
class PakEntry:
    name: str
    size: int


class Pak:
    def __init__(self, path: str | os.PathLike[str], tool: str | os.PathLike[str] | None = None):
        self.path = Path(path)
        self.tool = Path(tool) if tool else paktool_path()

    def _run(self, *args: str) -> str:
        if not self.tool.exists():
            raise PakToolError(f"paktool not built: {self.tool} (run: dotnet build -c Release -o bin/Release)")
        proc = subprocess.run(
            [str(self.tool), str(self.path), *args], capture_output=True, text=True, check=False
        )
        if proc.returncode != 0:
            raise PakToolError((proc.stderr or proc.stdout).strip())
        return proc.stdout

    # Reading
    def find(self, text: str = "") -> list[PakEntry]:
        entries = []
        for line in self._run("find", text).splitlines():
            parts = line.split(None, 1)
            if len(parts) == 2 and parts[0].isdigit() and parts[1] != "file(s)":
                entries.append(PakEntry(name=parts[1], size=int(parts[0])))
        return entries

    def extract(self, text: str, outdir: str | os.PathLike[str]) -> None:
        self._run("extract", text, str(outdir))

    def hash(self, name: str) -> str:
        return self._run("hash", name).split()[0]

    def read(self, name: str) -> bytes:
        """The exact file `name` (not every path containing it)."""
        with tempfile.TemporaryDirectory() as tmp:
            self.extract(name, tmp)
            target = Path(tmp, name.replace("\\", "/").lstrip("/"))
            matches = [p for p in Path(tmp).rglob("*") if p.is_file() and p.as_posix().lower() == target.as_posix().lower()]
            if not matches:
                raise PakToolError(f"not in pak: {name}")
            return matches[0].read_bytes()

    # Writing (journaled)
    def replace(self, name: str, source: str | os.PathLike[str]) -> None:
        self._run("replace", name, str(source))

    def add(self, name: str, source: str | os.PathLike[str]) -> None:
        self._run("add", name, str(source))

    def apply(self, items: list[tuple[str, str | os.PathLike[str]]]) -> None:
        """Add or replace many files with one open of the pak."""
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            for name, source in items:
                f.write(f"{name}\t{Path(source).resolve()}\n")
            listfile = f.name
        try:
            self._run("apply", listfile)
        finally:
            os.unlink(listfile)

    # Undo
    def status(self) -> str:
        return self._run("status").strip()

    def has_journal(self) -> bool:
        return Path(str(self.path) + ".aacm-journal", "journal.json").exists()

    def restore(self) -> None:
        self._run("restore")

    @classmethod
    def create(cls, path: str | os.PathLike[str], tool: str | os.PathLike[str] | None = None) -> "Pak":
        """A new, empty pak (for tests)."""
        pak = cls(path, tool)
        pak._run("new")
        return pak
