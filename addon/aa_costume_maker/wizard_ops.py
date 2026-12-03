"""P5.10 'Start from Existing Costume' wizard + browseable AAClassic Donor Browser with full auto-config."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import bpy
from bpy.props import BoolProperty, StringProperty

from . import cli_bridge, common, diagnostics, material_ops, scene_ops, sync, workspace_ops

DONOR_HEELS: dict[str, dict[str, float]] = {
    "sk_library001": {
        "nu_f": 0.09, "el_f": 0.08, "ha_f": 0.05, "fe_f": 0.045,
        "nu_m": 0.03, "el_m": 0.03, "ha_m": 0.03, "fe_m": 0.0,
        "dw_f": 0.04, "dw_m": 0.02, "wa_f": 0.06, "wa_m": 0.02,
    },
}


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
    refs = refs_dir or common.get_cli_env()[1]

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
        resolved_g = (meta.get("resolved_textures") or {}).get(g, {})
        df_cand = resolved_g.get("diffuse") if isinstance(resolved_g, dict) else None
        df_p = Path(df_cand) if df_cand else None
        if (df_p is None or not df_p.is_file()) and mtl_p.is_file():
            try:
                cli_bridge.ensure_aacm_importable()
                from aacm import donors
                tex = donors.resolve_mtl_textures(mtl_p, refs, used_t)
                df_p = tex.get("diffuse")
            except Exception:
                df_p = None
        if df_p is None or not df_p.is_file():
            df_p = donor_dir / f"nu_{g}_{donor}_df.dds"
        icon_candidates = [
            refs / used_t / "game/ui/icon/costume_set" / f"nu_{g}_{donor}.dds",
        ]
        icons_cfg = cli_bridge.find_icons_dir(executable, str(refs))
        if icons_cfg is not None:
            icon_candidates.append(icons_cfg / f"nu_{g}_{donor}.dds")
        icon_p = next((c for c in icon_candidates if c.is_file()), None)

        with sync.suppress_sync():
            if mtl_p.is_file():
                gp.template_mtl = common.make_relative_to_project(scene, mtl_p)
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
                gp.diffuse = common.make_relative_to_project(scene, df_p)
            if icon_p is not None and (overwrite_diffuse or not gp.icon):
                gp.icon = common.make_relative_to_project(scene, icon_p)

    filled_variants = 0
    detail_rev = {0xE000: "0xE000", 0xF000: "0xF000", 0xE800: "0xE800"}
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
                row.detail_preset = detail_rev.get(int(row.detail), "CUSTOM")
            if populate_meshes and chr_p and chr_p.is_file():
                if overwrite_meshes or not row.mesh:
                    row.mesh = common.make_relative_to_project(scene, chr_p)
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
        icon_p = None
        if item.cached:
            _, refs = common.get_cli_env(context)
            icon_p = live_preview.find_donor_icon_path(item.code, refs_dir=refs)
            if icon_p is not None:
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
        exe, refs = common.get_cli_env(context)
        refs_arg = str(refs) if refs.is_dir() else ""
        res = cli_bridge.donors_list(self.target, refresh=self.force_rescan, refs_dir=refs_arg, executable=exe)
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

        exe, refs = common.get_cli_env(context)
        refs_arg = str(refs) if refs.is_dir() else ""

        metadata_override = None
        if item is None or not item.cached:
            eres = cli_bridge.donors_extract(code, target_src, refs_dir=refs_arg, executable=exe)
            if not eres.ok or not isinstance(eres.data, dict) or not eres.data.get("ok"):
                err = (eres.data or {}).get("error") if isinstance(eres.data, dict) else (eres.stderr or eres.stdout)
                self.report({"ERROR"}, f"Donor extraction failed: {err}")
                return {"CANCELLED"}
            metadata_override = eres.data.get("metadata")
            if item is not None:
                item.cached = True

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
        if not getattr(bpy.app, "background", False) or scene_ops.find_scene_costume_mesh() is not None:
            cur_v = p.active_variant
            chosen = next((v.prefix for v in p.variants if v.prefix == cur_v and v.enabled), None)
            if chosen is None:
                chosen = next((v.prefix for v in p.variants if v.prefix == f"nu_{p.active_gender or 'f'}" and v.enabled), None)
            if chosen is None:
                chosen = next((v.prefix for v in p.variants if v.enabled), None)
            if chosen:
                try:
                    bpy.ops.aacm.load_variant(variant=chosen)
                except Exception:
                    pass
        self.report(
            {"INFO"},
            f"Loaded donor '{code}' ({info['filled_variants']} variants, {len(info['filled_genders'])} genders)",
        )
        return {"FINISHED"}


class AACM_OT_studio_load_donor(bpy.types.Operator):
    bl_idname = "aacm.studio_load_donor"
    bl_label = "Load Selected Costume"
    bl_description = (
        "Auto-create project if needed, extract donor non-blockingly with progress, "
        "load 3D model, scan Mesh Parts, and apply live ArcheAge preview"
    )

    code: StringProperty(name="Donor Code", default="")
    create_new_project_if_different: BoolProperty(name="New Project for Different Donor", default=True)

    _timer = None
    _proc = None
    _step: int = 0
    _donor_code: str = ""
    _target_src: str = "aac35"
    _meta: dict | None = None
    _start_t: float = 0.0

    def _cleanup_modal(self, context) -> None:
        wm = context.window_manager
        if self._timer is not None:
            try:
                wm.event_timer_remove(self._timer)
            except Exception:
                pass
            self._timer = None
        try:
            wm.progress_end()
        except Exception:
            pass
        self._proc = None
        context.scene.aacm.busy_active = False

    def _ensure_project_exists(self, context, code: str, display_name: str = "") -> None:
        p = context.scene.aacm
        base_root = (Path.home() / "AA_Costumes").resolve()
        if p.costume_json and Path(p.costume_json).is_file():
            cur_proj = Path(p.costume_json).resolve()
            in_aa_costumes = cur_proj.is_relative_to(base_root)
            different_donor = any(v.donor and v.donor != code for v in p.variants)
            if not (self.create_new_project_if_different and in_aa_costumes and different_donor):
                return

        slug = re.sub(r"[^a-z0-9]+", "_", (display_name or code).lower()).strip("_") or code
        proj_dir = base_root / f"{slug}_custom"
        idx = 1
        while (proj_dir / "costume.json").is_file():
            idx += 1
            proj_dir = base_root / f"{slug}_custom_{idx}"
        exe, _ = common.get_cli_env(context)
        custom_code = f"sk_{slug[:18]}001" if not slug.startswith("sk_") else f"{slug}_mod"
        res = cli_bridge.project_init(
            proj_dir,
            code=custom_code,
            name=f"{display_name or code} (Custom)",
            description="Modified in AA Costume Studio",
            targets=["1.2", "aac35"],
            donor=code,
            executable=exe,
        )
        if res.ok and res.data:
            sync.load_from_json(context.scene, res.data["costume_json"])
            nid = cli_bridge.next_id(executable=exe)
            if nid.ok and isinstance(nid.data, dict) and nid.data.get("ok"):
                with sync.suppress_sync():
                    p.item_id = int(nid.data["item_id"])
                    p.armor_asset_id = int(nid.data["armor_asset_id"])
                    p.icon_id_f = int(nid.data["icon_id_f"])
                    p.icon_id_m = int(nid.data["icon_id_m"])
                    p.item_asset_id_start = int(nid.data["item_asset_id_start"])
                sync.save_to_json(context.scene)

    def _finish_load(self, context) -> None:
        scene = context.scene
        p = scene.aacm
        exe, refs = common.get_cli_env(context)
        meta = self._meta or {}
        self._ensure_project_exists(context, self._donor_code, meta.get("display_name", ""))
        autofill_from_donor(
            scene,
            self._donor_code,
            refs_dir=refs,
            donor_target=self._target_src,
            metadata_override=meta if meta.get("ok") else None,
            executable=exe,
            populate_meshes=True,
            overwrite_diffuse=True,
            overwrite_meshes=True,
        )
        # Pick best starting variant (nu_f if enabled, else nu_m, else first enabled)
        has_f = any(v.enabled and v.gender == "f" for v in p.variants)
        has_m = any(v.enabled and v.gender == "m" for v in p.variants)
        chosen = None
        if has_f:
            chosen = next((v.prefix for v in p.variants if v.prefix == "nu_f" and v.enabled), None)
        if chosen is None and has_m:
            chosen = next((v.prefix for v in p.variants if v.prefix == "nu_m" and v.enabled), None)
        if chosen is None:
            chosen = next((v.prefix for v in p.variants if v.enabled), "nu_f")
        with sync.suppress_sync():
            p.active_variant = chosen
            for idx, v in enumerate(p.variants):
                if v.prefix == chosen:
                    p.active_variant_index = idx
                    p.active_gender = v.gender
                    break
        bpy.ops.aacm.load_variant(variant=chosen)
        workspace_ops.activate_studio_workspace(context, simplify_layout=bool(p.simplify_blender_ui))
        if not getattr(bpy.app, "background", False):
            from . import live_preview

            live_preview.schedule_live_preview(scene, delay=0.1)

    def execute(self, context):
        p = context.scene.aacm
        code = self.code.strip()
        item = None
        if not code:
            if 0 <= p.active_donor_index < len(p.donors):
                item = p.donors[p.active_donor_index]
                code = item.code
                self._target_src = item.target_src or "aac35"
            else:
                self.report({"ERROR"}, "Select a costume from the Donor Browser first")
                return {"CANCELLED"}
        else:
            item = next((d for d in p.donors if d.code == code), None)
            if item is not None:
                self._target_src = item.target_src or "aac35"
        self._donor_code = code
        self._meta = None

        exe, refs = common.get_cli_env(context)
        refs_arg = str(refs) if refs.is_dir() else ""

        if getattr(bpy.app, "background", False):
            if item is None or not item.cached:
                ext = cli_bridge.donors_extract(code, self._target_src, refs_dir=refs_arg, executable=exe)
                if not ext.ok or (isinstance(ext.data, dict) and ext.data.get("ok") is False):
                    raw_err = ext.data.get("error") if isinstance(ext.data, dict) else (ext.stderr or ext.stdout)
                    self.report({"ERROR"}, diagnostics.humanize_cli_error(str(raw_err or "")))
                    return {"CANCELLED"}
                if item is not None:
                    item.cached = True
                if isinstance(ext.data, dict) and isinstance(ext.data.get("metadata"), dict) and ext.data["metadata"].get("ok"):
                    self._meta = ext.data["metadata"]
            if self._meta is None:
                mres = cli_bridge.donors_metadata(code, self._target_src, refs_dir=refs_arg, executable=exe)
                self._meta = mres.data if (mres.ok and isinstance(mres.data, dict)) else {}
            self._finish_load(context)
            return {"FINISHED"}

        # Interactive non-blocking modal flow
        p.busy_active = True
        self._start_t = time.monotonic()
        if item is not None and item.cached:
            self._step = 2
            p.busy_label = f"Step 1/2: Analyzing heels & materials for {code}..."
            p.busy_progress = 0.5
            args = ["donors", "metadata", code, "--target", self._target_src, "--json"]
        else:
            self._step = 1
            p.busy_label = f"Step 1/3: Extracting {code} from game_pak..."
            p.busy_progress = 0.2
            args = ["donors", "extract", code, "--target", self._target_src, "--json"]
        if refs_arg:
            args.extend(["--refs", refs_arg])
        self._proc = cli_bridge.spawn_aacm(args, executable=exe)
        common.redraw_viewports(context)

        wm = context.window_manager
        wm.progress_begin(0, 100)
        self._timer = wm.event_timer_add(0.15, window=context.window)
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type != "TIMER":
            return {"PASS_THROUGH"}
        p = context.scene.aacm
        wm = context.window_manager
        if self._proc is None:
            self._cleanup_modal(context)
            common.redraw_viewports(context)
            return {"CANCELLED"}
        rc = self._proc.poll()
        if rc is None:
            elapsed = int(time.monotonic() - self._start_t)
            base_prog = 0.25 if self._step == 1 else 0.65
            p.busy_progress = min(base_prog + 0.25, base_prog + elapsed * 0.02)
            wm.progress_update(int(p.busy_progress * 100))
            common.redraw_viewports(context)
            return {"PASS_THROUGH"}

        out, err = self._proc.communicate()
        edata = {}
        if out.strip():
            try:
                parsed = json.loads(out)
                if isinstance(parsed, dict):
                    edata = parsed
            except Exception:
                edata = {}

        if rc != 0 or edata.get("ok") is False:
            self._cleanup_modal(context)
            p.last_status = diagnostics.humanize_cli_error(str(edata.get("error") or err or out))
            self.report({"ERROR"}, p.last_status)
            common.redraw_viewports(context)
            return {"CANCELLED"}

        if self._step == 1:
            item = next((d for d in p.donors if d.code == self._donor_code), None)
            if item is not None:
                item.cached = True
            meta_cand = edata.get("metadata")
            if isinstance(meta_cand, dict) and meta_cand.get("ok"):
                self._meta = meta_cand
            else:
                # Move to Step 2: metadata & material analysis
                self._step = 2
                exe, refs = common.get_cli_env(context)
                p.busy_label = f"Step 2/3: Analyzing heels & materials for {self._donor_code}..."
                p.busy_progress = 0.6
                args = ["donors", "metadata", self._donor_code, "--target", self._target_src, "--json"]
                if refs.is_dir():
                    args.extend(["--refs", str(refs)])
                self._proc = cli_bridge.spawn_aacm(args, executable=exe)
                common.redraw_viewports(context)
                return {"PASS_THROUGH"}
        else:
            self._meta = edata

        p.busy_label = "Step 3/3: Loading 3D costume & scanning parts..."
        p.busy_progress = 0.9
        common.redraw_viewports(context)
        try:
            self._finish_load(context)
        except Exception as exc:
            self._cleanup_modal(context)
            p.last_status = diagnostics.humanize_cli_error(str(exc))
            self.report({"ERROR"}, p.last_status)
            common.redraw_viewports(context)
            return {"CANCELLED"}

        self._cleanup_modal(context)
        p.busy_progress = 1.0
        common.redraw_viewports(context)
        self.report({"INFO"}, f"Loaded {self._donor_code} — ready to edit!")
        return {"FINISHED"}


class AACM_OT_start_from_donor(bpy.types.Operator):
    bl_idname = "aacm.start_from_donor"
    bl_label = "Auto-Fill from Donor"
    bl_description = "Populate heel heights, detail flags, template .mtl, material slots, icons, and starter meshes from a donor costume"

    donor: StringProperty(name="Donor Costume Code", default="sk_library001")
    populate_meshes: BoolProperty(name="Use Donor Meshes as Starting Point", default=True)

    def execute(self, context):
        exe, refs = common.get_cli_env(context)
        info = autofill_from_donor(
            context.scene,
            self.donor,
            refs_dir=refs,
            executable=exe,
            populate_meshes=self.populate_meshes,
        )
        p = context.scene.aacm
        if not getattr(bpy.app, "background", False) or scene_ops.find_scene_costume_mesh() is not None:
            chosen = next((v.prefix for v in p.variants if v.prefix == p.active_variant and v.enabled), None)
            if chosen is None:
                chosen = next((v.prefix for v in p.variants if v.enabled), None)
            if chosen:
                try:
                    bpy.ops.aacm.load_variant(variant=chosen)
                except Exception:
                    pass
        self.report(
            {"INFO"},
            f"Auto-filled {info['filled_variants']} variants and {len(info['filled_genders'])} genders from {info['donor']}",
        )
        return {"FINISHED"}


CLASSES = (
    AACM_UL_donors,
    AACM_OT_refresh_donors,
    AACM_OT_use_selected_donor,
    AACM_OT_studio_load_donor,
    AACM_OT_start_from_donor,
)
