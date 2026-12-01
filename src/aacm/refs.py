"""Reference library: everything we read from a target's game_pak to build costumes.

Layout: refs/<target>/game/... (files at their pak paths), refs/<target>/skin/<prefix>.xml (skin blocks
taken from the donor .mtl) and refs/<target>/manifest.json (what each variant needs, with hashes).
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from aacm.pak import Pak
from aacm.targets import DEFAULT_DONOR, Target, Variant


@dataclass
class Want:
    path: str  # pak path, lowercase, game/...
    role: str
    required: bool


def normalize_game_path(path: str) -> str:
    """Texture paths in .mtl files vary: case, backslashes, with or without the leading game/, and a few
    absolute developer paths such as d:/work/x2/trunk/game/objects/..."""
    p = path.strip().replace("\\", "/").lower()
    if len(p) > 2 and p[1] == ":" and "/game/" in p:
        p = p[p.index("/game/") + 1 :]
    p = p.lstrip("/")
    return p if p.startswith("game/") else "game/" + p


def variant_wants(v: Variant, donor: str = DEFAULT_DONOR) -> list[Want]:
    nude = f"{v.folder}/nude/{v.prefix}"
    cos = f"{v.folder}/costume/{v.prefix}_{donor}/{v.prefix}_{donor}"
    wants = [
        Want(f"{nude}_base.chr", "base_skeleton", True),
        Want(f"{nude}_base.cal", "base_animlist", True),
        Want(f"{nude}_base.cdf", "base_cdf", True),
        Want(f"{nude}_base.bonelodxml", "base_bonelod", True),
        Want(f"{v.folder}/nude/{v.prefix}.cdf", "master_cdf", True),
        Want(f"{nude}_nude.chr", "nude_mesh", True),
        Want(f"{nude}_nude.mtl", "nude_mtl", True),
        Want(f"{nude}_nude_lod1.chr", "nude_lod1", False),
        Want(f"{nude}_nude_lod2.chr", "nude_lod2", False),
        Want(f"{cos}.chr", "donor_chr", True),
        Want(f"{cos}.mtl", "donor_mtl", True),
        Want(f"{cos}_lod1.chr", "donor_lod1", False),
        Want(f"{cos}_lod2.chr", "donor_lod2", False),
    ]
    return [Want(w.path.lower(), w.role, w.required) for w in wants]


def mtl_textures(mtl_file: Path) -> list[tuple[str, bool]]:
    """(normalized texture path, is_skin) for every texture a .mtl references."""
    root = ET.parse(mtl_file).getroot()
    out = []
    for mat in root.iter("Material"):
        is_skin = mat.get("Shader", "").lower() == "humanskin"
        textures = mat.find("Textures")
        if textures is None:
            continue
        for tex in textures.findall("Texture"):
            if tex.get("File"):
                out.append((normalize_game_path(tex.get("File")), is_skin))
    return out


def skin_block(mtl_file: Path) -> str:
    """Every Humanskin submaterial of a costume .mtl (Ferre has two: skin and fur)."""
    root = ET.parse(mtl_file).getroot()
    block = ET.Element("SkinBlock", source=mtl_file.name)
    subs = root.find("SubMaterials")
    for i, mat in enumerate(subs if subs is not None else []):
        if mat.get("Shader", "").lower() == "humanskin":
            mat.set("aacmSlotIndex", str(i))
            block.append(mat)
    if len(block) == 0:
        raise ValueError(f"no Humanskin submaterial in {mtl_file}")
    ET.indent(block)
    return ET.tostring(block, encoding="unicode") + "\n"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class BuildResult:
    manifest: dict
    missing_required: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _extract(pak: Pak, paths: list[str], out: Path) -> set[str]:
    """Extracts exact paths; returns the ones the pak doesn't have."""
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        f.write("\n".join(paths) + "\n")
        listfile = f.name
    try:
        stdout = pak._run("extractlist", listfile, str(out))
    finally:
        Path(listfile).unlink()
    return {line.split(" ", 1)[1] for line in stdout.splitlines() if line.startswith("missing ")}


def build(target: Target, pak: Pak, root: Path, donor: str = DEFAULT_DONOR) -> BuildResult:
    out = root / target.name
    out.mkdir(parents=True, exist_ok=True)

    shared = [Want(f"game/shaders/{s}.ext", "shader_ext", True) for s in target.shaders]
    per_variant = {v.prefix: variant_wants(v, donor) for v in target.variants}

    # Pass 1: fixed files.
    first = sorted({w.path for w in shared} | {w.path for ws in per_variant.values() for w in ws})
    missing = _extract(pak, first, out)

    # Pass 2: textures referenced by the donor and nude materials.
    for prefix, wants in per_variant.items():
        for w in list(wants):
            if w.role in ("donor_mtl", "nude_mtl") and w.path not in missing:
                for tex, is_skin in mtl_textures(out / w.path):
                    role = ("skin" if is_skin else "costume") + "_texture" if w.role == "donor_mtl" else "nude_texture"
                    if not any(x.path == tex for x in wants):
                        wants.append(Want(tex, role, False))
    second = sorted({w.path for ws in per_variant.values() for w in ws} - set(first))
    missing |= _extract(pak, second, out)

    result = BuildResult(manifest={})
    variants = {}
    for prefix, wants in per_variant.items():
        entries = []
        for w in wants:
            entries.append(_entry(out, w, missing))
            if w.path in missing:
                (result.missing_required if w.required else result.warnings).append(f"{prefix}: {w.role} {w.path}")
        donor_mtl = out / next(w.path for w in wants if w.role == "donor_mtl")
        if donor_mtl.exists():
            skin_path = out / "skin" / f"{prefix}.xml"
            skin_path.parent.mkdir(exist_ok=True)
            skin_path.write_text(skin_block(donor_mtl))
            entries.append({"role": "skin_block", "path": f"skin/{prefix}.xml", "required": True,
                            "derived_from": str(donor_mtl.relative_to(out)), "sha256": sha256(skin_path),
                            "size": skin_path.stat().st_size})
        variants[prefix] = entries

    shared_entries = []
    for w in shared:
        shared_entries.append(_entry(out, w, missing))
        if w.path in missing:
            result.missing_required.append(f"shared: {w.role} {w.path}")

    result.manifest = {
        "target": target.name,
        "donor": donor,
        "pak": str(pak.path),
        "pak_size": pak.path.stat().st_size,
        "built": datetime.now().isoformat(timespec="seconds"),
        "shared": shared_entries,
        "variants": variants,
        "warnings": result.warnings,
    }
    (out / "manifest.json").write_text(json.dumps(result.manifest, indent=1) + "\n")
    return result


def _entry(out: Path, w: Want, missing: set[str]) -> dict:
    entry = {"role": w.role, "path": w.path, "required": w.required}
    if w.path in missing:
        entry["missing_in_pak"] = True
    else:
        f = out / w.path
        entry["sha256"] = sha256(f)
        entry["size"] = f.stat().st_size
    return entry


def check(root: Path, target: Target) -> list[str]:
    """Problems with refs/<target>: absent manifest, missing required files, changed files."""
    out = root / target.name
    manifest_path = out / "manifest.json"
    if not manifest_path.exists():
        return [f"no manifest: {manifest_path} (run: aacm refs build --target {target.name})"]
    manifest = json.loads(manifest_path.read_text())
    problems = []
    expected = {v.prefix for v in target.variants}
    got = set(manifest.get("variants", {}))
    for prefix in sorted(expected - got):
        problems.append(f"{prefix}: variant missing from manifest")
    groups = [("shared", manifest.get("shared", []))] + sorted(manifest.get("variants", {}).items())
    for prefix, entries in groups:
        for e in entries:
            f = out / e["path"]
            if e.get("missing_in_pak"):
                if e["required"]:
                    problems.append(f"{prefix}: required {e['role']} not in pak: {e['path']}")
                continue
            if not f.exists():
                problems.append(f"{prefix}: file gone: {e['path']}")
            elif sha256(f) != e["sha256"]:
                problems.append(f"{prefix}: file changed since build: {e['path']}")
    return problems
