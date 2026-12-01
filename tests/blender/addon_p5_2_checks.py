"""Headless Blender checks for P5.2: scene scaffolding, locked nude ref & armature, no root weighting, locked skin slot."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import bpy

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "addon"))

import aa_costume_maker  # noqa: E402


def main() -> None:
    aa_costume_maker.register()
    try:
        res = bpy.ops.aacm.scaffold_scene(variant="nu_f", import_donor=True)
        arm = bpy.data.objects.get("nu_f_skeleton")
        nude = bpy.data.objects.get("nu_f_nude_ref")
        cos = bpy.data.objects.get("nu_f_costume")

        arm_locked = bool(
            arm and all(arm.lock_location) and all(arm.lock_rotation) and all(arm.lock_scale)
            and arm.hide_select and arm.get("aacm_locked_armature")
        )
        root_deform_off = bool(arm and not arm.data.bones["Bip01"].use_deform)
        nude_locked = bool(
            nude and all(nude.lock_location) and nude.hide_select and nude.get("aacm_nude_ref")
        )

        # Deliberately add root weight + unlock armature, then enforce locks
        vg = cos.vertex_groups.new(name="Bip01")
        vg.add([0, 1, 2], 0.5, "REPLACE")
        arm.hide_select = False

        enf = bpy.ops.aacm.enforce_locks()
        root_vg_after = cos.vertex_groups.get("Bip01")
        arm_relocked = bool(arm.hide_select)

        skin_mats = [m for m in cos.data.materials if m and m.get("aacm_locked_skin")]
        skin_slots = [s for s in bpy.context.scene.aacm.gender_f.slots if s.is_skin]

        result = {
            "scaffold_res": list(res),
            "arm_locked": arm_locked,
            "root_deform_off": root_deform_off,
            "nude_locked": nude_locked,
            "bone_count": len(arm.data.bones) if arm else 0,
            "enforce_res": list(enf),
            "root_vg_removed": root_vg_after is None,
            "arm_relocked": arm_relocked,
            "locked_skin_mat_count": len(skin_mats),
            "locked_skin_slot_count": len(skin_slots),
        }
    finally:
        aa_costume_maker.unregister()

    print("AACM_RESULT " + json.dumps(result))


if __name__ == "__main__":
    main()
