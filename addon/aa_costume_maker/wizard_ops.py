"""P5.10 'Start from Existing Costume' wizard + browseable AAClassic Donor Browser with full auto-config."""

from __future__ import annotations

from pathlib import Path

import bpy
from bpy.props import BoolProperty, StringProperty

from . import cli_bridge, material_ops, scene_ops, sync, variant_ops

DONOR_HEELS: dict[str, dict[str, float]] = {
    "sk_library001": {
        "nu_f": 0.09, "el_f": 0.08, "ha_f": 0.05, "fe_f": 0.045,
        "nu_m": 0.03, "el_m": 0.03, "ha_m": 0.03, "fe_m": 0.0,
        "dw_f": 0.04, "dw_m": 0.02, "wa_f": 0.06, "wa_m": 0.02,
    },
}

# Optional fallback directory configured via `icons_dir` in aacm.local.json.
DEFAULT_ICONS_DIR: Path | None = None


def _find_donor_dir(refs: Path, vfolder: str, prefix: str, donor: str, preferred_targets: tuple[str, ...]) -> tuple[Path | None, str]:
    for t in preferred_targets:
        d = refs / t / vfolder / "costume" / f"{prefix}_{donor}"
        if (d / f"{prefix}_{donor}.chr").is_file() or (d / f"{prefix}_{donor}.mtl").is_file():
            return d, t
    return None, preferred_targets[0]


def autofill_from_donor(
    scene,
    donor: str = "sk_library001",
    *,
    refs_dir: Path | None = None,
    donor_target: str = "1.2",
    metadata_override: dict | None = None,
    executable: str = "",
    populate_meshes: bool = True,
    overwrite_diffuse: bool = False,
    overwrite_meshes: bool = False,
) -> dict:
    """Auto-fill heels, detail flags, type/skin_kind IDs, single-gender enablement, .mtl, slots, analyzed material sliders, icons, and meshes."""
    p = scene.aacm
    sync.ensure_variant_rows(p)
    refs = refs_dir or cli_bridge.find_refs_dir()

    # Fetch full auto-config metadata (DB display_name/heels/detail/type_id/skin_kind_id + geometric heels + analyzed _sp/_ddn)
    meta = dict(metadata_override) if metadata_override else {}
    if not meta:
        mres = cli_bridge.donors_metadata(donor, donor_target, refs_dir=str(refs), executable=executable)
        if mres.ok and isinstance(mres.data, dict) and mres.data.get("ok"):
            meta = mres.data

    heels: dict[str, float] = dict(DONOR_HEELS.get(donor, {}))
    heels.update({k: float(v) for k, v in meta.get("heels", {}).items()})
    details: dict[str, int] = {k: int(v) for k, v in meta.get("details", {}).items()}
    mat_analysis: dict[str, dict] = meta.get("materials", {})

    with sync.suppress_sync():
        if "type_id" in meta:
            p.type_id = int(meta["type_id"])
        if "skin_kind_id" in meta:
            p.skin_kind_id = int(meta["skin_kind_id"])

    target_order = (donor_target, "aac35" if donor_target != "aac35" else "1.2")

    filled_genders: list[str] = []
    for g, gfolder in (("f", "female"), ("m", "male")):
        gp = p.gender_f if g == "f" else p.gender_m
        vfolder = f"game/objects/characters/nuian/{gfolder}"
        donor_dir, used_t = _find_donor_dir(refs, vfolder, f"nu_{g}", donor, target_order)
        if donor_dir is None:
            continue
        mtl_p = donor_dir / f"nu_{g}_{donor}.mtl"
        df_p = donor_dir / f"nu_{g}_{donor}_df.dds"
        icon_candidates = [
            refs / used_t / "game/ui/icon/costume_set" / f"nu_{g}_{donor}.dds",
        ]
        icons_cfg = cli_bridge.find_icons_dir() or DEFAULT_ICONS_DIR
        if icons_cfg is not None:
            icon_candidates.append(icons_cfg / f"nu_{g}_{donor}.dds")
        icon_p = next((c for c in icon_candidates if c.is_file()), None)

        with sync.suppress_sync():
            if mtl_p.is_file():
                gp.template_mtl = variant_ops.make_relative_to_project(scene, mtl_p)
                material_ops.load_slots_from_mtl_file(gp, mtl_p)
                filled_genders.append(g)
                # Apply auto-analyzed normal & specular sliders from donor's original _ddn/_sp
                g_mat = mat_analysis.get(g, {})
                for slot in gp.slots:
                    if slot.is_skin:
                        continue
                    rec = g_mat.get(slot.name)
                    if rec:
                        if "preset" in rec:
                            slot.preset = rec["preset"]
                        if "base" in rec:
                            slot.base = float(rec["base"])
                        if "reflection" in rec:
                            slot.reflection = float(rec["reflection"])
                        if "shininess" in rec:
                            slot.spec_shininess = float(rec["shininess"])
                        if "normal_strength" in rec:
                            slot.normal_strength = float(rec["normal_strength"])
            if df_p.is_file() and (overwrite_diffuse or not gp.diffuse):
                gp.diffuse = variant_ops.make_relative_to_project(scene, df_p)
            if icon_p is not None and (overwrite_diffuse or not gp.icon):
                gp.icon = variant_ops.make_relative_to_project(scene, icon_p)

    filled_variants = 0
    with sync.suppress_sync():
        for row in p.variants:
            pref_t = "aac35" if (donor_target == "aac35" or not row.in_12) else scene_ops.pick_target_for_variant(scene, row.prefix)
            order = (pref_t, "aac35" if pref_t != "aac35" else "1.2")
            vfolder = scene_ops.variant_folder(row.prefix)
            vdir, _ = _find_donor_dir(refs, vfolder, row.prefix, donor, order)
            chr_p = (vdir / f"{row.prefix}_{donor}.chr") if vdir else None
            row.donor = donor
            if row.prefix in heels:
                row.heel_offset_height = heels[row.prefix]
            if row.prefix in details:
                row.detail = details[row.prefix]
            if populate_meshes and chr_p and chr_p.is_file():
                if overwrite_meshes or not row.mesh:
                    row.mesh = variant_ops.make_relative_to_project(scene, chr_p)
                row.enabled = row.in_12 or p.target_aac35
                if row.enabled:
                    row.status = "ready"
                    filled_variants += 1
            elif populate_meshes and (chr_p is None or not chr_p.is_file()):
                # Auto-disable variants this donor doesn't support (e.g. single-gender costumes)
                row.enabled = False
                row.status = "empty"

    if p.costume_json:
        sync.save_to_json(scene)
    disp = f" ({meta['display_name']})" if meta.get("display_name") else ""
    p.last_status = f"Auto-filled {donor}{disp} ({filled_variants}v)"
    return {
        "donor": donor,
        "display_name": meta.get("display_name", ""),
        "filled_genders": filled_genders,
        "filled_variants": filled_variants,
    }


class AACM_UL_donors(bpy.types.UIList):
    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        query = (context.scene.aacm.donor_search or "").strip().lower()
        if not query:
            return [self.bitflag_filter_item] * len(items), []
        flags = [
            self.bitflag_filter_item
            if (query in it.code.lower() or query in (it.display_name or "").lower())
            else 0
            for it in items
        ]
        return flags, []

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        from . import live_preview

        row = layout.row(align=True)
        icon_id = 0
        if item.cached:
            icon_p = live_preview.find_donor_icon_path(item.code)
            icon_id = live_preview.get_image_icon_id(icon_p)
        if icon_id:
            row.label(text="", icon_value=icon_id)
        else:
            row.label(text="", icon="CHECKMARK" if item.cached else "PACKAGE")
        label = f"{item.display_name} ({item.code})" if item.display_name else item.code
        row.label(text=label)
        g_str = ("F" if item.has_f else "") + ("/" if (item.has_f and item.has_m) else "") + ("M" if item.has_m else "")
        row.label(text=f"{item.variant_count}v · {g_str}")


class AACM_OT_refresh_donors(bpy.types.Operator):
    bl_idname = "aacm.refresh_donors"
    bl_label = "Load AAClassic Donor List"
    bl_description = "Load all sk_* donor costumes from the read-only AAClassic game_pak copy (cached in donors.json)"

    target: StringProperty(name="Source Target", default="aac35")
    force_rescan: BoolProperty(name="Rescan Pak", default=False)

    def execute(self, context):
        p = context.scene.aacm
        addon = context.preferences.addons.get(__package__)
        exe = addon.preferences.aacm_executable if addon else ""
        refs_cfg = addon.preferences.refs_dir if addon else ""
        res = cli_bridge.donors_list(self.target, refresh=self.force_rescan, refs_dir=refs_cfg, executable=exe)
        if not res.ok or not isinstance(res.data, dict) or not res.data.get("ok"):
            err = (res.data or {}).get("error") if isinstance(res.data, dict) else (res.stderr or res.stdout)
            self.report({"ERROR"}, f"Failed to load donor list: {err}")
            return {"CANCELLED"}

        p.donors.clear()
        for entry in res.data.get("donors", []):
            it = p.donors.add()
            it.code = entry["code"]
            it.display_name = entry.get("display_name", "")
            it.variant_count = int(entry.get("variant_count", 0))
            it.has_f = bool(entry.get("has_f", False))
            it.has_m = bool(entry.get("has_m", False))
            it.cached = bool(entry.get("cached", False))
            it.target_src = entry.get("target", self.target)
        p.active_donor_index = 0
        p.last_status = f"Loaded {len(p.donors)} donors ({self.target})"
        self.report({"INFO"}, f"Loaded {len(p.donors)} donor costumes from {self.target}")
        return {"FINISHED"}


class AACM_OT_use_selected_donor(bpy.types.Operator):
    bl_idname = "aacm.use_selected_donor"
    bl_label = "Extract & Auto-Fill Donor"
    bl_description = "Extract the selected donor costume from the read-only AAClassic pak (if needed) and auto-fill the project"

    donor_code: StringProperty(name="Donor Code", default="")
    overwrite_existing: BoolProperty(name="Overwrite Existing Meshes & Diffuse", default=True)

    def execute(self, context):
        p = context.scene.aacm
        code = self.donor_code.strip()
        target_src = "aac35"
        item = None
        if not code:
            if not (0 <= p.active_donor_index < len(p.donors)):
                self.report({"ERROR"}, "Select a donor from the list first (click Refresh to load)")
                return {"CANCELLED"}
            item = p.donors[p.active_donor_index]
            code = item.code
            target_src = item.target_src or "aac35"
        else:
            item = next((d for d in p.donors if d.code == code), None)
            if item is not None:
                target_src = item.target_src or "aac35"

        addon = context.preferences.addons.get(__package__)
        exe = addon.preferences.aacm_executable if addon else ""
        refs_cfg = addon.preferences.refs_dir if addon else ""

        metadata_override = None
        if item is None or not item.cached:
            eres = cli_bridge.donors_extract(code, target_src, refs_dir=refs_cfg, executable=exe)
            if not eres.ok or not isinstance(eres.data, dict) or not eres.data.get("ok"):
                err = (eres.data or {}).get("error") if isinstance(eres.data, dict) else (eres.stderr or eres.stdout)
                self.report({"ERROR"}, f"Donor extraction failed: {err}")
                return {"CANCELLED"}
            metadata_override = eres.data.get("metadata")
            if item is not None:
                item.cached = True

        refs = cli_bridge.find_refs_dir(refs_cfg)
        info = autofill_from_donor(
            context.scene,
            code,
            refs_dir=refs,
            donor_target=target_src,
            metadata_override=metadata_override,
            executable=exe,
            populate_meshes=True,
            overwrite_diffuse=self.overwrite_existing,
            overwrite_meshes=self.overwrite_existing,
        )
        self.report(
            {"INFO"},
            f"Loaded donor '{code}' ({info['filled_variants']} variants, {len(info['filled_genders'])} genders)",
        )
        return {"FINISHED"}


class AACM_OT_start_from_donor(bpy.types.Operator):
    bl_idname = "aacm.start_from_donor"
    bl_label = "Auto-Fill from Donor"
    bl_description = "Populate heel heights, detail flags, template .mtl, material slots, icons, and starter meshes from a donor costume"

    donor: StringProperty(name="Donor Costume Code", default="sk_library001")
    populate_meshes: BoolProperty(name="Use Donor Meshes as Starting Point", default=True)

    def execute(self, context):
        addon = context.preferences.addons.get(__package__)
        exe = addon.preferences.aacm_executable if addon else ""
        refs_cfg = addon.preferences.refs_dir if addon else ""
        refs = cli_bridge.find_refs_dir(refs_cfg)
        info = autofill_from_donor(
            context.scene,
            self.donor,
            refs_dir=refs,
            executable=exe,
            populate_meshes=self.populate_meshes,
        )
        self.report(
            {"INFO"},
            f"Auto-filled {info['filled_variants']} variants and {len(info['filled_genders'])} genders from {info['donor']}",
        )
        return {"FINISHED"}


CLASSES = (
    AACM_UL_donors,
    AACM_OT_refresh_donors,
    AACM_OT_use_selected_donor,
    AACM_OT_start_from_donor,
)
