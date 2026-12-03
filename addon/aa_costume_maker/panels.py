"""Unified 5-stage progressive-disclosure N-panel UI ("AA Costume") + Workspace & Setup."""

from __future__ import annotations

import textwrap

import bpy

from . import common, live_preview, preflight_ops, scene_ops, workspace_ops
from .project_ops import _slug_from_name  # noqa: F401


# ==========================================================================================================
# Shared UI drawing helpers
# ==========================================================================================================


def _draw_wrapped_lines(layout: bpy.types.UILayout, text: str, *, icon: str = "NONE", width: int = 32) -> None:
    """Wrap multi-sentence text across panel rows so long explanations are never clipped."""
    lines: list[str] = []
    for para in (text or "").splitlines():
        wrapped = textwrap.wrap(para.strip(), width=width) if para.strip() else []
        lines.extend(wrapped or [""])
    for idx, line in enumerate(lines):
        if line:
            layout.label(text=line, icon=icon if idx == 0 else "NONE")


def _drawer(
    layout: bpy.types.UILayout,
    data,
    prop_name: str,
    text: str,
    *,
    force_open: bool = False,
    parent_box: bpy.types.UILayout | None = None,
) -> tuple[bpy.types.UILayout, bool]:
    """Draw a collapsible drawer toggle header and return `(box, is_open)`."""
    box = parent_box if parent_box is not None else layout.box()
    is_open = bool(getattr(data, prop_name)) or force_open
    box.prop(data, prop_name, text=text, icon="TRIA_DOWN" if is_open else "TRIA_RIGHT", emboss=False)
    return box, is_open


def _draw_race_quick_switcher(layout: bpy.types.UILayout, p) -> None:
    """Quick 6-race switcher row for the active gender."""
    box = layout.box()
    g = p.active_gender or "f"
    box.label(text=f"Race Preview ({'Female' if g == 'f' else 'Male'})", icon="GROUP_BONE")
    row = box.row(align=True)
    for prefix, short in (("nu", "Nui"), ("el", "Elf"), ("ha", "Har"), ("fe", "Fir"), ("dw", "Dwf"), ("wa", "Wrb")):
        op = row.operator("aacm.switch_race", text=short, depress=(p.active_variant == f"{prefix}_{g}"))
        op.race = prefix


def _draw_pose_bar(layout: bpy.types.UILayout, p) -> None:
    """Shared deformation pose test bar."""
    pbox = layout.box()
    pbox.label(text=f"Pose Check (Current: {p.active_pose or 'BIND'})", icon="POSE_HLT")
    for row_poses in ((("BIND", "Bind"), ("RUN", "Run"), ("SIT", "Sit")), (("ARMS_UP", "Arms Up"), ("ROPE_SWING", "Rope Swing"))):
        r = pbox.row(align=True)
        r.scale_y = 1.2
        for pid, lbl in row_poses:
            op = r.operator("aacm.apply_pose", text=lbl, depress=(p.active_pose == pid))
            op.pose = pid


def _draw_live_thumbnails(layout: bpy.types.UILayout, context, gender: str) -> None:
    """Draw inline live thumbnails for Diffuse, Normal, Specular, Regions, and 40x40 Icon."""
    maps = live_preview.get_preview_map_paths(context.scene, gender)
    items = [
        ("Diffuse", maps.get("diffuse")),
        ("Normal", maps.get("normal")),
        ("Specular", maps.get("specular")),
        ("Regions", maps.get("regions")),
        ("Icon", maps.get("icon")),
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
        col.template_icon(icon_value=iid, scale=2.8)
        col.label(text=lbl)


def _draw_slot_guardrail_warnings(layout: bpy.types.UILayout, gp, slot) -> None:
    """Show inline specular/normal guardrail warnings whenever settings risk plastic glare or noisy normals."""
    msgs = [line.strip() for line in (getattr(gp, "last_preview_warnings", "") or "").splitlines() if line.strip()]
    if slot is not None and not common.is_skin_slot(slot=slot) and not common.is_cut_slot(slot=slot):
        if slot.base > 0.35:
            msgs.append(f"Base Specular ({slot.base:.2f}) > 0.35 may cause harsh plastic sheen on cloth/leather.")
        if slot.tint > 0.20 and slot.preset != "metal":
            msgs.append(f"Specular Tint ({slot.tint:.2f}) > 0.20 can tint cloth highlights unnaturally.")
    if not msgs:
        return
    wbox = layout.box()
    wbox.alert = True
    wbox.label(text="Look-Dev Guardrail Warning", icon="ERROR")
    for m in msgs:
        _draw_wrapped_lines(wbox, m, width=32)


def _draw_preflight_block(layout: bpy.types.UILayout, p) -> None:
    """Shared Pre-flight Summary, Auto-Fix All Safe button, Issue List, and Wrapped Detail Box."""
    box = layout.box()
    has_err, has_warn = p.preflight_errors > 0, p.preflight_warnings > 0
    status_icon = "CANCEL" if has_err else ("INFO" if has_warn else "CHECKMARK")
    hrow = box.row(align=True)
    if has_err:
        hrow.alert = True
    hrow.label(
        text=f"Pre-flight: {p.preflight_errors} Errors · {p.preflight_autofixes} Auto-Fixed · {p.preflight_warnings} Warnings",
        icon=status_icon,
    )

    brow = box.row(align=True)
    brow.scale_y = 1.2
    brow.operator("aacm.run_preflight", text="Run Pre-flight", icon="CHECKMARK")
    safe_cnt = sum(1 for it in p.issues if it.fixable and it.auto_fix_safe)
    sub = brow.row(align=True)
    sub.enabled = safe_cnt > 0
    sub.operator(
        "aacm.fix_all_safe_issues",
        text=f"Auto-Fix Safe ({safe_cnt})" if safe_cnt else "Auto-Fix Safe",
        icon="TOOL_SETTINGS",
    )

    if len(p.issues) == 0:
        box.label(text="No issues currently flagged — run Pre-flight before release.", icon="INFO")
        return

    box.template_list("AACM_UL_preflight_issues", "", p, "issues", p, "active_issue_index", rows=4)
    if 0 <= p.active_issue_index < len(p.issues):
        it = p.issues[p.active_issue_index]
        dbox = box.box()
        ic = "CANCEL" if it.level == "error" else ("FILE_REFRESH" if it.level == "autofix" else "INFO")
        dbox.label(text=it.title or it.check, icon=ic)
        if it.message and it.message != it.title:
            _draw_wrapped_lines(dbox, it.message, width=32)
        if it.impact:
            _draw_wrapped_lines(dbox, f"Impact: {it.impact}", icon="ERROR", width=32)
        if it.fix_hint:
            _draw_wrapped_lines(dbox, f"How to fix: {it.fix_hint}", icon="HELP", width=32)
        if it.selectable or it.fixable:
            arow = dbox.row(align=True)
            if it.selectable:
                arow.operator("aacm.select_issue", text="Select Problem Verts", icon="RESTRICT_SELECT_OFF").check = it.check
            if it.fixable:
                arow.operator("aacm.fix_issue", text="Auto-Fix This Issue", icon="TOOL_SETTINGS").check = it.check


def _draw_extras_section(layout: bpy.types.UILayout, p, gp) -> None:
    ebox, is_open = _drawer(
        layout, p, "show_advanced_extras", f"Extras (Dye / Colour Variants [{len(p.colour_variants)}] / Hood)"
    )
    if not is_open:
        return
    ebox.prop(p, "extras_dyeing")
    if p.extras_dyeing:
        ebox.prop(gp, "dye_mask", text="Dye Mask")
        ebox.operator("aacm.generate_dye_mask_from_regions", text="Generate Dye Mask from Regions", icon="IMAGE_RGB")

    cbox = ebox.box()
    cbox.label(text="Colour Variants (_vNNN)", icon="COLOR")
    crow = cbox.row()
    crow.template_list("AACM_UL_colour_variants", "", p, "colour_variants", p, "active_colour_variant_index", rows=2)
    ccol = crow.column(align=True)
    ccol.operator("aacm.add_colour_variant", text="", icon="ADD")
    ccol.operator("aacm.remove_colour_variant", text="", icon="REMOVE")
    if 0 <= p.active_colour_variant_index < len(p.colour_variants):
        cv = p.colour_variants[p.active_colour_variant_index]
        for prop_name in ("suffix", "name", "diffuse_f", "diffuse_m"):
            cbox.prop(cv, prop_name)

    ebox.prop(p, "extras_hood")
    if p.extras_hood and 0 <= p.active_variant_index < len(p.variants):
        v = p.variants[p.active_variant_index]
        ebox.prop(v, "hood_mesh", text=f"Hood Mesh ({v.prefix})")


def _draw_localization_section(layout: bpy.types.UILayout, p) -> None:
    lbox, is_open = _drawer(layout, p, "show_advanced_loc", "Localization (de / fr / ko)")
    if not is_open:
        return
    col = lbox.column(align=True)
    for prop_name in ("loc_de_name", "loc_de_desc", "loc_fr_name", "loc_fr_desc", "loc_ko_name", "loc_ko_desc"):
        col.prop(p, prop_name)


# ==========================================================================================================
# Unified 5-Stage Progressive-Disclosure Panels + Workspace & Setup
# ==========================================================================================================


class AACM_PT_project(bpy.types.Panel):
    bl_label = "1 · Project & Source"
    bl_idname = "AACM_PT_project"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm
        gp = common.active_gender_props(context.scene)

        live_preview.draw_busy_banner(layout, p)

        setup = workspace_ops.detect_setup_status(context)
        if (not setup["configured"]) or (not p.costume_json and setup.get("missing_items")):
            sbox = layout.box()
            sbox.label(
                text="Setup Status" if setup["configured"] else "First-Time Setup Needed",
                icon="CHECKMARK" if not setup.get("missing_items") else "PREFERENCES",
            )
            checks = (
                ("aacm CLI", setup.get("cli_ok", False)),
                ("1.2 Reference Pak", setup.get("has_12", False)),
                ("AAClassic 3.5 Refs", setup.get("has_aac", False)),
                ("1.2 Client DB", setup.get("has_12_db", False)),
                ("paktool Binary", setup.get("has_paktool", False)),
            )
            for lbl, ok in checks:
                sbox.label(text=lbl, icon="CHECKMARK" if ok else "CANCEL")
            btn = sbox.row()
            btn.scale_y = 1.35
            btn.operator("aacm.quick_setup", text="Auto-Configure & Build Refs", icon="PLAY")

        qrow = layout.row(align=True)
        qrow.scale_y = 1.3
        qrow.operator("aacm.set_workflow_mode", text="Modify Donor", icon="BRUSH_DATA").mode = "MODIFY"
        qrow.operator("aacm.new_costume", text="New From Scratch", icon="MESH_CUBE").scaffold_empty_rig = True
        qrow.operator("aacm.open_project", text="Open", icon="FILE_FOLDER")

        if p.costume_json:
            prow = layout.row(align=True)
            prow.prop(p, "costume_json", text="")
            prow.operator("aacm.save_project", text="", icon="FILE_TICK")
            prow.operator("aacm.reload_project", text="", icon="FILE_REFRESH")

        donor_lbl = f"Donor Browser ({len(p.donors)} Costumes)" if len(p.donors) else "Donor Browser (212 Costumes)"
        auto_open_donors = (not p.costume_json) and (p.workflow_mode in ("START", "MODIFY"))
        dbox, donor_open = _drawer(layout, p, "show_donor_browser", donor_lbl, force_open=auto_open_donors)
        if donor_open:
            top = dbox.row(align=True)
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
                    matches = sum(1 for it in p.donors if q in it.code.lower() or q in (it.display_name or "").lower())
                    dbox.label(text=f"Found {matches} of {len(p.donors)} costumes", icon="FILTER")
                dbox.template_list("AACM_UL_donors", "", p, "donors", p, "active_donor_index", rows=5)
                if 0 <= p.active_donor_index < len(p.donors):
                    sel = p.donors[p.active_donor_index]
                    iid = live_preview.get_image_icon_id(live_preview.find_donor_icon_path(sel.code))
                    irow = dbox.row(align=True)
                    if iid:
                        irow.template_icon(icon_value=iid, scale=2.5)
                    icol = irow.column(align=True)
                    icol.label(text=sel.display_name or sel.code)
                    genders = "/".join(g for ok, g in ((sel.has_f, "F"), (sel.has_m, "M")) if ok) or "?"
                    icol.label(text=f"{sel.code} · {sel.variant_count} variants ({genders})")
                lrow = dbox.row()
                lrow.scale_y = 1.35
                lrow.enabled = not (p.busy_active or p.build_in_progress)
                lrow.operator("aacm.studio_load_donor", text="Load Selected Costume", icon="IMPORT")
            else:
                lrow = dbox.row()
                lrow.scale_y = 1.3
                lrow.operator("aacm.refresh_donors", text="Load All Costumes", icon="FILE_REFRESH")

        mbox = layout.box()
        mbox.prop(p, "name", text="Item Name")
        mbox.prop(p, "description", text="Tooltip")
        trow = mbox.row(align=True)
        trow.prop(p, "target_12", toggle=True)
        trow.prop(p, "target_aac35", toggle=True)
        grow = mbox.row(align=True)
        grow.scale_y = 1.2
        grow.prop(p, "active_gender", expand=True)
        _draw_race_quick_switcher(mbox, p)

        idbox, ids_open = _drawer(layout, p, "show_advanced_ids", f"Code, IDs & Strict Mode ({p.code} · {p.item_id})")
        if ids_open:
            col = idbox.column(align=True)
            for prop_name in ("code", "item_id", "armor_asset_id", "icon_id_f", "icon_id_m", "item_asset_id_start"):
                col.prop(p, prop_name)
            r = idbox.row(align=True)
            r.prop(p, "non_temperable")
            r.prop(p, "strict")

        _draw_extras_section(layout, p, gp)
        _draw_localization_section(layout, p)

        if p.last_status:
            layout.label(text=p.last_status, icon="INFO")


class AACM_PT_mesh_rig(bpy.types.Panel):
    bl_label = "2 · Mesh, Parts & Rigging"
    bl_idname = "AACM_PT_mesh_rig"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm
        mesh_obj = scene_ops.find_scene_costume_mesh()
        arm_obj = scene_ops.find_scene_armature()

        if mesh_obj is not None:
            mbox = layout.box()
            diag = preflight_ops._scene_mesh_diagnostics(mesh_obj, arm_obj, gp=common.active_gender_props(context.scene))
            tris, rverts = diag["est_tris"], diag["est_render_verts"]
            mbox.label(text=f"Mesh: {mesh_obj.name} ({tris:,} / 12k tris)", icon="CHECKMARK" if tris <= 12000 else "ERROR")
            mbox.label(text=f"Est Render Verts: {rverts:,} / 65,535 max", icon="CHECKMARK" if rverts <= 65535 else "CANCEL")
            uv_cnt = diag["uv_count"]
            if uv_cnt == 0:
                mbox.label(text="UVMap: Missing (unwrap on 2:1 sheet)", icon="ERROR")
            elif uv_cnt > 1:
                mbox.label(text=f"UVMaps: {uv_cnt} found (keep 1)", icon="ERROR")
            elif diag["uv_oob_verts"]:
                mbox.label(text=f"UVMap: {len(diag['uv_oob_verts'])} verts outside 0..1", icon="ERROR")
            else:
                mbox.label(text="UVMap: 1 layer in 0..1 bounds", icon="CHECKMARK")
            if diag["uv_skin_zone_verts"]:
                mbox.label(text=f"Skin-Atlas UV Warning: {len(diag['uv_skin_zone_verts'])} verts on right side", icon="ERROR")
            if diag["unapplied_transforms"]:
                trow = mbox.row(align=True)
                trow.alert = True
                trow.label(text="Unapplied Transforms!", icon="ERROR")
                trow.operator("aacm.apply_costume_transforms", text="Apply Now", icon="CHECKMARK")
            variant_meshes = (
                scene_ops.find_variant_costume_meshes(p.active_variant)
                if hasattr(scene_ops, "find_variant_costume_meshes")
                else []
            )
            if len(variant_meshes) > 1:
                jrow = mbox.row(align=True)
                jrow.alert = True
                jrow.label(text=f"{len(variant_meshes)} costume objects!", icon="ERROR")
                jrow.operator("aacm.join_costume_meshes", text="Join Now", icon="LINKED")

        pbox = layout.box()
        row = pbox.row(align=True)
        row.scale_y = 1.25
        row.operator("aacm.scan_mesh_parts", text="Scan Parts", icon="OUTLINER_OB_MESH")
        row.operator("aacm.restore_all_parts", text="Restore All", icon="LOOP_BACK")
        if len(p.mesh_parts) > 0:
            pbox.template_list("AACM_UL_mesh_parts", "", p, "mesh_parts", p, "active_part_index", rows=5)
            arow = pbox.row(align=True)
            arow.operator("aacm.isolate_part", text="Isolate", icon="RESTRICT_VIEW_OFF")
            arow.operator("aacm.invert_parts", text="Invert", icon="ARROW_LEFTRIGHT")
            arow.operator("aacm.clear_part_highlight", text="Clear", icon="X")
            if any(getattr(it, "is_cut", False) for it in p.mesh_parts):
                pbox.label(text="Ghost icon = Hair-Cut volume (invisible in-game)", icon="GHOST_ENABLED")
        else:
            pbox.label(text="Load or scan a costume to list removable parts.", icon="INFO")

        nude_shown = scene_ops.nude_reference_visible()
        layout.operator(
            "aacm.toggle_nude_reference",
            text="Hide Nude Body" if nude_shown else "Show Nude Body",
            icon="HIDE_OFF" if nude_shown else "HIDE_ON",
        )
        layout.prop(p, "show_cut_volumes", text="Show Hair-Cut Volumes")
        uv_row = layout.row(align=True)
        uv_row.scale_y = 1.2
        uv_row.operator("aacm.toggle_uv_view", text="Close UV Map View" if p.uv_view_open else "Open UV Map View", icon="UV")
        uv_row.operator("aacm.export_uv_layout", text="Export UV PNG", icon="EXPORT")
        layout.operator("aacm.toggle_face_orientation", text="Check Normals", icon="NORMALS_FACE")

        _draw_pose_bar(layout, p)

        tbox, modeling_open = _drawer(layout, p, "show_modeling_tools", "Modeling, Skin & Rope Physics")
        if modeling_open:
            v_active = p.active_variant or "nu_f"
            srow = tbox.row(align=True)
            op_nude = srow.operator("aacm.scaffold_scene", text="Load Nude + Locked Rig", icon="OUTLINER_OB_ARMATURE")
            op_nude.variant, op_nude.import_donor = v_active, False
            op_don = srow.operator("aacm.scaffold_scene", text="+ Donor Mesh", icon="MESH_DATA")
            op_don.variant, op_don.import_donor = v_active, True

            tbox.operator("aacm.drop_mesh", text="Import Mesh (.fbx/.obj/.glb/.chr/.npz)", icon="IMPORT")

            erow = tbox.row(align=True)
            erow.operator("aacm.extract_exposed_skin", text="Extract Exposed Skin", icon="USER")
            erow.operator("aacm.join_costume_meshes", text="Join Meshes", icon="LINKED")

            tbox.operator("aacm.auto_transfer_nude_weights", text="Auto-Copy Body Weights from Nude", icon="MOD_DATA_TRANSFER")
            lrow = tbox.row(align=True)
            lrow.operator("aacm.apply_costume_transforms", text="Apply Transforms", icon="OBJECT_ORIGIN")
            lrow.operator("aacm.enforce_locks", text="Enforce Locks", icon="LOCKED")

            rbox = tbox.box()
            rrow = rbox.row(align=True)
            rrow.label(text=f"Rope Bones ({len(p.rope_bones)})", icon="BONE_DATA")
            rrow.operator("aacm.refresh_rope_bones", text="Refresh", icon="FILE_REFRESH")
            if len(p.rope_bones) > 0:
                rbox.template_list("AACM_UL_rope_bones", "", p, "rope_bones", p, "active_rope_index", rows=4)


class AACM_PT_materials(bpy.types.Panel):
    bl_label = "3 · Materials & Look"
    bl_idname = "AACM_PT_materials"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm
        gp = common.active_gender_props(context.scene)

        tbox = layout.box()
        tbox.label(text="Drag & drop a PNG/DDS onto the 3D view, or browse:", icon="TEXTURE")
        tbox.prop(gp, "diffuse", text="Diffuse (_df)")
        erow = tbox.row(align=True)
        erow.operator("aacm.open_external_texture", text="Open in 2D Editor", icon="GREASEPENCIL").kind = "diffuse"
        erow.operator("aacm.reload_textures", text="Reload", icon="FILE_REFRESH")
        irow = tbox.row(align=True)
        irow.prop(gp, "icon", text="Icon (40x40)")
        irow.operator("aacm.render_icon", text="Render 40x40 Icon", icon="RENDER_STILL")
        _draw_live_thumbnails(tbox, context, p.active_gender or "f")

        sbox = layout.box()
        sbox.label(text="Material Slots & Finish", icon="MATERIAL")
        row = sbox.row()
        row.template_list("AACM_UL_material_slots", "", gp, "slots", gp, "active_slot_index", rows=3)
        col = row.column(align=True)
        col.operator("aacm.add_material_slot", text="", icon="ADD")
        col.operator("aacm.remove_material_slot", text="", icon="REMOVE")
        col.operator("aacm.add_skin_slot", text="", icon="USER")
        srow = sbox.row(align=True)
        srow.operator("aacm.load_slots_from_mtl", text="Load .mtl", icon="IMPORT")
        srow.operator("aacm.write_template_mtl", text="Write .mtl", icon="EXPORT")
        srow.operator("aacm.sync_slots_to_mesh", text="Sync Mesh", icon="UV_SYNC_SELECT")

        slot = gp.slots[gp.active_slot_index] if 0 <= gp.active_slot_index < len(gp.slots) else None
        if slot is not None:
            ed = sbox.box()
            if common.is_skin_slot(slot=slot):
                ed.label(text=f"{slot.name} (Locked Race Skin — auto-swapped per race)", icon="LOCKED")
            elif common.is_cut_slot(slot=slot):
                ed.label(text=f"{slot.name} (Invisible Hair-Cut NoDraw Volume)", icon="GHOST_ENABLED")
                ed.prop(slot, "shader")
            else:
                prow = ed.row(align=True)
                prow.scale_y = 1.3
                for pid, lbl in (("cloth", "Cloth"), ("leather", "Leather"), ("metal", "Metal")):
                    prow.operator("aacm.set_finish_preset", text=lbl, depress=(slot.preset == pid)).preset = pid
                ed.prop(slot, "shader")
                r1 = ed.row(align=True)
                r1.prop(slot, "shininess")
                r1.prop(slot, "specular_level")
                ed.prop(slot, "normal_strength", text="Normal Depth")
                r2 = ed.row(align=True)
                r2.prop(slot, "alpha_test")
                r2.prop(slot, "double_sided")

        _draw_slot_guardrail_warnings(layout, gp, slot)

        ibox = layout.box()
        ibox.label(text="Viewport Inspection & Preview", icon="SHADING_TEXTURE")
        ibox.prop(p, "preview_channel", text="Inspect")
        ibox.prop(p, "preview_lighting", text="Lighting")
        ibox.prop(p, "preview_half_res")
        brow = ibox.row(align=True)
        brow.scale_y = 1.25
        brow.enabled = not p.busy_active
        brow.operator("aacm.live_preview_modal", text="Refresh 3D Preview", icon="RENDER_STILL")
        brow.operator("aacm.apply_preview_shader", text="Apply Shader", icon="MATERIAL").generate_maps = False

        pbbox, paint_open = _drawer(layout, p, "show_paint_bake", "Paint Regions & High-Poly Bake")
        if paint_open:
            pbbox.prop(gp, "material_id_map", text="Regions Map")
            pbrow = pbbox.row(align=True)
            pbrow.operator("aacm.create_material_id_map", text="Paint Regions", icon="COLOR")
            pbrow.operator("aacm.bake_highpoly_normal", text="Bake High-Poly", icon="RENDER_RESULT")

        nbox, ddn_open = _drawer(layout, p, "show_advanced_ddn", "Normal Map (_ddn) Layers")
        if ddn_open:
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
                    for props_row in (
                        ("ddn_diffuse_fine", "ddn_diffuse_medium", "ddn_diffuse_large"),
                        ("ddn_diffuse_strength", "ddn_diffuse_ignore_colour"),
                        ("ddn_diffuse_blur", "ddn_diffuse_contrast", "ddn_diffuse_invert"),
                    ):
                        row = nbox.row(align=True)
                        for prop_name in props_row:
                            row.prop(gp, prop_name)
                nbox.prop(gp, "ddn_override_enabled")
                if gp.ddn_override_enabled:
                    row = nbox.row(align=True)
                    row.prop(gp, "ddn_override_path", text="")
                    row.prop(gp, "ddn_override_opacity", text="Opac")

        spbox, sp_open = _drawer(layout, p, "show_advanced_sp", "Specular (_sp), Curves & .mtl")
        if sp_open:
            if slot is not None and not common.is_skin_slot(slot=slot) and not common.is_cut_slot(slot=slot):
                d6_row = spbox.row(align=True)
                d6_row.enabled = slot.shader != "Cloth"
                d6_row.prop(slot, "split_gloss")
                if slot.split_gloss and slot.shader != "Cloth":
                    d6_row.prop(slot, "use_glossz")
                col = spbox.column(align=True)
                for prop_name in ("base", "diffuse_amount", "gamma", "cavity", "tint"):
                    col.prop(slot, prop_name)
                if slot.split_gloss and slot.shader != "Cloth":
                    col.prop(slot, "reflection")
                    col.prop(slot, "spec_shininess")
            for prop_name in ("template_mtl", "dye_mask", "sp_bypass_path", "sp_bypass_r", "sp_bypass_g", "sp_bypass_b", "sp_override_path"):
                spbox.prop(gp, prop_name)
            if gp.sp_override_path:
                row = spbox.row(align=True)
                row.prop(gp, "sp_override_mode", text="")
                row.prop(gp, "sp_override_opacity")
            spbox.prop(gp, "sp_full_res")


class AACM_PT_variants(bpy.types.Panel):
    bl_label = "4 · Race Variants & Heels"
    bl_idname = "AACM_PT_variants"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm
        v = common.active_variant_row(context.scene)

        if v is not None:
            cbox = layout.box()
            cbox.label(text=f"Active: {v.prefix} — {v.label} [{v.status}]", icon="MESH_DATA")
            hrow = cbox.row(align=True)
            hrow.prop(v, "heel_offset_height", text="Heel Height (m)")
            hrow.operator("aacm.measure_heel_from_mesh", text="", icon="DRIVER_DISTANCE").variant = v.prefix
            cbox.operator(
                "aacm.toggle_heel_plane",
                text="Hide Floor Plane" if p.show_heel_plane else "Show Floor Plane",
                icon="MESH_GRID",
            )
            cbox.prop(v, "detail_preset", text="Hair / Head Visibility")
            if v.detail_preset == "CUSTOM":
                cbox.prop(v, "detail", text="Custom Detail Int")

        arow = layout.row(align=True)
        arow.scale_y = 1.3
        arow.operator("aacm.autofit_same_gender", text="Auto-Fit All Same-Gender Races", icon="MOD_ARMATURE")
        arow.operator("aacm.export_active_variant", text="Save Active Mesh", icon="EXPORT")
        layout.prop(p, "autofit_recalc_heels")
        layout.prop(p, "auto_save_on_switch")

        vbox, matrix_open = _drawer(layout, p, "show_variant_matrix", "All 12 Race Variants")
        if matrix_open:
            vbox.template_list("AACM_UL_variants", "", p, "variants", p, "active_variant_index", rows=5)
            vrow = vbox.row(align=True)
            vrow.operator("aacm.load_variant", text="Load Variant", icon="IMPORT")
            vrow.operator("aacm.batch_export_variants", text="Batch Save", icon="FILE_TICK")

            if 0 <= p.active_variant_index < len(p.variants):
                sel = p.variants[p.active_variant_index]
                sbox = vbox.box()
                for prop_name in ("donor", "mesh", "lod1", "lod2", "hood_mesh"):
                    sbox.prop(sel, prop_name)
                master = f"nu_{sel.gender}"
                if sel.prefix != master:
                    op = sbox.operator("aacm.transfer_from_master", text=f"Transfer from {master} (D7)", icon="MOD_DATA_TRANSFER")
                    op.source_variant, op.target_variant = master, sel.prefix

            lbox, lod_open = _drawer(vbox, p, "show_advanced_lods", "LOD Generation Ratios")
            if lod_open:
                lbox.prop(p, "lods_enabled")
                if p.lods_enabled:
                    lrow = lbox.row(align=True)
                    lrow.prop(p, "lod1_ratio")
                    lrow.prop(p, "lod2_ratio")


class AACM_PT_release(bpy.types.Panel):
    bl_label = "5 · Pre-flight & Release"
    bl_idname = "AACM_PT_release"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm

        _draw_preflight_block(layout, p)

        opts = layout.box()
        opts.prop(p, "fast_test_skip_lods")
        opts.prop(p, "textures_meshes_only")
        _, build_open = _drawer(layout, p, "show_build_options", "Build Options", parent_box=opts)
        if build_open:
            opts.prop(p, "release_out_dir")
            opts.prop(p, "auto_save_mesh_on_build")
            opts.prop(p, "auto_render_missing_icon")

        col = layout.column(align=True)
        col.enabled = not (p.build_in_progress or p.busy_active)
        col.scale_y = 1.4
        col.operator("aacm.test_on_12", text="Test In-Game (1.2)", icon="PLAY")
        col.operator("aacm.export_release", text="Export Release", icon="PACKAGE")

        sbox = layout.box()
        sbox.label(text=p.build_progress_msg or "Ready", icon="TIME" if p.build_in_progress else "INFO")
        if p.last_build_summary or p.last_build_restart_hint:
            if p.last_build_summary:
                _draw_wrapped_lines(sbox, p.last_build_summary, icon="CHECKMARK", width=32)
            if p.last_build_restart_hint:
                _draw_wrapped_lines(sbox, p.last_build_restart_hint, icon="INFO", width=32)
            sbox.operator("aacm.open_release_folder", text="Open Output Folder", icon="FILE_FOLDER")

        crow = sbox.row(align=True)
        crow.scale_y = 1.2
        crow.operator("aacm.copy_spawn_cmd", text=f"Copy /item add self {p.item_id}", icon="COPYDOWN")
        prow = sbox.row(align=True)
        prow.label(text=f"1.2 Pak: {p.pak_status_text}", icon="CHECKMARK" if p.pak_is_patched else "INFO")
        prow.operator("aacm.refresh_pak_status", text="", icon="FILE_REFRESH")

        rrow = layout.row()
        rrow.scale_y = 1.15
        rrow.operator("aacm.restore_12", text="Restore Stock 1.2 Pak & DB", icon="LOOP_BACK")


class AACM_PT_config(bpy.types.Panel):
    bl_label = "Workspace & Setup"
    bl_idname = "AACM_PT_config"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        p = context.scene.aacm

        layout.prop(p, "workflow_mode", text="Focus Preset")
        wrow = layout.row(align=True)
        wrow.operator("aacm.enter_studio_workspace", text="Clean Studio View", icon="WORKSPACE")
        wrow.operator("aacm.restore_blender_ui", text="Full Blender UI", icon="BLENDER")
        layout.prop(p, "auto_preview_on_change")
        layout.prop(p, "auto_sync")
        layout.operator("aacm.quick_setup", text="Re-run Pak / Refs Setup", icon="TOOL_SETTINGS")
        layout.operator("aacm.check_cli", text="Check aacm CLI", icon="CONSOLE")


CLASSES = (
    AACM_PT_project,
    AACM_PT_mesh_rig,
    AACM_PT_materials,
    AACM_PT_variants,
    AACM_PT_release,
    AACM_PT_config,
)
