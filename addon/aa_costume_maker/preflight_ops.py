"""P5.6 Live pre-flight drawer with Select/Fix buttons, heel floor-plane preview, and rope bone picker."""

from __future__ import annotations

import bpy
from bpy.props import StringProperty

from . import cli_bridge, scene_ops, sync, variant_ops

SELECTABLE_CHECKS = {
    "scene_root_weighted",
    "root_bone_weighted",
    "scene_unweighted_vertices",
    "unweighted_vertices",
    "scene_over_4_weights",
    "scene_unnormalised_weights",
    "unnormalised_weights",
}

FIXABLE_CHECKS = {
    "scene_root_weighted",
    "root_bone_weighted",
    "scene_over_4_weights",
    "scene_unnormalised_weights",
    "unnormalised_weights",
    "scene_armature_unlocked",
    "id_below_minimum",
}

HEEL_PLANE_NAME = "AACM_HeelFloorPlane"


def _scene_mesh_diagnostics(mesh_obj: bpy.types.Object, arm_obj: bpy.types.Object | None) -> dict[str, list[int]]:
    """Inspect live Blender costume mesh vertices for root/unweighted/over-4/unnormalised issues."""
    root_bone = arm_obj.get("aacm_root_bone", scene_ops.ROOT_BONE_DEFAULT) if arm_obj else scene_ops.ROOT_BONE_DEFAULT
    allowed = {b.name for b in arm_obj.data.bones} if (arm_obj and arm_obj.type == "ARMATURE") else None
    g_name = {g.index: g.name for g in mesh_obj.vertex_groups}

    root_verts: list[int] = []
    unweighted: list[int] = []
    over_4: list[int] = []
    unnorm: list[int] = []

    for v in mesh_obj.data.vertices:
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

    return {
        "root": root_verts,
        "unweighted": unweighted,
        "over_4": over_4,
        "unnormalised": unnorm,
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


class AACM_UL_preflight_issues(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        ic = "CANCEL" if item.level == "error" else ("MODIFIER" if item.level == "autofix" else "ERROR")
        row = layout.row(align=True)
        row.label(text="", icon=ic)
        row.label(text=f"[{item.scope}] {item.message}")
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
        op = row.operator("aacm.add_rope_bone_group", text="Add", icon="ADD")
        op.bone_name = item.name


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
            it = p.issues.add()
            it.level = level
            it.check = check
            it.scope = scope
            it.message = message
            it.selectable = check in SELECTABLE_CHECKS
            it.fixable = check in FIXABLE_CHECKS
            if level == "error":
                errs += 1
            elif level == "autofix":
                fixes += 1
            else:
                warns += 1

        # 1. Live Blender scene checks
        arm = scene_ops.find_scene_armature()
        mesh_obj = scene_ops.find_scene_costume_mesh()
        v_scope = p.active_variant or "scene"
        if arm is not None and not arm.hide_select:
            _add("warning", "scene_armature_unlocked", v_scope, f"Armature {arm.name} is unlocked")
        if mesh_obj is not None:
            diag = _scene_mesh_diagnostics(mesh_obj, arm)
            if diag["root"]:
                _add("error", "scene_root_weighted", v_scope, f"{len(diag['root'])} vertices weighted to root bone Bip01")
            if diag["unweighted"]:
                _add("error", "scene_unweighted_vertices", v_scope, f"{len(diag['unweighted'])} vertices have zero bone weight")
            if diag["over_4"]:
                _add("autofix", "scene_over_4_weights", v_scope, f"{len(diag['over_4'])} vertices have >4 bone influences")
            if diag["unnormalised"]:
                _add("autofix", "scene_unnormalised_weights", v_scope, f"{len(diag['unnormalised'])} vertices have non-unit weight sum")

        # 2. Full CLI validator (`aacm validate --json`) when a project is loaded
        if p.costume_json:
            sync.save_to_json(context.scene)
            addon = context.preferences.addons.get(__package__)
            exe = addon.preferences.aacm_executable if addon else ""
            refs_cfg = addon.preferences.refs_dir if addon else ""
            res = cli_bridge.validate_project(p.costume_json, refs_dir=refs_cfg, executable=exe)
            if res.data and "issues" in res.data:
                for iss in res.data["issues"]:
                    _add(iss["level"], iss["check"], iss["scope"], iss["message"])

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
        diag = _scene_mesh_diagnostics(mesh_obj, arm)
        key_map = {
            "scene_root_weighted": "root",
            "root_bone_weighted": "root",
            "scene_unweighted_vertices": "unweighted",
            "unweighted_vertices": "unweighted",
            "scene_over_4_weights": "over_4",
            "scene_unnormalised_weights": "unnormalised",
            "unnormalised_weights": "unnormalised",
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
        p = context.scene.aacm
        mesh_obj = scene_ops.find_scene_costume_mesh()
        arm = scene_ops.find_scene_armature()

        if self.check in ("scene_root_weighted", "root_bone_weighted") and mesh_obj is not None:
            root_bone = arm.get("aacm_root_bone", scene_ops.ROOT_BONE_DEFAULT) if arm else scene_ops.ROOT_BONE_DEFAULT
            scene_ops.strip_root_weights(mesh_obj, root_bone)
            _prune_and_normalise_weights(mesh_obj, arm, max_bones=4)
        elif self.check in ("scene_over_4_weights", "scene_unnormalised_weights", "unnormalised_weights") and mesh_obj is not None:
            _prune_and_normalise_weights(mesh_obj, arm, max_bones=4)
        elif self.check == "scene_armature_unlocked" and arm is not None:
            scene_ops.lock_armature(arm, arm.get("aacm_root_bone", scene_ops.ROOT_BONE_DEFAULT))
        elif self.check == "id_below_minimum":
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
        else:
            self.report({"WARNING"}, f"No automatic fix for {self.check!r}")
            return {"CANCELLED"}

        bpy.ops.aacm.run_preflight()
        self.report({"INFO"}, f"Fixed {self.check}")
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
        target = scene_ops.pick_target_for_variant(context.scene, v)
        addon = context.preferences.addons.get(__package__)
        exe = addon.preferences.aacm_executable if addon else ""
        refs_cfg = addon.preferences.refs_dir if addon else ""
        res = cli_bridge.skeleton_info(target, v, refs_dir=refs_cfg, executable=exe)
        if not res.ok or not res.data:
            self.report({"ERROR"}, f"skeleton-info failed: {res.stderr or res.stdout}")
            return {"CANCELLED"}
        p.rope_bones.clear()
        for bname in res.data.get("rope_bones", []):
            it = p.rope_bones.add()
            it.name = bname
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


CLASSES = (
    AACM_UL_preflight_issues,
    AACM_UL_rope_bones,
    AACM_OT_run_preflight,
    AACM_OT_select_issue,
    AACM_OT_fix_issue,
    AACM_OT_toggle_heel_plane,
    AACM_OT_refresh_rope_bones,
    AACM_OT_add_rope_bone_group,
)
