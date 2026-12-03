"""P5.11 Icon Snapshot: render a 40x40 RGBA PNG inventory icon of the active costume mesh."""

from __future__ import annotations

import math
from pathlib import Path

import bpy
from bpy.props import IntProperty, StringProperty
from mathutils import Vector

from . import common, pose_ops, preview_shader, scene_ops, sync


def _pick_render_engine(scene: bpy.types.Scene) -> str:
    """Choose a render engine that works reliably in both interactive GUI and headless mode."""
    enum_items = scene.render.bl_rna.properties["engine"].enum_items
    available = {item.identifier for item in enum_items}
    if not bpy.app.background:
        for candidate in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
            if candidate in available:
                return candidate
    if "CYCLES" in available:
        return "CYCLES"
    for candidate in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT", "BLENDER_WORKBENCH"):
        if candidate in available:
            return candidate
    return scene.render.engine


def _active_gender_slots(obj: bpy.types.Object):
    scene = getattr(bpy.context, "scene", None)
    if scene is None or not hasattr(scene, "aacm"):
        return None
    return common.active_gender_props(scene).slots


def _compute_world_bbox(obj: bpy.types.Object, slots=None) -> tuple[Vector, Vector]:
    """Return (min_corner, max_corner) of `obj` in world space, excluding `Shader='Cut'` polygons."""
    mesh = obj.data
    mats = getattr(mesh, "materials", ()) or ()
    if slots is None:
        slots = _active_gender_slots(obj)

    vert_indices: set[int] = set()
    if hasattr(mesh, "polygons") and len(mesh.polygons) > 0:
        for poly in mesh.polygons:
            mat_idx = poly.material_index
            mat = mats[mat_idx] if 0 <= mat_idx < len(mats) else None
            slot = slots[mat_idx] if (slots is not None and 0 <= mat_idx < len(slots)) else None
            if common.is_cut_slot(mat, slot):
                continue
            vert_indices.update(poly.vertices)

    if vert_indices:
        mw = obj.matrix_world
        verts = mesh.vertices
        corners = [mw @ verts[vi].co for vi in vert_indices]
    else:
        corners = [obj.matrix_world @ Vector(corner) for corner in obj.bound_box]

    min_v = Vector((
        min(c.x for c in corners),
        min(c.y for c in corners),
        min(c.z for c in corners),
    ))
    max_v = Vector((
        max(c.x for c in corners),
        max(c.y for c in corners),
        max(c.z for c in corners),
    ))
    return min_v, max_v


def _find_icon_mesh(scene, gender: str, variant: str = "") -> bpy.types.Object | None:
    """Find a costume mesh strictly matching `gender` (never cross-gender)."""
    active_g = common.active_gender(scene)
    if variant:
        cand = scene_ops.find_scene_costume_mesh(variant)
        if cand is not None:
            cv = str(cand.get("aacm_variant") or "")
            if cv == variant or cv.endswith(f"_{gender}") or (not cv and gender == active_g):
                return cand
        return None

    col = bpy.data.collections.get("AA Costume")
    if col:
        for obj in col.objects:
            if obj.type == "MESH" and str(obj.get("aacm_variant") or "").endswith(f"_{gender}"):
                return obj
        if gender == active_g:
            for obj in col.objects:
                if obj.type == "MESH" and not obj.get("aacm_variant"):
                    return obj

    if gender == active_g:
        cand = scene_ops.find_scene_costume_mesh()
        if cand is not None:
            cv = str(cand.get("aacm_variant") or "")
            if not cv or cv.endswith(f"_{gender}"):
                return cand
    return None


class AACM_OT_render_icon(bpy.types.Operator):
    bl_idname = "aacm.render_icon"
    bl_label = "Render 40x40 Icon"
    bl_description = "Render a 40x40 RGBA PNG icon of the active costume mesh and assign it to the target gender"

    output_path: StringProperty(name="Output Path", default="", subtype="FILE_PATH")
    size: IntProperty(name="Size", default=40, min=40, max=256)
    gender: StringProperty(name="Gender", default="")
    variant: StringProperty(name="Variant", default="")

    def execute(self, context):
        scene = context.scene
        p = scene.aacm

        gender = self.gender.strip().lower()
        if gender not in ("f", "m") and self.variant and "_" in self.variant:
            vg = self.variant.rsplit("_", 1)[-1].lower()
            if vg in ("f", "m"):
                gender = vg
        if gender not in ("f", "m"):
            gender = common.active_gender(scene)

        mesh_obj = _find_icon_mesh(scene, gender, self.variant.strip())
        if mesh_obj is None:
            self.report({"ERROR"}, f"No costume mesh for gender '{gender}' found in 'AA Costume' collection")
            return {"CANCELLED"}

        if self.output_path:
            resolved_out = common.resolve_project_path(scene, self.output_path)
            out_path = resolved_out if resolved_out is not None else Path(self.output_path).resolve()
        elif p.costume_json:
            proj_dir = Path(p.costume_json).resolve().parent
            out_path = proj_dir / "textures" / f"icon_{gender}.png"
        else:
            self.report({"ERROR"}, "Create or open a costume.json project first (or pass output_path)")
            return {"CANCELLED"}

        out_path.parent.mkdir(parents=True, exist_ok=True)

        # Save scene render settings
        render = scene.render
        saved_engine = render.engine
        saved_res_x = render.resolution_x
        saved_res_y = render.resolution_y
        saved_res_pct = render.resolution_percentage
        saved_file_format = render.image_settings.file_format
        saved_color_mode = render.image_settings.color_mode
        saved_filepath = render.filepath
        saved_camera = scene.camera
        saved_film_transparent = render.film_transparent

        has_cycles = hasattr(scene, "cycles")
        saved_cycles_device = scene.cycles.device if has_cycles else None
        saved_cycles_samples = scene.cycles.samples if has_cycles else None
        saved_cycles_denoising = scene.cycles.use_denoising if has_cycles else None

        # Temporarily hide nude reference meshes during render to prevent z-fighting
        hidden_nude: list[tuple[bpy.types.Object, bool]] = []
        for obj in bpy.data.objects:
            if obj.get("aacm_nude_ref"):
                hidden_nude.append((obj, obj.hide_render))
                obj.hide_render = True

        # Ensure Cut volumes are hidden during icon render (even if show_cut_volumes=True)
        show_cut_was_on = bool(p.show_cut_volumes)
        gp = p.gender_f if gender == "f" else p.gender_m
        cut_mats_to_restore: list[bpy.types.Material] = []
        for idx, mat in enumerate(mesh_obj.data.materials):
            if mat is None:
                continue
            slot = gp.slots[idx] if idx < len(gp.slots) else None
            if common.is_cut_slot(mat, slot):
                preview_shader.build_cut_material_nodes(mat, show_cut_volumes=False)
                if show_cut_was_on:
                    cut_mats_to_restore.append(mat)

        # Reset armature pose temporarily so icons are always framed in bind pose
        arm = scene_ops.find_scene_armature()
        saved_pose = pose_ops.get_pose_state(arm) if arm is not None else None
        if arm is not None:
            pose_ops.reset_pose(arm)
            context.view_layer.update()

        cam_data = None
        cam_obj = None
        light_data = None
        light_obj = None

        try:
            # Compute world-space bounding box of non-Cut polygons in bind pose.
            # ArcheAge skin-frame characters face -Y, so place camera at (cx, min_y - dist, cz) looking toward +Y.
            min_v, max_v = _compute_world_bbox(mesh_obj, slots=gp.slots)
            width = max(max_v.x - min_v.x, 0.01)
            height = max(max_v.z - min_v.z, 0.01)
            cx = 0.5 * (min_v.x + max_v.x)
            cy = 0.5 * (min_v.y + max_v.y)
            cz = min_v.z + 0.60 * height
            target = Vector((cx, cy, cz))

            # Create temporary camera framed on upper torso / full body
            cam_data = bpy.data.cameras.new("AACM_IconCam_Tmp")
            cam_data.lens = 50.0
            fov = cam_data.angle if cam_data.angle > 1e-4 else math.radians(39.6)
            half_span = 0.55 * max(height * 0.85, width * 1.15)
            dist = max(half_span / math.tan(0.5 * fov), 0.5)
            cam_data.clip_start = 0.01
            cam_data.clip_end = max(100.0, dist * 10.0)

            cam_obj = bpy.data.objects.new("AACM_IconCam_Tmp", cam_data)
            scene.collection.objects.link(cam_obj)
            cam_loc = Vector((cx, min_v.y - dist, cz))
            cam_obj.location = cam_loc
            cam_obj.rotation_euler = (target - cam_loc).to_track_quat("-Z", "Y").to_euler()

            # Create temporary soft key light
            light_data = bpy.data.lights.new("AACM_IconKeyLight_Tmp", type="AREA")
            light_data.energy = 80.0
            light_data.size = max(height, 1.0)
            light_obj = bpy.data.objects.new("AACM_IconKeyLight_Tmp", light_data)
            scene.collection.objects.link(light_obj)
            light_loc = Vector((cx + 0.6 * dist, min_v.y - 0.8 * dist, cz + 0.5 * height))
            light_obj.location = light_loc
            light_obj.rotation_euler = (target - light_loc).to_track_quat("-Z", "Y").to_euler()

            # Configure render settings
            engine = _pick_render_engine(scene)
            render.engine = engine
            if engine == "CYCLES" and has_cycles:
                scene.cycles.device = "CPU"
                scene.cycles.samples = 8
                scene.cycles.use_denoising = False

            render.resolution_x = int(self.size)
            render.resolution_y = int(self.size)
            render.resolution_percentage = 100
            render.image_settings.file_format = "PNG"
            render.image_settings.color_mode = "RGBA"
            render.film_transparent = True
            render.filepath = str(out_path)
            scene.camera = cam_obj

            bpy.ops.render.render(write_still=True)
        except Exception as exc:
            self.report({"ERROR"}, f"Icon render failed: {exc}")
            return {"CANCELLED"}
        finally:
            # Restore pose and cut volume overlays
            if arm is not None and saved_pose is not None:
                pose_ops.restore_pose_state(arm, saved_pose)
                context.view_layer.update()

            for mat in cut_mats_to_restore:
                preview_shader.build_cut_material_nodes(mat, show_cut_volumes=True)

            # Restore render settings
            render.engine = saved_engine
            render.resolution_x = saved_res_x
            render.resolution_y = saved_res_y
            render.resolution_percentage = saved_res_pct
            render.image_settings.file_format = saved_file_format
            render.image_settings.color_mode = saved_color_mode
            render.filepath = saved_filepath
            scene.camera = saved_camera
            render.film_transparent = saved_film_transparent

            if has_cycles:
                if saved_cycles_device is not None:
                    scene.cycles.device = saved_cycles_device
                if saved_cycles_samples is not None:
                    scene.cycles.samples = saved_cycles_samples
                if saved_cycles_denoising is not None:
                    scene.cycles.use_denoising = saved_cycles_denoising

            for obj, prev_hide in hidden_nude:
                obj.hide_render = prev_hide

            # Clean up temporary camera, light, and datablocks
            if cam_obj is not None:
                bpy.data.objects.remove(cam_obj, do_unlink=True)
            if cam_data is not None and cam_data.users == 0:
                bpy.data.cameras.remove(cam_data)
            if light_obj is not None:
                bpy.data.objects.remove(light_obj, do_unlink=True)
            if light_data is not None and light_data.users == 0:
                bpy.data.lights.remove(light_data)

        if not out_path.is_file():
            self.report({"ERROR"}, f"Expected rendered icon was not created: {out_path}")
            return {"CANCELLED"}

        rel_path = common.make_relative_to_project(scene, out_path)
        with sync.suppress_sync():
            gp.icon = rel_path
            p.last_status = f"Rendered {self.size}x{self.size} icon -> {rel_path}"
        if p.costume_json:
            sync.save_to_json(scene)

        self.report({"INFO"}, f"Rendered {self.size}x{self.size} icon -> {rel_path}")
        return {"FINISHED"}


CLASSES = (AACM_OT_render_icon,)
