"""Phase U2: Native Blender 4.1+ / 5.3 FileHandler drag-and-drop for textures, meshes, and costume.json."""

from __future__ import annotations

from pathlib import Path

import bpy
from bpy.props import StringProperty

from . import live_preview, scene_ops, sync, variant_ops, workspace_ops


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
        gp = p.gender_f if g == "f" else p.gender_m
        gp.diffuse = variant_ops.make_relative_to_project(scene, p_file)
        workspace_ops.activate_studio_workspace(context, simplify_layout=bool(p.simplify_blender_ui))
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

        if suffix == ".npz":
            obj = variant_ops.build_mesh_from_export_npz(p_file, p_file.stem, col, arm)
            scene_ops.strip_root_weights(obj)
        elif suffix == ".chr":
            from . import cli_bridge
            cli_bridge.ensure_aacm_importable()
            from aacm.blender.importer import import_chr
            res = import_chr(p_file, collection_name="AA Costume", create_armature=False)
            obj = res.mesh_object
            if arm is not None and obj is not None:
                obj.parent = arm
                mod = obj.modifiers.new("Armature", "ARMATURE")
                mod.object = arm
            if obj is not None:
                scene_ops.strip_root_weights(obj)
        elif suffix in (".glb", ".gltf"):
            before = set(bpy.data.objects)
            bpy.ops.import_scene.gltf(filepath=str(p_file))
            new_objs = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
            for o in new_objs:
                for c in list(o.users_collection):
                    c.objects.unlink(o)
                col.objects.link(o)
        elif suffix == ".fbx":
            before = set(bpy.data.objects)
            bpy.ops.import_scene.fbx(filepath=str(p_file))
            new_objs = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
            for o in new_objs:
                for c in list(o.users_collection):
                    c.objects.unlink(o)
                col.objects.link(o)
        elif suffix == ".obj":
            before = set(bpy.data.objects)
            bpy.ops.wm.obj_import(filepath=str(p_file))
            new_objs = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
            for o in new_objs:
                for c in list(o.users_collection):
                    c.objects.unlink(o)
                col.objects.link(o)
        else:
            self.report({"ERROR"}, f"Unsupported mesh format: {suffix}")
            return {"CANCELLED"}

        try:
            bpy.ops.aacm.scan_mesh_parts()
        except Exception:
            pass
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
        if context.scene.aacm.workflow_mode == "START":
            context.scene.aacm.workflow_mode = "MODIFY"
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
            return context.area is not None and context.area.type == "VIEW_3D"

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
