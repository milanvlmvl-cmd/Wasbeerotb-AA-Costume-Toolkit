"""Shared UIList classes for the AA Costume Maker add-on."""

from __future__ import annotations

import bpy


class AACM_UL_colour_variants(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.label(text=item.suffix or "v100", icon="COLOR")
        row.label(text=item.name or "(unnamed)")


CLASSES = (AACM_UL_colour_variants,)
