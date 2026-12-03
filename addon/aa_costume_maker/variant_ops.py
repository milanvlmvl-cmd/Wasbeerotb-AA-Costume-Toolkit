"""P5.3 Variant matrix, Load Variant, Export Active Variant, and Transfer from Master (same gender only, D7)."""

from __future__ import annotations

import json
import time
from pathlib import Path

import bpy
import numpy as np
from bpy.props import BoolProperty, StringProperty

from . import cli_bridge, common, scene_ops, sync

STATUS_ICONS = {
    "ready": "SEQUENCE_COLOR_04",
    "warning": "SEQUENCE_COLOR_03",
    "error": "SEQUENCE_COLOR_01",
    "empty": "RADIOBUT_OFF",
}

resolve_project_path = common.resolve_project_path
make_relative_to_project = common.make_relative_to_project


def unmasked_cache_path(proj_dir: Path, variant: str) -> Path:
    """Return the hidden unmasked `.npz` cache path for non-destructive part restoration."""
    return proj_dir / "meshes" / f".unmasked_{variant}.npz"


def preserve_current_variant_before_switch(scene) -> None:
    """Auto-save dirty active variant mesh & hidden parts before switching races or gender."""
    p = scene.aacm
    if not p.costume_json or not p.auto_save_on_switch:
        return
    cur_mesh = scene_ops.find_scene_costume_mesh()
    if cur_mesh is None:
        return
    cur_v = cur_mesh.get("aacm_variant")
    if not cur_v:
        return
    cur_row = next((r for r in p.variants if r.prefix == cur_v), None)
    if cur_row is None or not cur_row.mesh_dirty:
        return
    try:
        bpy.ops.aacm.export_active_variant(variant=str(cur_v))
    except Exception:
        pass


def build_mesh_from_export_npz(
    npz_path: Path,
    name: str,
    collection: bpy.types.Collection,
    armature: bpy.types.Object | None = None,
) -> bpy.types.Object:
    """Import an ExportMesh `.npz` into Blender preserving UVs, normals, materials, and bone-name weights."""
    cli_bridge.ensure_aacm_importable()
    from aacm.exportdata import ExportMesh

    em = ExportMesh.load(npz_path)
    faces = em.rv_vertex[em.triangles]
    me = bpy.data.meshes.new(name)
    me.from_pydata(em.positions.tolist(), [], faces.tolist())

    uv = em.rv_uv[em.triangles].reshape(-1, 2).copy()
    uv[:, 1] = 1.0 - uv[:, 1]
    uv_layer = me.uv_layers.new(name="UVMap")
    uv_layer.data.foreach_set("uv", uv.ravel())

    me.polygons.foreach_set("material_index", em.tri_material.astype(np.int32))
    me.polygons.foreach_set("use_smooth", np.ones(len(faces), dtype=bool))
    me.normals_split_custom_set(em.rv_normal[em.triangles].reshape(-1, 3).tolist())
    me.update()

    obj = bpy.data.objects.new(name, me)
    collection.objects.link(obj)
    for mname in em.material_names:
        mat = bpy.data.materials.get(mname) or bpy.data.materials.new(mname)
        mat.use_nodes = True
        me.materials.append(mat)

    # Create vertex groups by bone name (never by index, D7)
    bone_groups: dict[str, bpy.types.VertexGroup] = {}
    for v_idx in range(len(em.positions)):
        for slot in range(em.weights.shape[1]):
            w = float(em.weights[v_idx, slot])
            if w <= 1e-6:
                continue
            b_idx = int(em.weight_bones[v_idx, slot])
            if 0 <= b_idx < len(em.bone_names):
                bname = em.bone_names[b_idx]
                vg = bone_groups.get(bname)
                if vg is None:
                    vg = obj.vertex_groups.new(name=bname)
                    bone_groups[bname] = vg
                vg.add([v_idx], w, "REPLACE")

    if armature is not None:
        obj.parent = armature
        mod = obj.modifiers.new("Armature", "ARMATURE")
        mod.object = armature
    obj["aacm_source"] = str(npz_path)
    return obj


def refresh_variant_statuses(scene) -> None:
    """Update status dots for all variants based on mesh existence and pre-flight issues."""
    p = scene.aacm
    sync.ensure_variant_rows(p)
    err_scopes = {i.scope for i in p.issues if i.level == "error"}
    warn_scopes = {i.scope for i in p.issues if i.level in ("warning", "autofix")}
    with sync.suppress_sync():
        for row in p.variants:
            mesh_p = resolve_project_path(scene, row.mesh) if row.mesh else None
            has_err = any(row.prefix in s for s in err_scopes)
            has_warn = any(row.prefix in s for s in warn_scopes)
            if has_err:
                row.status = "error"
            elif not (mesh_p and mesh_p.is_file()):
                row.status = "empty"
            elif has_warn:
                row.status = "warning"
            else:
                row.status = "ready"


class AACM_UL_variants(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        p = context.scene.aacm
        if not item.in_12 and not p.target_aac35:
            layout.enabled = False
        row = layout.row(align=True)
        row.prop(item, "enabled", text="")
        row.label(text="", icon=STATUS_ICONS.get(item.status, "RADIOBUT_OFF"))
        row.label(text=f"{item.prefix}  {item.label}")
        if item.heel_offset_height > 0.0:
            row.label(text=f"{item.heel_offset_height:.3f}m")


class AACM_OT_load_variant(bpy.types.Operator):
    bl_idname = "aacm.load_variant"
    bl_label = "Load Variant"
    bl_description = "Load nude reference, locked rig, and variant mesh (or donor) into the scene"

    variant: StringProperty(name="Variant", default="")
    use_donor_if_empty: BoolProperty(name="Use Donor If Empty", default=True)

    def execute(self, context):
        p = context.scene.aacm
        sync.ensure_variant_rows(p)
        v = self.variant
        if not v and 0 <= p.active_variant_index < len(p.variants):
            v = p.variants[p.active_variant_index].prefix
        v = v or p.active_variant or "nu_f"

        row = next((r for r in p.variants if r.prefix == v), None)
        donor = row.donor if (row and row.donor) else "sk_library001"
        mesh_p = resolve_project_path(context.scene, row.mesh) if (row and row.mesh) else None

        _, refs = common.get_cli_env(context)

        try:
            has_saved_mesh = bool(mesh_p and mesh_p.is_file())
            want_donor = (not has_saved_mesh) and self.use_donor_if_empty
            donor_available = False
            if want_donor:
                target_t = scene_ops.pick_target_for_variant(context.scene, v)
                vfolder = scene_ops.variant_folder(v)
                for cand_t in (target_t, "aac35" if target_t != "aac35" else "1.2"):
                    if (refs / cand_t / vfolder / "costume" / f"{v}_{donor}" / f"{v}_{donor}.chr").is_file():
                        donor_available = True
                        break

            info = scene_ops.scaffold_variant_scene(
                context.scene,
                v,
                refs_dir=refs,
                import_donor=(want_donor and donor_available),
                donor=donor,
            )
            loaded_costume = bool(info.get("costume_mesh"))
            if has_saved_mesh:
                arm = bpy.data.objects.get(info["armature"])
                cos_col = bpy.data.collections.get("AA Costume")
                if mesh_p.suffix.lower() == ".npz":
                    load_p = mesh_p
                    if p.costume_json:
                        unmasked_p = unmasked_cache_path(Path(p.costume_json).resolve().parent, v)
                        if unmasked_p.is_file():
                            load_p = unmasked_p
                    obj = build_mesh_from_export_npz(load_p, f"{v}_costume", cos_col, arm)
                else:
                    cli_bridge.ensure_aacm_importable()
                    from aacm.blender.importer import import_chr
                    obj, _ = import_chr(
                        mesh_p,
                        name=f"{v}_costume",
                        with_armature=False,
                        refs_root=refs / info["target"],
                        collection="AA Costume",
                    )
                    if arm is not None:
                        obj.parent = arm
                        mod = obj.modifiers.new("Armature", "ARMATURE")
                        mod.object = arm
                obj["aacm_variant"] = v
                obj["aacm_costume_mesh"] = True
                scene_ops.strip_root_weights(obj, info["root_bone"])
                gp = p.gender_f if v.endswith("_f") else p.gender_m
                scene_ops.ensure_locked_skin_material(obj, gp, force_add=False)
                scene_ops.set_nude_reference_visible(False)
                loaded_costume = True
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        from . import live_preview, parts_ops

        refresh_variant_statuses(context.scene)
        parts_ops._clear_highlight()
        if loaded_costume:
            try:
                bpy.ops.aacm.scan_mesh_parts()
            except Exception:
                pass
            gp = p.gender_f if v.endswith("_f") else p.gender_m
            loaded_obj = scene_ops.find_scene_costume_mesh(v)
            if row is not None and row.hidden_parts_json:
                try:
                    hidden_ids = set(json.loads(row.hidden_parts_json or "[]"))
                except Exception:
                    hidden_ids = set()
                if hidden_ids and loaded_obj is not None:
                    with sync.suppress_sync():
                        for it in p.mesh_parts:
                            it.visible = it.part_id not in hidden_ids
                    parts_ops.apply_parts_visibility_mask(loaded_obj, context.scene)
            has_cut_or_skin = bool(
                loaded_obj
                and any(
                    m and (m.get("aacm_cut_volume") or m.get("aacm_locked_skin"))
                    for m in loaded_obj.data.materials
                )
            )
            # Apply cached/direct preview shader immediately (including headless when diffuse or cut/skin exist)
            if gp.diffuse or has_cut_or_skin or not getattr(bpy.app, "background", False):
                live_preview.apply_cached_or_direct_preview(context.scene)
            if not getattr(bpy.app, "background", False):
                live_preview.schedule_live_preview(context.scene, delay=0.15)
        else:
            with sync.suppress_sync():
                p.mesh_parts.clear()

        if row is not None:
            row.mesh_dirty = False

        live_preview.sync_heel_plane(context.scene)
        live_preview.sync_uv_editor_image(context.scene)
        common.redraw_viewports(context)

        if want_donor and not donor_available:
            msg = f"No {v} costume mesh for donor '{donor}' (showing reference body)"
            p.last_status = msg
            self.report({"WARNING"}, msg)
        else:
            p.last_status = f"Loaded variant {v}"
            self.report({"INFO"}, f"Loaded variant {v}")
        return {"FINISHED"}


class AACM_OT_export_active_variant(bpy.types.Operator):
    bl_idname = "aacm.export_active_variant"
    bl_label = "Save Variant Mesh (.npz)"
    bl_description = "Export the active costume mesh to meshes/<variant>.npz and update costume.json"

    variant: StringProperty(name="Variant", default="")

    def execute(self, context):
        p = context.scene.aacm
        sync.ensure_variant_rows(p)
        v = self.variant or p.active_variant
        if not v and 0 <= p.active_variant_index < len(p.variants):
            v = p.variants[p.active_variant_index].prefix
        if not v:
            self.report({"ERROR"}, "No active variant selected")
            return {"CANCELLED"}

        if len(scene_ops.find_variant_costume_meshes(v)) > 1:
            self.report({"ERROR"}, f"Multiple unjoined meshes in 'AA Costume' for {v} — click 'Join Meshes' before exporting")
            return {"CANCELLED"}

        mesh_obj = scene_ops.find_scene_costume_mesh(v)
        arm = scene_ops.find_scene_armature()
        if mesh_obj is None:
            self.report({"ERROR"}, "No costume mesh found in 'AA Costume' collection")
            return {"CANCELLED"}
        if arm is None:
            self.report({"ERROR"}, "No reference armature found in 'AA Reference' collection")
            return {"CANCELLED"}

        if not p.costume_json:
            self.report({"ERROR"}, "Create or open a costume.json project first")
            return {"CANCELLED"}

        cli_bridge.ensure_aacm_importable()
        from aacm.blender.exporter import export_object
        from . import parts_ops

        root_bone = arm.get("aacm_root_bone", scene_ops.ROOT_BONE_DEFAULT)
        scene_ops.strip_root_weights(mesh_obj, root_bone)

        bone_names = [b.name for b in arm.data.bones]
        proj_dir = Path(p.costume_json).resolve().parent
        out_npz = proj_dir / "meshes" / f"{v}.npz"
        out_npz.parent.mkdir(parents=True, exist_ok=True)
        unmasked_p = unmasked_cache_path(proj_dir, v)
        mask_mod = mesh_obj.modifiers.get(parts_ops.MASK_MODIFIER)

        try:
            if mask_mod is not None:
                prev_show = mask_mod.show_viewport
                try:
                    mask_mod.show_viewport = False
                    mesh_obj.update_tag()
                    context.view_layer.update()
                    unmasked_em, _ = export_object(mesh_obj, bone_names)
                    unmasked_em.save(unmasked_p)
                finally:
                    mask_mod.show_viewport = prev_show
                    mesh_obj.update_tag()
                    context.view_layer.update()
            elif unmasked_p.is_file():
                unmasked_p.unlink()

            em, rep = export_object(mesh_obj, bone_names)
        except Exception as exc:
            self.report({"ERROR"}, f"Export failed: {exc}")
            return {"CANCELLED"}

        em.save(out_npz)

        row = next((r for r in p.variants if r.prefix == v), None)
        if row is not None:
            row.mesh = make_relative_to_project(context.scene, out_npz)
            row.status = "ready"
            row.mesh_mtime = time.time()
            row.mesh_dirty = False
            if len(p.mesh_parts) > 0 and (p.active_variant == v or mesh_obj.get("aacm_variant") == v):
                row.hidden_parts_json = json.dumps([it.part_id for it in p.mesh_parts if not it.visible])
        sync.save_to_json(context.scene)
        p.last_status = f"Saved {v}.npz ({rep['triangles']} tris)"
        self.report({"INFO"}, f"Exported {v} -> {out_npz.name} ({rep['triangles']} tris)")
        return {"FINISHED"}


class AACM_OT_transfer_from_master(bpy.types.Operator):
    bl_idname = "aacm.transfer_from_master"
    bl_label = "Transfer from Master"
    bl_description = "Transfer weights (by bone name) and UVs from the same-gender master variant (D7)"

    source_variant: StringProperty(name="Master Variant", default="")
    target_variant: StringProperty(name="Target Variant", default="")
    transfer_uvs: BoolProperty(name="Transfer UVs", default=True)
    transfer_weights: BoolProperty(name="Transfer Weights (by bone name)", default=True)

    def execute(self, context):
        p = context.scene.aacm
        sync.ensure_variant_rows(p)
        dst_v = self.target_variant or p.active_variant
        if not dst_v and 0 <= p.active_variant_index < len(p.variants):
            dst_v = p.variants[p.active_variant_index].prefix
        if not dst_v or "_" not in dst_v:
            self.report({"ERROR"}, "Select a valid target variant")
            return {"CANCELLED"}

        dst_gender = dst_v.split("_", 1)[1]
        src_v = self.source_variant or f"nu_{dst_gender}"
        if "_" not in src_v:
            self.report({"ERROR"}, f"Invalid master variant: {src_v}")
            return {"CANCELLED"}
        src_gender = src_v.split("_", 1)[1]

        # Decision D7: same gender only!
        if src_gender != dst_gender:
            self.report({"ERROR"}, f"Decision D7: cannot transfer from {src_v} ({src_gender}) to {dst_v} ({dst_gender}); same gender only")
            return {"CANCELLED"}
        if src_v == dst_v:
            self.report({"ERROR"}, f"Target variant {dst_v} is already the master variant")
            return {"CANCELLED"}

        dst_obj = scene_ops.find_scene_costume_mesh(dst_v)
        arm = scene_ops.find_scene_armature()
        if dst_obj is None:
            self.report({"ERROR"}, f"Load target variant {dst_v} into the scene first")
            return {"CANCELLED"}
        if arm is None:
            self.report({"ERROR"}, "No reference armature found in scene")
            return {"CANCELLED"}

        # Locate master mesh file
        src_row = next((r for r in p.variants if r.prefix == src_v), None)
        src_mesh_p = resolve_project_path(context.scene, src_row.mesh) if (src_row and src_row.mesh) else None
        if not (src_mesh_p and src_mesh_p.is_file()):
            self.report({"ERROR"}, f"Master variant {src_v} has no saved mesh file yet")
            return {"CANCELLED"}

        # Load master mesh temporarily into scene for Data Transfer
        tmp_col = bpy.data.collections.new("AACM_Transfer_Tmp")
        context.scene.collection.children.link(tmp_col)
        src_obj = None
        try:
            if src_mesh_p.suffix.lower() == ".npz":
                src_obj = build_mesh_from_export_npz(src_mesh_p, f"{src_v}_master_tmp", tmp_col)
            else:
                cli_bridge.ensure_aacm_importable()
                from aacm.blender.importer import import_chr
                src_obj, _ = import_chr(src_mesh_p, name=f"{src_v}_master_tmp", with_armature=False, collection=tmp_col.name)

            allowed_bones = {b.name for b in arm.data.bones}
            root_bone = arm.get("aacm_root_bone", scene_ops.ROOT_BONE_DEFAULT)
            allowed_bones.discard(root_bone)

            # Transfer weights by bone name (never by index, D7)
            transferred_groups = 0
            if self.transfer_weights:
                # Ensure target has matching vertex groups for every bone name present in both master and target skeleton
                for vg in src_obj.vertex_groups:
                    if vg.name in allowed_bones and vg.name not in dst_obj.vertex_groups:
                        dst_obj.vertex_groups.new(name=vg.name)
                mod = dst_obj.modifiers.new("AACM_TransferWeights", "DATA_TRANSFER")
                mod.object = src_obj
                mod.use_vert_data = True
                mod.data_types_verts = {"VGROUP_WEIGHTS"}
                mod.vert_mapping = "POLYINTERP_NEAREST"
                mod.layers_vgroup_select_src = "ALL"
                mod.layers_vgroup_select_dst = "NAME"
                context.view_layer.objects.active = dst_obj
                bpy.ops.object.modifier_apply(modifier=mod.name)
                # Strip any group not in target base skeleton (or root)
                for vg in list(dst_obj.vertex_groups):
                    if vg.name not in allowed_bones:
                        dst_obj.vertex_groups.remove(vg)
                transferred_groups = len(dst_obj.vertex_groups)

            # Transfer UVs (same gender only, D7)
            if self.transfer_uvs and len(src_obj.data.uv_layers) > 0:
                src_uv_name = src_obj.data.uv_layers[0].name
                if src_uv_name not in dst_obj.data.uv_layers:
                    if len(dst_obj.data.uv_layers) == 0:
                        dst_obj.data.uv_layers.new(name=src_uv_name)
                    else:
                        dst_obj.data.uv_layers[0].name = src_uv_name
                uv_mod = dst_obj.modifiers.new("AACM_TransferUV", "DATA_TRANSFER")
                uv_mod.object = src_obj
                uv_mod.use_loop_data = True
                uv_mod.data_types_loops = {"UV"}
                uv_mod.loop_mapping = "POLYINTERP_NEAREST"
                uv_mod.layers_uv_select_src = src_uv_name
                uv_mod.layers_uv_select_dst = "NAME"
                context.view_layer.objects.active = dst_obj
                bpy.ops.object.modifier_apply(modifier=uv_mod.name)
        finally:
            if src_obj is not None:
                me = src_obj.data
                bpy.data.objects.remove(src_obj, do_unlink=True)
                if me and me.users == 0:
                    bpy.data.meshes.remove(me)
            bpy.data.collections.remove(tmp_col)

        p.last_status = f"Transferred {src_v} -> {dst_v} ({transferred_groups} bone groups)"
        self.report({"INFO"}, f"Transferred from {src_v} to {dst_v} ({transferred_groups} bone groups, D7)")
        return {"FINISHED"}


class AACM_OT_measure_heel_from_mesh(bpy.types.Operator):
    bl_idname = "aacm.measure_heel_from_mesh"
    bl_label = "Auto-Measure Heel"
    bl_description = "Compute heel_offset_height from the active costume mesh vs nude reference min-Z"

    variant: StringProperty(name="Variant", default="")

    def execute(self, context):
        p = context.scene.aacm
        v = self.variant or p.active_variant
        if not v and 0 <= p.active_variant_index < len(p.variants):
            v = p.variants[p.active_variant_index].prefix
        cos = scene_ops.find_scene_costume_mesh(v)
        nude = next((o for o in bpy.data.objects if o.type == "MESH" and o.get("aacm_nude_ref")), None)
        if cos is None:
            self.report({"ERROR"}, "No costume mesh found in 'AA Costume' collection")
            return {"CANCELLED"}
        if nude is None:
            self.report({"ERROR"}, "No nude reference mesh found in 'AA Reference' collection")
            return {"CANCELLED"}

        from mathutils import Vector

        gp = p.gender_f if (v or p.active_gender or "f").endswith("_f") or p.active_gender == "f" else p.gender_m
        cut_mat_indices: set[int] = set()
        for idx, mat in enumerate(cos.data.materials):
            slot = gp.slots[idx] if idx < len(gp.slots) else None
            if common.is_cut_slot(mat, slot):
                cut_mat_indices.add(idx)

        non_cut_verts: set[int] = set()
        if len(cos.data.polygons) > 0:
            for poly in cos.data.polygons:
                if poly.material_index not in cut_mat_indices:
                    for vi in poly.vertices:
                        non_cut_verts.add(int(vi))

        if non_cut_verts:
            cos_min_z = min((cos.matrix_world @ cos.data.vertices[vi].co).z for vi in non_cut_verts)
        elif len(cos.data.vertices) > 0 and not cut_mat_indices:
            cos_min_z = min((cos.matrix_world @ vert.co).z for vert in cos.data.vertices)
        else:
            cos_min_z = min((cos.matrix_world @ Vector(co)).z for co in cos.bound_box)

        nude_min_z = (
            min((nude.matrix_world @ vert.co).z for vert in nude.data.vertices)
            if len(nude.data.vertices) > 0
            else min((nude.matrix_world @ Vector(co)).z for co in nude.bound_box)
        )
        heel = round(max(0.0, min(0.25, nude_min_z - cos_min_z)), 3)

        row = next((r for r in p.variants if r.prefix == v), None) if (v and v != p.active_variant) else common.active_variant_row(context.scene)
        if row is not None:
            row.heel_offset_height = heel
        p.last_status = f"Measured {v} heel: {heel:.3f} m"
        self.report({"INFO"}, f"Measured {v} heel height: {heel:.3f} m")
        return {"FINISHED"}


class AACM_OT_switch_race(bpy.types.Operator):
    bl_idname = "aacm.switch_race"
    bl_label = "Switch Race Variant"
    bl_description = "Switch cleanly to the selected race for the active gender and load it into the viewport"

    race: StringProperty(name="Race Prefix", default="nu")

    def execute(self, context):
        p = context.scene.aacm
        race = self.race.strip().lower()
        if race not in scene_ops.RACE_FOLDERS:
            self.report({"ERROR"}, f"Unknown race prefix: {self.race!r}")
            return {"CANCELLED"}
        sync.ensure_variant_rows(p)
        gender = p.active_gender or "f"
        target_v = f"{race}_{gender}"
        preserve_current_variant_before_switch(context.scene)
        with sync.suppress_sync():
            p.active_variant = target_v
            for idx, r in enumerate(p.variants):
                if r.prefix == target_v:
                    p.active_variant_index = idx
                    break
        return bpy.ops.aacm.load_variant(variant=target_v)


CLASSES = (
    AACM_UL_variants,
    AACM_OT_load_variant,
    AACM_OT_export_active_variant,
    AACM_OT_transfer_from_master,
    AACM_OT_measure_heel_from_mesh,
    AACM_OT_switch_race,
)
