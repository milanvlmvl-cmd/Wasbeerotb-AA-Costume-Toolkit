"""Headless Blender checks for P5.12: Pose Test Library on locked armature + bind-pose export safety."""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "addon"))
sys.path.insert(0, str(REPO_ROOT / "src"))

import aa_costume_maker  # noqa: E402
from aa_costume_maker import pose_ops  # noqa: E402
from aacm.blender.exporter import export_object  # noqa: E402


def _eval_world_positions(obj: bpy.types.Object) -> np.ndarray:
    """Return evaluated vertex positions (with Armature modifier active)."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    depsgraph.update()
    eval_obj = obj.evaluated_get(depsgraph)
    me = bpy.data.meshes.new_from_object(eval_obj, preserve_all_data_layers=False, depsgraph=depsgraph)
    try:
        co = np.zeros(len(me.vertices) * 3, dtype=np.float64)
        me.vertices.foreach_get("co", co)
        return co.reshape(-1, 3)
    finally:
        bpy.data.meshes.remove(me)


def _max_pose_bone_rotation(arm: bpy.types.Object) -> float:
    """Return maximum absolute rotation component across all pose bones (radians)."""
    max_rot = 0.0
    for pb in arm.pose.bones:
        if pb.rotation_mode == "QUATERNION":
            q = pb.rotation_quaternion
            # Identity quaternion is (1, 0, 0, 0)
            diff = max(abs(q[0] - 1.0), abs(q[1]), abs(q[2]), abs(q[3]))
        else:
            e = pb.rotation_euler
            diff = max(abs(e[0]), abs(e[1]), abs(e[2]))
        if diff > max_rot:
            max_rot = float(diff)
    return max_rot


def main() -> None:
    aa_costume_maker.register()
    registered_extra = []
    for cls in pose_ops.CLASSES:
        if not hasattr(bpy.types, cls.__name__):
            bpy.utils.register_class(cls)
            registered_extra.append(cls)

    try:
        scaffold_res = bpy.ops.aacm.scaffold_scene(variant="nu_f", import_donor=True)
        arm = bpy.data.objects.get("nu_f_skeleton")
        cos = bpy.data.objects.get("nu_f_costume")
        assert arm is not None and cos is not None, "Scaffold did not create armature and costume mesh"

        bone_names = [b.name for b in arm.data.bones]
        arm_locked_before = bool(arm.hide_select)

        # Record bind-pose evaluated positions & exported positions
        bind_eval_pos = _eval_world_positions(cos)
        bind_export_mesh, _ = export_object(cos, bone_names)
        bind_export_pos = bind_export_mesh.positions.copy()

        preset_results: dict[str, dict] = {}
        run_eval_max_delta = 0.0
        run_export_max_diff = 0.0

        for preset in ("RUN", "SIT", "ARMS_UP", "ROPE_SWING"):
            res = bpy.ops.aacm.apply_pose(pose=preset)
            status = bpy.context.scene.aacm.last_status
            eval_pos = _eval_world_positions(cos)
            eval_max_delta = float(np.max(np.linalg.norm(eval_pos - bind_eval_pos, axis=1)))
            max_rot = _max_pose_bone_rotation(arm)

            info = {
                "op_res": list(res),
                "status": status,
                "eval_max_delta": eval_max_delta,
                "max_bone_rot_deg": math.degrees(max_rot),
                "arm_still_locked": bool(arm.hide_select),
            }

            if preset == "RUN":
                run_eval_max_delta = eval_max_delta
                run_export_mesh, _ = export_object(cos, bone_names)
                run_export_max_diff = float(np.max(np.abs(run_export_mesh.positions - bind_export_pos)))
                info["export_max_diff"] = run_export_max_diff

            if preset == "ROPE_SWING":
                rope_bones = [pb for pb in arm.pose.bones if pb.name.lower().startswith("rope")]
                rope_angled = sum(
                    1 for pb in rope_bones if abs(math.degrees(pb.rotation_euler[0]) - 25.0) < 1e-3
                )
                info["rope_bone_count"] = len(rope_bones)
                info["rope_bones_at_25deg"] = rope_angled

            preset_results[preset] = info

        # Restore BIND pose and verify all pose bones return to zero rotation
        bind_res = bpy.ops.aacm.apply_pose(pose="BIND")
        bind_status = bpy.context.scene.aacm.last_status
        bind_max_rot = _max_pose_bone_rotation(arm)
        bind_eval_after = _eval_world_positions(cos)
        bind_eval_restore_diff = float(np.max(np.linalg.norm(bind_eval_after - bind_eval_pos, axis=1)))

        result = {
            "scaffold_res": list(scaffold_res),
            "presets_tuple": list(pose_ops.POSE_PRESETS),
            "arm_locked_before": arm_locked_before,
            "arm_locked_after": bool(arm.hide_select),
            "presets": preset_results,
            "run_eval_max_delta": run_eval_max_delta,
            "run_export_max_diff": run_export_max_diff,
            "bind_res": list(bind_res),
            "bind_status": bind_status,
            "bind_max_rot": bind_max_rot,
            "bind_eval_restore_diff": bind_eval_restore_diff,
        }
    finally:
        for cls in reversed(registered_extra):
            bpy.utils.unregister_class(cls)
        aa_costume_maker.unregister()

    print("AACM_RESULT " + json.dumps(result))


if __name__ == "__main__":
    main()
