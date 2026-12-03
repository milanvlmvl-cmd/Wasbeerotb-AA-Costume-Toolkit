"""Two-way sync between Blender Scene.aacm properties and costume.json."""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
from typing import Any

from .props import ALL_VARIANTS

_SYNC_DEPTH = 0


def is_syncing() -> bool:
    return _SYNC_DEPTH > 0


@contextlib.contextmanager
def suppress_sync():
    global _SYNC_DEPTH
    _SYNC_DEPTH += 1
    try:
        yield
    finally:
        _SYNC_DEPTH -= 1


def ensure_variant_rows(props) -> None:
    """Ensure all 12 ArcheAge variant rows exist in `props.variants`."""
    existing = {v.prefix for v in props.variants}
    for prefix, label, gender, in_12 in ALL_VARIANTS:
        if prefix not in existing:
            row = props.variants.add()
            row.prefix = prefix
            row.label = label
            row.gender = gender
            row.in_12 = in_12
            row.enabled = in_12
            row.donor = "sk_library001"
            row.heel_offset_height = 0.0
            row.detail = 0xE000
            row.hidden_parts_json = "[]"
            row.mesh_dirty = False
            row.status = "empty"


def _gender_props(props, g: str):
    return props.gender_f if g == "f" else props.gender_m


def _parse_hidden_parts(raw: str) -> list[int]:
    if not raw:
        return []
    try:
        vals = json.loads(raw)
        if isinstance(vals, list):
            return [int(x) for x in vals]
    except Exception:
        pass
    return []


def _gender_to_dict(gp, existing_gd: dict[str, Any] | None = None) -> dict[str, Any]:
    region_strength: dict[str, float] = {}
    spec_regions: dict[str, dict[str, Any]] = {}
    for slot in gp.slots:
        if slot.is_skin or slot.is_cut or slot.shader == "Cut":
            continue
        region_strength[slot.name] = round(float(slot.normal_strength), 4)
        spec_regions[slot.name] = {
            "preset": slot.preset,
            "base": round(float(slot.base), 4),
            "diffuse_amount": round(float(slot.diffuse_amount), 4),
            "gamma": round(float(slot.gamma), 4),
            "cavity": round(float(slot.cavity), 4),
            "tint": round(float(slot.tint), 4),
            "reflection": round(float(slot.reflection), 4),
            "shininess": round(float(slot.spec_shininess), 4),
            "split": False if slot.shader == "Cloth" else bool(slot.split_gloss),
            "use_glossz": False if slot.shader == "Cloth" else bool(slot.use_glossz),
        }

    # Preserve existing per-region normal/spec overrides if gp.slots is empty (e.g. partial UI load)
    ex_n = (existing_gd or {}).get("normal", {})
    ex_s = (existing_gd or {}).get("specular", {})
    if not gp.slots:
        if not region_strength and isinstance(ex_n.get("region_strength"), dict):
            region_strength = dict(ex_n["region_strength"])
        if not spec_regions and isinstance(ex_s.get("regions"), dict):
            spec_regions = dict(ex_s["regions"])

    default_spec = next(
        iter(spec_regions.values()),
        ex_s.get("default")
        if (not gp.slots and isinstance(ex_s.get("default"), dict))
        else {
            "preset": "cloth",
            "base": 0.04,
            "diffuse_amount": 0.3,
            "gamma": 1.0,
            "cavity": 0.5,
            "tint": 0.0,
            "reflection": 0.0,
            "shininess": 0.2,
            "split": None,
            "use_glossz": None,
        },
    )

    return {
        "diffuse": gp.diffuse or None,
        "icon": gp.icon or None,
        "template_mtl": gp.template_mtl or None,
        "dye_mask": gp.dye_mask or None,
        "material_id_map": gp.material_id_map or None,
        "normal": {
            "bypass": {
                "path": gp.ddn_bypass_path or None,
                "flip_green": bool(gp.ddn_bypass_flip_green),
                "strength": round(float(gp.ddn_bypass_strength), 4),
            },
            "bake": {
                "enabled": bool(gp.ddn_bake_enabled),
                "path": gp.ddn_bake_path or None,
                "strength": round(float(gp.ddn_bake_strength), 4),
            },
            "height": {
                "enabled": bool(gp.ddn_height_enabled),
                "path": gp.ddn_height_path or None,
                "strength": round(float(gp.ddn_height_strength), 4),
                "blur": round(float(gp.ddn_height_blur), 4),
                "invert": bool(gp.ddn_height_invert),
            },
            "diffuse": {
                "enabled": bool(gp.ddn_diffuse_enabled),
                "fine": round(float(gp.ddn_diffuse_fine), 4),
                "medium": round(float(gp.ddn_diffuse_medium), 4),
                "large": round(float(gp.ddn_diffuse_large), 4),
                "blur": round(float(gp.ddn_diffuse_blur), 4),
                "contrast": round(float(gp.ddn_diffuse_contrast), 4),
                "invert": bool(gp.ddn_diffuse_invert),
                "ignore_colour_edges": round(float(gp.ddn_diffuse_ignore_colour), 4),
                "strength": round(float(gp.ddn_diffuse_strength), 4),
            },
            "override": {
                "enabled": bool(gp.ddn_override_enabled),
                "path": gp.ddn_override_path or None,
                "opacity": round(float(gp.ddn_override_opacity), 4),
            },
            "region_strength": region_strength,
            "padding": 12,
            "seam_fade": 3,
        },
        "specular": {
            "bypass": {
                "path": gp.sp_bypass_path or None,
                "spec_path": gp.sp_bypass_r or None,
                "reflection_path": gp.sp_bypass_g or None,
                "shininess_path": gp.sp_bypass_b or None,
            },
            "default": default_spec,
            "regions": spec_regions,
            "override": {
                "enabled": bool(gp.sp_override_enabled),
                "path": gp.sp_override_path or None,
                "mode": gp.sp_override_mode,
                "opacity": round(float(gp.sp_override_opacity), 4),
            },
            "padding": 8,
            "full_res": bool(gp.sp_full_res),
        },
    }


def _load_gender_dict(gp, gd: dict[str, Any], base_dir: Path | None = None) -> None:
    gp.diffuse = gd.get("diffuse") or ""
    gp.icon = gd.get("icon") or ""
    gp.template_mtl = gd.get("template_mtl") or ""
    gp.dye_mask = gd.get("dye_mask") or ""
    gp.material_id_map = gd.get("material_id_map") or ""
    gp.mtl_dirty = False
    gp.last_tilt_median = 0.0
    gp.last_preview_warnings = ""

    # Populate slots from template_mtl if it exists on disk so reopening a project preserves slots & sliders
    if gp.template_mtl:
        tpl_p = Path(gp.template_mtl)
        if not tpl_p.is_absolute() and base_dir is not None:
            tpl_p = (base_dir / tpl_p).resolve()
        if tpl_p.is_file():
            try:
                from . import material_ops
                material_ops.load_slots_from_mtl_file(gp, tpl_p)
            except Exception:
                pass

    n = gd.get("normal", {})
    nb = n.get("bypass", {})
    gp.ddn_bypass_path = nb.get("path") or ""
    gp.ddn_bypass_flip_green = bool(nb.get("flip_green", False))
    gp.ddn_bypass_strength = float(nb.get("strength", 1.0))

    nk = n.get("bake", {})
    gp.ddn_bake_enabled = bool(nk.get("enabled", True))
    gp.ddn_bake_path = nk.get("path") or ""
    gp.ddn_bake_strength = float(nk.get("strength", 1.0))

    nh = n.get("height", {})
    gp.ddn_height_enabled = bool(nh.get("enabled", True))
    gp.ddn_height_path = nh.get("path") or ""
    gp.ddn_height_strength = float(nh.get("strength", 4.0))
    gp.ddn_height_blur = float(nh.get("blur", 0.0))
    gp.ddn_height_invert = bool(nh.get("invert", False))

    nd = n.get("diffuse", {})
    gp.ddn_diffuse_enabled = bool(nd.get("enabled", True))
    gp.ddn_diffuse_fine = float(nd.get("fine", 0.6))
    gp.ddn_diffuse_medium = float(nd.get("medium", 0.3))
    gp.ddn_diffuse_large = float(nd.get("large", 0.0))
    gp.ddn_diffuse_blur = float(nd.get("blur", 0.5))
    gp.ddn_diffuse_contrast = float(nd.get("contrast", 1.0))
    gp.ddn_diffuse_invert = bool(nd.get("invert", False))
    gp.ddn_diffuse_ignore_colour = float(nd.get("ignore_colour_edges", 0.7))
    gp.ddn_diffuse_strength = float(nd.get("strength", 1.8))

    no = n.get("override", {})
    gp.ddn_override_enabled = bool(no.get("enabled", True))
    gp.ddn_override_path = no.get("path") or ""
    gp.ddn_override_opacity = float(no.get("opacity", 1.0))

    s = gd.get("specular", {})
    sb = s.get("bypass", {})
    gp.sp_bypass_path = sb.get("path") or ""
    gp.sp_bypass_r = sb.get("spec_path") or ""
    gp.sp_bypass_g = sb.get("reflection_path") or ""
    gp.sp_bypass_b = sb.get("shininess_path") or ""

    so = s.get("override", {})
    gp.sp_override_enabled = bool(so.get("enabled", True))
    gp.sp_override_path = so.get("path") or ""
    gp.sp_override_mode = so.get("mode", "normal")
    gp.sp_override_opacity = float(so.get("opacity", 1.0))
    gp.sp_full_res = bool(s.get("full_res", False))

    # Sync per-region normal/specular values onto existing slots if any
    reg_str = n.get("region_strength", {})
    reg_sp = s.get("regions", {})
    for slot in gp.slots:
        if slot.name in reg_str:
            slot.normal_strength = float(reg_str[slot.name])
        if slot.name in reg_sp:
            rs = reg_sp[slot.name]
            slot.preset = rs.get("preset", "cloth")
            slot.base = float(rs.get("base", 0.04))
            slot.diffuse_amount = float(rs.get("diffuse_amount", 0.3))
            slot.gamma = float(rs.get("gamma", 1.0))
            slot.cavity = float(rs.get("cavity", 0.5))
            slot.tint = float(rs.get("tint", 0.0))
            slot.reflection = float(rs.get("reflection", 0.0))
            slot.spec_shininess = float(rs.get("shininess", 0.2))
            if rs.get("split") is not None:
                slot.split_gloss = bool(rs["split"])
            if rs.get("use_glossz") is not None:
                slot.use_glossz = bool(rs["use_glossz"])


def scene_to_dict(scene) -> dict[str, Any]:
    """Serialize `scene.aacm` into a `costume.json`-compatible dict."""
    p = scene.aacm
    ensure_variant_rows(p)

    # Preserve fields we don't edit directly if file already exists
    existing: dict[str, Any] = {}
    if p.costume_json and Path(p.costume_json).is_file():
        try:
            existing = json.loads(Path(p.costume_json).read_text(encoding="utf-8"))
        except Exception:
            existing = {}

    targets: list[str] = []
    if p.target_12:
        targets.append("1.2")
    if p.target_aac35:
        targets.append("aac35")

    variants: dict[str, Any] = {}
    for v in p.variants:
        v_dict: dict[str, Any] = {
            "mesh": v.mesh or None,
            "lod1": v.lod1 or None,
            "lod2": v.lod2 or None,
            "donor": v.donor or "sk_library001",
            "heel_offset_height": round(float(v.heel_offset_height), 4),
            "detail": int(v.detail),
            "enabled": bool(v.enabled),
        }
        hidden = _parse_hidden_parts(v.hidden_parts_json)
        if hidden:
            v_dict["hidden_parts"] = hidden
        variants[v.prefix] = v_dict

    ex_existing = existing.get("extras", {})
    ex_genders = existing.get("genders", {})
    hood_meshes = dict(ex_existing.get("hood", {}).get("meshes", {}))
    for v in p.variants:
        hm = v.hood_mesh or ""
        if hm:
            hood_meshes[v.prefix] = hm
        else:
            hood_meshes.pop(v.prefix, None)

    colour_list = []
    if len(p.colour_variants) > 0:
        for cv in p.colour_variants:
            if not (cv.suffix or "").strip():
                continue
            colour_list.append({
                "suffix": cv.suffix.strip().lstrip("_"),
                "diffuse_f": cv.diffuse_f or None,
                "diffuse_m": cv.diffuse_m or None,
                "name": cv.name or None,
            })
    elif ex_existing.get("colour_variants"):
        colour_list = list(ex_existing.get("colour_variants", []))

    localized = dict(existing.get("localized", {}))
    if p.name or p.description:
        localized["en_us"] = {"name": p.name, "description": p.description}
    for lang, n_attr, d_attr in (
        ("de", "loc_de_name", "loc_de_desc"),
        ("fr", "loc_fr_name", "loc_fr_desc"),
        ("ko", "loc_ko_name", "loc_ko_desc"),
    ):
        lv_n = getattr(p, n_attr).strip()
        lv_d = getattr(p, d_attr).strip()
        if lv_n or lv_d:
            localized[lang] = {"name": lv_n or p.name, "description": lv_d or p.description}
        elif lang in localized:
            localized.pop(lang, None)

    return {
        "code": p.code,
        "name": p.name,
        "description": p.description,
        "schema_version": existing.get("schema_version", 1),
        "localized": localized,
        "ids": {
            "item_id": int(p.item_id),
            "armor_asset_id": int(p.armor_asset_id),
            "icon_id_f": int(p.icon_id_f),
            "icon_id_m": int(p.icon_id_m),
            "item_asset_id_start": int(p.item_asset_id_start),
        },
        "targets": targets,
        "strict": bool(p.strict),
        "non_temperable": bool(p.non_temperable),
        "type_id": int(p.type_id),
        "skin_kind_id": int(p.skin_kind_id),
        "genders": {
            "f": _gender_to_dict(p.gender_f, ex_genders.get("f")),
            "m": _gender_to_dict(p.gender_m, ex_genders.get("m")),
        },
        "variants": variants,
        "lods": {
            "enabled": bool(p.lods_enabled),
            "lod1_ratio": round(float(p.lod1_ratio), 4),
            "lod2_ratio": round(float(p.lod2_ratio), 4),
        },
        "extras": {
            "dyeing": bool(p.extras_dyeing),
            "colour_variants": colour_list,
            "hood": {
                "enabled": bool(p.extras_hood),
                "meshes": hood_meshes,
            },
        },
    }


def save_to_json(scene, path: str | Path | None = None) -> Path:
    """Write `scene.aacm` to `costume.json`."""
    p = scene.aacm
    target = Path(path or p.costume_json).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    data = scene_to_dict(scene)
    target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    with suppress_sync():
        p.costume_json = str(target)
    return target


def load_from_json(scene, path: str | Path) -> dict[str, Any]:
    """Read `costume.json` into `scene.aacm` without triggering recursive saves."""
    src = Path(path).resolve()
    data = json.loads(src.read_text(encoding="utf-8"))
    p = scene.aacm
    with suppress_sync():
        p.costume_json = str(src)
        p.code = data.get("code", "")
        p.name = data.get("name", "")
        p.description = data.get("description", "")
        tlist = data.get("targets", ["1.2", "aac35"])
        p.target_12 = "1.2" in tlist
        p.target_aac35 = "aac35" in tlist
        p.strict = bool(data.get("strict", False))
        p.non_temperable = bool(data.get("non_temperable", True))
        p.type_id = int(data.get("type_id", 5))
        p.skin_kind_id = int(data.get("skin_kind_id", 3))

        ids = data.get("ids", {})
        p.item_id = int(ids.get("item_id", 9_000_001))
        p.armor_asset_id = int(ids.get("armor_asset_id", 9_000_001))
        p.icon_id_f = int(ids.get("icon_id_f", 9_000_001))
        p.icon_id_m = int(ids.get("icon_id_m", 9_000_002))
        p.item_asset_id_start = int(ids.get("item_asset_id_start", 9_000_001))

        lods = data.get("lods", {})
        p.lods_enabled = bool(lods.get("enabled", True))
        p.lod1_ratio = float(lods.get("lod1_ratio", 0.60))
        p.lod2_ratio = float(lods.get("lod2_ratio", 0.30))

        ex = data.get("extras", {})
        p.extras_dyeing = bool(ex.get("dyeing", False))
        p.extras_hood = bool(ex.get("hood", {}).get("enabled", False))
        hood_meshes = ex.get("hood", {}).get("meshes", {}) or {}
        p.colour_variants.clear()
        for cv in ex.get("colour_variants", []) or []:
            item = p.colour_variants.add()
            item.suffix = str(cv.get("suffix") or "v100")
            item.name = str(cv.get("name") or "")
            item.diffuse_f = str(cv.get("diffuse_f") or "")
            item.diffuse_m = str(cv.get("diffuse_m") or "")

        loc = data.get("localized", {}) or {}
        for lang, n_attr, d_attr in (
            ("de", "loc_de_name", "loc_de_desc"),
            ("fr", "loc_fr_name", "loc_fr_desc"),
            ("ko", "loc_ko_name", "loc_ko_desc"),
        ):
            setattr(p, n_attr, str((loc.get(lang) or {}).get("name") or ""))
            setattr(p, d_attr, str((loc.get(lang) or {}).get("description") or ""))

        ensure_variant_rows(p)
        v_map = data.get("variants", {})
        detail_rev = {0xE000: "0xE000", 0xF000: "0xF000", 0xE800: "0xE800"}
        for row in p.variants:
            vc = v_map.get(row.prefix)
            if vc is not None:
                row.mesh = vc.get("mesh") or ""
                row.lod1 = vc.get("lod1") or ""
                row.lod2 = vc.get("lod2") or ""
                row.hood_mesh = str(hood_meshes.get(row.prefix) or "")
                row.donor = vc.get("donor", "sk_library001")
                row.heel_offset_height = float(vc.get("heel_offset_height", 0.0))
                row.detail = int(vc.get("detail", 0xE000))
                row.detail_preset = detail_rev.get(row.detail, "CUSTOM")
                row.enabled = bool(vc.get("enabled", True))
                row.hidden_parts_json = json.dumps([int(x) for x in (vc.get("hidden_parts") or [])])
                row.mesh_dirty = False
                mesh_path = Path(row.mesh) if row.mesh else None
                if mesh_path and not mesh_path.is_absolute():
                    mesh_path = src.parent / mesh_path
                row.status = "ready" if (mesh_path and mesh_path.is_file()) else "empty"
            else:
                row.hood_mesh = ""
                row.hidden_parts_json = "[]"
                row.mesh_dirty = False
                row.enabled = False
                row.status = "empty"

        genders = data.get("genders", {})
        for g in ("f", "m"):
            if g in genders:
                _load_gender_dict(_gender_props(p, g), genders[g], base_dir=src.parent)
            else:
                _gender_props(p, g).slots.clear()

        p.last_status = f"Loaded {src.name}"
    return data


def on_property_updated(scene) -> None:
    """Called by Blender property update callbacks to persist changes to costume.json."""
    if is_syncing():
        return
    p = scene.aacm
    if p.auto_sync and p.costume_json:
        try:
            save_to_json(scene)
        except Exception as exc:
            with suppress_sync():
                p.last_status = f"Sync error: {exc}"
