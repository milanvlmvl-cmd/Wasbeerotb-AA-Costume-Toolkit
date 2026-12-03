"""Small zip helper used by the release workflow. Avoids shell heredocs."""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _write(out: Path, items: list[tuple[Path, str]]) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, arc in items:
            zf.write(path, arc)


def addon_zip(out: Path) -> None:
    addon_root = ROOT / "addon" / "aa_costume_maker"
    aacm_root = ROOT / "src" / "aacm"
    items: list[tuple[Path, str]] = []
    for path in sorted(addon_root.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
            items.append((path, str(Path("aa_costume_maker") / path.relative_to(addon_root))))
    for path in sorted(aacm_root.rglob("*")):
        rel = path.relative_to(aacm_root)
        if "viewer" in rel.parts or "__pycache__" in path.parts or path.suffix == ".pyc" or not path.is_file():
            continue
        items.append((path, str(Path("aa_costume_maker") / "_bundled" / "aacm" / rel)))
    _write(out, items)


def stage_zip(src: Path, out: Path) -> None:
    items = []
    for path in sorted(src.rglob("*")):
        if path.is_file():
            items.append((path, str(path.relative_to(src.parent))))
    _write(out, items)


def flat_zip(src: Path, out: Path) -> None:
    items = []
    for path in sorted(src.rglob("*")):
        if path.is_file():
            items.append((path, path.relative_to(src).as_posix()))
    _write(out, items)


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: release_zip.py addon <out> | stage <src> <out> | flat <src> <out>", file=sys.stderr)
        return 2
    if argv[1] == "addon":
        addon_zip(Path(argv[2]))
        return 0
    if argv[1] == "stage":
        stage_zip(Path(argv[2]), Path(argv[3]))
        return 0
    if argv[1] == "flat":
        flat_zip(Path(argv[2]), Path(argv[3]))
        return 0
    print("unknown command", argv[1], file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
