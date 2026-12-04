"""Install and enable AA Costume Maker in the Blender that launched this script.

Invoked as:
    blender --background --python setup_blender_addon.py -- <addon.zip> <aacm.exe> <refs dir>
"""

from __future__ import annotations

import shutil
import sys
import traceback
import zipfile
from pathlib import Path

import addon_utils
import bpy


def _log(message: str) -> None:
    print(message, flush=True)


def _install_zip(zip_path: str) -> None:
    scripts = Path(bpy.utils.user_resource("SCRIPTS", path="addons", create=True))
    dest = scripts / "aa_costume_maker"
    if dest.exists():
        shutil.rmtree(dest)
    with zipfile.ZipFile(zip_path) as archive:
        for info in archive.infolist():
            name = info.filename.replace("\\", "/")
            if not name or name.endswith("/"):
                continue
            if name.startswith("/") or ".." in Path(name).parts:
                raise RuntimeError(f"refusing to extract {name}")
            target = scripts / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as src, target.open("wb") as out:
                shutil.copyfileobj(src, out)
    if not (dest / "__init__.py").is_file():
        raise RuntimeError(f"addon zip did not contain aa_costume_maker/__init__.py ({dest})")


def main() -> int:
    argv = sys.argv
    if "--" not in argv or len(argv[argv.index("--") + 1 :]) < 3:
        print("AACM_ADDON_FAIL missing arguments", file=sys.stderr)
        return 2
    zip_path, exe, refs = argv[argv.index("--") + 1 :][:3]
    try:
        _install_zip(zip_path)
        addon_utils.modules(refresh=True)
        addon_utils.enable("aa_costume_maker", default_set=True, persistent=True)
        addon = bpy.context.preferences.addons.get("aa_costume_maker")
        if addon is None:
            print("AACM_ADDON_FAIL preferences entry missing after enable", file=sys.stderr)
            return 1
        addon.preferences.aacm_executable = str(Path(exe))
        addon.preferences.refs_dir = str(Path(refs))
        bpy.ops.wm.save_userpref()
    except Exception:
        traceback.print_exc()
        print("AACM_ADDON_FAIL", file=sys.stderr)
        return 1
    _log("AACM_ADDON_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
