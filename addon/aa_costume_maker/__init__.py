"""AA Costume Maker — Blender N-panel add-on for ArcheAge 1.2 & AAClassic 3.5 costumes."""

from __future__ import annotations

import bpy
from bpy.props import PointerProperty, StringProperty

from . import (
    autofit_ops,
    icon_ops,
    material_ops,
    paint_bake_ops,
    panels,
    pose_ops,
    preflight_ops,
    preview_shader,
    props,
    release_ops,
    scene_ops,
    variant_ops,
    wizard_ops,
)

bl_info = {
    "name": "AA Costume Maker",
    "author": "ArcheAge Costume Maker",
    "version": (0, 5, 0),
    "blender": (4, 0, 0),
    "location": "View3D > Sidebar > AA Costume",
    "description": "Author ArcheAge 1.2 & AAClassic 3.5 costumes backed by the `aacm` CLI",
    "category": "Object",
}


class AACMAddonPreferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    aacm_executable: StringProperty(
        name="aacm CLI Executable",
        description="Leave blank to auto-detect .venv/bin/aacm or PATH",
        subtype="FILE_PATH",
        default="",
    )
    refs_dir: StringProperty(
        name="Reference Library Folder",
        description="Leave blank to auto-detect from aacm.local.json or repo refs/",
        subtype="DIR_PATH",
        default="",
    )

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "aacm_executable")
        layout.prop(self, "refs_dir")


ALL_CLASSES = (
    AACMAddonPreferences,
    *props.CLASSES,
    *scene_ops.CLASSES,
    *variant_ops.CLASSES,
    *autofit_ops.CLASSES,
    *material_ops.CLASSES,
    *preview_shader.CLASSES,
    *icon_ops.CLASSES,
    *paint_bake_ops.CLASSES,
    *pose_ops.CLASSES,
    *wizard_ops.CLASSES,
    *preflight_ops.CLASSES,
    *release_ops.CLASSES,
    *panels.CLASSES,
)


def register():
    for cls in ALL_CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.aacm = PointerProperty(type=props.AACMSceneProps)


def unregister():
    if hasattr(bpy.types.Scene, "aacm"):
        del bpy.types.Scene.aacm
    for cls in reversed(ALL_CLASSES):
        bpy.utils.unregister_class(cls)
