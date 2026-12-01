"""N-panel UI ("AA Costume") and P5.1 project operators."""

from __future__ import annotations

from pathlib import Path

import bpy
from bpy.props import StringProperty

from . import cli_bridge, sync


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

        # P5.9: auto-assign next collision-free custom ID block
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

        # P5.10: optional 1-click donor auto-fill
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


class AACM_PT_project(bpy.types.Panel):
    bl_label = "Project & Metadata"
    bl_idname = "AACM_PT_project"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm

        row = layout.row(align=True)
        row.operator("aacm.new_costume", icon="FILE_NEW")
        row.operator("aacm.open_project", text="Open", icon="FILE_FOLDER")

        # Browseable AAClassic Donor List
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

        # P5.9 collapsible Advanced: IDs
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

        # P5.9 collapsible Advanced: LODs & Extras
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


class AACM_PT_scene_rig(bpy.types.Panel):
    bl_label = "Scene & Rig Locks"
    bl_idname = "AACM_PT_scene_rig"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"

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

        # Heel floor-plane preview (P5.6)
        heel_label = "Hide Heel Floor Plane" if p.show_heel_plane else "Show Heel Floor Plane"
        layout.operator("aacm.toggle_heel_plane", text=heel_label, icon="MESH_GRID")

        # Pose test library (P5.12)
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

        # Rope bone picker (P5.6)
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

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm
        layout.template_list("AACM_UL_variants", "", p, "variants", p, "active_variant_index", rows=6)

        row = layout.row(align=True)
        row.operator("aacm.load_variant", text="Load Variant", icon="IMPORT")
        row.operator("aacm.export_active_variant", text="Save Mesh", icon="EXPORT")

        # P5.14 Auto-Fit & Batch Export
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

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm
        layout.prop(p, "active_gender", expand=True)
        gp = p.gender_f if p.active_gender == "f" else p.gender_m

        # Texture inputs
        tbox = layout.box()
        tbox.label(text="Texture Inputs", icon="TEXTURE")
        tbox.prop(gp, "diffuse")
        row = tbox.row(align=True)
        row.prop(gp, "icon")
        row.operator("aacm.render_icon", text="", icon="RENDER_STILL")
        tbox.prop(gp, "template_mtl")
        tbox.prop(gp, "dye_mask")

        # Material slots (restricted shaders + D6 split/colour switch)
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

        # Normal map generator layers (P5.9 collapsible)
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

        # Specular global options (P5.9 collapsible)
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

        # Viewport preview shader (P5.5 + P5.11 fast half-res)
        pbox = layout.box()
        pbox.label(text="ArcheAge Viewport Preview", icon="SHADING_TEXTURE")
        pbox.prop(p, "preview_half_res")
        row = pbox.row(align=True)
        op1 = row.operator("aacm.apply_preview_shader", text="Apply Shader", icon="MATERIAL")
        op1.generate_maps = False
        op2 = row.operator("aacm.apply_preview_shader", text="Generate Maps + Preview", icon="RENDER_STILL")
        op2.generate_maps = True

        # Paint & Bake helpers (P5.13)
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

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm
        layout.prop(p, "release_out_dir")

        # P5.8 fast look-dev & auto-save options
        opts = layout.box()
        opts.prop(p, "fast_test_skip_lods")
        opts.prop(p, "textures_meshes_only")
        opts.prop(p, "auto_save_mesh_on_build")
        opts.prop(p, "auto_render_missing_icon")

        col = layout.column(align=True)
        col.enabled = not p.build_in_progress
        col.scale_y = 1.3
        col.operator("aacm.test_on_12", text="Test on 1.2", icon="PLAY")
        col.operator("aacm.export_release", text="Export Release", icon="PACKAGE")

        # P5.8 live build status + spawn command copy + 1.2 pak status badge
        sbox = layout.box()
        sbox.label(
            text=p.build_progress_msg or "Ready",
            icon="TIME" if p.build_in_progress else "INFO",
        )
        row = sbox.row(align=True)
        row.operator("aacm.copy_spawn_cmd", text=f"Copy /item add self {p.item_id}", icon="COPYDOWN")
        prow = sbox.row(align=True)
        prow.label(
            text=f"1.2 Pak: {p.pak_status_text}",
            icon="SEQUENCE_COLOR_03" if p.pak_is_patched else "SEQUENCE_COLOR_04",
        )
        prow.operator("aacm.refresh_pak_status", text="", icon="FILE_REFRESH")

        layout.separator()
        layout.operator("aacm.restore_12", text="Restore 1.2 Pak & DB", icon="LOOP_BACK")


CLASSES = (
    AACM_OT_new_costume,
    AACM_OT_open_project,
    AACM_OT_save_project,
    AACM_OT_reload_project,
    AACM_OT_check_cli,
    AACM_PT_project,
    AACM_PT_scene_rig,
    AACM_PT_variants,
    AACM_PT_materials,
    AACM_PT_preflight,
    AACM_PT_release,
)
