"""AA Costume Maker — Blender N-panel add-on for ArcheAge 1.2 & AAClassic 3.5 costumes."""

from __future__ import annotations

import bpy
from bpy.props import BoolProperty, PointerProperty, StringProperty

from . import (
    autofit_ops,
    drop_ops,
    icon_ops,
    kitbash_ops,
    live_preview,
    material_ops,
    paint_bake_ops,
    panels,
    parts_ops,
    pose_ops,
    preflight_ops,
    preview_shader,
    project_ops,
    props,
    release_ops,
    scene_ops,
    ui_lists,
    variant_ops,
    wizard_ops,
    workspace_ops,
)

bl_info = {
    "name": "AA Costume Maker",
    "author": "ArcheAge Costume Maker",
    "version": (0, 7, 0),
    "blender": (4, 0, 0),
    "location": "View3D > Sidebar > AA Costume",
    "description": "Author & modify ArcheAge 1.2 & AAClassic 3.5 costumes backed by the `aacm` CLI",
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
    open_studio_on_launch: BoolProperty(
        name="Open AA Costume Studio on Launch",
        description="Automatically open the simplified AA Costume workspace and mode picker when Blender starts",
        default=True,
    )

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "open_studio_on_launch")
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
    *kitbash_ops.CLASSES,
    *paint_bake_ops.CLASSES,
    *pose_ops.CLASSES,
    *wizard_ops.CLASSES,
    *preflight_ops.CLASSES,
    *release_ops.CLASSES,
    *workspace_ops.CLASSES,
    *parts_ops.CLASSES,
    *live_preview.CLASSES,
    *drop_ops.CLASSES,
    *project_ops.CLASSES,
    *ui_lists.CLASSES,
    *panels.CLASSES,
)


def register():
    for cls in ALL_CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.aacm = PointerProperty(type=props.AACMSceneProps)
    workspace_ops.register_handlers()


def unregister():
    workspace_ops.unregister_handlers()
    live_preview.clear_previews()
    if hasattr(bpy.types.Scene, "aacm"):
        del bpy.types.Scene.aacm
    for cls in reversed(ALL_CLASSES):
        bpy.utils.unregister_class(cls)
