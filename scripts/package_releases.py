"""Build cross-OS precompiled release bundles (win-x64, linux-x64, osx-arm64, osx-x64) in dist/releases/."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
RELEASES = DIST / "releases"

TARGETS = [
    ("win-x64", "paktool.exe", "zip", "docs/install-windows.md"),
    ("linux-x64", "paktool", "tar.gz", "docs/install-linux.md"),
    ("osx-arm64", "paktool", "tar.gz", "docs/install-macos.md"),
    ("osx-x64", "paktool", "tar.gz", "docs/install-macos.md"),
]


def run(cmd: list[str], cwd: Path = ROOT) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=str(cwd), check=True)


def build_addon_zip(out_zip: Path) -> None:
    addon_root = ROOT / "addon" / "aa_costume_maker"
    aacm_root = ROOT / "src" / "aacm"
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(addon_root.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc":
                zf.write(p, Path("aa_costume_maker") / p.relative_to(addon_root))
        for p in sorted(aacm_root.rglob("*")):
            rel = p.relative_to(aacm_root)
            if "viewer" in rel.parts or "__pycache__" in p.parts or p.suffix == ".pyc":
                continue
            if p.is_file():
                zf.write(p, Path("aa_costume_maker") / "_bundled" / "aacm" / rel)
    print(f"Built {out_zip} ({out_zip.stat().st_size} bytes)")


def build_wheel(wheel_dir: Path) -> Path:
    wheel_dir.mkdir(parents=True, exist_ok=True)
    for old in wheel_dir.glob("*.whl"):
        old.unlink()
    run([sys.executable, "-m", "pip", "wheel", "--no-deps", "-w", str(wheel_dir), str(ROOT)])
    wheels = sorted(wheel_dir.glob("aacm-*.whl"))
    if not wheels:
        raise RuntimeError("No wheel produced")
    return wheels[-1]


def publish_paktool(rid: str, exe_name: str) -> Path:
    out_dir = DIST / f"paktool-{rid}"
    run([
        "dotnet", "publish", str(ROOT / "tools" / "paktool" / "paktool.csproj"),
        "-c", "Release",
        "-r", rid,
        "--self-contained", "true",
        "-p:PublishSingleFile=true",
        "-p:DebugType=None",
        "-p:DebugSymbols=false",
        "-o", str(out_dir),
    ])
    exe = out_dir / exe_name
    if not exe.is_file():
        raise FileNotFoundError(f"Expected {exe}")
    return exe


def main() -> int:
    sys.path.insert(0, str(ROOT / "src"))
    import aacm

    ver = aacm.__version__
    RELEASES.mkdir(parents=True, exist_ok=True)

    addon_zip = RELEASES / "aa_costume_maker.zip"
    build_addon_zip(addon_zip)
    wheel = build_wheel(DIST / "wheel")
    shutil.copy2(wheel, RELEASES / wheel.name)

    for rid, exe_name, fmt, install_doc in TARGETS:
        paktool_bin = publish_paktool(rid, exe_name)
        bundle_name = f"aacm-{ver}-{rid}"
        stage = DIST / "stage" / bundle_name
        if stage.exists():
            shutil.rmtree(stage)
        stage.mkdir(parents=True, exist_ok=True)

        shutil.copy2(paktool_bin, stage / exe_name)
        shutil.copy2(addon_zip, stage / addon_zip.name)
        shutil.copy2(wheel, stage / wheel.name)
        shutil.copy2(ROOT / "aacm.local.example.json", stage / "aacm.local.example.json")
        shutil.copy2(ROOT / "README.md", stage / "README.md")
        shutil.copy2(ROOT / install_doc, stage / Path(install_doc).name)

        if fmt == "zip":
            archive = RELEASES / f"{bundle_name}.zip"
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
                for p in sorted(stage.rglob("*")):
                    if p.is_file():
                        zf.write(p, p.relative_to(stage.parent))
        else:
            archive = RELEASES / f"{bundle_name}.tar.gz"
            with tarfile.open(archive, "w:gz") as tf:
                tf.add(stage, arcname=bundle_name)
        print(f"Packaged {archive} ({archive.stat().st_size / (1024 * 1024):.1f} MB)")

    print("\nAll release artifacts ready in:", RELEASES)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
