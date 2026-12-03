"""Build a standalone native Windows (.exe) or Linux binary of AA Costume Viewer using PyInstaller.

Usage (from costume-maker/):
    python scripts/build_viewer.py
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    entry = root / "src" / "aacm" / "viewer" / "app.py"
    dist_dir = root / "dist" / "viewer"

    if shutil.which("pyinstaller") is None:
        try:
            import PyInstaller  # noqa: F401
        except ImportError:
            print("PyInstaller is not installed. Install it with: pip install pyinstaller")
            return 1

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--name",
        "AACostumeViewer",
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(root / "build" / "viewer"),
        "--specpath",
        str(root / "build" / "viewer"),
        "--paths",
        str(root / "src"),
        "--collect-submodules",
        "aacm",
        "--hidden-import",
        "OpenGL.platform.egl",
        "--hidden-import",
        "OpenGL.platform.glx",
        "--hidden-import",
        "OpenGL.platform.win32",
        str(entry),
    ]
    print("Running:", " ".join(cmd))
    res = subprocess.run(cmd, cwd=str(root), check=False)
    if res.returncode == 0:
        print(f"\nBuilt native bundle in: {dist_dir / 'AACostumeViewer'}")
    return res.returncode


if __name__ == "__main__":
    raise SystemExit(main())
