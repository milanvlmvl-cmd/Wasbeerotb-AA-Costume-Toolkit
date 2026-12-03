"""Phase U2: Native Blender 4.1+ / 5.3 FileHandler drag-and-drop for textures, meshes, and costume.json."""

from __future__ import annotations

from pathlib import Path

import bpy
from bpy.props import StringProperty

from . import common, live_preview, scene_ops, sync, variant_ops


def is_costume_session_active(context) -> bool:
    """Return True when a costume project, workflow mode, mesh, or reference rig is active."""
    scene = getattr(context, "scene", None) if context else None
    if scene is None or not hasattr(scene, "aacm"):
        return False
    p = scene.aacm
    if p.costume_json or p.workflow_mode != "START":
        return True
    if scene_ops.find_scene_costume_mesh() is not None:
        return True
    if scene_ops.find_scene_armature() is not None:
        return True
    return False


class AACM_OT_drop_texture(bpy.types.Operator):
    bl_idname = "aacm.drop_texture"
    bl_label = "Apply Dropped Texture as Diffuse"
    bl_description = "Set the dropped PNG/DDS/TGA image as the active gender's Diffuse (_df) and update live preview"
    bl_options = {"REGISTER", "UNDO"}

    filepath: StringProperty(subtype="FILE_PATH", options={"SKIP_SAVE"})

    def execute(self, context):
        p_file = Path(self.filepath)
        if not p_file.is_file():
            self.report({"ERROR"}, f"Texture file not found: {self.filepath}")
            return {"CANCELLED"}
        scene = context.scene
        p = scene.aacm
        g = p.active_gender or "f"
        gp = common.active_gender_props(scene)
        gp.diffuse = common.make_relative_to_project(scene, p_file)

        # Non-intrusive: only switch SOLID -> MATERIAL shading if currently SOLID, never reset user layout
        if not getattr(bpy.app, "background", False) and getattr(context, "window", None) and context.window.screen:
            for area in context.window.screen.areas:
                if area.type == "VIEW_3D":
                    for space in area.spaces:
                        if space.type == "VIEW_3D" and hasattr(space, "shading") and space.shading.type == "SOLID":
                            try:
                                space.shading.type = "MATERIAL"
                            except Exception:
                                pass

        live_preview.apply_cached_or_direct_preview(scene)
        live_preview.schedule_live_preview(scene, delay=0.1)
        p.last_status = f"Applied texture: {p_file.name}"
        self.report({"INFO"}, f"Applied {p_file.name} as {'Female' if g == 'f' else 'Male'} diffuse")
        return {"FINISHED"}


class AACM_OT_drop_mesh(bpy.types.Operator):
    bl_idname = "aacm.drop_mesh"
    bl_label = "Import Dropped Costume Mesh"
    bl_description = "Import a dropped .chr / .npz / .glb / .fbx / .obj mesh into the AA Costume collection"
    bl_options = {"REGISTER", "UNDO"}

    filepath: StringProperty(subtype="FILE_PATH", options={"SKIP_SAVE"})
    filter_glob: StringProperty(default="*.chr;*.npz;*.glb;*.gltf;*.fbx;*.obj", options={"HIDDEN"})

    def invoke(self, context, event):
        if self.filepath:
            return self.execute(context)
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        p_file = Path(self.filepath)
        if not p_file.is_file():
            self.report({"ERROR"}, f"Mesh file not found: {self.filepath}")
            return {"CANCELLED"}
        scene = context.scene
        p = scene.aacm
        suffix = p_file.suffix.lower()

        # Ensure locked reference rig is present
        arm = scene_ops.find_scene_armature()
        if arm is None:
            bpy.ops.aacm.scaffold_scene(variant=p.active_variant or "nu_f", import_donor=False)
            arm = scene_ops.find_scene_armature()

        col = bpy.data.collections.get("AA Costume") or bpy.data.collections.new("AA Costume")
        if col.name not in scene.collection.children:
            scene.collection.children.link(col)

        imported_objs: list[bpy.types.Object] = []
        if suffix == ".npz":
            obj = variant_ops.build_mesh_from_export_npz(p_file, p_file.stem, col, arm)
            if obj is not None:
                imported_objs.append(obj)
        elif suffix == ".chr":
            from . import cli_bridge
            cli_bridge.ensure_aacm_importable()
            from aacm.blender.importer import import_chr
            obj, _ = import_chr(p_file, name=p_file.stem, with_armature=False, collection="AA Costume")
            if obj is not None:
                imported_objs.append(obj)
        elif suffix in (".glb", ".gltf"):
            before = set(bpy.data.objects)
            bpy.ops.import_scene.gltf(filepath=str(p_file))
            new_objs = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
            for o in new_objs:
                for c in list(o.users_collection):
                    c.objects.unlink(o)
                col.objects.link(o)
            imported_objs.extend(new_objs)
        elif suffix == ".fbx":
            before = set(bpy.data.objects)
            bpy.ops.import_scene.fbx(filepath=str(p_file))
            new_objs = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
            for o in new_objs:
                for c in list(o.users_collection):
                    c.objects.unlink(o)
                col.objects.link(o)
            imported_objs.extend(new_objs)
        elif suffix == ".obj":
            before = set(bpy.data.objects)
            bpy.ops.wm.obj_import(filepath=str(p_file))
            new_objs = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
            for o in new_objs:
                for c in list(o.users_collection):
                    c.objects.unlink(o)
                col.objects.link(o)
            imported_objs.extend(new_objs)
        else:
            self.report({"ERROR"}, f"Unsupported mesh format: {suffix}")
            return {"CANCELLED"}

        gp = common.active_gender_props(scene)
        root_bone = arm.get("aacm_root_bone", scene_ops.ROOT_BONE_DEFAULT) if arm is not None else scene_ops.ROOT_BONE_DEFAULT
        if imported_objs:
            scene_ops.set_nude_reference_visible(False)
        for o in imported_objs:
            if o is not None and o.type == "MESH":
                if not o.get("aacm_variant"):
                    o["aacm_variant"] = p.active_variant or "nu_f"
                o["aacm_costume_mesh"] = True
                if arm is not None:
                    has_arm_mod = any(m.type == "ARMATURE" and m.object is not None for m in o.modifiers)
                    if not has_arm_mod:
                        o.parent = arm
                        mod = o.modifiers.new("Armature", "ARMATURE")
                        mod.object = arm
                    elif o.parent is None:
                        o.parent = arm
                scene_ops.strip_root_weights(o, root_bone)
                scene_ops.ensure_locked_skin_material(o, gp, force_add=False)

        try:
            bpy.ops.aacm.scan_mesh_parts()
        except Exception:
            pass
        live_preview.apply_cached_or_direct_preview(scene)
        if not getattr(bpy.app, "background", False):
            live_preview.schedule_live_preview(scene, delay=0.1)
        common.redraw_viewports(context)
        p.last_status = f"Imported mesh: {p_file.name}"
        self.report({"INFO"}, p.last_status)
        return {"FINISHED"}


class AACM_OT_drop_project(bpy.types.Operator):
    bl_idname = "aacm.drop_project"
    bl_label = "Open Dropped costume.json"
    bl_description = "Load a dropped costume.json project into AA Costume Studio"

    filepath: StringProperty(subtype="FILE_PATH", options={"SKIP_SAVE"})

    def execute(self, context):
        p_file = Path(self.filepath)
        if not p_file.is_file():
            self.report({"ERROR"}, f"File not found: {self.filepath}")
            return {"CANCELLED"}
        sync.load_from_json(context.scene, str(p_file))
        p = context.scene.aacm
        if p.workflow_mode == "START":
            p.workflow_mode = "MODIFY"
        # Auto-load the first enabled variant with a mesh into the viewport
        chosen = next(
            (v.prefix for v in p.variants if v.enabled and v.status == "ready"),
            next((v.prefix for v in p.variants if v.enabled), None),
        )
        if chosen and not getattr(bpy.app, "background", False):
            try:
                bpy.ops.aacm.load_variant(variant=chosen)
            except Exception:
                pass
        self.report({"INFO"}, f"Opened project: {p_file.name}")
        return {"FINISHED"}


CLASSES: tuple = (
    AACM_OT_drop_texture,
    AACM_OT_drop_mesh,
    AACM_OT_drop_project,
)

# Register native Blender 4.1+ / 5.3 FileHandlers when available
if hasattr(bpy.types, "FileHandler"):

    class AACM_FH_drop_texture(bpy.types.FileHandler):
        bl_idname = "AACM_FH_drop_texture"
        bl_label = "AA Costume: Apply Diffuse Texture"
        bl_import_operator = "aacm.drop_texture"
        bl_file_extensions = ".png;.dds;.tga;.jpg;.jpeg"

        @classmethod
        def poll_drop(cls, context):
            return (
                context.area is not None
                and context.area.type == "VIEW_3D"
                and is_costume_session_active(context)
            )

    class AACM_FH_drop_mesh(bpy.types.FileHandler):
        bl_idname = "AACM_FH_drop_mesh"
        bl_label = "AA Costume: Import Costume Mesh"
        bl_import_operator = "aacm.drop_mesh"
        bl_file_extensions = ".chr;.npz"

        @classmethod
        def poll_drop(cls, context):
            return context.area is not None and context.area.type == "VIEW_3D"

    class AACM_FH_drop_project(bpy.types.FileHandler):
        bl_idname = "AACM_FH_drop_project"
        bl_label = "AA Costume: Open costume.json"
        bl_import_operator = "aacm.drop_project"
        bl_file_extensions = ".json"

        @classmethod
        def poll_drop(cls, context):
            return context.area is not None and context.area.type == "VIEW_3D"

    CLASSES = CLASSES + (
        AACM_FH_drop_texture,
        AACM_FH_drop_mesh,
        AACM_FH_drop_project,
    )
