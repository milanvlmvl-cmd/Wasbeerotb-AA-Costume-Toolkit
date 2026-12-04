"""Phase 0 profiler: scan unpacked parts/ and costume/ trees.

The scanner records ``.cdf`` -> ``.chr`` / ``.mtl`` / ``.dds`` resolution, CryEngine
chunk versions (file ``0x745``, bones and skin vertices ``0x801`` when present),
bind-pose translation delta against ``<r>_<g>_base.chr``, texture sizes, a normal-map
Y+/Y- polarity flag, and whether the same part shares UV bounds across races.

It reads chunks through :class:`aacm.chunkfile.ChunkFile` and DDS headers through
``aacm.dds``. It does not unpack paks and it does not invent stock meshes when the
configured directories are missing.

Paths are taken from CLI flags, environment variables, or a JSON config. Nothing
is hardcoded to a machine directory.

CLI::

    python -m kitbash.profiler profile --root-1.2 DIR --root-aaclassic DIR \\
        --sqlite catalog.sqlite --json catalog.json

Environment (used when the matching flag is omitted):

    KITBASH_ROOT_12, KITBASH_ROOT_AAC, KITBASH_UNPACK_ROOT,
    KITBASH_PAK_12, KITBASH_PAK_AAC, KITBASH_CONFIG
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Mapping

import numpy as np

from aacm.chunkfile import ChunkFile, ChunkFileError
from aacm.chunks import STREAM_TEXCOORDS, CompiledBones, DataStream
from aacm.dds import read_info, read_level

from kitbash.ir import TARGET_CLIENTS, CatalogAsset, TargetClient

ENV_ROOT_12 = "KITBASH_ROOT_12"
ENV_ROOT_AAC = "KITBASH_ROOT_AAC"
ENV_PAK_12 = "KITBASH_PAK_12"
ENV_PAK_AAC = "KITBASH_PAK_AAC"
ENV_UNPACK = "KITBASH_UNPACK_ROOT"
ENV_CONFIG = "KITBASH_CONFIG"

RACE_FOLDERS = {
    "nuian": "nu",
    "elf": "el",
    "hariharan": "ha",
    "harani": "ha",
    "ferre": "fe",
    "dwarf": "dw",
    "warborn": "wa",
}
GENDER_FOLDERS = {"female": "f", "male": "m", "f": "f", "m": "m"}
_UNPACK_ALIASES = {"1.2": "1.2", "aaclassic": "aaclassic", "aac35": "aaclassic"}


class ProfilerError(RuntimeError):
    """The profiler refused to scan because a required path is missing or unusable."""


@dataclass
class Settings:
    roots: dict[str, Path]
    paks: dict[str, Path] = field(default_factory=dict)
    config_path: Path | None = None


@dataclass(frozen=True)
class ProfileResult:
    assets: tuple[CatalogAsset, ...]
    roots: dict[str, str]
    paks: dict[str, str]
    notes: tuple[str, ...]


@dataclass
class _Draft:
    client: str
    kind: str
    race: str
    gender: str
    variant: str
    asset_key: str
    race_folder: str
    gender_folder: str
    slot: str | None = None
    subtype: str | None = None
    cdf_path: str | None = None
    chr_path: str | None = None
    mtl_path: str | None = None
    dds_paths: list[str] = field(default_factory=list)
    file_version: int | None = None
    chunk_versions: list[tuple[str, int]] = field(default_factory=list)
    texture_width: int | None = None
    texture_height: int | None = None
    texture_fourcc: str | None = None
    normal_polarity: str | None = None
    uv_bounds: tuple[float, float, float, float] | None = None
    bind_pose_max_delta_m: float | None = None
    bind_pose_base: str | None = None
    cross_race_uv_match: bool | None = None
    notes: list[str] = field(default_factory=list)
    characters: Path | None = None


def profile(roots: Mapping[str, str | Path], *, paks: Mapping[str, str | Path] | None = None) -> ProfileResult:
    """Scan ``roots`` (client id -> unpack directory) into a :class:`ProfileResult`."""
    clean_roots = _require_roots(roots)
    clean_paks = _optional_paks(paks or {})
    notes: list[str] = []
    for client, pak in clean_paks.items():
        if not pak.exists():
            notes.append(f"client {client}: pak path does not exist ({pak}); catalog records the path only")
        elif not pak.is_file():
            notes.append(f"client {client}: pak path is not a file ({pak})")
    assets: list[CatalogAsset] = []
    for client, root in clean_roots.items():
        found, scan_notes = _scan_client(client, root)
        assets.extend(found)
        notes.extend(scan_notes)
    assets.sort(key=lambda a: (a.client, a.kind, a.asset_key, a.variant, a.chr_path or "", a.cdf_path or ""))
    return ProfileResult(
        assets=tuple(assets),
        roots={k: str(v) for k, v in clean_roots.items()},
        paks={k: str(v) for k, v in clean_paks.items()},
        notes=tuple(notes),
    )


def write_sqlite(path: str | Path, result: ProfileResult) -> None:
    """Replace ``path`` with a SQLite catalog of ``result``."""
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    con = sqlite3.connect(dest)
    try:
        con.execute(
            """
            CREATE TABLE meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        con.execute(
            """
            CREATE TABLE assets (
                id INTEGER PRIMARY KEY,
                client TEXT NOT NULL,
                kind TEXT NOT NULL,
                race TEXT NOT NULL,
                gender TEXT NOT NULL,
                variant TEXT NOT NULL,
                asset_key TEXT NOT NULL,
                slot TEXT,
                subtype TEXT,
                cdf_path TEXT,
                chr_path TEXT,
                mtl_path TEXT,
                dds_json TEXT NOT NULL,
                file_version INTEGER,
                chunk_versions_json TEXT NOT NULL,
                texture_width INTEGER,
                texture_height INTEGER,
                texture_fourcc TEXT,
                normal_polarity TEXT,
                uv_min_u REAL,
                uv_min_v REAL,
                uv_max_u REAL,
                uv_max_v REAL,
                bind_pose_max_delta_m REAL,
                bind_pose_base TEXT,
                cross_race_uv_match INTEGER,
                notes_json TEXT NOT NULL
            )
            """
        )
        meta = {
            "roots": json.dumps(result.roots),
            "paks": json.dumps(result.paks),
            "notes": json.dumps(list(result.notes)),
        }
        con.executemany("INSERT INTO meta (key, value) VALUES (?, ?)", meta.items())
        rows = [_asset_row(a) for a in result.assets]
        con.executemany(
            """
            INSERT INTO assets (
                client, kind, race, gender, variant, asset_key, slot, subtype,
                cdf_path, chr_path, mtl_path, dds_json, file_version, chunk_versions_json,
                texture_width, texture_height, texture_fourcc, normal_polarity,
                uv_min_u, uv_min_v, uv_max_u, uv_max_v, bind_pose_max_delta_m,
                bind_pose_base, cross_race_uv_match, notes_json
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            rows,
        )
        con.commit()
    finally:
        con.close()


def read_sqlite(path: str | Path) -> ProfileResult:
    """Load a catalog written by :func:`write_sqlite`."""
    con = sqlite3.connect(path)
    try:
        meta = dict(con.execute("SELECT key, value FROM meta"))
        cur = con.execute(
            """
            SELECT client, kind, race, gender, variant, asset_key, slot, subtype,
                   cdf_path, chr_path, mtl_path, dds_json, file_version, chunk_versions_json,
                   texture_width, texture_height, texture_fourcc, normal_polarity,
                   uv_min_u, uv_min_v, uv_max_u, uv_max_v, bind_pose_max_delta_m,
                   bind_pose_base, cross_race_uv_match, notes_json
            FROM assets ORDER BY id
            """
        )
        assets = tuple(_asset_from_row(row) for row in cur)
    finally:
        con.close()
    return ProfileResult(
        assets=assets,
        roots=json.loads(meta.get("roots", "{}")),
        paks=json.loads(meta.get("paks", "{}")),
        notes=tuple(json.loads(meta.get("notes", "[]"))),
    )


def write_json(path: str | Path, result: ProfileResult) -> None:
    """Write ``result`` as JSON."""
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "roots": result.roots,
        "paks": result.paks,
        "notes": list(result.notes),
        "assets": [_asset_dict(a) for a in result.assets],
    }
    dest.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def read_json(path: str | Path) -> ProfileResult:
    """Load a catalog written by :func:`write_json`."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    assets = tuple(_asset_from_dict(item) for item in payload.get("assets", []))
    return ProfileResult(
        assets=assets,
        roots=dict(payload.get("roots", {})),
        paks=dict(payload.get("paks", {})),
        notes=tuple(payload.get("notes", [])),
    )


def resolve_settings(argv: argparse.Namespace | None = None, environ: Mapping[str, str] | None = None) -> Settings:
    """Merge CLI flags, environment, and JSON config. CLI wins over env over config."""
    env = os.environ if environ is None else environ
    args = argv
    config_path = _config_path(args, env)
    cfg: dict = {}
    if config_path is not None:
        if not config_path.is_file():
            raise ProfilerError(f"kitbash config does not exist: {config_path}")
        try:
            cfg = json.loads(config_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ProfilerError(f"kitbash config is not valid JSON ({config_path}): {exc}") from exc
        if not isinstance(cfg, dict):
            raise ProfilerError(f"kitbash config root must be a JSON object: {config_path}")

    cfg_roots = cfg.get("roots") or {}
    cfg_paks = cfg.get("paks") or {}
    if not isinstance(cfg_roots, dict) or not isinstance(cfg_paks, dict):
        raise ProfilerError("kitbash config 'roots' and 'paks' must be objects keyed by client")

    unpack = _first(
        getattr(args, "unpack_root", None) if args else None,
        env.get(ENV_UNPACK),
        cfg.get("unpack_root"),
    )
    roots: dict[str, Path] = {}
    if unpack:
        unpack_path = Path(unpack)
        if not unpack_path.is_dir():
            raise ProfilerError(
                f"unpack root does not exist: {unpack_path}. "
                "Set --unpack-root, KITBASH_UNPACK_ROOT, or config unpack_root. "
                "Refusing to fabricate stock game data."
            )
        for child in sorted(unpack_path.iterdir()):
            client = _UNPACK_ALIASES.get(child.name)
            if client and child.is_dir():
                roots[client] = child

    def pick_root(client: str, flag: str | None, env_name: str, cfg_key: str) -> None:
        raw = _first(flag, env.get(env_name), cfg_roots.get(cfg_key), cfg_roots.get(client))
        if raw:
            roots[client] = Path(raw)

    pick_root("1.2", getattr(args, "root_12", None) if args else None, ENV_ROOT_12, "1.2")
    pick_root("aaclassic", getattr(args, "root_aaclassic", None) if args else None, ENV_ROOT_AAC, "aaclassic")

    requested = list(getattr(args, "clients", None) or []) if args else []
    if requested:
        missing = [c for c in requested if c not in roots]
        if missing:
            raise ProfilerError(
                "no unpack root configured for "
                + ", ".join(missing)
                + ". Pass --root-1.2 / --root-aaclassic, set KITBASH_ROOT_12 / KITBASH_ROOT_AAC "
                "or KITBASH_UNPACK_ROOT, or set roots in the kitbash config. "
                "Refusing to fabricate stock game data."
            )
        roots = {c: roots[c] for c in requested}

    if not roots:
        raise ProfilerError(
            "no unpack root configured. Pass --root-1.2 / --root-aaclassic or --unpack-root, "
            f"set {ENV_ROOT_12} / {ENV_ROOT_AAC} / {ENV_UNPACK}, or set roots in a JSON config "
            f"({ENV_CONFIG} or --config). Refusing to fabricate stock game data."
        )

    paks: dict[str, Path] = {}

    def pick_pak(client: str, flag: str | None, env_name: str) -> None:
        raw = _first(flag, env.get(env_name), cfg_paks.get(client))
        if raw:
            paks[client] = Path(raw)

    pick_pak("1.2", getattr(args, "pak_12", None) if args else None, ENV_PAK_12)
    pick_pak("aaclassic", getattr(args, "pak_aaclassic", None) if args else None, ENV_PAK_AAC)
    if requested:
        paks = {c: p for c, p in paks.items() if c in requested}
    return Settings(roots=roots, paks=paks, config_path=config_path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kitbash.profiler",
        description="Scan unpacked ArcheAge parts/ and costume/ trees into a local asset catalog.",
    )
    sub = parser.add_subparsers(dest="command")
    profile_p = sub.add_parser("profile", help="profile unpacked 1.2 and/or aaclassic trees")
    profile_p.add_argument("--root-1.2", dest="root_12", help="unpacked 1.2 tree (or game/ folder)")
    profile_p.add_argument("--root-aaclassic", dest="root_aaclassic", help="unpacked AAClassic tree")
    profile_p.add_argument("--pak-1.2", dest="pak_12", help="1.2 game_pak path to record (not read)")
    profile_p.add_argument("--pak-aaclassic", dest="pak_aaclassic", help="AAClassic game_pak path to record")
    profile_p.add_argument(
        "--unpack-root",
        help="directory whose children are named 1.2 and aaclassic (aac35 is accepted as an alias folder)",
    )
    profile_p.add_argument("--config", help="JSON config with roots, paks, and optional unpack_root")
    profile_p.add_argument("--client", dest="clients", action="append", choices=list(TARGET_CLIENTS))
    profile_p.add_argument("--sqlite", help="write a SQLite catalog here")
    profile_p.add_argument("--json", dest="json_path", help="write a JSON catalog here")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry. Returns 0 on a completed scan, 2 when a root is missing or the command is invalid."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command != "profile":
        parser.print_help(sys.stderr)
        print(
            "\nprofile is required. Example: python -m kitbash.profiler profile --root-1.2 DIR",
            file=sys.stderr,
        )
        return 2
    try:
        settings = resolve_settings(args)
        result = profile(settings.roots, paks=settings.paks)
    except ProfilerError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.sqlite:
        write_sqlite(args.sqlite, result)
    if args.json_path:
        write_json(args.json_path, result)
    print(
        f"profiled {len(result.assets)} assets "
        f"from {', '.join(f'{k}={v}' for k, v in result.roots.items())}"
    )
    for note in result.notes:
        print(f"note: {note}", file=sys.stderr)
    return 0


def _require_roots(roots: Mapping[str, str | Path]) -> dict[str, Path]:
    if not roots:
        raise ProfilerError(
            "no unpack root configured. Pass --root-1.2 / --root-aaclassic or set "
            f"{ENV_ROOT_12} / {ENV_ROOT_AAC}. Refusing to fabricate stock game data."
        )
    out: dict[str, Path] = {}
    for client, raw in roots.items():
        if client not in TARGET_CLIENTS:
            raise ProfilerError(
                f"unknown client {client!r}; choose from {', '.join(TARGET_CLIENTS)}. "
                "Refusing to fabricate stock game data."
            )
        root = Path(raw)
        if not root.exists():
            raise ProfilerError(
                f"client {client} unpack root does not exist: {root}. "
                "Pass --root-1.2 / --root-aaclassic, set KITBASH_ROOT_12 / KITBASH_ROOT_AAC, "
                "or set roots in the kitbash config. Refusing to fabricate stock game data."
            )
        if not root.is_dir():
            raise ProfilerError(
                f"client {client} unpack root is not a directory: {root}. "
                "Refusing to fabricate stock game data."
            )
        out[client] = root
    return out


def _optional_paks(paks: Mapping[str, str | Path]) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for client, raw in paks.items():
        if client not in TARGET_CLIENTS:
            raise ProfilerError(f"unknown client {client!r} for pak path; choose from {', '.join(TARGET_CLIENTS)}")
        out[client] = Path(raw)
    return out


def _scan_client(client: TargetClient, root: Path) -> tuple[list[CatalogAsset], list[str]]:
    characters = _characters_dir(root)
    if characters is None:
        raise ProfilerError(
            f"client {client}: no parts/ or costume/ tree under {root}. "
            "Expected game/objects/characters/<race>/<gender>/(parts|costume). "
            "Refusing to fabricate stock game data."
        )
    part_dirs = [p for p in characters.rglob("parts") if p.is_dir()]
    costume_dirs = [p for p in characters.rglob("costume") if p.is_dir()]
    if not part_dirs and not costume_dirs:
        raise ProfilerError(
            f"client {client}: found {characters} but no parts/ or costume/ directories. "
            "Refusing to fabricate stock game data."
        )
    notes: list[str] = []
    if not part_dirs:
        notes.append(f"client {client}: no parts/ directory under {characters}")
    if not costume_dirs:
        notes.append(f"client {client}: no costume/ directory under {characters}")

    drafts: dict[str, _Draft] = {}
    for cdf in _files_with_suffix(characters, ".cdf"):
        _take_cdf(client, characters, cdf, drafts)
    for chr_path in _files_with_suffix(characters, ".chr"):
        _take_chr(client, characters, chr_path, drafts)

    base_cache: dict[tuple[str, str], tuple[Path | None, CompiledBones | None]] = {}
    for draft in drafts.values():
        _measure(draft, characters, base_cache)

    _assign_uv_parity(list(drafts.values()))
    assets = [_freeze(d) for d in drafts.values()]
    return assets, notes


def _characters_dir(root: Path) -> Path | None:
    candidates = [
        root / "game" / "objects" / "characters",
        root / "objects" / "characters",
        root / "characters",
    ]
    for cand in candidates:
        if cand.is_dir():
            return cand
    if any((root / name).is_dir() for name in RACE_FOLDERS):
        return root
    return None


def _files_with_suffix(root: Path, suffix: str) -> list[Path]:
    out = [p for p in root.rglob(f"*{suffix}") if p.is_file() and p.suffix.lower() == suffix]
    out.extend(p for p in root.rglob(f"*{suffix.upper()}") if p.is_file() and p.suffix.lower() == suffix)
    # rglob is case-sensitive on Linux; the second pass covers .CDF / .CHR / .DDS.
    unique = sorted({p.resolve() for p in out})
    return unique


def _take_cdf(client: str, characters: Path, cdf: Path, drafts: dict[str, _Draft]) -> None:
    chr_raw, mtl_raw, note = _cdf_refs(cdf)
    chr_path = _resolve_ref(cdf, chr_raw, characters) if chr_raw else None
    mtl_path = _resolve_ref(cdf, mtl_raw, characters) if mtl_raw else None
    anchor = chr_path or cdf
    draft = _draft_for(client, characters, anchor, drafts, create_key=str(chr_path.resolve()) if chr_path else f"cdf:{cdf.resolve()}")
    draft.cdf_path = str(cdf.resolve())
    if mtl_path is not None:
        draft.mtl_path = str(mtl_path.resolve())
    elif mtl_raw:
        draft.notes.append(f"CDF Material not found: {mtl_raw}")
    if chr_path is None and chr_raw:
        draft.notes.append(f"CDF Model File not found: {chr_raw}")
    if note:
        draft.notes.append(note)
    if chr_path is not None:
        _read_chr_into(draft, chr_path)
        _attach_textures(draft, chr_path.parent)


def _take_chr(client: str, characters: Path, chr_path: Path, drafts: dict[str, _Draft]) -> None:
    key = str(chr_path.resolve())
    if key in drafts and drafts[key].chr_path:
        _attach_textures(drafts[key], chr_path.parent)
        return
    draft = _draft_for(client, characters, chr_path, drafts, create_key=key)
    _read_chr_into(draft, chr_path)
    if draft.mtl_path is None:
        sibling = chr_path.with_suffix(".mtl")
        if sibling.is_file():
            draft.mtl_path = str(sibling.resolve())
    _attach_textures(draft, chr_path.parent)


def _draft_for(client: str, characters: Path, anchor: Path, drafts: dict[str, _Draft], create_key: str) -> _Draft:
    existing = drafts.get(create_key)
    if existing is not None:
        return existing
    race_folder, gender_folder, race, gender = _race_gender(anchor, characters)
    variant = f"{race}_{gender}" if race and gender else ""
    kind, slot, subtype = _classify(anchor)
    draft = _Draft(
        client=client,
        kind=kind,
        race=race,
        gender=gender,
        variant=variant,
        asset_key=_asset_key(anchor, characters, race_folder, gender_folder, race, gender),
        race_folder=race_folder,
        gender_folder=gender_folder,
        slot=slot,
        subtype=subtype,
        characters=characters,
    )
    if not race or not gender:
        draft.notes.append(f"could not read race/gender from {anchor}")
    drafts[create_key] = draft
    return draft


def _race_gender(path: Path, characters: Path) -> tuple[str, str, str, str]:
    try:
        rel = path.resolve().relative_to(characters.resolve())
    except ValueError:
        rel = path
    race_folder = ""
    gender_folder = ""
    race = ""
    gender = ""
    for part in rel.parts:
        low = part.lower()
        if low in RACE_FOLDERS and not race:
            race_folder = part
            race = RACE_FOLDERS[low]
        elif low in GENDER_FOLDERS and race and not gender:
            gender_folder = part
            gender = GENDER_FOLDERS[low]
    return race_folder, gender_folder, race, gender


def _classify(path: Path) -> tuple[str, str | None, str | None]:
    parts = [p.lower() for p in path.parts]
    if "nude" in parts:
        stem = path.stem.lower()
        kind = "base" if stem.endswith("_base") else "nude"
        return kind, None, None
    if "parts" in parts:
        idx = parts.index("parts")
        slot = path.parts[idx + 1] if idx + 1 < len(path.parts) and path.parts[idx + 1] != path.name else None
        subtype = None
        if slot and idx + 2 < len(path.parts) and path.parts[idx + 2] != path.name:
            subtype = path.parts[idx + 2]
        return "part", slot, subtype
    if "costume" in parts:
        return "costume", None, None
    return "other", None, None


def _asset_key(path: Path, characters: Path, race_folder: str, gender_folder: str, race: str, gender: str) -> str:
    try:
        rel = path.resolve().relative_to(characters.resolve())
    except ValueError:
        rel = Path(path.name)
    if race_folder and gender_folder:
        prefix = Path(race_folder) / gender_folder
        try:
            rel = rel.relative_to(prefix)
        except ValueError:
            pass
    name = rel.name
    variant_prefix = f"{race}_{gender}_"
    if race and gender and name.lower().startswith(variant_prefix):
        name = name[len(variant_prefix):]
    return str(rel.parent / name).replace("\\", "/")


def _cdf_refs(path: Path) -> tuple[str | None, str | None, str | None]:
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as exc:
        return None, None, f"CDF XML parse error: {exc}"
    model = None
    for el in root.iter():
        if el.tag.lower().endswith("model"):
            model = el
            break
    if model is None:
        return None, None, "CDF has no Model element"
    attrs = {k.lower(): v for k, v in model.attrib.items()}
    return attrs.get("file") or None, attrs.get("material") or None, None


def _resolve_ref(cdf: Path, raw: str, characters: Path) -> Path | None:
    text = raw.replace("\\", "/").strip()
    if not text:
        return None
    rel = text.lstrip("/")
    if rel.lower().startswith("game/"):
        without_game = rel[5:]
    else:
        without_game = rel
    candidates = []
    given = Path(text)
    if given.is_absolute():
        candidates.append(given)
    candidates.append((cdf.parent / text).resolve())
    # characters/ is .../objects/characters, so game root is parents[2] when layout is standard,
    # but callers also pass a root that IS characters/. Try several anchors.
    anchors = [characters, characters.parent, characters.parent.parent, characters.parent.parent.parent]
    for anchor in anchors:
        candidates.append((anchor / rel).resolve())
        candidates.append((anchor / without_game).resolve())
        candidates.append((anchor / "game" / without_game).resolve())
    seen: set[Path] = set()
    for cand in candidates:
        if cand in seen:
            continue
        seen.add(cand)
        if cand.is_file():
            return cand
    return None


def _read_chr_into(draft: _Draft, chr_path: Path) -> None:
    draft.chr_path = str(chr_path.resolve())
    try:
        cf = ChunkFile.read_file(chr_path, parse=True)
        parse_note = None
    except ChunkFileError as exc:
        parse_note = f"chunk parse failed ({exc}); versions were read without typed bodies"
        try:
            cf = ChunkFile.read_file(chr_path, parse=False)
        except ChunkFileError as exc2:
            draft.notes.append(f"not a readable CryTek chunk file: {exc2}")
            return
    draft.file_version = cf.version
    draft.chunk_versions = [(c.name, int(c.version)) for c in cf.chunks]
    if cf.version != 0x745:
        draft.notes.append(f"chunk file version is 0x{cf.version:x}, expected 0x745")
    for c in cf.chunks:
        if c.name == "CompiledBones" and c.version != 0x801:
            draft.notes.append(f"CompiledBones version is 0x{c.version:x}, expected 0x801")
        if c.name == "CompiledIntSkinVertices" and c.version != 0x801:
            draft.notes.append(f"CompiledIntSkinVertices version is 0x{c.version:x}, expected 0x801")
    if parse_note:
        draft.notes.append(parse_note)
        return
    uvs = _texcoord_bounds(cf)
    if uvs is not None:
        draft.uv_bounds = uvs


def _texcoord_bounds(cf: ChunkFile) -> tuple[float, float, float, float] | None:
    for chunk in cf.chunks:
        parsed = chunk.parsed
        if not isinstance(parsed, DataStream) or parsed.stream_type != STREAM_TEXCOORDS:
            continue
        data = np.asarray(parsed.data, dtype=np.float64)
        if data.size < 2:
            continue
        data = data.reshape(-1, 2)
        return (
            round(float(data[:, 0].min()), 6),
            round(float(data[:, 1].min()), 6),
            round(float(data[:, 0].max()), 6),
            round(float(data[:, 1].max()), 6),
        )
    return None


def _attach_textures(draft: _Draft, folder: Path) -> None:
    paths: list[Path] = []
    if folder.is_dir():
        paths.extend(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".dds")
    if draft.mtl_path:
        paths.extend(_mtl_textures(Path(draft.mtl_path), draft))
    unique = sorted({p.resolve() for p in paths if p.is_file()})
    draft.dds_paths = [str(p) for p in unique]
    diffuse = _pick_diffuse(unique)
    normal = _pick_normal(unique)
    target = diffuse or (unique[0] if unique else None)
    if target is not None:
        info = _dds_info(target, draft)
        if info is not None:
            draft.texture_width = info[0]
            draft.texture_height = info[1]
            draft.texture_fourcc = info[2]
    if normal is not None:
        draft.normal_polarity = _normal_polarity(normal, draft)


def _mtl_textures(mtl_path: Path, draft: _Draft) -> list[Path]:
    try:
        root = ET.parse(mtl_path).getroot()
    except ET.ParseError as exc:
        draft.notes.append(f"MTL XML parse error: {exc}")
        return []
    found: list[Path] = []
    for el in root.iter():
        if el.tag.lower() != "texture":
            continue
        attrs = {k.lower(): v for k, v in el.attrib.items()}
        raw = attrs.get("file")
        if not raw:
            continue
        resolved = _resolve_ref(mtl_path, raw, mtl_path.parent)
        if resolved is None:
            # Textures are usually beside the mtl; try the file name alone.
            sibling = mtl_path.parent / Path(raw.replace("\\", "/")).name
            if sibling.is_file():
                resolved = sibling
        if resolved is None:
            draft.notes.append(f"MTL texture not found: {raw}")
        else:
            found.append(resolved)
    return found


def _pick_diffuse(paths: list[Path]) -> Path | None:
    for p in paths:
        stem = p.stem.lower()
        if stem.endswith("_df") or stem.endswith("_diff") or "diffuse" in stem:
            return p
    return None


def _pick_normal(paths: list[Path]) -> Path | None:
    for p in paths:
        stem = p.stem.lower()
        if stem.endswith("_ddn") or "normal" in stem or stem.endswith("_bump"):
            return p
    for p in paths:
        info = _peek_cry_flags(p)
        if info is not None and info & 0x40:
            return p
    return None


def _peek_cry_flags(path: Path) -> int | None:
    try:
        info = read_info(path.read_bytes())
    except (OSError, ValueError):
        return None
    return int(info.cry_flags)


def _dds_info(path: Path, draft: _Draft) -> tuple[int, int, str] | None:
    try:
        info = read_info(path.read_bytes())
    except (OSError, ValueError) as exc:
        draft.notes.append(f"DDS unreadable {path.name}: {exc}")
        return None
    fourcc = info.fourcc.decode("ascii", "replace").rstrip("\x00") or "rgb"
    return int(info.width), int(info.height), fourcc


def _normal_polarity(path: Path, draft: _Draft) -> str:
    try:
        rgb = read_level(path.read_bytes(), 0)
    except (OSError, ValueError) as exc:
        draft.notes.append(f"normal map unreadable {path.name}: {exc}")
        return "unclear"
    return _polarity_from_rgb(np.asarray(rgb))


def _polarity_from_rgb(rgb: np.ndarray) -> str:
    """Flag Y+ vs Y- by which green-channel sign is more integrable. Flat maps are unclear."""
    if rgb.ndim != 3 or rgb.shape[0] < 3 or rgb.shape[1] < 3 or rgb.shape[2] < 3:
        return "unclear"
    n = rgb[..., :3].astype(np.float64) / 255.0 * 2.0 - 1.0
    xy = np.linalg.norm(n[..., :2], axis=-1)
    if float(np.median(xy)) < 0.05:
        return "unclear"

    def score(sign: float) -> float:
        nx = n[..., 0]
        ny = n[..., 1] * sign
        nz = np.maximum(n[..., 2], 0.05)
        gx = -nx / nz
        gy = -ny / nz
        dgx_dy = gx[1:, :-1] - gx[:-1, :-1]
        dgy_dx = gy[:-1, 1:] - gy[:-1, :-1]
        return float(np.mean(np.abs(dgx_dy - dgy_dx)))

    plus, minus = score(1.0), score(-1.0)
    if abs(plus - minus) <= 1e-4:
        return "unclear"
    return "y_plus" if plus < minus else "y_minus"


def _measure(draft: _Draft, characters: Path, cache: dict[tuple[str, str], tuple[Path | None, CompiledBones | None]]) -> None:
    if draft.kind not in ("part", "costume") or not draft.chr_path or not draft.race_folder:
        return
    key = (draft.race_folder, draft.gender_folder)
    if key not in cache:
        cache[key] = _load_base(characters, draft.race_folder, draft.gender_folder, draft.variant)
    base_path, base_bones = cache[key]
    if base_path is None or base_bones is None:
        draft.notes.append(f"no {draft.variant}_base.chr to compare bind pose")
        return
    draft.bind_pose_base = str(base_path)
    part_bones = _bones_of(Path(draft.chr_path))
    if part_bones is None:
        draft.notes.append("bind pose not compared: donor has no parsable CompiledBones 0x801 chunk")
        return
    draft.bind_pose_max_delta_m = _translation_delta(part_bones, base_bones, draft)


def _load_base(characters: Path, race_folder: str, gender_folder: str, variant: str) -> tuple[Path | None, CompiledBones | None]:
    candidate = characters / race_folder / gender_folder / "nude" / f"{variant}_base.chr"
    if not candidate.is_file():
        return None, None
    bones = _bones_of(candidate)
    return candidate.resolve(), bones


def _bones_of(path: Path) -> CompiledBones | None:
    try:
        cf = ChunkFile.read_file(path, parse=True)
    except (OSError, ChunkFileError):
        return None
    for chunk in cf.by_type("CompiledBones"):
        if isinstance(chunk.parsed, CompiledBones):
            return chunk.parsed
    return None


def _translation_delta(part: CompiledBones, base: CompiledBones, draft: _Draft) -> float | None:
    base_index = {name: i for i, name in enumerate(base.names)}
    deltas: list[float] = []
    missing = []
    for i, name in enumerate(part.names):
        j = base_index.get(name)
        if j is None:
            missing.append(name)
            continue
        a = np.asarray(part.bones["bone_to_world"][i], dtype=np.float64)
        b = np.asarray(base.bones["bone_to_world"][j], dtype=np.float64)
        deltas.append(float(np.linalg.norm(a[:, 3] - b[:, 3])))
    if missing:
        shown = ", ".join(missing[:8])
        extra = "" if len(missing) <= 8 else f" (+{len(missing) - 8} more)"
        draft.notes.append(f"bones absent from base skeleton: {shown}{extra}")
    if not deltas:
        return None
    return round(max(deltas), 6)


def _assign_uv_parity(drafts: list[_Draft]) -> None:
    groups: dict[tuple[str, str, str, str], list[_Draft]] = {}
    for draft in drafts:
        if draft.kind not in ("part", "costume"):
            continue
        groups.setdefault((draft.client, draft.gender, draft.kind, draft.asset_key), []).append(draft)
    for group in groups.values():
        races = {d.race for d in group if d.uv_bounds is not None}
        bounded = [d for d in group if d.uv_bounds is not None]
        if len(races) < 2:
            for d in group:
                d.cross_race_uv_match = None
            continue
        reference = bounded[0].uv_bounds
        match = all(
            reference is not None
            and d.uv_bounds is not None
            and all(abs(a - b) <= 1e-4 for a, b in zip(reference, d.uv_bounds))
            for d in bounded
        )
        for d in group:
            d.cross_race_uv_match = match


def _freeze(draft: _Draft) -> CatalogAsset:
    notes = tuple(dict.fromkeys(draft.notes))
    return CatalogAsset(
        client=draft.client,  # type: ignore[arg-type]
        kind=draft.kind,  # type: ignore[arg-type]
        race=draft.race,
        gender=draft.gender,
        variant=draft.variant,
        asset_key=draft.asset_key,
        slot=draft.slot,
        subtype=draft.subtype,
        cdf_path=draft.cdf_path,
        chr_path=draft.chr_path,
        mtl_path=draft.mtl_path,
        dds_paths=tuple(draft.dds_paths),
        file_version=draft.file_version,
        chunk_versions=tuple(draft.chunk_versions),
        texture_width=draft.texture_width,
        texture_height=draft.texture_height,
        texture_fourcc=draft.texture_fourcc,
        normal_polarity=draft.normal_polarity,  # type: ignore[arg-type]
        uv_bounds=draft.uv_bounds,
        bind_pose_max_delta_m=draft.bind_pose_max_delta_m,
        bind_pose_base=draft.bind_pose_base,
        cross_race_uv_match=draft.cross_race_uv_match,
        notes=notes,
    )


def _asset_dict(asset: CatalogAsset) -> dict:
    data = asdict(asset)
    data["chunk_versions"] = [list(pair) for pair in asset.chunk_versions]
    data["dds_paths"] = list(asset.dds_paths)
    data["notes"] = list(asset.notes)
    if asset.uv_bounds is not None:
        data["uv_bounds"] = list(asset.uv_bounds)
    return data


def _asset_from_dict(data: dict) -> CatalogAsset:
    uv = data.get("uv_bounds")
    return CatalogAsset(
        client=data["client"],
        kind=data["kind"],
        race=data["race"],
        gender=data["gender"],
        variant=data["variant"],
        asset_key=data["asset_key"],
        slot=data.get("slot"),
        subtype=data.get("subtype"),
        cdf_path=data.get("cdf_path"),
        chr_path=data.get("chr_path"),
        mtl_path=data.get("mtl_path"),
        dds_paths=tuple(data.get("dds_paths") or ()),
        file_version=data.get("file_version"),
        chunk_versions=tuple((str(n), int(v)) for n, v in data.get("chunk_versions") or ()),
        texture_width=data.get("texture_width"),
        texture_height=data.get("texture_height"),
        texture_fourcc=data.get("texture_fourcc"),
        normal_polarity=data.get("normal_polarity"),
        uv_bounds=tuple(uv) if uv else None,
        bind_pose_max_delta_m=data.get("bind_pose_max_delta_m"),
        bind_pose_base=data.get("bind_pose_base"),
        cross_race_uv_match=data.get("cross_race_uv_match"),
        notes=tuple(data.get("notes") or ()),
    )


def _asset_row(asset: CatalogAsset) -> tuple:
    uv = asset.uv_bounds or (None, None, None, None)
    match = None if asset.cross_race_uv_match is None else int(asset.cross_race_uv_match)
    return (
        asset.client,
        asset.kind,
        asset.race,
        asset.gender,
        asset.variant,
        asset.asset_key,
        asset.slot,
        asset.subtype,
        asset.cdf_path,
        asset.chr_path,
        asset.mtl_path,
        json.dumps(list(asset.dds_paths)),
        asset.file_version,
        json.dumps([list(pair) for pair in asset.chunk_versions]),
        asset.texture_width,
        asset.texture_height,
        asset.texture_fourcc,
        asset.normal_polarity,
        uv[0],
        uv[1],
        uv[2],
        uv[3],
        asset.bind_pose_max_delta_m,
        asset.bind_pose_base,
        match,
        json.dumps(list(asset.notes)),
    )


def _asset_from_row(row: tuple) -> CatalogAsset:
    (
        client, kind, race, gender, variant, asset_key, slot, subtype,
        cdf_path, chr_path, mtl_path, dds_json, file_version, chunks_json,
        width, height, fourcc, polarity,
        u0, v0, u1, v1, delta, base, match, notes_json,
    ) = row
    uv = None if u0 is None else (float(u0), float(v0), float(u1), float(v1))
    if match is None:
        cross = None
    else:
        cross = bool(match)
    return CatalogAsset(
        client=client,
        kind=kind,
        race=race,
        gender=gender,
        variant=variant,
        asset_key=asset_key,
        slot=slot,
        subtype=subtype,
        cdf_path=cdf_path,
        chr_path=chr_path,
        mtl_path=mtl_path,
        dds_paths=tuple(json.loads(dds_json)),
        file_version=file_version,
        chunk_versions=tuple((str(n), int(v)) for n, v in json.loads(chunks_json)),
        texture_width=width,
        texture_height=height,
        texture_fourcc=fourcc,
        normal_polarity=polarity,
        uv_bounds=uv,
        bind_pose_max_delta_m=None if delta is None else float(delta),
        bind_pose_base=base,
        cross_race_uv_match=cross,
        notes=tuple(json.loads(notes_json)),
    )


def _config_path(args: argparse.Namespace | None, env: Mapping[str, str]) -> Path | None:
    flag = getattr(args, "config", None) if args else None
    if flag:
        return Path(flag)
    if env.get(ENV_CONFIG):
        return Path(env[ENV_CONFIG])
    local = Path.cwd() / "kitbash.local.json"
    if local.is_file():
        return local
    return None


def _first(*values: object) -> str | None:
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return None


if __name__ == "__main__":
    raise SystemExit(main())
