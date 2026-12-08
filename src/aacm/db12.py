"""P4.5 1.2 database adapter: generates rows for the 6 costume tables + localized_texts (ids >= 9,000,000),
writes idempotent SQL for the server, applies to the loose client compact.sqlite3, and exports neutral JSON/CSV.
"""

from __future__ import annotations

import csv
import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from aacm import targets
from aacm.project import MIN_CUSTOM_ID, CostumeProject

# Race/gender model_id values from compact.sqlite3
MODEL_IDS: dict[str, int] = {
    "nu_m": 10, "nu_f": 11,
    "dw_m": 14, "dw_f": 15,
    "el_m": 16, "el_f": 17,
    "ha_m": 18, "ha_f": 19,
    "fe_m": 20, "fe_f": 21,
    "wa_m": 24, "wa_f": 25,
}

TABLE_ORDER = (
    "icons",
    "armor_assets",
    "item_assets",
    "item_armor_assets",
    "items",
    "item_armors",
    "item_cap_scale_forbids",
    "localized_texts",
)


def _check_id(name: str, value: int) -> None:
    if value < MIN_CUSTOM_ID:
        raise ValueError(f"{name}={value} must be >= {MIN_CUSTOM_ID} (decision D11)")


def build_rows(
    project: CostumeProject,
    target: str = "1.2",
    *,
    use_cdf: bool = False,
    sfx_variants: set[str] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Build exact 1.2-schema row dicts for all 7 tables from a CostumeProject."""
    t = targets.get_target(target)
    ids = project.ids
    _check_id("item_id", ids.item_id)
    _check_id("armor_asset_id", ids.armor_asset_id)
    _check_id("icon_id_f", ids.icon_id_f)
    _check_id("icon_id_m", ids.icon_id_m)
    _check_id("item_asset_id_start", ids.item_asset_id_start)

    code = project.code
    icons = [
        {"id": ids.icon_id_f, "filename": f"costume_set/nu_f_{code}.dds", "name": f"{project.name} (F)"},
        {"id": ids.icon_id_m, "filename": f"costume_set/nu_m_{code}.dds", "name": f"{project.name} (M)"},
    ]

    armor_assets = [
        {"id": ids.armor_asset_id, "name": code, "slot_type_id": 31, "default_asset_id": 0},
    ]

    item_assets: list[dict[str, Any]] = []
    item_armor_assets: list[dict[str, Any]] = []
    asset_id = ids.item_asset_id_start
    for v in t.variants:
        vc = project.variants.get(v.prefix)
        if vc is None or not vc.enabled:
            continue
        ext = "cdf" if (use_cdf or (sfx_variants is not None and v.prefix in sfx_variants)) else "chr"
        chr_rel = f"{v.folder[5:]}/costume/{v.prefix}_{code}/{v.prefix}_{code}.{ext}"
        item_assets.append({
            "id": asset_id,
            "model_id": MODEL_IDS[v.prefix],
            "path": chr_rel,
            "detail": int(vc.detail),
            "attachment_offset_pos_x": 0.0,
            "attachment_offset_pos_y": 0.0,
            "attachment_offset_pos_z": 0.0,
            "attachment_offset_rot_x": 0.0,
            "attachment_offset_rot_y": 0.0,
            "attachment_offset_rot_z": 0.0,
            "heel_offset_height": float(vc.heel_offset_height),
            "hinge_idx": -1,
            "hinge_limit": 0.0,
            "hinge_damping": 0.0,
            "allow_mirror": "f",
            "default_anim": "",
            "more_asset_id": None,
            "name_tag_offset_height": 0.0,
        })
        item_armor_assets.append({
            "id": asset_id,
            "armor_asset_id": ids.armor_asset_id,
            "asset_id": asset_id,
        })
        asset_id += 1

    active_genders = {
        v.gender for v in t.variants
        if (vc := project.variants.get(v.prefix)) is not None and vc.enabled
    }
    char_gender_id = 1 if active_genders == {"m"} else (2 if active_genders == {"f"} else 0)

    items = [{
        "id": ids.item_id,
        "name": project.name,
        "category_id": 10,
        "level": 1,
        "description": project.description,
        "price": 10,
        "refund": 10,
        "bind_id": 2,
        "pickup_limit": 0,
        "max_stack_size": 1,
        "icon_id": ids.icon_id_f,
        "sellable": "t",
        "use_skill_id": 0,
        "use_skill_as_reagent": "f",
        "impl_id": 2,
        "pickup_sound_id": 72,
        "milestone_id": 12,
        "buff_id": 0,
        "gradable": "f",
        "loot_multi": "f",
        "loot_quest_id": 0,
        "notify_ui": "t",
        "use_or_equipment_sound_id": 354,
        "honor_price": 0,
        "exp_abs_lifetime": 0,
        "exp_online_lifetime": 0,
        "exp_date": None,
        "specialty_zone_id": None,
        "level_requirement": 0,
        "comment": f"aacm:{code}",
        "auction_a_category_id": 5,
        "auction_b_category_id": None,
        "auction_c_category_id": None,
        "level_limit": 0,
        "fixed_grade": 3,
        "disenchantable": "f",
        "living_point_price": 0,
        "actability_group_id": None,
        "actability_requirement": 0,
        "grade_enchantable": "f",
        "char_gender_id": char_gender_id,
        "one_time_sale": "f",
        "limited_sale_count": 0,
        "male_icon_id": ids.icon_id_m,
        "over_icon_id": None,
        "translate": "t",
        "auto_register_to_actionbar": "f",
    }]

    item_armors = [{
        "id": ids.item_id,
        "item_id": ids.item_id,
        "slot_type_id": 31,
        "type_id": int(project.type_id),
        "base_enchantable": "f" if project.non_temperable else "t",
        "asset_id": ids.armor_asset_id,
        "mod_set_id": None,
        "eiset_id": None,
        "or_unit_reqs": "f",
        "repairable": "f",
        "durability_multiplier": 100,
        "base_equipment": "t",
        "recharge_buff_id": None,
        "charge_lifetime": 0,
        "charge_count": 0,
        "useAsStat": "t",
        "skin_kind_id": int(project.skin_kind_id),
        "equip_only_has_armor_visual": "f",
        "no_visual_error_message": "",
    }]

    loc_base = MIN_CUSTOM_ID + (ids.item_id - MIN_CUSTOM_ID) * 2

    def _loc_row(row_id: int, col: str, default_val: str) -> dict[str, Any]:
        def _lang(lang: str) -> str:
            return project.localized.get(lang, {}).get(col, default_val)

        return {
            "id": row_id,
            "tbl_name": "items",
            "tbl_column_name": col,
            "idx": ids.item_id,
            "ko": _lang("ko"), "ko_ver": 1,
            "en_us": _lang("en_us"), "en_us_ver": 1,
            "zh_cn": _lang("zh_cn"), "zh_cn_ver": 0,
            "ja": _lang("ja"), "ja_ver": 0,
            "ru": _lang("ru"), "ru_ver": 0,
            "zh_tw": _lang("zh_tw"), "zh_tw_ver": 0,
            "de": _lang("de"), "de_ver": 1,
            "fr": _lang("fr"), "fr_ver": 1,
        }

    localized_texts = [
        _loc_row(loc_base, "name", project.name),
        _loc_row(loc_base + 1, "description", project.description),
    ]

    item_cap_scale_forbids = (
        [{"id": ids.item_id, "name": project.name, "item_id": ids.item_id}]
        if project.non_temperable
        else []
    )

    return {
        "icons": icons,
        "armor_assets": armor_assets,
        "item_assets": item_assets,
        "item_armor_assets": item_armor_assets,
        "items": items,
        "item_armors": item_armors,
        "item_cap_scale_forbids": item_cap_scale_forbids,
        "localized_texts": localized_texts,
    }


def _sql_literal(v: Any) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, (int, float)):
        return repr(v)
    return "'" + str(v).replace("'", "''") + "'"


def to_sql(rows: dict[str, list[dict[str, Any]]]) -> str:
    """Render idempotent SQL for all 7 tables (explicit DELETE before INSERT, since compact.sqlite3 omits PKs)."""
    lines = ["BEGIN TRANSACTION;"]
    for table in TABLE_ORDER:
        trows = rows.get(table, [])
        if not trows:
            continue
        ids = [row["id"] for row in trows if "id" in row]
        if ids:
            lines.append(f"DELETE FROM {table} WHERE id IN ({', '.join(str(i) for i in ids)});")
        for row in trows:
            cols = ", ".join(row.keys())
            vals = ", ".join(_sql_literal(v) for v in row.values())
            lines.append(f"INSERT INTO {table} ({cols}) VALUES ({vals});")
    lines.append("COMMIT;")
    return "\n".join(lines) + "\n"


def to_delete_sql(rows: dict[str, list[dict[str, Any]]]) -> str:
    """Render rollback SQL deleting every row created by `rows`."""
    lines = ["BEGIN TRANSACTION;"]
    for table in reversed(TABLE_ORDER):
        ids = [row["id"] for row in rows.get(table, [])]
        if ids:
            lines.append(f"DELETE FROM {table} WHERE id IN ({', '.join(str(i) for i in ids)});")
    lines.append("COMMIT;")
    return "\n".join(lines) + "\n"


def apply_sqlite(db_path: str | Path, rows: dict[str, list[dict[str, Any]]], *, backup: bool = True) -> Path | None:
    """Apply `rows` to a SQLite compact.sqlite3 file (creates a one-time .aacm-bak backup if requested)."""
    p = Path(db_path)
    bak: Path | None = None
    if backup:
        bak = Path(str(p) + ".aacm-bak")
        if not bak.exists():
            shutil.copy2(p, bak)
    con = sqlite3.connect(p)
    try:
        con.executescript(to_sql(rows))
    finally:
        con.close()
    return bak


def remove_sqlite(db_path: str | Path, rows: dict[str, list[dict[str, Any]]]) -> None:
    """Remove `rows` from a SQLite compact.sqlite3 file."""
    con = sqlite3.connect(db_path)
    try:
        con.executescript(to_delete_sql(rows))
    finally:
        con.close()


def export_neutral(rows: dict[str, list[dict[str, Any]]], out_dir: str | Path) -> list[Path]:
    """Write rows.json plus one CSV per table (for AAClassic admin handoff)."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    js_path = out / "rows.json"
    js_path.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    written.append(js_path)

    for table in TABLE_ORDER:
        trows = rows.get(table, [])
        if not trows:
            continue
        csv_path = out / f"{table}.csv"
        with csv_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(trows[0].keys()))
            writer.writeheader()
            writer.writerows(trows)
        written.append(csv_path)
    return written
