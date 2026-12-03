"""P5.6 Live pre-flight drawer with Select/Fix buttons, heel floor-plane preview, and rope bone picker."""

from __future__ import annotations

import json
import re
from typing import Any

import bpy
from bpy.props import StringProperty

from . import cli_bridge, common, diagnostics, material_ops, scene_ops, sync, variant_ops

SELECTABLE_CHECKS = {
    "scene_root_weighted",
    "root_bone_weighted",
    "scene_unweighted_vertices",
    "unweighted_vertices",
    "scene_over_4_weights",
    "scene_unnormalised_weights",
    "unnormalised_weights",
    "scene_uv_out_of_bounds",
    "scene_uv_in_skin_zone",
    "uv_in_skin_reserved_zone",
}

FIXABLE_CHECKS = {
    "scene_root_weighted",
    "root_bone_weighted",
    "scene_over_4_weights",
    "scene_unnormalised_weights",
    "unnormalised_weights",
    "scene_armature_unlocked",
    "scene_unapplied_transforms",
    "scene_multiple_uvs",
    "scene_missing_armature_mod",
    "scene_multiple_costume_objects",
    "id_below_minimum",
    "stale_race_variants",
}

_MESH_FIX_CHECKS = {
    "scene_root_weighted",
    "root_bone_weighted",
    "scene_over_4_weights",
    "scene_unnormalised_weights",
    "unnormalised_weights",
    "scene_unapplied_transforms",
    "scene_multiple_uvs",
    "scene_multiple_costume_objects",
}

_LIVE_DEDUP_CHECKS = {
    "root_bone_weighted",
    "unweighted_vertices",
    "unnormalised_weights",
    "vertex_limit_exceeded",
    "high_triangle_count",
    "uv_in_skin_reserved_zone",
}

HEEL_PLANE_NAME = "AACM_HeelFloorPlane"


def _scene_mesh_diagnostics(
    mesh_obj: bpy.types.Object,
    arm_obj: bpy.types.Object | None,
    gp=None,
) -> dict[str, Any]:
    """Inspect live Blender costume mesh for weight, transform, UV, armature, and budget issues."""
    root_bone = arm_obj.get("aacm_root_bone", scene_ops.ROOT_BONE_DEFAULT) if arm_obj else scene_ops.ROOT_BONE_DEFAULT
    allowed = {b.name for b in arm_obj.data.bones} if (arm_obj and arm_obj.type == "ARMATURE") else None
    g_name = {g.index: g.name for g in mesh_obj.vertex_groups}

    root_verts: list[int] = []
    unweighted: list[int] = []
    over_4: list[int] = []
    unnorm: list[int] = []

    me = mesh_obj.data
    for v in me.vertices:
        total = 0.0
        n_bone = 0
        has_root = False
        for g in v.groups:
            name = g_name.get(g.group)
            if name is None or g.weight <= 1e-6:
                continue
            if name == root_bone:
                has_root = True
            if allowed is None or name in allowed:
                total += g.weight
                n_bone += 1
        if has_root:
            root_verts.append(v.index)
        if total < 1e-4:
            unweighted.append(v.index)
        else:
            if n_bone > 4:
                over_4.append(v.index)
            if abs(total - 1.0) > 1e-2:
                unnorm.append(v.index)

    unapplied_transforms = (
        any(abs(val) > 1e-4 for val in mesh_obj.location)
        or any(abs(val) > 1e-4 for val in mesh_obj.rotation_euler)
        or any(abs(val - 1.0) > 1e-4 for val in mesh_obj.scale)
    )

    uv_count = len(me.uv_layers)
    uv_layer = me.uv_layers.active or (me.uv_layers[0] if uv_count > 0 else None)
    uv_oob_set: set[int] = set()
    uv_skin_zone_set: set[int] = set()
    if uv_layer is not None and len(me.loops) > 0:
        render_vert_keys: set[tuple[int, float, float]] = set()
        for lp, uv_d in zip(me.loops, uv_layer.data):
            u, vc = uv_d.uv[0], uv_d.uv[1]
            if u < -0.02 or u > 1.02 or vc < -0.02 or vc > 1.02:
                uv_oob_set.add(lp.vertex_index)
            render_vert_keys.add((lp.vertex_index, round(u, 4), round(vc, 4)))
        est_render_verts = len(render_vert_keys)

        slots = gp.slots if gp is not None else ()
        ignored_mats: set[int] = set()
        for idx, mat in enumerate(me.materials):
            slot = slots[idx] if idx < len(slots) else None
            if common.is_skin_slot(mat, slot) or common.is_cut_slot(mat, slot):
                ignored_mats.add(idx)

        for poly in me.polygons:
            if poly.material_index in ignored_mats:
                continue
            for li in poly.loop_indices:
                u, v_bl = uv_layer.data[li].uv[0], uv_layer.data[li].uv[1]
                v_game = 1.0 - v_bl
                if -0.02 <= u <= 1.02 and -0.02 <= v_game <= 1.02:
                    if (u > 0.755 and v_game < 0.495) or (u > 0.878):
                        uv_skin_zone_set.add(int(me.loops[li].vertex_index))
    else:
        est_render_verts = len(me.vertices)

    est_tris = sum(max(1, poly.loop_total - 2) for poly in me.polygons)
    missing_armature_mod = (
        arm_obj is not None
        and not any(m.type == "ARMATURE" and m.object == arm_obj for m in mesh_obj.modifiers)
    )

    return {
        "root": root_verts,
        "unweighted": unweighted,
        "over_4": over_4,
        "unnormalised": unnorm,
        "unapplied_transforms": unapplied_transforms,
        "uv_count": uv_count,
        "uv_oob_verts": sorted(uv_oob_set),
        "uv_skin_zone_verts": sorted(uv_skin_zone_set),
        "missing_armature_mod": missing_armature_mod,
        "est_tris": est_tris,
        "est_render_verts": est_render_verts,
    }


def _select_vertices(mesh_obj: bpy.types.Object, indices: list[int]) -> int:
    bpy.context.view_layer.objects.active = mesh_obj
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    me = mesh_obj.data
    me.polygons.foreach_set("select", [False] * len(me.polygons))
    me.edges.foreach_set("select", [False] * len(me.edges))
    idx_set = set(indices)
    me.vertices.foreach_set("select", [v.index in idx_set for v in me.vertices])
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.context.tool_settings.mesh_select_mode = (True, False, False)
    return len(idx_set)


def _prune_and_normalise_weights(mesh_obj: bpy.types.Object, arm_obj: bpy.types.Object | None, max_bones: int = 4) -> int:
    """Prune every vertex to top-`max_bones` valid bone weights and normalise to sum 1.0."""
    root_bone = arm_obj.get("aacm_root_bone", scene_ops.ROOT_BONE_DEFAULT) if arm_obj else scene_ops.ROOT_BONE_DEFAULT
    allowed = {b.name for b in arm_obj.data.bones if b.name != root_bone} if (arm_obj and arm_obj.type == "ARMATURE") else None
    g_by_idx = {g.index: g for g in mesh_obj.vertex_groups}

    fixed = 0
    for v in mesh_obj.data.vertices:
        infl = []
        for g in v.groups:
            vg = g_by_idx.get(g.group)
            if vg is None or g.weight <= 1e-6:
                continue
            if allowed is not None and vg.name not in allowed:
                continue
            infl.append((g.weight, vg))
        if not infl:
            continue
        infl.sort(key=lambda pair: pair[0], reverse=True)
        keep = infl[:max_bones]
        drop = infl[max_bones:]
        for _, vg in drop:
            vg.remove([v.index])
        total = sum(w for w, _ in keep)
        if total > 1e-6 and (drop or abs(total - 1.0) > 1e-4):
            for w, vg in keep:
                vg.add([v.index], w / total, "REPLACE")
            fixed += 1
    return fixed


def populate_issue_item(it, level: str, check: str, scope: str, message: str) -> None:
    """Populate a pre-flight issue item with raw metadata and plain-English diagnostics."""
    it.level = level
    it.check = check
    it.scope = scope
    it.message = message
    it.selectable = check in SELECTABLE_CHECKS
    it.fixable = check in FIXABLE_CHECKS
    desc = diagnostics.describe_issue(check, message, scope)
    it.title = str(desc.get("title", ""))
    it.impact = str(desc.get("impact", ""))
    it.fix_hint = str(desc.get("fix_hint", ""))
    it.auto_fix_safe = bool(desc.get("auto_fix_safe", False))


def populate_issues_from_report(scene, issues_list: list[dict]) -> tuple[int, int, int]:
    """Replace the Pre-flight drawer issues from a CLI validation report list."""
    p = scene.aacm
    p.issues.clear()
    errs = fixes = warns = 0
    for iss in issues_list:
        level = str(iss.get("level", "warning"))
        check = str(iss.get("check", ""))
        scope = str(iss.get("scope", "project"))
        message = str(iss.get("message", ""))
        populate_issue_item(p.issues.add(), level, check, scope, message)
        if level == "error":
            errs += 1
        elif level == "autofix":
            fixes += 1
        else:
            warns += 1
    p.preflight_errors = errs
    p.preflight_autofixes = fixes
    p.preflight_warnings = warns
    variant_ops.refresh_variant_statuses(scene)
    p.last_status = f"Pre-flight: {errs}E / {fixes}F / {warns}W"
    return errs, fixes, warns


def _parse_preview_warnings(raw_warn: str) -> list[str]:
    raw = (raw_warn or "").strip()
    if not raw:
        return []
    if raw.startswith("["):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(w).strip() for w in parsed if str(w).strip()]
        except Exception:
            pass
    return [ln.strip() for ln in raw.splitlines() if ln.strip()]


def _apply_fix(context, check: str) -> bool:
    """Apply an automatic fix for `check`. Returns True if a fix ran, False otherwise."""
    p = context.scene.aacm
    mesh_obj = scene_ops.find_scene_costume_mesh()
    arm = scene_ops.find_scene_armature()

    ran = False
    if check in ("scene_root_weighted", "root_bone_weighted") and mesh_obj is not None:
        root_bone = arm.get("aacm_root_bone", scene_ops.ROOT_BONE_DEFAULT) if arm else scene_ops.ROOT_BONE_DEFAULT
        scene_ops.strip_root_weights(mesh_obj, root_bone)
        _prune_and_normalise_weights(mesh_obj, arm, max_bones=4)
        ran = True
    elif check in ("scene_over_4_weights", "scene_unnormalised_weights", "unnormalised_weights") and mesh_obj is not None:
        _prune_and_normalise_weights(mesh_obj, arm, max_bones=4)
        ran = True
    elif check == "scene_armature_unlocked" and arm is not None:
        scene_ops.lock_armature(arm, arm.get("aacm_root_bone", scene_ops.ROOT_BONE_DEFAULT))
        ran = True
    elif check == "scene_unapplied_transforms" and mesh_obj is not None:
        context.view_layer.objects.active = mesh_obj
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        if mesh_obj.data.users > 1:
            mesh_obj.data = mesh_obj.data.copy()
        for obj in list(context.selected_objects):
            obj.select_set(False)
        mesh_obj.select_set(True)
        bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
        ran = True
    elif check == "scene_multiple_uvs" and mesh_obj is not None:
        uvs = mesh_obj.data.uv_layers
        if len(uvs) > 1:
            keep_name = (uvs.active or uvs[0]).name
            for uv in list(uvs):
                if uv.name != keep_name:
                    uvs.remove(uv)
        ran = True
    elif check == "scene_missing_armature_mod" and mesh_obj is not None and arm is not None:
        arm_mod = next((m for m in mesh_obj.modifiers if m.type == "ARMATURE"), None)
        if arm_mod is None:
            arm_mod = mesh_obj.modifiers.new("Armature", "ARMATURE")
        arm_mod.object = arm
        ran = True
    elif check == "scene_multiple_costume_objects":
        ran = bpy.ops.aacm.join_costume_meshes() == {"FINISHED"}
    elif check == "id_below_minimum":
        with sync.suppress_sync():
            if p.item_id < 9_000_000:
                p.item_id = 9_000_001
            if p.armor_asset_id < 9_000_000:
                p.armor_asset_id = 9_000_001
            if p.icon_id_f < 9_000_000:
                p.icon_id_f = 9_000_001
            if p.icon_id_m < 9_000_000:
                p.icon_id_m = 9_000_002
            if p.item_asset_id_start < 9_000_000:
                p.item_asset_id_start = 9_000_001
        sync.on_property_updated(context.scene)
        ran = True
    elif check == "stale_race_variants":
        res = bpy.ops.aacm.autofit_same_gender()
        if res != {"FINISHED"}:
            return False
        with sync.suppress_sync():
            for row in p.variants:
                if row.enabled and row.mesh:
                    mp = common.resolve_project_path(context.scene, row.mesh)
                    if mp and mp.is_file():
                        row.mesh_mtime = max(float(row.mesh_mtime), mp.stat().st_mtime)
        ran = True

    if ran and check in _MESH_FIX_CHECKS and p.costume_json:
        row = common.active_variant_row(context.scene)
        if row is not None and row.mesh.lower().endswith(".npz") and scene_ops.find_scene_armature() is not None:
            try:
                bpy.ops.aacm.export_active_variant(variant=row.prefix)
            except Exception:
                pass
    return ran


class AACM_UL_preflight_issues(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        ic = "CANCEL" if item.level == "error" else ("FILE_REFRESH" if item.level == "autofix" else "INFO")
        row = layout.row(align=True)
        row.label(text="", icon=ic)
        row.label(text=f"[{item.scope}] {item.title or item.message}")
        if item.selectable:
            op_s = row.operator("aacm.select_issue", text="", icon="RESTRICT_SELECT_OFF")
            op_s.check = item.check
        if item.fixable:
            op_f = row.operator("aacm.fix_issue", text="Fix", icon="TOOL_SETTINGS")
            op_f.check = item.check


class AACM_UL_rope_bones(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.label(text=item.name, icon="BONE_DATA")
        row.label(text="In Donor" if item.in_donor else "Auto-Add (D3)")
        op = row.operator("aacm.add_rope_bone_group", text="Add", icon="ADD")
        op.bone_name = item.name
        op_chain = row.operator("aacm.add_rope_chain", text="Chain", icon="LINKED")
        op_chain.bone_name = item.name


class AACM_OT_run_preflight(bpy.types.Operator):
    bl_idname = "aacm.run_preflight"
    bl_label = "Run Pre-flight"
    bl_description = "Run live scene diagnostics and `aacm validate --json` into the pre-flight drawer"

    def execute(self, context):
        p = context.scene.aacm
        p.issues.clear()
        errs = fixes = warns = 0

        def _add(level: str, check: str, scope: str, message: str) -> None:
            nonlocal errs, fixes, warns
            populate_issue_item(p.issues.add(), level, check, scope, message)
            if level == "error":
                errs += 1
            elif level == "autofix":
                fixes += 1
            else:
                warns += 1

        enabled_genders = {
            row.gender
            for row in p.variants
            if row.enabled and row.gender in ("f", "m")
        }
        if not enabled_genders:
            enabled_genders = {p.active_gender if p.active_gender in ("f", "m") else "f"}

        if p.costume_json:
            for g in sorted(enabled_genders):
                try:
                    material_ops.ensure_project_template_mtl(context.scene, g)
                except Exception:
                    pass

        # 1. Live Blender scene checks
        arm = scene_ops.find_scene_armature()
        mesh_obj = scene_ops.find_scene_costume_mesh()
        v_scope = p.active_variant or "scene"
        live_checked_variant = str(mesh_obj.get("aacm_variant") or p.active_variant) if mesh_obj is not None else ""
        has_live_slot_mismatch = False
        if p.active_variant or mesh_obj is not None:
            variant_meshes = scene_ops.find_variant_costume_meshes(p.active_variant)
            if len(variant_meshes) > 1:
                _add(
                    "error",
                    "scene_multiple_costume_objects",
                    v_scope,
                    f"Found {len(variant_meshes)} separate mesh objects in AA Costume for {v_scope}",
                )
        if arm is not None and not arm.hide_select:
            _add("warning", "scene_armature_unlocked", v_scope, f"Armature {arm.name} is unlocked")
        if mesh_obj is not None:
            active_g = v_scope.split("_", 1)[1] if "_" in v_scope else (p.active_gender or "f")
            active_gp = p.gender_f if active_g == "f" else p.gender_m
            diag = _scene_mesh_diagnostics(mesh_obj, arm, gp=active_gp)
            if diag["unapplied_transforms"]:
                _add(
                    "error",
                    "scene_unapplied_transforms",
                    v_scope,
                    f"{mesh_obj.name} has unapplied location/rotation/scale transforms",
                )
            if diag["uv_count"] == 0:
                _add("error", "scene_missing_uv", v_scope, f"{mesh_obj.name} has no UV map")
            elif diag["uv_count"] > 1:
                _add(
                    "error",
                    "scene_multiple_uvs",
                    v_scope,
                    f"{mesh_obj.name} has {diag['uv_count']} UV maps (game allows 1)",
                )
            if diag["uv_oob_verts"]:
                _add(
                    "warning",
                    "scene_uv_out_of_bounds",
                    v_scope,
                    f"{len(diag['uv_oob_verts'])} vertices have UV coords outside [0, 1]",
                )
            if diag["uv_skin_zone_verts"]:
                _add(
                    "warning",
                    "scene_uv_in_skin_zone",
                    v_scope,
                    f"{len(diag['uv_skin_zone_verts'])} non-skin vertices have UVs in the right-hand reserved skin-atlas zone (U>0.75 top / U>0.875 bottom)",
                )
            if diag["missing_armature_mod"]:
                _add(
                    "warning",
                    "scene_missing_armature_mod",
                    v_scope,
                    f"{mesh_obj.name} has no Armature modifier linked to {arm.name}",
                )
            if diag["root"]:
                _add("error", "scene_root_weighted", v_scope, f"{len(diag['root'])} vertices weighted to root bone Bip01")
            if diag["unweighted"]:
                _add("error", "scene_unweighted_vertices", v_scope, f"{len(diag['unweighted'])} vertices have zero bone weight")
            if diag["over_4"]:
                _add("autofix", "scene_over_4_weights", v_scope, f"{len(diag['over_4'])} vertices have >4 bone influences")
            if diag["unnormalised"]:
                _add("autofix", "scene_unnormalised_weights", v_scope, f"{len(diag['unnormalised'])} vertices have non-unit weight sum")
            if diag["est_render_verts"] > 65535:
                _add(
                    "error",
                    "scene_vertex_limit_exceeded",
                    v_scope,
                    f"Estimated render vertices ({diag['est_render_verts']}) exceeds 65,535 cap",
                )
            if diag["est_tris"] > 12000:
                _add(
                    "warning",
                    "scene_high_triangles",
                    v_scope,
                    f"Estimated triangles ({diag['est_tris']}) exceeds 12,000 budget",
                )

            active_g = v_scope.split("_", 1)[1] if "_" in v_scope else (p.active_gender or "f")
            active_gp = p.gender_f if active_g == "f" else p.gender_m
            if len(active_gp.slots) > 0 and len(mesh_obj.data.materials) > len(active_gp.slots):
                has_live_slot_mismatch = True
                _add(
                    "warning",
                    "scene_slot_mismatch",
                    v_scope,
                    f"{mesh_obj.name} uses {len(mesh_obj.data.materials)} material slots, but {len(active_gp.slots)} defined",
                )

        # 2. Cached look-dev guardrail warnings
        for g in ("f", "m"):
            gp = p.gender_f if g == "f" else p.gender_m
            for wmsg in _parse_preview_warnings(gp.last_preview_warnings):
                low = wmsg.lower()
                chk = "specular_warning" if ("specular" in low or "tint" in low or "_sp" in low) else "normal_warning"
                _add("warning", chk, f"gender:{g}", wmsg)

        # 3. Stale same-gender variants
        for g in ("f", "m"):
            master = next((r for r in p.variants if r.prefix == f"nu_{g}"), None)
            if master is None or float(master.mesh_mtime) <= 0.0:
                continue
            m_time = float(master.mesh_mtime)
            stale = [
                r.prefix
                for r in p.variants
                if r.enabled
                and r.gender == g
                and r.prefix != master.prefix
                and r.mesh
                and 0.0 < float(r.mesh_mtime) < m_time - 1.0
            ]
            if stale:
                _add(
                    "warning",
                    "stale_race_variants",
                    f"gender:{g}",
                    f"Master nu_{g} was edited more recently than: {', '.join(stale)}",
                )

        # 4. Full CLI validator (`aacm validate --json`) when a project is loaded
        if p.costume_json:
            sync.save_to_json(context.scene)
            exe, refs_dir = common.get_cli_env(context)
            res = cli_bridge.validate_project(
                p.costume_json,
                refs_dir=str(refs_dir) if refs_dir.is_dir() else "",
                executable=exe,
            )
            if res.data and "issues" in res.data:
                for iss in res.data["issues"]:
                    isc = str(iss.get("scope", ""))
                    ichk = str(iss.get("check", ""))
                    if live_checked_variant and (
                        isc == live_checked_variant or isc.endswith(f":{live_checked_variant}")
                    ):
                        if ichk in _LIVE_DEDUP_CHECKS:
                            continue
                        if ichk == "material_slot_mismatch" and has_live_slot_mismatch:
                            continue
                    _add(iss["level"], ichk, isc, iss["message"])

        p.preflight_errors = errs
        p.preflight_autofixes = fixes
        p.preflight_warnings = warns
        variant_ops.refresh_variant_statuses(context.scene)
        p.last_status = f"Pre-flight: {errs}E / {fixes}F / {warns}W"
        self.report({"INFO"}, f"Pre-flight complete: {errs} errors, {fixes} auto-fixes, {warns} warnings")
        return {"FINISHED"}


class AACM_OT_select_issue(bpy.types.Operator):
    bl_idname = "aacm.select_issue"
    bl_label = "Select Issue Vertices"
    bl_description = "Select the offending vertices on the active costume mesh in Edit Mode"

    check: StringProperty(name="Check ID")

    def execute(self, context):
        mesh_obj = scene_ops.find_scene_costume_mesh()
        arm = scene_ops.find_scene_armature()
        if mesh_obj is None:
            self.report({"ERROR"}, "No costume mesh in scene")
            return {"CANCELLED"}
        diag = _scene_mesh_diagnostics(mesh_obj, arm, gp=common.active_gender_props(context.scene))
        key_map = {
            "scene_root_weighted": "root",
            "root_bone_weighted": "root",
            "scene_unweighted_vertices": "unweighted",
            "unweighted_vertices": "unweighted",
            "scene_over_4_weights": "over_4",
            "scene_unnormalised_weights": "unnormalised",
            "unnormalised_weights": "unnormalised",
            "scene_uv_out_of_bounds": "uv_oob_verts",
            "scene_uv_in_skin_zone": "uv_skin_zone_verts",
            "uv_in_skin_reserved_zone": "uv_skin_zone_verts",
        }
        key = key_map.get(self.check)
        if not key:
            self.report({"WARNING"}, f"Check {self.check!r} has no vertex selection")
            return {"CANCELLED"}
        n = _select_vertices(mesh_obj, diag[key])
        self.report({"INFO"}, f"Selected {n} vertices for {self.check}")
        return {"FINISHED"}


class AACM_OT_fix_issue(bpy.types.Operator):
    bl_idname = "aacm.fix_issue"
    bl_label = "Fix Issue"
    bl_description = "Automatically fix the selected pre-flight issue"

    check: StringProperty(name="Check ID")

    def execute(self, context):
        if not _apply_fix(context, self.check):
            self.report({"WARNING"}, f"No automatic fix for {self.check!r}")
            return {"CANCELLED"}
        bpy.ops.aacm.run_preflight()
        self.report({"INFO"}, f"Fixed {self.check}")
        return {"FINISHED"}


class AACM_OT_fix_all_safe_issues(bpy.types.Operator):
    bl_idname = "aacm.fix_all_safe_issues"
    bl_label = "Auto-Fix Safe Issues"
    bl_description = "Automatically fix all safe fixable pre-flight issues in one pass"

    def execute(self, context):
        p = context.scene.aacm
        safe_checks: list[str] = []
        seen: set[str] = set()
        for it in p.issues:
            is_safe = bool(it.auto_fix_safe or diagnostics.describe_issue(it.check, it.message, it.scope).get("auto_fix_safe"))
            if it.fixable and is_safe and it.check not in seen:
                safe_checks.append(it.check)
                seen.add(it.check)

        fixed = 0
        for chk in safe_checks:
            if _apply_fix(context, chk):
                fixed += 1

        if fixed:
            bpy.ops.aacm.run_preflight()
            self.report({"INFO"}, f"Auto-fixed {fixed} safe issue type(s)")
        else:
            self.report({"INFO"}, "No auto-fixable safe issues found")
        return {"FINISHED"}


class AACM_OT_toggle_heel_plane(bpy.types.Operator):
    bl_idname = "aacm.toggle_heel_plane"
    bl_label = "Toggle Heel Floor Plane"
    bl_description = "Show or hide a ground plane at z = -heel_offset_height for the active variant"

    def execute(self, context):
        p = context.scene.aacm
        existing = bpy.data.objects.get(HEEL_PLANE_NAME)
        if existing is not None:
            me = existing.data
            bpy.data.objects.remove(existing, do_unlink=True)
            if me and me.users == 0:
                bpy.data.meshes.remove(me)
            p.show_heel_plane = False
            self.report({"INFO"}, "Removed heel floor plane")
            return {"FINISHED"}

        v = p.active_variant or "nu_f"
        heel = 0.0
        for row in p.variants:
            if row.prefix == v:
                heel = float(row.heel_offset_height)
                break

        me = bpy.data.meshes.new(HEEL_PLANE_NAME)
        s = 0.45
        me.from_pydata([(-s, -s, 0.0), (s, -s, 0.0), (s, s, 0.0), (-s, s, 0.0)], [], [(0, 1, 2, 3)])
        me.update()
        plane = bpy.data.objects.new(HEEL_PLANE_NAME, me)
        plane.location = (0.0, 0.0, -heel)
        plane.display_type = "WIRE"
        plane.hide_select = True
        plane["aacm_heel_plane"] = True
        col = scene_ops._get_or_create_collection("AA Reference")
        col.objects.link(plane)
        p.show_heel_plane = True
        self.report({"INFO"}, f"Heel floor plane at z = {-heel:.3f} m ({v})")
        return {"FINISHED"}


class AACM_OT_refresh_rope_bones(bpy.types.Operator):
    bl_idname = "aacm.refresh_rope_bones"
    bl_label = "Load Rope Bones"
    bl_description = "Query available rope/cloth bones for the active variant via `aacm skeleton-info`"

    def execute(self, context):
        p = context.scene.aacm
        v = p.active_variant or "nu_f"
        donor = "sk_library001"
        for row in p.variants:
            if row.prefix == v and row.donor:
                donor = row.donor
                break
        target = scene_ops.pick_target_for_variant(context.scene, v)
        exe, refs_dir = common.get_cli_env(context)
        res = cli_bridge.skeleton_info(
            target,
            v,
            refs_dir=str(refs_dir) if refs_dir.is_dir() else "",
            donor=donor,
            executable=exe,
        )
        if not res.ok or not res.data:
            self.report({"ERROR"}, f"skeleton-info failed: {diagnostics.humanize_cli_error(res.stderr or res.stdout)}")
            return {"CANCELLED"}
        donor_bones_set = set(res.data.get("donor_bones", []))
        p.rope_bones.clear()
        for bname in res.data.get("rope_bones", []):
            it = p.rope_bones.add()
            it.name = bname
            it.in_donor = bname in donor_bones_set
        p.last_status = f"Loaded {len(p.rope_bones)} rope bones ({v})"
        self.report({"INFO"}, f"Found {len(p.rope_bones)} rope bones for {target}:{v}")
        return {"FINISHED"}


class AACM_OT_add_rope_bone_group(bpy.types.Operator):
    bl_idname = "aacm.add_rope_bone_group"
    bl_label = "Add Rope Bone Group"
    bl_description = "Add a vertex group for this rope bone to the active costume mesh (D3 auto-extends donor skeleton)"

    bone_name: StringProperty(name="Bone Name")

    def execute(self, context):
        mesh_obj = scene_ops.find_scene_costume_mesh()
        if mesh_obj is None:
            self.report({"ERROR"}, "No costume mesh in scene")
            return {"CANCELLED"}
        if not self.bone_name:
            return {"CANCELLED"}
        vg = mesh_obj.vertex_groups.get(self.bone_name) or mesh_obj.vertex_groups.new(name=self.bone_name)
        mesh_obj.vertex_groups.active_index = vg.index
        self.report({"INFO"}, f"Added/selected rope bone vertex group '{self.bone_name}' (D3)")
        return {"FINISHED"}


class AACM_OT_add_rope_chain(bpy.types.Operator):
    bl_idname = "aacm.add_rope_chain"
    bl_label = "Add Rope Chain"
    bl_description = "Add vertex groups for all segments sharing this rope chain prefix in one click"

    bone_name: StringProperty(name="Bone Name")

    def execute(self, context):
        mesh_obj = scene_ops.find_scene_costume_mesh()
        if mesh_obj is None:
            self.report({"ERROR"}, "No costume mesh in scene")
            return {"CANCELLED"}
        if not self.bone_name:
            return {"CANCELLED"}

        p = context.scene.aacm
        if "_" in self.bone_name:
            prefix = self.bone_name.rsplit("_", 1)[0] + "_"
        else:
            prefix = re.sub(r"\d+$", "", self.bone_name) or self.bone_name

        chain_bones: list[str] = []
        seen: set[str] = set()
        for rb in p.rope_bones:
            if rb.name.startswith(prefix) and rb.name not in seen:
                chain_bones.append(rb.name)
                seen.add(rb.name)
        arm = scene_ops.find_scene_armature()
        if arm is not None and arm.type == "ARMATURE":
            for b in arm.data.bones:
                if b.name.startswith(prefix) and b.name not in seen:
                    chain_bones.append(b.name)
                    seen.add(b.name)
        if self.bone_name not in seen:
            chain_bones.append(self.bone_name)

        last_vg = None
        added = 0
        for bname in chain_bones:
            vg = mesh_obj.vertex_groups.get(bname)
            if vg is None:
                vg = mesh_obj.vertex_groups.new(name=bname)
                added += 1
            last_vg = vg
        if last_vg is not None:
            mesh_obj.vertex_groups.active_index = last_vg.index
        self.report({"INFO"}, f"Added {added} new vertex group(s) ({len(chain_bones)} total) for chain '{prefix.rstrip('_')}'")
        return {"FINISHED"}


CLASSES = (
    AACM_UL_preflight_issues,
    AACM_UL_rope_bones,
    AACM_OT_run_preflight,
    AACM_OT_select_issue,
    AACM_OT_fix_issue,
    AACM_OT_fix_all_safe_issues,
    AACM_OT_toggle_heel_plane,
    AACM_OT_refresh_rope_bones,
    AACM_OT_add_rope_bone_group,
    AACM_OT_add_rope_chain,
)
