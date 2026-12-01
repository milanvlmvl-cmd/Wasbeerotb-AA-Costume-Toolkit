"""Headless Blender checks for P5.6: live pre-flight drawer, Select/Fix buttons, heel floor-plane, rope bone picker."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import bpy

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "addon"))

import aa_costume_maker  # noqa: E402


def main() -> None:
    aa_costume_maker.register()
    try:
        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "pf_demo"
            bpy.ops.aacm.new_costume(directory=str(proj_dir), code="sk_pf_demo001", name="PF Demo")
            p = bpy.context.scene.aacm
            bpy.ops.aacm.load_variant(variant="nu_f")
            cos = bpy.data.objects.get("nu_f_costume")

            # Inject faults: root bone weight on verts 0,1,2 + item_id below 9,000,000
            vg = cos.vertex_groups.new(name="Bip01")
            vg.add([0, 1, 2], 0.5, "REPLACE")
            p.item_id = 12345

            bpy.ops.aacm.run_preflight()
            checks_before = {i.check for i in p.issues}

            # Select offending root-weighted vertices
            sel_res = bpy.ops.aacm.select_issue(check="scene_root_weighted")
            in_edit = bpy.context.mode == "EDIT_MESH"
            bpy.ops.object.mode_set(mode="OBJECT")
            selected_verts = [v.index for v in cos.data.vertices if v.select]

            # Fix both issues
            fix_root = bpy.ops.aacm.fix_issue(check="scene_root_weighted")
            fix_id = bpy.ops.aacm.fix_issue(check="id_below_minimum")
            checks_after = {i.check for i in p.issues}
            item_id_after = p.item_id

            # Heel floor-plane preview
            nu_f_row = next(v for v in p.variants if v.prefix == "nu_f")
            nu_f_row.heel_offset_height = 0.09
            bpy.ops.aacm.toggle_heel_plane()
            plane = bpy.data.objects.get("AACM_HeelFloorPlane")
            plane_z_1 = round(plane.location.z, 4) if plane else None
            nu_f_row.heel_offset_height = 0.05
            plane_z_2 = round(plane.location.z, 4) if plane else None
            bpy.ops.aacm.toggle_heel_plane()
            plane_removed = bpy.data.objects.get("AACM_HeelFloorPlane") is None

            # Rope bone picker (via CLI `aacm skeleton-info`)
            rope_res = bpy.ops.aacm.refresh_rope_bones()
            rope_count = len(p.rope_bones)
            picked_rope = p.rope_bones[0].name if rope_count else ""
            add_rope = bpy.ops.aacm.add_rope_bone_group(bone_name=picked_rope)
            rope_vg_active = cos.vertex_groups.active.name if cos.vertex_groups.active else None

            result = {
                "checks_before": sorted(checks_before),
                "sel_res": list(sel_res),
                "in_edit": in_edit,
                "selected_verts": selected_verts,
                "fix_root": list(fix_root),
                "fix_id": list(fix_id),
                "checks_after": sorted(checks_after),
                "item_id_after": item_id_after,
                "plane_z_1": plane_z_1,
                "plane_z_2": plane_z_2,
                "plane_removed": plane_removed,
                "rope_res": list(rope_res),
                "rope_count": rope_count,
                "picked_rope": picked_rope,
                "add_rope": list(add_rope),
                "rope_vg_active": rope_vg_active,
            }
    finally:
        aa_costume_maker.unregister()

    print("AACM_RESULT " + json.dumps(result))


if __name__ == "__main__":
    main()
