"""Cross-platform GIMP launcher (Windows, Linux, macOS) and live file-save texture watcher."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal


def find_gimp_command(custom_path: str | None = None) -> list[str] | None:
    """Return argv prefix to launch GIMP on Windows, Linux, or macOS, or None if not found."""
    if custom_path:
        p = Path(custom_path).expanduser()
        if p.is_file():
            return [str(p)]
        # Allow "flatpak run org.gimp.GIMP" style custom commands
        if "flatpak" in custom_path:
            return custom_path.split()

    if sys.platform.startswith("win"):
        for exe in ("gimp-3.exe", "gimp-2.10.exe", "gimp.exe"):
            found = shutil.which(exe)
            if found:
                return [found]

        program_files = [
            os.environ.get("ProgramFiles", r"C:\Program Files"),
            os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs"),
        ]
        for base in program_files:
            if not base:
                continue
            for folder in ("GIMP 3", "GIMP 2", "GIMP 2.10"):
                bin_dir = Path(base) / folder / "bin"
                if bin_dir.is_dir():
                    for cand in sorted(bin_dir.glob("gimp-*.exe"), reverse=True):
                        if "console" not in cand.name.lower():
                            return [str(cand)]
                    plain = bin_dir / "gimp.exe"
                    if plain.is_file():
                        return [str(plain)]

        # Windows Registry fallback
        try:
            import winreg  # type: ignore[import-not-found]

            for subkey in (
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\gimp-3.exe",
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\gimp-2.10.exe",
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\gimp.exe",
            ):
                try:
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey) as key:
                        val, _ = winreg.QueryValueEx(key, None)
                        if val and Path(val).is_file():
                            return [str(val)]
                except OSError:
                    continue
        except Exception:
            pass
        return None

    if sys.platform == "darwin":
        for app in (
            "/Applications/GIMP.app/Contents/MacOS/gimp",
            "/Applications/GIMP-2.10.app/Contents/MacOS/gimp",
        ):
            if Path(app).is_file():
                return [app]
        found = shutil.which("gimp")
        return [found] if found else None

    # Linux / BSD
    for exe in ("gimp", "gimp-3.0", "gimp-3", "gimp-2.10"):
        found = shutil.which(exe)
        if found:
            return [found]

    for fixed in ("/usr/bin/gimp", "/usr/local/bin/gimp", "/snap/bin/gimp"):
        if Path(fixed).is_file():
            return [fixed]

    if shutil.which("flatpak"):
        try:
            res = subprocess.run(
                ["flatpak", "info", "org.gimp.GIMP"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
                check=False,
            )
            if res.returncode == 0:
                return ["flatpak", "run", "org.gimp.GIMP"]
        except Exception:
            pass

    return None


def launch_in_gimp(image_path: Path, custom_path: str | None = None) -> tuple[bool, str]:
    """Launch `image_path` in GIMP (non-blocking). Returns (ok, message)."""
    cmd_prefix = find_gimp_command(custom_path)
    if not cmd_prefix:
        return (
            False,
            "GIMP was not found automatically. Use 'Set GIMP Path...' to select your GIMP executable.",
        )

    cmd = [*cmd_prefix, str(image_path)]
    try:
        if sys.platform.startswith("win"):
            creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
            subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
                close_fds=True,
            )
        else:
            subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
        return True, f"Opened {image_path.name} in GIMP ({Path(cmd_prefix[0]).name})"
    except Exception as exc:
        return False, f"Failed to launch GIMP: {exc}"


class TextureLiveWatcher(QObject):
    """Watches exported/overridden texture files and emits `textureModified(tex_key, path)` on every save.

    Handles GIMP's atomic save/rename behavior on both Linux and Windows by watching parent directories,
    re-registering file paths after replacement, debouncing rapid writes, and running a lightweight
    mtime/size fallback poll so saves are never missed.
    """

    textureModified = Signal(str, str)  # (tex_key, file_path)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._watcher = QFileSystemWatcher(self)
        self._watcher.fileChanged.connect(self._on_fs_event)
        self._watcher.directoryChanged.connect(self._on_dir_event)

        # resolved file path str -> set of tex_keys
        self._path_to_keys: dict[str, set[str]] = {}
        # resolved file path str -> (mtime_ns, size)
        self._last_stat: dict[str, tuple[int, int]] = {}
        # pending debounced paths
        self._pending: set[str] = set()

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(180)
        self._debounce.timeout.connect(self._flush_pending)

        # Lightweight fallback poll (catches edge cases on Windows/FUSE/atomic saves)
        self._poll = QTimer(self)
        self._poll.setInterval(500)
        self._poll.timeout.connect(self._poll_all)
        self._poll.start()

    def watch(self, tex_key: str, file_path: Path) -> None:
        rp = str(file_path.resolve())
        # Remove previous binding for this tex_key if any
        self.unwatch_key(tex_key)

        self._path_to_keys.setdefault(rp, set()).add(tex_key)
        self._last_stat[rp] = self._stat(rp)
        self._ensure_watched(rp)

    def unwatch_key(self, tex_key: str) -> None:
        empty_paths: list[str] = []
        for rp, keys in self._path_to_keys.items():
            keys.discard(tex_key)
            if not keys:
                empty_paths.append(rp)
        for rp in empty_paths:
            self._path_to_keys.pop(rp, None)
            self._last_stat.pop(rp, None)
            if rp in self._watcher.files():
                self._watcher.removePath(rp)

    def clear(self) -> None:
        self._path_to_keys.clear()
        self._last_stat.clear()
        self._pending.clear()
        if self._watcher.files():
            self._watcher.removePaths(self._watcher.files())
        if self._watcher.directories():
            self._watcher.removePaths(self._watcher.directories())

    def watched_count(self) -> int:
        return sum(len(keys) for keys in self._path_to_keys.values())

    def _stat(self, rp: str) -> tuple[int, int]:
        try:
            st = os.stat(rp)
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return (0, 0)

    def _ensure_watched(self, rp: str) -> None:
        p = Path(rp)
        parent = str(p.parent)
        if p.parent.is_dir() and parent not in self._watcher.directories():
            self._watcher.addPath(parent)
        if p.is_file() and rp not in self._watcher.files():
            self._watcher.addPath(rp)

    def _on_fs_event(self, path: str) -> None:
        rp = str(Path(path).resolve())
        if rp in self._path_to_keys:
            self._pending.add(rp)
            self._debounce.start()

    def _on_dir_event(self, dir_path: str) -> None:
        d = str(Path(dir_path).resolve())
        for rp in list(self._path_to_keys.keys()):
            if str(Path(rp).parent) == d:
                st = self._stat(rp)
                if st != self._last_stat.get(rp) and st[1] > 0:
                    self._pending.add(rp)
                    self._debounce.start()

    def _poll_all(self) -> None:
        for rp in list(self._path_to_keys.keys()):
            st = self._stat(rp)
            if st != self._last_stat.get(rp) and st[1] > 0:
                self._pending.add(rp)
                if not self._debounce.isActive():
                    self._debounce.start()

    def _flush_pending(self) -> None:
        ready = list(self._pending)
        self._pending.clear()
        for rp in ready:
            if rp not in self._path_to_keys:
                continue
            st = self._stat(rp)
            if st[1] <= 0:
                # File might be mid-replace; retry shortly
                self._pending.add(rp)
                self._debounce.start()
                continue
            if st == self._last_stat.get(rp):
                continue
            self._last_stat[rp] = st
            self._ensure_watched(rp)
            for tex_key in list(self._path_to_keys.get(rp, ())):
                self.textureModified.emit(tex_key, rp)
