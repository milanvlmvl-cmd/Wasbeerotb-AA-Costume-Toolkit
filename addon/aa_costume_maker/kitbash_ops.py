"""Export the current mesh selection as a kitbash YAML recipe.

``bpy`` stays in this module. The YAML writer lives in ``kitbash.cli`` and is
imported only when the operator runs, so registering the add-on does not import
the kitbash package at class-definition time.
"""

from __future__ import annotations

import sys
from pathlib import Path

import bpy
from bpy.props import EnumProperty, StringProperty
from bpy_extras.io_utils import ExportHelper


def _recipe_writer():
    root = Path(__file__).resolve().parents[2]
    for entry in (root, root / "src"):
        text = str(entry)
        if text not in sys.path:
            sys.path.insert(0, text)
    from kitbash.cli import recipe_yaml_from_records

    return recipe_yaml_from_records


class AACM_OT_export_kitbash_recipe(bpy.types.Operator, ExportHelper):
    """Write a YAML recipe describing the selected objects and their vertex groups."""

    bl_idname = "aacm.export_kitbash_recipe"
    bl_label = "Export Kitbash Recipe"
    filename_ext = ".yaml"
    filter_glob: StringProperty(default="*.yaml", options={"HIDDEN"})
    target_client: EnumProperty(
        name="Client",
        items=(("1.2", "ArcheAge 1.2", ""), ("aaclassic", "AAClassic 3.5", "")),
        default="1.2",
    )
    costume_code: StringProperty(name="Costume code", default="sk_kitbash001")

    def execute(self, context):
        objects = [obj for obj in context.selected_objects if obj.type == "MESH"]
        if not objects:
            self.report({"ERROR"}, "Select at least one mesh to export a kitbash recipe")
            return {"CANCELLED"}
        parts = []
        for obj in objects:
            bones = [group.name for group in obj.vertex_groups]
            selector: dict = {"kind": "by_bones", "bones": bones} if bones else {"kind": "all"}
            parts.append(
                {
                    "id": obj.name,
                    "source_type": "costume",
                    "asset": obj.name,
                    "selector": selector,
                }
            )
        text = _recipe_writer()(
            costume_code=self.costume_code,
            target_client=self.target_client,
            genders=("f", "m"),
            parts=tuple(parts),
            metadata={
                "heel_source": None,
                "detail_source": None,
                "item_id": 9_000_001,
                "armor_asset_id": 9_000_001,
                "icon_id_f": 9_000_001,
                "icon_id_m": 9_000_002,
                "item_asset_id_start": 9_000_003,
                "heel_offset_height": 0.0,
            },
            name=self.costume_code,
            description="Exported from the AA Costume kitbash panel.",
        )
        Path(self.filepath).write_text(text, encoding="utf-8")
        self.report({"INFO"}, f"Wrote {self.filepath}")
        return {"FINISHED"}


class AACM_PT_kitbash(bpy.types.Panel):
    """Small hook on the existing AA Costume sidebar."""

    bl_label = "Kitbash"
    bl_idname = "AACM_PT_kitbash"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "AA Costume"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        layout.label(text="Write a recipe from the selection")
        layout.operator("aacm.export_kitbash_recipe", icon="EXPORT")


CLASSES = (
    AACM_OT_export_kitbash_recipe,
    AACM_PT_kitbash,
)
