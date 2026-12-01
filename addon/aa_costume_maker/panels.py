"""Overhauled N-panel UI ("AA Costume"): Auto-launch Mode Picker, Modify/Retexture (SH Studio style),
Create From Scratch (6-step artist pipeline), Classic mode, and Configuration panel.
"""

from __future__ import annotations

from pathlib import Path

import bpy
from bpy.props import StringProperty

from . import cli_bridge, live_preview, scene_ops, sync, workspace_ops


def get_prefs(context):
    addon = context.preferences.addons.get(__package__)
    return addon.preferences if addon else None


def _slug_from_name(name: str) -> str:
    import re
    slug = re.sub(r"[^a-z0-9]+", "_", (name or "").strip().lower()).strip("_")
    if not slug:
        return "sk_custom001"
    if not slug.startswith("sk_"):
        slug = "sk_" + slug
    if not slug[-1].isdigit():
        slug += "001"
    return slug


def _on_new_costume_name(self, context):
    if not self.code or self.code == "sk_custom001" or self.code == self.last_auto_code:
        auto = _slug_from_name(self.name)
        self.code = auto
        self.last_auto_code = auto


class AACM_OT_new_costume(bpy.types.Operator):
    bl_idname = "aacm.new_costume"
    bl_label = "New Costume"
    bl_description = "Create a new ArcheAge costume project folder and costume.json via `aacm project init`"

    directory: StringProperty(name="Project Directory", subtype="DIR_PATH")
    name: StringProperty(name="Item Name", default="Custom Costume", update=_on_new_costume_name)
    code: StringProperty(name="Costume Code", default="sk_custom001")
    last_auto_code: StringProperty(default="sk_custom001", options={"HIDDEN"})
    description: StringProperty(name="Description", default="")
    auto_id: bpy.props.BoolProperty(name="Auto-Assign Free ID (>= 9,000,000)", default=True)
    autofill_donor: StringProperty(
        name="Start from Donor (optional)",
        description="Leave blank for empty project, or e.g. sk_library001 to auto-fill heels, .mtl, slots & meshes",
        default="",
    )

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=420)

    def execute(self, context):
        if not self.directory:
            self.report({"ERROR"}, "Choose a project directory")
            return {"CANCELLED"}
        prefs = get_prefs(context)
        exe = prefs.aacm_executable if prefs else ""
        p = context.scene.aacm
        targets = []
        if p.target_12:
            targets.append("1.2")
        if p.target_aac35:
            targets.append("aac35")
        res = cli_bridge.project_init(
            self.directory,
            code=self.code,
            name=self.name,
            description=self.description,
            targets=targets or ["1.2", "aac35"],
            executable=exe,
        )
        if not res.ok or not res.data:
            self.report({"ERROR"}, f"aacm project init failed: {res.stderr or res.stdout}")
            return {"CANCELLED"}
        sync.load_from_json(context.scene, res.data["costume_json"])

        if self.auto_id:
            nid = cli_bridge.next_id(executable=exe)
            if nid.ok and isinstance(nid.data, dict) and nid.data.get("ok"):
                with sync.suppress_sync():
                    p.item_id = int(nid.data["item_id"])
                    p.armor_asset_id = int(nid.data["armor_asset_id"])
                    p.icon_id_f = int(nid.data["icon_id_f"])
                    p.icon_id_m = int(nid.data["icon_id_m"])
                    p.item_asset_id_start = int(nid.data["item_asset_id_start"])
                sync.save_to_json(context.scene)

        if self.autofill_donor.strip():
            from . import wizard_ops
            refs_cfg = prefs.refs_dir if prefs else ""
            wizard_ops.autofill_from_donor(
                context.scene,
                self.autofill_donor.strip(),
                refs_dir=cli_bridge.find_refs_dir(refs_cfg),
            )

        context.scene.aacm.last_status = f"Created {self.code} (ID {p.item_id})"
        self.report({"INFO"}, f"Created costume project at {res.data['costume_json']}")
        return {"FINISHED"}


class AACM_OT_open_project(bpy.types.Operator):
    bl_idname = "aacm.open_project"
    bl_label = "Open costume.json"
    bl_description = "Load an existing costume.json into the AA Costume panel"

    filepath: StringProperty(name="costume.json", subtype="FILE_PATH")
    filter_glob: StringProperty(default="*.json", options={"HIDDEN"})

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        if not self.filepath or not Path(self.filepath).is_file():
            self.report({"ERROR"}, f"File not found: {self.filepath}")
            return {"CANCELLED"}
        sync.load_from_json(context.scene, self.filepath)
        if context.scene.aacm.workflow_mode == "START":
            context.scene.aacm.workflow_mode = "MODIFY"
        self.report({"INFO"}, f"Loaded {self.filepath}")
        return {"FINISHED"}


class AACM_OT_save_project(bpy.types.Operator):
    bl_idname = "aacm.save_project"
    bl_label = "Save costume.json"
    bl_description = "Write all AA Costume panel settings to costume.json"

    def execute(self, context):
        p = context.scene.aacm
        if not p.costume_json:
            self.report({"ERROR"}, "No costume.json path set — use New Costume or Open first")
            return {"CANCELLED"}
        out = sync.save_to_json(context.scene)
        p.last_status = f"Saved {out.name}"
        self.report({"INFO"}, f"Saved {out}")
        return {"FINISHED"}


class AACM_OT_reload_project(bpy.types.Operator):
    bl_idname = "aacm.reload_project"
    bl_label = "Reload"
    bl_description = "Reload settings from costume.json on disk"

    def execute(self, context):
        p = context.scene.aacm
        if not p.costume_json or not Path(p.costume_json).is_file():
            self.report({"ERROR"}, "No costume.json file to reload")
            return {"CANCELLED"}
        sync.load_from_json(context.scene, p.costume_json)
        self.report({"INFO"}, f"Reloaded {p.costume_json}")
        return {"FINISHED"}


class AACM_OT_check_cli(bpy.types.Operator):
    bl_idname = "aacm.check_cli"
    bl_label = "Check CLI"
    bl_description = "Verify the `aacm` CLI subprocess is reachable"

    def execute(self, context):
        prefs = get_prefs(context)
        exe = prefs.aacm_executable if prefs else ""
        ver = cli_bridge.get_version(exe)
        context.scene.aacm.last_status = ver
        if ver.startswith("error:"):
            self.report({"ERROR"}, ver)
            return {"CANCELLED"}
        self.report({"INFO"}, ver)
        return {"FINISHED"}


class AACM_OT_clear_donor_search(bpy.types.Operator):
    bl_idname = "aacm.clear_donor_search"
    bl_label = "Clear Search"
    bl_description = "Clear the costume search filter"

    def execute(self, context):
        context.scene.aacm.donor_search = ""
        return {"FINISHED"}


class AACM_OT_set_finish_preset(bpy.types.Operator):
    bl_idname = "aacm.set_finish_preset"
    bl_label = "Set Material Finish"
    bl_description = "Apply Cloth, Leather, or Metal finish preset to the active costume slot and update live preview"

    preset: StringProperty(default="cloth")

    def execute(self, context):
        p = context.scene.aacm
        gp = p.gender_f if p.active_gender == "f" else p.gender_m
        slot = None
        if 0 <= gp.active_slot_index < len(gp.slots) and not gp.slots[gp.active_slot_index].is_skin:
            slot = gp.slots[gp.active_slot_index]
        else:
            slot = next((s for s in gp.slots if not s.is_skin), None)
        if slot is None:
            self.report({"WARNING"}, "No editable material slot found yet — load a costume first")
            return {"CANCELLED"}
        slot.preset = self.preset
        p.last_status = f"Finish set to {self.preset.title()} on '{slot.name}'"
        return {"FINISHED"}


# ==========================================================================================================
# Shared UI drawing helpers
# ==========================================================================================================

def _draw_live_thumbnails(layout: bpy.types.UILayout, context, gender: str) -> None:
    """Draw inline live thumbnails for Diffuse, Normal, Specular, and 40x40 Icon when available."""
    maps = live_preview.get_preview_map_paths(context.scene, gender)
    items = [
        ("Diffuse", maps["diffuse"]),
        ("Normal", maps["normal"]),
        ("Specular", maps["specular"]),
        ("Icon", maps["icon"]),
    ]
    loaded = [(lbl, live_preview.get_image_icon_id(path)) for lbl, path in items if path is not None]
    loaded = [(lbl, iid) for lbl, iid in loaded if iid]
    if not loaded:
        return
    tbox = layout.box()
    tbox.label(text="Live Map Previews", icon="IMAGE_DATA")
    row = tbox.row(align=True)
    for lbl, iid in loaded:
        col = row.column(align=True)
        col.template_icon(icon_value=iid, scale=3.2)
        col.label(text=lbl)


def _draw_mode_bar(layout: bpy.types.UILayout, p) -> None:
    row = layout.row(align=True)
    row.scale_y = 1.15
    op = row.operator("aacm.set_workflow_mode", text="Change Workflow", icon="BACK")
    op.mode = "START"
    if p.workflow_mode == "MODIFY":
        row.label(text="Modify / Retexture")
    elif p.workflow_mode == "SCRATCH":
        row.label(text="From Scratch")
    elif p.workflow_mode == "CLASSIC":
        row.label(text="Classic")


def _draw_active_non_skin_slot(gp):
    if 0 <= gp.active_slot_index < len(gp.slots) and not gp.slots[gp.active_slot_index].is_skin:
        return gp.slots[gp.active_slot_index]
    return next((s for s in gp.slots if not s.is_skin), None)


def _draw_build_release_block(layout: bpy.types.UILayout, p, *, simplified: bool = False) -> None:
    opts = layout.box()
    if simplified:
        opts.prop(p, "fast_test_skip_lods", text="Quick Test (Skip LODs — ~6s)")
        opts.prop(p, "textures_meshes_only", text="Textures/Meshes Only (No Server Restart)")
    else:
        opts.prop(p, "fast_test_skip_lods")
        opts.prop(p, "textures_meshes_only")
        opts.prop(p, "auto_save_mesh_on_build")
        opts.prop(p, "auto_render_missing_icon")

    col = layout.column(align=True)
    col.enabled = not (p.build_in_progress or p.busy_active)
    col.scale_y = 1.5 if simplified else 1.3
    col.operator("aacm.test_on_12", text="Test In-Game (1.2)" if simplified else "Test on 1.2", icon="PLAY")
    col.operator("aacm.export_release", text="Export for AAClassic & 1.2" if simplified else "Export Release", icon="PACKAGE")

    sbox = layout.box()
    sbox.label(
        text=p.build_progress_msg or "Ready",
        icon="TIME" if p.build_in_progress else "INFO",
    )
    row = sbox.row(align=True)
    row.scale_y = 1.2
    row.operator("aacm.copy_spawn_cmd", text=f"Copy /item add self {p.item_id}", icon="COPYDOWN")
    prow = sbox.row(align=True)
    prow.label(
        text=f"1.2 Pak: {p.pak_status_text}",
        icon="SEQUENCE_COLOR_03" if p.pak_is_patched else "SEQUENCE_COLOR_04",
    )
    prow.operator("aacm.refresh_pak_status", text="", icon="FILE_REFRESH")

    rrow = layout.row()
    rrow.scale_y = 1.15
    rrow.operator("aacm.restore_12", text="Restore Stock 1.2 Pak & DB", icon="LOOP_BACK")


# ==========================================================================================================
# Top Panel: AACM_PT_project (Handles Start Screen, Modify Step 1, Scratch Header, and Classic Project)
# ==========================================================================================================

class AACM_PT_project(bpy.types.Panel):
    bl_label = "AA Costume Studio"
    bl_idname = "AACM_PT_project"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm

        # Always show prominent live progress banner when busy
        live_preview.draw_busy_banner(layout, p)

        # --- START / LAUNCH MODE PICKER ---
        if p.workflow_mode == "START":
            if not p.is_configured:
                sbox = layout.box()
                sbox.label(text="First-Time Setup Needed", icon="PREFERENCES")
                sbox.label(text="Point to your game_pak to auto-build refs.")
                btn = sbox.row()
                btn.scale_y = 1.5
                btn.operator("aacm.quick_setup", text="Auto-Configure & Build Refs", icon="PLAY")
                layout.separator()

            hero = layout.box()
            hero.label(text="Choose Your Workflow", icon="ARMATURE_DATA")

            c1 = hero.column(align=True)
            c1.scale_y = 1.65
            op1 = c1.operator("aacm.set_workflow_mode", text="Modify / Retexture Costume", icon="BRUSH_DATA")
            op1.mode = "MODIFY"
            hero.label(text="Pick an existing costume, hide parts & drop textures.")

            hero.separator()
            c2 = hero.column(align=True)
            c2.scale_y = 1.5
            op2 = c2.operator("aacm.set_workflow_mode", text="Create Costume From Scratch", icon="MESH_CUBE")
            op2.mode = "SCRATCH"
            hero.label(text="Model, UV, bake, rig & auto-fit a brand-new costume.")

            hero.separator()
            c3 = hero.column(align=True)
            c3.scale_y = 1.3
            c3.operator("aacm.open_project", text="Open Existing Project (costume.json)", icon="FILE_FOLDER")

            if p.last_status:
                layout.label(text=p.last_status, icon="INFO")
            return

        # --- MODE A: MODIFY / RETEXTURE (Step 1: Pick Costume) ---
        if p.workflow_mode == "MODIFY":
            _draw_mode_bar(layout, p)
            box = layout.box()
            box.label(text="Step 1 · Pick a Costume", icon="OUTLINER_OB_ARMATURE")

            top = box.row(align=True)
            top.scale_y = 1.3
            try:
                top.prop(p, "donor_search", text="", icon="VIEWZOOM", placeholder="Search costumes by name or code...")
            except TypeError:
                top.prop(p, "donor_search", text="", icon="VIEWZOOM")
            if p.donor_search:
                top.operator("aacm.clear_donor_search", text="", icon="X")
            top.operator("aacm.refresh_donors", text="", icon="FILE_REFRESH")

            if len(p.donors) > 0:
                q = p.donor_search.strip().lower()
                if q:
                    matches = sum(
                        1 for it in p.donors if q in it.code.lower() or q in (it.display_name or "").lower()
                    )
                    box.label(text=f"Found {matches} of {len(p.donors)} costumes", icon="FILTER")
                box.template_list("AACM_UL_donors", "", p, "donors", p, "active_donor_index", rows=6)
                # Show selected donor icon preview if available
                if 0 <= p.active_donor_index < len(p.donors):
                    sel = p.donors[p.active_donor_index]
                    iid = live_preview.get_image_icon_id(live_preview.find_donor_icon_path(sel.code))
                    if iid:
                        prow = box.row(align=True)
                        prow.template_icon(icon_value=iid, scale=2.5)
                        pcol = prow.column(align=True)
                        pcol.label(text=sel.display_name or sel.code)
                        pcol.label(text=f"Code: {sel.code} ({sel.variant_count} variants)")

                load_row = box.row()
                load_row.scale_y = 1.5
                load_row.enabled = not (p.busy_active or p.build_in_progress)
                load_row.operator("aacm.studio_load_donor", text="Load Selected Costume", icon="IMPORT")
            else:
                lrow = box.row()
                lrow.scale_y = 1.4
                lrow.operator("aacm.refresh_donors", text="Load All 212 Costumes", icon="FILE_REFRESH")

            # Active project name & gender switch
            if p.costume_json:
                info = layout.box()
                info.prop(p, "name", text="In-Game Name")
                grow = info.row(align=True)
                grow.scale_y = 1.3
                grow.prop(p, "active_gender", expand=True)
            return

        # --- MODE B: CREATE FROM SCRATCH (Project Header) ---
        if p.workflow_mode == "SCRATCH":
            _draw_mode_bar(layout, p)
            row = layout.row(align=True)
            row.scale_y = 1.4
            row.operator("aacm.new_costume", text="New Project", icon="FILE_NEW")
            row.operator("aacm.open_project", text="Open", icon="FILE_FOLDER")
            if p.costume_json:
                box = layout.box()
                box.prop(p, "name", text="Item Name")
                box.prop(p, "code", text="Code")
                box.prop(p, "description", text="Tooltip")
                grow = box.row(align=True)
                grow.scale_y = 1.25
                grow.prop(p, "active_gender", expand=True)
            if p.last_status:
                layout.label(text=p.last_status, icon="INFO")
            return

        # --- CLASSIC MODE (Original full Project & Metadata panel) ---
        _draw_mode_bar(layout, p)
        row = layout.row(align=True)
        row.operator("aacm.new_costume", icon="FILE_NEW")
        row.operator("aacm.open_project", text="Open", icon="FILE_FOLDER")

        dbox = layout.box()
        dbox.prop(
            p,
            "show_donor_browser",
            text=f"Donor Browser ({len(p.donors)} AAClassic)" if len(p.donors) else "Donor Browser (AAClassic)",
            icon="TRIA_DOWN" if p.show_donor_browser else "TRIA_RIGHT",
            emboss=False,
        )
        if p.show_donor_browser:
            top = dbox.row(align=True)
            top.prop(p, "donor_search", text="", icon="VIEWZOOM")
            top.operator("aacm.refresh_donors", text="", icon="FILE_REFRESH")
            if len(p.donors) > 0:
                dbox.template_list("AACM_UL_donors", "", p, "donors", p, "active_donor_index", rows=6)
                dbox.operator("aacm.use_selected_donor", text="Extract & Auto-Fill Selected", icon="IMPORT")
            else:
                dbox.operator("aacm.refresh_donors", text="Load All AAClassic Costumes", icon="FILE_REFRESH")

        if p.costume_json:
            row = layout.row(align=True)
            row.prop(p, "costume_json", text="")
            row.operator("aacm.save_project", text="", icon="FILE_TICK")
            row.operator("aacm.reload_project", text="", icon="FILE_REFRESH")

        box = layout.box()
        box.prop(p, "code")
        box.prop(p, "name")
        box.prop(p, "description")
        row = box.row(align=True)
        row.prop(p, "target_12", toggle=True)
        row.prop(p, "target_aac35", toggle=True)
        row = box.row(align=True)
        row.prop(p, "non_temperable")
        row.prop(p, "strict")

        ids_box = layout.box()
        ids_box.prop(
            p,
            "show_advanced_ids",
            text=f"IDs (Item {p.item_id})",
            icon="TRIA_DOWN" if p.show_advanced_ids else "TRIA_RIGHT",
            emboss=False,
        )
        if p.show_advanced_ids:
            col = ids_box.column(align=True)
            col.prop(p, "item_id")
            col.prop(p, "armor_asset_id")
            col.prop(p, "icon_id_f")
            col.prop(p, "icon_id_m")
            col.prop(p, "item_asset_id_start")

        lod_box = layout.box()
        lod_box.prop(
            p,
            "show_advanced_lods",
            text="LODs & Extras",
            icon="TRIA_DOWN" if p.show_advanced_lods else "TRIA_RIGHT",
            emboss=False,
        )
        if p.show_advanced_lods:
            lod_box.prop(p, "lods_enabled")
            if p.lods_enabled:
                row = lod_box.row(align=True)
                row.prop(p, "lod1_ratio")
                row.prop(p, "lod2_ratio")
            row = lod_box.row(align=True)
            row.prop(p, "extras_dyeing")
            row.prop(p, "extras_hood")

        foot = layout.row(align=True)
        foot.prop(p, "auto_sync")
        foot.operator("aacm.check_cli", text="CLI", icon="CONSOLE")
        if p.last_status:
            layout.label(text=p.last_status, icon="INFO")


# ==========================================================================================================
# MODE A: Modify / Retexture Panels (SH Studio Style)
# ==========================================================================================================

class AACM_PT_modify_parts(bpy.types.Panel):
    bl_label = "Step 2 · Remove Parts & UV View"
    bl_idname = "AACM_PT_modify_parts"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"

    @classmethod
    def poll(cls, context):
        return context.scene.aacm.workflow_mode == "MODIFY"

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm

        row = layout.row(align=True)
        row.scale_y = 1.3
        row.operator("aacm.scan_mesh_parts", text="Scan Parts", icon="OUTLINER_OB_MESH")
        row.operator("aacm.restore_all_parts", text="Restore All", icon="LOOP_BACK")

        if len(p.mesh_parts) > 0:
            layout.label(text="Click a part to highlight · uncheck eye to remove:", icon="HIDE_OFF")
            layout.template_list("AACM_UL_mesh_parts", "", p, "mesh_parts", p, "active_part_index", rows=5)
            layout.operator("aacm.clear_part_highlight", text="Clear Highlight", icon="X")
        else:
            layout.label(text="Load a costume to list removable parts.", icon="INFO")

        nude_shown = scene_ops.nude_reference_visible()
        layout.operator(
            "aacm.toggle_nude_reference",
            text="Hide Nude Body" if nude_shown else "Show Nude Body (for reference)",
            icon="HIDE_OFF" if nude_shown else "HIDE_ON",
        )

        layout.separator()
        uv_row = layout.row()
        uv_row.scale_y = 1.35
        uv_lbl = "Close UV Map View" if p.uv_view_open else "Open UV Map View"
        uv_row.operator("aacm.toggle_uv_view", text=uv_lbl, icon="UV")


class AACM_PT_modify_look(bpy.types.Panel):
    bl_label = "Step 3 · Texture & Material Look"
    bl_idname = "AACM_PT_modify_look"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"

    @classmethod
    def poll(cls, context):
        return context.scene.aacm.workflow_mode == "MODIFY"

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm
        gp = p.gender_f if p.active_gender == "f" else p.gender_m

        tbox = layout.box()
        tbox.label(text="Drag & drop a PNG/DDS onto the 3D view, or browse:", icon="TEXTURE")
        tbox.prop(gp, "diffuse", text="Texture")

        _draw_live_thumbnails(layout, context, p.active_gender or "f")

        slot = _draw_active_non_skin_slot(gp)
        if slot is not None:
            fbox = layout.box()
            fbox.label(text="Material Finish", icon="SHADING_RENDERED")
            prow = fbox.row(align=True)
            prow.scale_y = 1.35
            for pid, lbl in (("cloth", "Cloth"), ("leather", "Leather"), ("metal", "Metal")):
                op = prow.operator("aacm.set_finish_preset", text=lbl, depress=(slot.preset == pid))
                op.preset = pid
            col = fbox.column(align=True)
            col.prop(slot, "shininess", text="Shininess")
            col.prop(slot, "normal_strength", text="Normal Depth")

        # Active variant heel height + live floor plane
        if 0 <= p.active_variant_index < len(p.variants):
            v = p.variants[p.active_variant_index]
            hbox = layout.box()
            hrow = hbox.row(align=True)
            hrow.prop(v, "heel_offset_height", text="Heel Height (m)")
            mop = hrow.operator("aacm.measure_heel_from_mesh", text="", icon="DRIVER_DISTANCE")
            mop.variant = v.prefix
            hbox.operator(
                "aacm.toggle_heel_plane",
                text="Hide Floor Plane" if p.show_heel_plane else "Show Floor Plane",
                icon="MESH_GRID",
            )

        # Quick pose test (only show Refresh Preview manually if auto-preview is disabled)
        if not p.auto_preview_on_change:
            prow = layout.row()
            prow.scale_y = 1.3
            prow.enabled = not p.busy_active
            prow.operator("aacm.live_preview_modal", text="Refresh 3D Preview", icon="RENDER_STILL")

        pbox = layout.box()
        pbox.label(text="Pose Check", icon="POSE_HLT")
        r = pbox.row(align=True)
        r.scale_y = 1.25
        for pid, lbl in (("BIND", "Stand"), ("RUN", "Run"), ("SIT", "Sit")):
            op = r.operator("aacm.apply_pose", text=lbl)
            op.pose = pid


class AACM_PT_modify_export(bpy.types.Panel):
    bl_label = "Step 4 · Fit Races & Export"
    bl_idname = "AACM_PT_modify_export"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"

    @classmethod
    def poll(cls, context):
        return context.scene.aacm.workflow_mode == "MODIFY"

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm

        arow = layout.row(align=True)
        arow.scale_y = 1.4
        arow.operator("aacm.autofit_same_gender", text="Apply to All Same-Gender Races", icon="MOD_ARMATURE")

        if p.preflight_errors > 0 and len(p.issues) > 0:
            layout.template_list("AACM_UL_preflight_issues", "", p, "issues", p, "active_variant_index", rows=3)

        layout.separator()
        _draw_build_release_block(layout, p, simplified=True)


# ==========================================================================================================
# MODE B: Create From Scratch Panels (Structured 6-Step Artist Pipeline)
# ==========================================================================================================

class AACM_PT_scratch_ref(bpy.types.Panel):
    bl_label = "Step 1 · Reference Body & Rig"
    bl_idname = "AACM_PT_scratch_ref"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"

    @classmethod
    def poll(cls, context):
        return context.scene.aacm.workflow_mode == "SCRATCH"

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm
        layout.label(text=f"Active Variant: {p.active_variant or 'nu_f'}", icon="ARMATURE_DATA")
        row = layout.row(align=True)
        row.scale_y = 1.4
        op = row.operator("aacm.scaffold_scene", text="Load Nude + Locked Rig", icon="OUTLINER_OB_ARMATURE")
        op.variant = p.active_variant or "nu_f"
        op.import_donor = False

        if 0 <= p.active_variant_index < len(p.variants):
            v = p.variants[p.active_variant_index]
            hrow = layout.row(align=True)
            hrow.prop(v, "heel_offset_height", text="Heel Height (m)")
            mop = hrow.operator("aacm.measure_heel_from_mesh", text="", icon="DRIVER_DISTANCE")
            mop.variant = v.prefix

        row2 = layout.row(align=True)
        row2.scale_y = 1.2
        row2.operator(
            "aacm.toggle_heel_plane",
            text="Hide Floor Plane" if p.show_heel_plane else "Show Floor Plane",
            icon="MESH_GRID",
        )
        row2.operator("aacm.enforce_locks", text="Enforce Locks", icon="LOCKED")
        nude_shown = scene_ops.nude_reference_visible()
        layout.operator(
            "aacm.toggle_nude_reference",
            text="Hide Nude Reference" if nude_shown else "Show Nude Reference",
            icon="HIDE_OFF" if nude_shown else "HIDE_ON",
        )


class AACM_PT_scratch_model(bpy.types.Panel):
    bl_label = "Step 2 · Model Health & UVs"
    bl_idname = "AACM_PT_scratch_model"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"

    @classmethod
    def poll(cls, context):
        return context.scene.aacm.workflow_mode == "SCRATCH"

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm
        mesh_obj = scene_ops.find_scene_costume_mesh()

        mbox = layout.box()
        if mesh_obj is not None:
            tris = sum(max(1, len(poly.vertices) - 2) for poly in mesh_obj.data.polygons)
            tri_ic = "CHECKMARK" if tris <= 12000 else "ERROR"
            mbox.label(text=f"Mesh: {mesh_obj.name} ({tris:,} tris · target 6k–9.5k)", icon=tri_ic)
            has_uv = len(mesh_obj.data.uv_layers) > 0
            mbox.label(text="UVMap: Present" if has_uv else "UVMap: Missing (unwrap on 2:1 sheet!)", icon="CHECKMARK" if has_uv else "ERROR")
        else:
            mbox.label(text="Place your costume mesh in 'AA Costume' collection.", icon="INFO")

        row = layout.row(align=True)
        row.scale_y = 1.3
        row.operator("aacm.toggle_uv_view", text="Close UV View" if p.uv_view_open else "Open UV Editor", icon="UV")
        row.operator("aacm.toggle_face_orientation", text="Check Normals", icon="NORMALS_FACE")


class AACM_PT_scratch_mat(bpy.types.Panel):
    bl_label = "Step 3 · Materials, Paint & Bake"
    bl_idname = "AACM_PT_scratch_mat"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"

    @classmethod
    def poll(cls, context):
        return context.scene.aacm.workflow_mode == "SCRATCH"

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm
        gp = p.gender_f if p.active_gender == "f" else p.gender_m

        # Material slots
        sbox = layout.box()
        sbox.label(text="Material Slots", icon="MATERIAL")
        row = sbox.row()
        row.template_list("AACM_UL_material_slots", "", gp, "slots", gp, "active_slot_index", rows=3)
        col = row.column(align=True)
        col.operator("aacm.add_material_slot", text="", icon="ADD")
        col.operator("aacm.remove_material_slot", text="", icon="REMOVE")
        srow = sbox.row(align=True)
        srow.operator("aacm.sync_slots_to_mesh", text="Sync Mesh", icon="UV_SYNC_SELECT")
        srow.operator("aacm.write_template_mtl", text="Save .mtl", icon="EXPORT")

        if 0 <= gp.active_slot_index < len(gp.slots):
            slot = gp.slots[gp.active_slot_index]
            if slot.is_skin:
                sbox.label(text=f"{slot.name} (Locked Race Skin)", icon="LOCKED")
            else:
                sbox.prop(slot, "shader")
                sbox.prop(slot, "preset")
                r = sbox.row(align=True)
                r.prop(slot, "shininess")
                r.prop(slot, "normal_strength", text="Normal")

        # Diffuse + Paint & Bake
        tbox = layout.box()
        tbox.prop(gp, "diffuse", text="Diffuse (_df)")
        pb = tbox.row(align=True)
        pb.scale_y = 1.3
        pb.operator("aacm.create_material_id_map", text="Paint Regions", icon="COLOR")
        pb.operator("aacm.bake_highpoly_normal", text="Bake High-Poly", icon="RENDER_RESULT")

        _draw_live_thumbnails(layout, context, p.active_gender or "f")

        prow = layout.row()
        prow.scale_y = 1.35
        prow.enabled = not p.busy_active
        prow.operator("aacm.live_preview_modal", text="Generate Maps & Live Preview", icon="RENDER_STILL")


class AACM_PT_scratch_rig(bpy.types.Panel):
    bl_label = "Step 4 · Rigging & Rope Physics"
    bl_idname = "AACM_PT_scratch_rig"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"

    @classmethod
    def poll(cls, context):
        return context.scene.aacm.workflow_mode == "SCRATCH"

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm

        wrow = layout.row()
        wrow.scale_y = 1.4
        wrow.operator("aacm.auto_transfer_nude_weights", text="Auto-Copy Body Weights from Nude", icon="MOD_DATA_TRANSFER")

        # Pose test
        pbox = layout.box()
        pbox.label(text="Test Deformations (Non-Destructive)", icon="POSE_HLT")
        r1 = pbox.row(align=True)
        r1.scale_y = 1.2
        for pid, lbl in (("BIND", "Bind"), ("RUN", "Run"), ("SIT", "Sit")):
            op = r1.operator("aacm.apply_pose", text=lbl)
            op.pose = pid
        r2 = pbox.row(align=True)
        r2.scale_y = 1.2
        for pid, lbl in (("ARMS_UP", "Arms Up"), ("ROPE_SWING", "Rope Swing")):
            op = r2.operator("aacm.apply_pose", text=lbl)
            op.pose = pid

        # Rope bones
        rbox = layout.box()
        row = rbox.row(align=True)
        row.label(text=f"Rope Bones ({len(p.rope_bones)})", icon="BONE_DATA")
        row.operator("aacm.refresh_rope_bones", text="Refresh", icon="FILE_REFRESH")
        if len(p.rope_bones) > 0:
            rbox.template_list("AACM_UL_rope_bones", "", p, "rope_bones", p, "active_rope_index", rows=4)


class AACM_PT_scratch_races(bpy.types.Panel):
    bl_label = "Step 5 · Fit All Races"
    bl_idname = "AACM_PT_scratch_races"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"

    @classmethod
    def poll(cls, context):
        return context.scene.aacm.workflow_mode == "SCRATCH"

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm
        layout.template_list("AACM_UL_variants", "", p, "variants", p, "active_variant_index", rows=5)

        r1 = layout.row(align=True)
        r1.scale_y = 1.3
        r1.operator("aacm.load_variant", text="Load Variant", icon="IMPORT")
        r1.operator("aacm.export_active_variant", text="Save Mesh", icon="EXPORT")

        r2 = layout.row(align=True)
        r2.scale_y = 1.35
        r2.operator("aacm.autofit_same_gender", text="Auto-Fit Same-Gender", icon="MOD_ARMATURE")
        r2.operator("aacm.batch_export_variants", text="Batch Save", icon="FILE_TICK")


class AACM_PT_scratch_export(bpy.types.Panel):
    bl_label = "Step 6 · Pre-flight & Export"
    bl_idname = "AACM_PT_scratch_export"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"

    @classmethod
    def poll(cls, context):
        return context.scene.aacm.workflow_mode == "SCRATCH"

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm

        r = layout.row(align=True)
        r.scale_y = 1.3
        r.operator("aacm.run_preflight", text=f"Run Pre-flight (E:{p.preflight_errors} W:{p.preflight_warnings})", icon="CHECKMARK")
        r.operator("aacm.render_icon", text="Icon", icon="RENDER_STILL")

        if len(p.issues) > 0:
            layout.template_list("AACM_UL_preflight_issues", "", p, "issues", p, "active_variant_index", rows=4)

        layout.separator()
        _draw_build_release_block(layout, p, simplified=False)


# ==========================================================================================================
# CLASSIC PANELS (Shown only in CLASSIC mode — 100% preserved for power users & backward compatibility)
# ==========================================================================================================

class AACM_PT_scene_rig(bpy.types.Panel):
    bl_label = "Scene & Rig Locks"
    bl_idname = "AACM_PT_scene_rig"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"

    @classmethod
    def poll(cls, context):
        return context.scene.aacm.workflow_mode == "CLASSIC"

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm
        layout.label(text=f"Active Variant: {p.active_variant or 'nu_f'}", icon="ARMATURE_DATA")
        row = layout.row(align=True)
        op = row.operator("aacm.scaffold_scene", text="Load Nude + Rig", icon="OUTLINER_OB_ARMATURE")
        op.variant = p.active_variant or "nu_f"
        op.import_donor = False
        op2 = row.operator("aacm.scaffold_scene", text="+ Donor Mesh", icon="MESH_DATA")
        op2.variant = p.active_variant or "nu_f"
        op2.import_donor = True

        layout.operator("aacm.enforce_locks", icon="LOCKED")
        heel_label = "Hide Heel Floor Plane" if p.show_heel_plane else "Show Heel Floor Plane"
        layout.operator("aacm.toggle_heel_plane", text=heel_label, icon="MESH_GRID")
        nude_shown = scene_ops.nude_reference_visible()
        layout.operator(
            "aacm.toggle_nude_reference",
            text="Hide Nude Reference" if nude_shown else "Show Nude Reference",
            icon="HIDE_OFF" if nude_shown else "HIDE_ON",
        )

        pose_box = layout.box()
        pose_box.label(text="Pose Test (Non-Destructive)", icon="POSE_HLT")
        prow1 = pose_box.row(align=True)
        for pid, lbl in (("BIND", "Bind"), ("RUN", "Run"), ("SIT", "Sit")):
            op = prow1.operator("aacm.apply_pose", text=lbl)
            op.pose = pid
        prow2 = pose_box.row(align=True)
        for pid, lbl in (("ARMS_UP", "Arms Up"), ("ROPE_SWING", "Rope Swing")):
            op = prow2.operator("aacm.apply_pose", text=lbl)
            op.pose = pid

        rbox = layout.box()
        row = rbox.row(align=True)
        row.label(text=f"Rope Bones ({len(p.rope_bones)})", icon="BONE_DATA")
        row.operator("aacm.refresh_rope_bones", text="Refresh", icon="FILE_REFRESH")
        if len(p.rope_bones) > 0:
            rbox.template_list("AACM_UL_rope_bones", "", p, "rope_bones", p, "active_rope_index", rows=4)


class AACM_PT_variants(bpy.types.Panel):
    bl_label = "Variants"
    bl_idname = "AACM_PT_variants"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"

    @classmethod
    def poll(cls, context):
        return context.scene.aacm.workflow_mode == "CLASSIC"

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm
        layout.template_list("AACM_UL_variants", "", p, "variants", p, "active_variant_index", rows=6)

        row = layout.row(align=True)
        row.operator("aacm.load_variant", text="Load Variant", icon="IMPORT")
        row.operator("aacm.export_active_variant", text="Save Mesh", icon="EXPORT")

        af_row = layout.row(align=True)
        af_row.operator("aacm.autofit_same_gender", text="Auto-Fit All Same-Gender", icon="MOD_ARMATURE")
        af_row.operator("aacm.batch_export_variants", text="Batch Save", icon="FILE_TICK")

        if 0 <= p.active_variant_index < len(p.variants):
            v = p.variants[p.active_variant_index]
            box = layout.box()
            box.label(text=f"{v.prefix} — {v.label} [{v.status}]", icon="MESH_DATA")
            hrow = box.row(align=True)
            hrow.prop(v, "heel_offset_height")
            mop = hrow.operator("aacm.measure_heel_from_mesh", text="", icon="DRIVER_DISTANCE")
            mop.variant = v.prefix
            box.prop(v, "donor")
            box.prop(v, "mesh")
            box.prop(v, "lod1")
            box.prop(v, "lod2")
            master = f"nu_{v.gender}"
            if v.prefix != master:
                op = box.operator("aacm.transfer_from_master", text=f"Transfer from {master} (D7)", icon="MOD_DATA_TRANSFER")
                op.source_variant = master
                op.target_variant = v.prefix


class AACM_PT_materials(bpy.types.Panel):
    bl_label = "Materials & Textures"
    bl_idname = "AACM_PT_materials"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"

    @classmethod
    def poll(cls, context):
        return context.scene.aacm.workflow_mode == "CLASSIC"

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm
        layout.prop(p, "active_gender", expand=True)
        gp = p.gender_f if p.active_gender == "f" else p.gender_m

        tbox = layout.box()
        tbox.label(text="Texture Inputs", icon="TEXTURE")
        tbox.prop(gp, "diffuse")
        row = tbox.row(align=True)
        row.prop(gp, "icon")
        row.operator("aacm.render_icon", text="", icon="RENDER_STILL")
        tbox.prop(gp, "template_mtl")
        tbox.prop(gp, "dye_mask")

        sbox = layout.box()
        sbox.label(text="Material Slots", icon="MATERIAL")
        row = sbox.row()
        row.template_list("AACM_UL_material_slots", "", gp, "slots", gp, "active_slot_index", rows=3)
        col = row.column(align=True)
        col.operator("aacm.add_material_slot", text="", icon="ADD")
        col.operator("aacm.remove_material_slot", text="", icon="REMOVE")

        row = sbox.row(align=True)
        row.operator("aacm.load_slots_from_mtl", text="Load .mtl", icon="IMPORT")
        row.operator("aacm.write_template_mtl", text="Write .mtl", icon="EXPORT")
        row.operator("aacm.sync_slots_to_mesh", text="Sync Mesh", icon="UV_SYNC_SELECT")

        if 0 <= gp.active_slot_index < len(gp.slots):
            slot = gp.slots[gp.active_slot_index]
            ed = sbox.box()
            if slot.is_skin:
                ed.label(text=f"{slot.name} (Locked Humanskin Slot)", icon="LOCKED")
            else:
                ed.prop(slot, "name")
                ed.prop(slot, "shader")
                d6_row = ed.row(align=True)
                d6_row.enabled = slot.shader != "Cloth"
                d6_row.prop(slot, "split_gloss")
                if slot.split_gloss and slot.shader != "Cloth":
                    d6_row.prop(slot, "use_glossz")
                row = ed.row(align=True)
                row.prop(slot, "shininess")
                row.prop(slot, "specular_level")
                row = ed.row(align=True)
                row.prop(slot, "alpha_test")
                row.prop(slot, "double_sided")
                ed.separator()
                ed.prop(slot, "normal_strength")
                ed.prop(slot, "preset")
                col = ed.column(align=True)
                col.prop(slot, "base")
                col.prop(slot, "diffuse_amount")
                col.prop(slot, "gamma")
                col.prop(slot, "cavity")
                col.prop(slot, "tint")
                if slot.split_gloss and slot.shader != "Cloth":
                    col.prop(slot, "reflection")
                    col.prop(slot, "spec_shininess")

        nbox = layout.box()
        nbox.prop(
            p,
            "show_advanced_ddn",
            text="Normal Map (_ddn) Layers",
            icon="TRIA_DOWN" if p.show_advanced_ddn else "TRIA_RIGHT",
            emboss=False,
        )
        if p.show_advanced_ddn:
            nbox.prop(gp, "ddn_bypass_path")
            if gp.ddn_bypass_path:
                row = nbox.row(align=True)
                row.prop(gp, "ddn_bypass_flip_green")
                row.prop(gp, "ddn_bypass_strength")
            else:
                nbox.prop(gp, "ddn_bake_enabled")
                if gp.ddn_bake_enabled:
                    row = nbox.row(align=True)
                    row.prop(gp, "ddn_bake_path", text="")
                    row.prop(gp, "ddn_bake_strength", text="Str")
                nbox.prop(gp, "ddn_height_enabled")
                if gp.ddn_height_enabled:
                    nbox.prop(gp, "ddn_height_path", text="")
                    row = nbox.row(align=True)
                    row.prop(gp, "ddn_height_strength")
                    row.prop(gp, "ddn_height_blur")
                    row.prop(gp, "ddn_height_invert")
                nbox.prop(gp, "ddn_diffuse_enabled")
                if gp.ddn_diffuse_enabled:
                    row = nbox.row(align=True)
                    row.prop(gp, "ddn_diffuse_fine")
                    row.prop(gp, "ddn_diffuse_medium")
                    row.prop(gp, "ddn_diffuse_large")
                    row = nbox.row(align=True)
                    row.prop(gp, "ddn_diffuse_strength")
                    row.prop(gp, "ddn_diffuse_ignore_colour")
                    row = nbox.row(align=True)
                    row.prop(gp, "ddn_diffuse_blur")
                    row.prop(gp, "ddn_diffuse_contrast")
                    row.prop(gp, "ddn_diffuse_invert")
                nbox.prop(gp, "ddn_override_enabled")
                if gp.ddn_override_enabled:
                    row = nbox.row(align=True)
                    row.prop(gp, "ddn_override_path", text="")
                    row.prop(gp, "ddn_override_opacity", text="Opac")

        spbox = layout.box()
        spbox.prop(
            p,
            "show_advanced_sp",
            text="Specular (_sp) Bypass & Override",
            icon="TRIA_DOWN" if p.show_advanced_sp else "TRIA_RIGHT",
            emboss=False,
        )
        if p.show_advanced_sp:
            spbox.prop(gp, "sp_bypass_path")
            spbox.prop(gp, "sp_override_path")
            if gp.sp_override_path:
                row = spbox.row(align=True)
                row.prop(gp, "sp_override_mode", text="")
                row.prop(gp, "sp_override_opacity")
            spbox.prop(gp, "sp_full_res")

        pbox = layout.box()
        pbox.label(text="ArcheAge Viewport Preview", icon="SHADING_TEXTURE")
        pbox.prop(p, "preview_half_res")
        row = pbox.row(align=True)
        op1 = row.operator("aacm.apply_preview_shader", text="Apply Shader", icon="MATERIAL")
        op1.generate_maps = False
        op2 = row.operator("aacm.apply_preview_shader", text="Generate Maps + Preview", icon="RENDER_STILL")
        op2.generate_maps = True

        pbbox = layout.box()
        pbbox.label(text="Paint & Bake Helpers", icon="BRUSH_DATA")
        row = pbbox.row(align=True)
        row.operator("aacm.create_material_id_map", text="Paint Regions", icon="COLOR")
        row.operator("aacm.bake_highpoly_normal", text="Bake High-Poly", icon="RENDER_RESULT")


class AACM_PT_preflight(bpy.types.Panel):
    bl_label = "Pre-flight Checks"
    bl_idname = "AACM_PT_preflight"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"

    @classmethod
    def poll(cls, context):
        return context.scene.aacm.workflow_mode == "CLASSIC"

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm
        row = layout.row(align=True)
        row.operator("aacm.run_preflight", text="Run Pre-flight", icon="CHECKMARK")
        row.label(text=f"E:{p.preflight_errors}  F:{p.preflight_autofixes}  W:{p.preflight_warnings}")

        if len(p.issues) > 0:
            layout.template_list("AACM_UL_preflight_issues", "", p, "issues", p, "active_variant_index", rows=5)
        else:
            layout.label(text="No issues reported", icon="INFO")


class AACM_PT_release(bpy.types.Panel):
    bl_label = "Build & Release"
    bl_idname = "AACM_PT_release"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"

    @classmethod
    def poll(cls, context):
        return context.scene.aacm.workflow_mode == "CLASSIC"

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm
        layout.prop(p, "release_out_dir")
        _draw_build_release_block(layout, p, simplified=False)


# ==========================================================================================================
# Configuration & Power-User Controls (Collapsed by Default in All Modes)
# ==========================================================================================================

class AACM_PT_config(bpy.types.Panel):
    bl_label = "Configuration & Advanced"
    bl_idname = "AACM_PT_config"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm
        gp = p.gender_f if p.active_gender == "f" else p.gender_m

        mbox = layout.box()
        mbox.label(text="UI Mode & Workspace", icon="PREFERENCES")
        mbox.prop(p, "workflow_mode", text="Mode")
        mbox.prop(p, "auto_preview_on_change")
        mbox.prop(p, "preview_half_res")
        wrow = mbox.row(align=True)
        wrow.operator("aacm.enter_studio_workspace", text="Clean Studio View", icon="WORKSPACE")
        wrow.operator("aacm.restore_blender_ui", text="Full Blender UI", icon="BLENDER")
        mbox.operator("aacm.quick_setup", text="Re-run Pak / Refs Setup", icon="TOOL_SETTINGS")

        # Power-user toggles (all OFF by default)
        abox = layout.box()
        abox.label(text="Power-User Panels (Optional)", icon="MODIFIER")
        abox.prop(p, "cfg_show_advanced_ids")
        if p.cfg_show_advanced_ids:
            col = abox.column(align=True)
            col.prop(p, "item_id")
            col.prop(p, "armor_asset_id")
            col.prop(p, "icon_id_f")
            col.prop(p, "icon_id_m")
            col.prop(p, "item_asset_id_start")
            r = abox.row(align=True)
            r.prop(p, "non_temperable")
            r.prop(p, "strict")

        abox.prop(p, "cfg_show_advanced_materials")
        if p.cfg_show_advanced_materials:
            abox.prop(gp, "template_mtl")
            abox.prop(gp, "dye_mask")
            abox.prop(gp, "ddn_bypass_path")
            abox.prop(gp, "sp_bypass_path")
            abox.prop(gp, "sp_full_res")
            r = abox.row(align=True)
            r.operator("aacm.load_slots_from_mtl", text="Load .mtl")
            r.operator("aacm.write_template_mtl", text="Write .mtl")

        abox.prop(p, "cfg_show_advanced_lods")
        if p.cfg_show_advanced_lods:
            abox.prop(p, "lods_enabled")
            if p.lods_enabled:
                r = abox.row(align=True)
                r.prop(p, "lod1_ratio")
                r.prop(p, "lod2_ratio")
            r = abox.row(align=True)
            r.prop(p, "extras_dyeing")
            r.prop(p, "extras_hood")

        abox.prop(p, "cfg_show_advanced_variants")
        if p.cfg_show_advanced_variants:
            abox.prop(p, "release_out_dir")
            abox.prop(p, "auto_sync")
            abox.operator("aacm.check_cli", text="Check aacm CLI", icon="CONSOLE")


CLASSES = (
    AACM_OT_new_costume,
    AACM_OT_open_project,
    AACM_OT_save_project,
    AACM_OT_reload_project,
    AACM_OT_check_cli,
    AACM_OT_clear_donor_search,
    AACM_OT_set_finish_preset,
    AACM_PT_project,
    AACM_PT_modify_parts,
    AACM_PT_modify_look,
    AACM_PT_modify_export,
    AACM_PT_scratch_ref,
    AACM_PT_scratch_model,
    AACM_PT_scratch_mat,
    AACM_PT_scratch_rig,
    AACM_PT_scratch_races,
    AACM_PT_scratch_export,
    AACM_PT_scene_rig,
    AACM_PT_variants,
    AACM_PT_materials,
    AACM_PT_preflight,
    AACM_PT_release,
    AACM_PT_config,
)
