"""P5.13 Material-ID paint helper & high-poly -> low-poly tangent-space normal bake."""

from __future__ import annotations

import tempfile
from pathlib import Path

import bpy
import numpy as np
from bpy.props import FloatProperty, IntProperty, StringProperty

from . import cli_bridge, common, scene_ops, sync

REGION_PALETTE_COLORS: dict[str, tuple[float, float, float]] = {
    "cloth": (0.20, 0.45, 0.85),
    "leather": (0.55, 0.30, 0.15),
    "metal": (0.85, 0.85, 0.90),
    "gold_trim": (0.95, 0.78, 0.20),
    "skin_flat": (0.50, 0.50, 0.50),
}

PALETTE_NAME = "AA Material Regions"


def _textures_dir(scene) -> Path:
    cj = scene.aacm.costume_json
    if cj:
        d = Path(cj).resolve().parent / "textures"
        d.mkdir(parents=True, exist_ok=True)
        return d
    return Path(tempfile.gettempdir())


def _create_or_replace_image(
    name: str,
    width: int,
    height: int,
    *,
    alpha: bool = True,
    colorspace: str | None = None,
) -> bpy.types.Image:
    existing = bpy.data.images.get(name)
    if existing is not None:
        bpy.data.images.remove(existing, do_unlink=True)
    img = bpy.data.images.new(name, width=width, height=height, alpha=alpha)
    if colorspace:
        img.colorspace_settings.name = colorspace
    return img


def _ensure_region_palette(context) -> bpy.types.Palette:
    pal = bpy.data.palettes.get(PALETTE_NAME)
    if pal is None:
        pal = bpy.data.palettes.new(PALETTE_NAME)
    pal.colors.clear()
    for rgb in REGION_PALETTE_COLORS.values():
        swatch = pal.colors.new()
        swatch.color = rgb
    try:
        if context and getattr(context, "tool_settings", None) and context.tool_settings.image_paint:
            context.tool_settings.image_paint.palette = pal
    except Exception:
        pass
    return pal


class AACM_OT_create_material_id_map(bpy.types.Operator):
    bl_idname = "aacm.create_material_id_map"
    bl_label = "Paint Material Regions"
    bl_description = "Create a Material-ID paint texture and populate the AA Material Regions palette"

    width: IntProperty(name="Width", default=2048, min=64, max=8192)
    height: IntProperty(name="Height", default=1024, min=64, max=8192)

    def execute(self, context):
        scene = context.scene
        g = scene.aacm.active_gender or "f"
        img_name = f"material_id_{g}.png"
        out_path = _textures_dir(scene) / img_name

        img = _create_or_replace_image(img_name, self.width, self.height, alpha=True)
        r, gr, b = REGION_PALETTE_COLORS["cloth"]
        pixels = np.empty((self.width * self.height, 4), dtype=np.float32)
        pixels[:, 0] = r
        pixels[:, 1] = gr
        pixels[:, 2] = b
        pixels[:, 3] = 1.0
        img.pixels.foreach_set(pixels.ravel())
        img.filepath_raw = str(out_path)
        img.file_format = "PNG"
        img.save()

        _ensure_region_palette(context)

        gp = common.active_gender_props(scene)
        with sync.suppress_sync():
            gp.material_id_map = common.make_relative_to_project(scene, out_path)
            scene.aacm.last_status = f"Created material ID map ({self.width}x{self.height})"
        if scene.aacm.costume_json:
            sync.save_to_json(scene)

        if not getattr(bpy.app, "background", False):
            mesh_obj = scene_ops.find_scene_costume_mesh()
            if mesh_obj is not None:
                try:
                    context.view_layer.objects.active = mesh_obj
                    if mesh_obj.mode != "TEXTURE_PAINT":
                        bpy.ops.object.mode_set(mode="TEXTURE_PAINT")
                except Exception:
                    pass
            wm = getattr(context, "window_manager", None)
            if wm is not None:
                for win in wm.windows:
                    if win.screen is None:
                        continue
                    for area in win.screen.areas:
                        if area.type != "VIEW_3D":
                            continue
                        for space in area.spaces:
                            if space.type == "VIEW_3D":
                                space.show_region_toolbar = True
                                if hasattr(space, "show_region_tool_header"):
                                    space.show_region_tool_header = True
                        area.tag_redraw()

        self.report({"INFO"}, f"Created {out_path} ({self.width}x{self.height})")
        return {"FINISHED"}


class AACM_OT_bake_highpoly_normal(bpy.types.Operator):
    bl_idname = "aacm.bake_highpoly_normal"
    bl_label = "Bake High-Poly -> _ddn"
    bl_description = "Bake tangent-space normal map from a high-poly mesh onto the active costume mesh"

    highpoly_name: StringProperty(name="High-Poly Mesh", default="")
    cage_extrusion: FloatProperty(name="Cage Extrusion", default=0.02, min=0.0, max=0.5)
    width: IntProperty(name="Width", default=2048, min=64, max=8192)
    height: IntProperty(name="Height", default=1024, min=64, max=8192)

    def execute(self, context):
        scene = context.scene
        target = scene_ops.find_scene_costume_mesh()
        if target is None or target.type != "MESH":
            self.report({"ERROR"}, "No active costume mesh found in scene")
            return {"CANCELLED"}

        highpoly = None
        if self.highpoly_name:
            cand = bpy.data.objects.get(self.highpoly_name)
            if cand is not None and cand.type == "MESH" and cand != target:
                highpoly = cand
        else:
            for obj in context.selected_objects:
                if obj.type == "MESH" and obj != target and not obj.get("aacm_nude_ref"):
                    highpoly = obj
                    break

        if highpoly is None:
            self.report({"ERROR"}, "Select a high-poly mesh (or specify highpoly_name) to bake from")
            return {"CANCELLED"}

        if not target.data.uv_layers:
            self.report({"ERROR"}, f"Target costume mesh '{target.name}' has no UV map")
            return {"CANCELLED"}

        g = scene.aacm.active_gender or "f"
        gp = common.active_gender_props(scene)
        img_name = f"baked_{g}_ddn.png"
        out_path = _textures_dir(scene) / img_name

        img = _create_or_replace_image(
            img_name,
            self.width,
            self.height,
            alpha=False,
            colorspace="Non-Color",
        )
        # Initialize with neutral tangent-space normal (0.5, 0.5, 1.0)
        neutral = np.empty((self.width * self.height, 4), dtype=np.float32)
        neutral[:, 0] = 0.5
        neutral[:, 1] = 0.5
        neutral[:, 2] = 1.0
        neutral[:, 3] = 1.0
        img.pixels.foreach_set(neutral.ravel())

        # Save previous state to restore cleanly in finally
        prev_engine = scene.render.engine
        prev_device = scene.cycles.device if hasattr(scene, "cycles") else None
        prev_samples = scene.cycles.samples if hasattr(scene, "cycles") else None
        prev_active = context.view_layer.objects.active
        prev_selected = [o for o in context.view_layer.objects if o.select_get()]
        prev_mode = prev_active.mode if prev_active is not None else None

        temp_mat = None
        temp_nodes: list[tuple[bpy.types.Material, bpy.types.Node, bpy.types.Node | None]] = []

        try:
            # Ensure target has at least one material
            mats = [m for m in target.data.materials if m is not None]
            if not mats:
                temp_mat = bpy.data.materials.new("AACM_TempBakeMat")
                if hasattr(temp_mat, "use_nodes") and not temp_mat.use_nodes:
                    temp_mat.use_nodes = True
                target.data.materials.append(temp_mat)
                mats = [temp_mat]

            # Attach temporary active ShaderNodeTexImage referencing baked image on every target material
            seen_mats: set[int] = set()
            for mat in mats:
                if id(mat) in seen_mats:
                    continue
                seen_mats.add(id(mat))
                if hasattr(mat, "use_nodes") and not mat.use_nodes:
                    mat.use_nodes = True
                nt = mat.node_tree
                prev_active_node = nt.nodes.active
                tex_node = nt.nodes.new("ShaderNodeTexImage")
                tex_node.name = "AACM_TempBakeTarget"
                tex_node.image = img
                nt.nodes.active = tex_node
                temp_nodes.append((mat, tex_node, prev_active_node))

            # Switch to OBJECT mode if needed
            if prev_active is not None and prev_active.mode != "OBJECT":
                bpy.ops.object.mode_set(mode="OBJECT")

            # Configure Cycles CPU 1-sample bake
            scene.render.engine = "CYCLES"
            scene.cycles.device = "CPU"
            scene.cycles.samples = 1

            # Select high-poly + make target active
            for obj in context.view_layer.objects:
                obj.select_set(False)
            highpoly.select_set(True)
            target.select_set(True)
            context.view_layer.objects.active = target

            bpy.ops.object.bake(
                type="NORMAL",
                use_selected_to_active=True,
                cage_extrusion=self.cage_extrusion,
                normal_space="TANGENT",
                normal_r="POS_X",
                normal_g="POS_Y",
                normal_b="POS_Z",
            )

            img.filepath_raw = str(out_path)
            img.file_format = "PNG"
            img.save()

            with sync.suppress_sync():
                gp.ddn_bake_path = common.make_relative_to_project(scene, out_path)
                gp.ddn_bake_enabled = True
                scene.aacm.last_status = f"Baked high-poly normal -> {out_path.name}"

            if scene.aacm.costume_json:
                sync.save_to_json(scene)

            self.report({"INFO"}, f"Baked normal map -> {out_path} ({self.width}x{self.height})")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, f"Normal bake failed: {exc}")
            return {"CANCELLED"}
        finally:
            # Remove temporary bake image nodes and restore active nodes
            for mat, tex_node, prev_node in temp_nodes:
                try:
                    nt = mat.node_tree
                    if nt is not None:
                        if tex_node.name in nt.nodes:
                            nt.nodes.remove(tex_node)
                        if prev_node is not None and prev_node.name in nt.nodes:
                            nt.nodes.active = prev_node
                except Exception:
                    pass

            if temp_mat is not None:
                try:
                    for idx in range(len(target.data.materials) - 1, -1, -1):
                        if target.data.materials[idx] == temp_mat:
                            target.data.materials.pop(index=idx)
                    if temp_mat.users == 0:
                        bpy.data.materials.remove(temp_mat)
                except Exception:
                    pass

            # Restore render engine and Cycles settings
            try:
                scene.render.engine = prev_engine
            except Exception:
                pass
            if prev_device is not None and hasattr(scene, "cycles"):
                try:
                    scene.cycles.device = prev_device
                except Exception:
                    pass
            if prev_samples is not None and hasattr(scene, "cycles"):
                try:
                    scene.cycles.samples = prev_samples
                except Exception:
                    pass

            # Restore selection & active object
            try:
                for obj in context.view_layer.objects:
                    obj.select_set(False)
                for obj in prev_selected:
                    if obj.name in bpy.data.objects and obj.name in context.view_layer.objects:
                        obj.select_set(True)
                if prev_active is not None and prev_active.name in bpy.data.objects:
                    context.view_layer.objects.active = prev_active
                    if prev_mode and prev_mode != "OBJECT":
                        bpy.ops.object.mode_set(mode=prev_mode)
            except Exception:
                pass


class AACM_OT_open_external_texture(bpy.types.Operator):
    bl_idname = "aacm.open_external_texture"
    bl_label = "Edit in External App"
    bl_description = "Convert .dds to an editable PNG copy in textures/ if needed and open it in the default image editor"

    kind: StringProperty(name="Texture Kind", default="diffuse")

    _ATTR_MAP = {
        "diffuse": "diffuse",
        "icon": "icon",
        "dye_mask": "dye_mask",
        "normal": "ddn_bypass_path",
        "specular": "sp_bypass_path",
        "material_id": "material_id_map",
    }

    def execute(self, context):
        scene = context.scene
        p = scene.aacm
        gp = common.active_gender_props(scene)
        attr = self._ATTR_MAP.get(self.kind, "diffuse")
        raw_val = getattr(gp, attr, "")
        tex_p = common.resolve_project_path(scene, raw_val) if raw_val else None
        if tex_p is None or not tex_p.is_file():
            self.report({"ERROR"}, f"No {self.kind} texture file found to open")
            return {"CANCELLED"}

        target_path = tex_p
        if tex_p.suffix.lower() == ".dds":
            cli_bridge.ensure_aacm_importable()
            from PIL import Image
            from aacm import dds

            rgba = dds.read_level0(tex_p.read_bytes())
            png_path = _textures_dir(scene) / f"{tex_p.stem}.png"
            Image.fromarray(rgba, "RGBA").save(png_path)
            rel_png = common.make_relative_to_project(scene, png_path)
            with sync.suppress_sync():
                setattr(gp, attr, rel_png)
            if p.costume_json:
                sync.save_to_json(scene)
            if attr == "diffuse":
                from . import live_preview
                live_preview.apply_cached_or_direct_preview(scene)
                live_preview.sync_uv_editor_image(scene)
            target_path = png_path

        if not getattr(bpy.app, "background", False):
            try:
                bpy.ops.wm.path_open(filepath=str(target_path))
            except Exception as exc:
                self.report({"WARNING"}, f"Saved {target_path.name} but could not launch viewer: {exc}")
                return {"FINISHED"}

        p.last_status = f"Editing {target_path.name}"
        self.report({"INFO"}, f"Opened {target_path}")
        return {"FINISHED"}


class AACM_OT_reload_textures(bpy.types.Operator):
    bl_idname = "aacm.reload_textures"
    bl_label = "Reload Textures"
    bl_description = "Reload all texture images from disk, re-check diffuse alpha cutout, and refresh live preview"

    def execute(self, context):
        scene = context.scene
        p = scene.aacm
        reloaded = 0
        for img in bpy.data.images:
            if img.filepath or img.filepath_raw:
                try:
                    img.reload()
                    reloaded += 1
                except Exception:
                    pass

        gp = common.active_gender_props(scene)
        changed = common.sync_alpha_cutout(scene, gp)
        if changed and p.costume_json:
            sync.save_to_json(scene)

        from . import live_preview
        live_preview.apply_cached_or_direct_preview(scene)
        live_preview.sync_uv_editor_image(scene)
        live_preview.schedule_live_preview(scene, delay=0.05)
        common.redraw_viewports(context)
        p.last_status = f"Reloaded {reloaded} texture(s)"
        self.report({"INFO"}, f"Reloaded {reloaded} texture(s)")
        return {"FINISHED"}


class AACM_OT_generate_dye_mask_from_regions(bpy.types.Operator):
    bl_idname = "aacm.generate_dye_mask_from_regions"
    bl_label = "Generate Dye Mask from Regions"
    bl_description = (
        "Pack Material-ID map (or mesh UV material slots) into an RGB channel-packed dye mask "
        "(R=Cloth/Zone1, G=Leather/Zone2, B=Metal+Trim/Zone3)"
    )

    width: IntProperty(name="Width", default=2048, min=64, max=8192)
    height: IntProperty(name="Height", default=1024, min=64, max=8192)

    def execute(self, context):
        from PIL import Image, ImageDraw

        scene = context.scene
        p = scene.aacm
        g = p.active_gender or "f"
        gp = common.active_gender_props(scene)
        out_path = _textures_dir(scene) / f"dye_mask_{g}.png"

        id_path = common.resolve_project_path(scene, gp.material_id_map) if gp.material_id_map else None
        if id_path is not None and id_path.is_file():
            id_im = Image.open(id_path).convert("RGB")
            arr = np.asarray(id_im, dtype=np.float64)
            h, w = arr.shape[:2]
            names = list(REGION_PALETTE_COLORS.keys())
            pal_rgb = np.array([np.array(REGION_PALETTE_COLORS[k]) * 255.0 for k in names], dtype=np.float64)
            dists = np.linalg.norm(arr[:, :, None, :] - pal_rgb[None, None, :, :], axis=-1)
            nearest = np.argmin(dists, axis=-1)

            out = np.zeros((h, w, 3), dtype=np.uint8)
            cloth_idx = names.index("cloth")
            leather_idx = names.index("leather")
            metal_idx = names.index("metal")
            trim_idx = names.index("gold_trim")
            out[nearest == cloth_idx, 0] = 255
            out[nearest == leather_idx, 1] = 255
            out[(nearest == metal_idx) | (nearest == trim_idx), 2] = 255
        else:
            mesh_obj = scene_ops.find_scene_costume_mesh()
            if mesh_obj is None or not mesh_obj.data.uv_layers:
                self.report({"ERROR"}, "Create a Material-ID map or load a UV-mapped costume mesh first")
                return {"CANCELLED"}

            w, h = int(self.width), int(self.height)
            ch_imgs = [Image.new("L", (w, h), 0) for _ in range(3)]
            draws = [ImageDraw.Draw(im) for im in ch_imgs]
            uv_layer = mesh_obj.data.uv_layers.active or mesh_obj.data.uv_layers[0]

            # Map each non-skin, non-cut material slot to RGB channel (0=R, 1=G, 2=B)
            slot_channel: dict[int, int] = {}
            non_skin_ord = 0
            for idx, mat in enumerate(mesh_obj.data.materials):
                slot = gp.slots[idx] if idx < len(gp.slots) else None
                if common.is_cut_slot(mat, slot) or common.is_skin_slot(mat, slot):
                    continue
                if slot is not None:
                    if slot.preset == "metal" or slot.shader == "Metal":
                        ch = 2
                    elif slot.preset == "leather":
                        ch = 1
                    else:
                        ch = non_skin_ord % 3
                else:
                    ch = non_skin_ord % 3
                slot_channel[idx] = ch
                non_skin_ord += 1

            for poly in mesh_obj.data.polygons:
                ch = slot_channel.get(int(poly.material_index))
                if ch is None:
                    continue
                pts = [
                    (
                        float(uv_layer.data[li].uv[0]) * w,
                        (1.0 - float(uv_layer.data[li].uv[1])) * h,
                    )
                    for li in poly.loop_indices
                ]
                if len(pts) >= 3:
                    draws[ch].polygon(pts, fill=255, outline=255)

            out = np.stack([np.asarray(im, dtype=np.uint8) for im in ch_imgs], axis=-1)

        Image.fromarray(out, "RGB").save(out_path)
        with sync.suppress_sync():
            gp.dye_mask = common.make_relative_to_project(scene, out_path)
            p.extras_dyeing = True
            p.last_status = f"Generated dye mask -> {out_path.name}"
        if p.costume_json:
            sync.save_to_json(scene)

        self.report({"INFO"}, f"Generated dye mask -> {out_path}")
        return {"FINISHED"}


CLASSES = (
    AACM_OT_create_material_id_map,
    AACM_OT_bake_highpoly_normal,
    AACM_OT_open_external_texture,
    AACM_OT_reload_textures,
    AACM_OT_generate_dye_mask_from_regions,
)
