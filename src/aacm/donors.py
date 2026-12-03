"""Donor costume catalog, DB metadata (names/heels/detail/type), material analysis & on-demand extractor."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

import numpy as np

from aacm import config, dds, meshdata, mtl, normalgen as ng, pak, regions
from aacm.chr import CostumeChr
from aacm.refs import normalize_game_path

# Resolved via `db_paths` in aacm.local.json (None by default for portability).
DEFAULT_12_CLIENT_DB: Path | None = None

_COSTUME_CHR_RE = re.compile(
    r"^game/objects/characters/[^/]+/[^/]+/costume/([a-z]{2}_[fm])_(sk_[a-z0-9_]+)/\1_\2\.chr$",
    re.IGNORECASE,
)

_DB_COSTUME_RE = re.compile(
    r"objects/characters/[^/]+/[^/]+/costume/([a-z]{2}_[fm])_(sk_[a-z0-9_]+)/\1_\2\.chr$",
    re.IGNORECASE,
)

_RACE_FOLDERS = {
    "nu": "nuian",
    "el": "elf",
    "ha": "hariharan",
    "fe": "ferre",
    "dw": "dwarf",
    "wa": "warborn",
}
_GENDER_FOLDERS = {"f": "female", "m": "male"}


def _variant_chr_path(refs_target_dir: Path, variant: str, code: str) -> Path:
    race, gender = variant.split("_", 1)
    return (
        refs_target_dir
        / "game"
        / "objects"
        / "characters"
        / _RACE_FOLDERS[race]
        / _GENDER_FOLDERS[gender]
        / "costume"
        / f"{variant}_{code}"
        / f"{variant}_{code}.chr"
    )


def _is_cached(refs_target_dir: Path, code: str, variants: list[str]) -> bool:
    for v in variants:
        if _variant_chr_path(refs_target_dir, v, code).is_file():
            return True
    return False


def catalog_path(target: str = "aac35", refs_root: Path | None = None) -> Path:
    refs = refs_root or config.refs_dir()
    return refs / target / "donors.json"


def load_db_metadata(db_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Read English name, per-variant heel/detail, type_id, and skin_kind_id for all `sk_*` costumes from 1.2 DB."""
    dbp = db_path or config.client_db_path() or DEFAULT_12_CLIENT_DB
    if not dbp or not Path(dbp).is_file():
        return {}
    out: dict[str, dict[str, Any]] = {}
    con = sqlite3.connect(str(dbp))
    try:
        q = """
            SELECT ia.path, ia.heel_offset_height, ia.detail, ar.type_id, ar.skin_kind_id,
                   COALESCE(NULLIF(lt.en_us, ''), i.name) AS display_name
            FROM item_assets ia
            LEFT JOIN item_armor_assets iaa ON ia.id = iaa.asset_id
            LEFT JOIN item_armors ar ON iaa.armor_asset_id = ar.asset_id
            LEFT JOIN items i ON ar.item_id = i.id
            LEFT JOIN localized_texts lt
                   ON lt.tbl_name = 'items' AND lt.tbl_column_name = 'name' AND lt.idx = i.id
            WHERE ia.path LIKE '%/costume/%'
        """
        for path_str, heel, detail, type_id, skin_kind_id, display_name in con.execute(q).fetchall():
            if not path_str:
                continue
            m = _DB_COSTUME_RE.search(path_str.replace("\\", "/"))
            if not m:
                continue
            v = m.group(1).lower()
            code = m.group(2).lower()
            rec = out.setdefault(code, {
                "display_name": "",
                "heels": {},
                "details": {},
                "type_id": 5,
                "skin_kind_id": 3,
            })
            if heel is not None:
                rec["heels"][v] = round(float(heel), 4)
            if detail is not None:
                rec["details"][v] = int(detail)
            if type_id is not None:
                rec["type_id"] = int(type_id)
            if skin_kind_id is not None:
                rec["skin_kind_id"] = int(skin_kind_id)
            if display_name and (not rec["display_name"] or not rec["display_name"].isascii()):
                rec["display_name"] = str(display_name).strip()
    finally:
        con.close()
    return out


def load_db_heels(db_path: Path | None = None) -> dict[str, dict[str, float]]:
    """Read exact per-variant `heel_offset_height` for all `sk_*` costumes from 1.2 `compact.sqlite3`."""
    return {code: dict(meta["heels"]) for code, meta in load_db_metadata(db_path).items() if meta["heels"]}


def list_donors(
    target: str = "aac35",
    *,
    refs_root: Path | None = None,
    pak_path: Path | None = None,
    db_path: Path | None = None,
    refresh: bool = False,
) -> list[dict[str, Any]]:
    """Return sorted list of all `sk_*` full-body donor costumes from `target`'s game_pak (cached in donors.json)."""
    refs = refs_root or config.refs_dir()
    tdir = refs / target
    cpath = catalog_path(target, refs)

    entries: list[dict[str, Any]] | None = None
    if not refresh and cpath.is_file():
        try:
            entries = json.loads(cpath.read_text(encoding="utf-8"))
        except Exception:
            entries = None

    db_meta = load_db_metadata(db_path)

    if entries is None:
        pk_p = pak_path or config.pak_for(target)
        if pk_p is None or not Path(pk_p).is_file():
            raise FileNotFoundError(f"game_pak for {target!r} not found: {pk_p}")
        pk = pak.Pak(pk_p)
        found = pk.find("/costume/")
        by_code: dict[str, set[str]] = {}
        for item in found:
            m = _COSTUME_CHR_RE.match(item.name.replace("\\", "/"))
            if not m:
                continue
            v = m.group(1).lower()
            code = m.group(2).lower()
            by_code.setdefault(code, set()).add(v)

        entries = []
        for code in sorted(by_code):
            vlist = sorted(by_code[code])
            entries.append({
                "code": code,
                "display_name": db_meta.get(code, {}).get("display_name", ""),
                "variants": vlist,
                "variant_count": len(vlist),
                "has_f": any(v.endswith("_f") for v in vlist),
                "has_m": any(v.endswith("_m") for v in vlist),
                "target": target,
            })
        cpath.parent.mkdir(parents=True, exist_ok=True)
        cpath.write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")

    # Always enrich live `cached` flag and `display_name` from 1.2 DB
    updated = False
    for e in entries:
        e["cached"] = _is_cached(tdir, e["code"], e.get("variants", []))
        if "display_name" not in e or (not e["display_name"] and e["code"] in db_meta):
            e["display_name"] = db_meta.get(e["code"], {}).get("display_name", "")
            updated = True
    if updated and cpath.is_file():
        cpath.write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")
    return entries


def measure_chr_heel(chr_path: Path, variant: str, target: str = "aac35", refs_root: Path | None = None) -> float:
    """Estimate heel_offset_height (m) from a donor .chr relative to its race's nude body min-Z."""
    refs = refs_root or config.refs_dir()
    race, gender = variant.split("_", 1)
    nude_p = refs / target / "game/objects/characters" / _RACE_FOLDERS[race] / _GENDER_FOLDERS[gender] / "nude" / f"{variant}_nude.chr"
    if not nude_p.is_file() and target != "1.2":
        nude_p = refs / "1.2" / "game/objects/characters" / _RACE_FOLDERS[race] / _GENDER_FOLDERS[gender] / "nude" / f"{variant}_nude.chr"
    if not nude_p.is_file() or not chr_path.is_file():
        return 0.0
    nude_min = float(CostumeChr.read_file(nude_p).positions[:, 2].min())
    cos_min = float(CostumeChr.read_file(chr_path).positions[:, 2].min())
    return round(max(0.0, min(0.25, nude_min - cos_min)), 3)


def _find_nu_donor_dir(
    code: str,
    gender: str,
    target: str,
    refs_root: Path,
    *,
    require_chr: bool = True,
) -> Path | None:
    """Locate refs/<target>/.../nu_<gender>_<code> directory across target and its fallback."""
    gfolder = _GENDER_FOLDERS[gender]
    v = f"nu_{gender}"
    other = "aac35" if target != "aac35" else "1.2"
    for t in (target, other):
        cand = refs_root / t / f"game/objects/characters/nuian/{gfolder}/costume/{v}_{code}"
        if (cand / f"{v}_{code}.mtl").is_file() and (not require_chr or (cand / f"{v}_{code}.chr").is_file()):
            return cand
    return None


def resolve_mtl_textures(mtl_path: Path, refs_root: Path, target: str = "aac35") -> dict[str, Path | None]:
    """Resolve diffuse/normal/specular texture paths from the first non-skin, non-Cut submaterial of `mtl_path`."""
    out: dict[str, Path | None] = {"diffuse": None, "normal": None, "specular": None}
    mtl_p = Path(mtl_path)
    refs = Path(refs_root)
    if not mtl_p.is_file():
        return out
    try:
        mf = mtl.parse(mtl_p)
    except Exception:
        return out

    costume_sub = next((s for s in mf.submaterials if not s.is_skin and s.shader.lower() != "cut"), None)
    if costume_sub is None:
        return out

    raw_paths: dict[str, str] = {}
    for t in costume_sub.textures:
        if not t.file:
            continue
        ml = t.map.lower()
        if ml == "diffuse" and "diffuse" not in raw_paths:
            raw_paths["diffuse"] = t.file
        elif ml in ("normalmap", "bumpmap") and ("normal" not in raw_paths or ml == "normalmap"):
            raw_paths["normal"] = t.file
        elif ml == "specular" and "specular" not in raw_paths:
            raw_paths["specular"] = t.file

    other = "aac35" if target != "aac35" else "1.2"
    for key, raw in raw_paths.items():
        norm = normalize_game_path(raw)
        for t in (target, other):
            cand = refs / t / norm
            if cand.is_file():
                out[key] = cand
                break
    return out


def analyze_donor_materials(
    code: str,
    gender: str,
    target: str = "aac35",
    *,
    refs_root: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Measure per-slot median specular (R/G/B) and normal tilt from donor's original _sp/_ddn maps."""
    refs = refs_root or config.refs_dir()
    v = f"nu_{gender}"
    vdir = _find_nu_donor_dir(code, gender, target, refs, require_chr=True)
    if vdir is None:
        return {}

    chr_p = vdir / f"{v}_{code}.chr"
    mtl_p = vdir / f"{v}_{code}.mtl"
    resolved = resolve_mtl_textures(mtl_p, refs, target)
    sp_p = resolved["specular"] or (vdir / f"{v}_{code}_sp.dds")
    ddn_p = resolved["normal"] or (vdir / f"{v}_{code}_ddn.dds")
    if not sp_p.is_file() and not ddn_p.is_file():
        return {}

    try:
        sm = meshdata.from_chr(CostumeChr.read_file(chr_p))
        slots = regions.slots_from_mtl(mtl_p)
    except Exception:
        return {}

    out: dict[str, dict[str, Any]] = {}
    sp_px = None
    rm_sp = None
    if sp_p.is_file():
        try:
            sp_px = dds.read_level0(sp_p.read_bytes())[..., :3].astype(np.float64) / 255.0
            rm_sp = regions.build(sm, slots, sp_px.shape[1], sp_px.shape[0], padding=0)
        except Exception:
            sp_px = None

    ddn_tilt = None
    rm_ddn = None
    if ddn_p.is_file():
        try:
            ddn_px = dds.read_level0(ddn_p.read_bytes())[..., :3].astype(np.float64)
            nrm = ng.rgb_to_normals(ddn_px)
            ddn_tilt = np.hypot(nrm[..., 0], nrm[..., 1])
            rm_ddn = regions.build(sm, slots, ddn_px.shape[1], ddn_px.shape[0], padding=0)
        except Exception:
            ddn_tilt = None

    for idx, sl in enumerate(slots):
        if sl.is_skin:
            continue
        rec: dict[str, Any] = {}
        if sp_px is not None and rm_sp is not None:
            mask = rm_sp.mask(idx)
            if mask.any():
                vals = sp_px[mask]
                med_r = float(np.median(vals[:, 0]))
                med_g = float(np.median(vals[:, 1]))
                med_b = float(np.median(vals[:, 2]))
                preset = "metal" if med_r > 0.22 else ("leather" if med_r > 0.08 else "cloth")
                rec.update({
                    "preset": preset,
                    "base": round(max(0.01, min(0.8, med_r * 0.55)), 3),
                    "reflection": round(max(0.0, min(1.0, med_g)), 3),
                    "shininess": round(max(0.05, min(1.0, med_b)), 3),
                })
        if ddn_tilt is not None and rm_ddn is not None:
            mask = rm_ddn.mask(idx)
            if mask.any():
                med_t = float(np.median(ddn_tilt[mask]))
                rec["normal_strength"] = round(max(0.4, min(2.0, med_t / 0.075)), 2)
        if rec:
            out[sl.name] = rec
    return out


def donor_heels(
    code: str,
    target: str = "aac35",
    *,
    refs_root: Path | None = None,
    db_path: Path | None = None,
) -> dict[str, float]:
    """Return per-variant heel heights for `code`: exact 1.2 DB values first, geometric .chr measurement fallback."""
    code = code.strip().lower()
    refs = refs_root or config.refs_dir()
    heels: dict[str, float] = dict(load_db_heels(db_path).get(code, {}))

    for race, rfolder in _RACE_FOLDERS.items():
        for g, gfolder in _GENDER_FOLDERS.items():
            v = f"{race}_{g}"
            if v in heels:
                continue
            for t in (target, "aac35" if target != "aac35" else "1.2"):
                chr_p = refs / t / "game/objects/characters" / rfolder / gfolder / "costume" / f"{v}_{code}" / f"{v}_{code}.chr"
                if chr_p.is_file():
                    heels[v] = measure_chr_heel(chr_p, v, t, refs)
                    break
    return heels


def donor_metadata(
    code: str,
    target: str = "aac35",
    *,
    refs_root: Path | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Return full auto-configuration metadata for donor `code`: display_name, heels, details, type_id, skin_kind_id, materials."""
    code = code.strip().lower()
    refs = refs_root or config.refs_dir()
    db_rec = load_db_metadata(db_path).get(code, {})
    heels = donor_heels(code, target, refs_root=refs, db_path=db_path)

    available_variants: list[str] = []
    for race, rfolder in _RACE_FOLDERS.items():
        for g, gfolder in _GENDER_FOLDERS.items():
            v = f"{race}_{g}"
            for t in (target, "aac35" if target != "aac35" else "1.2"):
                chr_p = refs / t / "game/objects/characters" / rfolder / gfolder / "costume" / f"{v}_{code}" / f"{v}_{code}.chr"
                if chr_p.is_file():
                    available_variants.append(v)
                    break

    materials = {
        "f": analyze_donor_materials(code, "f", target, refs_root=refs),
        "m": analyze_donor_materials(code, "m", target, refs_root=refs),
    }

    resolved_textures: dict[str, dict[str, str | None]] = {}
    has_skin_slot: dict[str, bool] = {}
    has_cut_slot: dict[str, bool] = {}
    for g in ("f", "m"):
        vdir = _find_nu_donor_dir(code, g, target, refs, require_chr=False)
        if vdir is not None:
            mtl_p = vdir / f"nu_{g}_{code}.mtl"
            tex = resolve_mtl_textures(mtl_p, refs, target)
            resolved_textures[g] = {k: str(p) if p else None for k, p in tex.items()}
            try:
                mf = mtl.parse(mtl_p)
                has_skin_slot[g] = any(s.is_skin for s in mf.submaterials)
                has_cut_slot[g] = any(s.shader.lower() == "cut" for s in mf.submaterials)
            except Exception:
                has_skin_slot[g] = False
                has_cut_slot[g] = False
        else:
            resolved_textures[g] = {"diffuse": None, "normal": None, "specular": None}
            has_skin_slot[g] = False
            has_cut_slot[g] = False

    return {
        "ok": True,
        "code": code,
        "display_name": db_rec.get("display_name", ""),
        "type_id": int(db_rec.get("type_id", 5)),
        "skin_kind_id": int(db_rec.get("skin_kind_id", 3)),
        "heels": heels,
        "details": dict(db_rec.get("details", {})),
        "available_variants": sorted(available_variants),
        "materials": materials,
        "resolved_textures": resolved_textures,
        "has_skin_slot": has_skin_slot,
        "has_cut_slot": has_cut_slot,
    }


def extract_donor(
    code: str,
    target: str = "aac35",
    *,
    refs_root: Path | None = None,
    pak_path: Path | None = None,
) -> dict[str, Any]:
    """Extract all variant meshes/LODs/.mtl/textures (and icons) for donor `code` into `refs/<target>/`."""
    code = code.strip().lower()
    refs = refs_root or config.refs_dir()
    tdir = refs / target
    tdir.mkdir(parents=True, exist_ok=True)

    pk_p = pak_path or config.pak_for(target)
    if pk_p is None or not Path(pk_p).is_file():
        raise FileNotFoundError(f"game_pak for {target!r} not found: {pk_p}")
    pk = pak.Pak(pk_p)

    # Extract all variant folders matching `_<code>/` in a single pak open
    pk.extract(f"_{code}/", tdir)

    # Best-effort extract UI icons if present
    for g in ("f", "m"):
        try:
            pk.extract(f"costume_set/nu_{g}_{code}.dds", tdir)
        except Exception:
            pass

    extracted_variants: list[str] = []
    files_count = 0
    for race, rfolder in _RACE_FOLDERS.items():
        for g, gfolder in _GENDER_FOLDERS.items():
            v = f"{race}_{g}"
            vdir = tdir / "game" / "objects" / "characters" / rfolder / gfolder / "costume" / f"{v}_{code}"
            if (vdir / f"{v}_{code}.chr").is_file():
                extracted_variants.append(v)
                files_count += sum(1 for p in vdir.iterdir() if p.is_file())

    if not extracted_variants:
        raise FileNotFoundError(f"Donor costume {code!r} not found in {target} pak")

    meta = donor_metadata(code, target, refs_root=refs)
    return {
        "ok": True,
        "code": code,
        "target": target,
        "extracted_variants": sorted(extracted_variants),
        "files_count": files_count,
        "heels": meta["heels"],
        "metadata": meta,
        "refs_dir": str(tdir),
    }
