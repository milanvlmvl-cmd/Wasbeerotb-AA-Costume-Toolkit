"""P5.12 Pose Test Library: non-destructive viewport poses on the locked reference armature."""

from __future__ import annotations

import math

import bpy
from bpy.props import EnumProperty

from . import common, scene_ops

POSE_PRESETS = ("BIND", "RUN", "SIT", "ARMS_UP", "ROPE_SWING")

_POSE_ITEMS = [
    ("BIND", "Bind Pose", "Reset all pose bones to rest / bind pose"),
    ("RUN", "Run", "Mid-stride running pose with opposite arm swing and trailing cloth"),
    ("SIT", "Sit", "Seated pose (~80 deg hip flexion, ~-80 deg knee flexion)"),
    ("ARMS_UP", "Arms Up", "Raise both upper arms ~70 deg to inspect shoulder / underarm weights"),
    ("ROPE_SWING", "Rope Swing", "Deflect all rope* physics bones ~25 deg to inspect skirt / cloth weights"),
]


def get_pose_state(arm: bpy.types.Object) -> list[tuple[str, str, tuple, tuple, tuple, tuple]]:
    """Capture (bone_name, rotation_mode, location, rotation_quaternion, rotation_euler, scale) for all pose bones."""
    if arm is None or arm.type != "ARMATURE" or arm.pose is None:
        return []
    return [
        (
            pb.name,
            str(pb.rotation_mode),
            tuple(float(x) for x in pb.location),
            tuple(float(x) for x in pb.rotation_quaternion),
            tuple(float(x) for x in pb.rotation_euler),
            tuple(float(x) for x in pb.scale),
        )
        for pb in arm.pose.bones
    ]


def restore_pose_state(arm: bpy.types.Object, state: list[tuple]) -> None:
    """Restore pose bone transforms captured by `get_pose_state`."""
    if arm is None or arm.type != "ARMATURE" or arm.pose is None or not state:
        return
    for name, rot_mode, loc, quat, euler, scale in state:
        pb = arm.pose.bones.get(name)
        if pb is None:
            continue
        pb.rotation_mode = rot_mode
        pb.location = loc
        pb.rotation_quaternion = quat
        pb.rotation_euler = euler
        pb.scale = scale


def reset_pose(arm: bpy.types.Object) -> None:
    """Reset every pose bone's transform to identity without changing selection or mode."""
    if arm is None or arm.type != "ARMATURE" or arm.pose is None:
        return
    for pb in arm.pose.bones:
        pb.location = (0.0, 0.0, 0.0)
        pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pb.rotation_euler = (0.0, 0.0, 0.0)
        pb.scale = (1.0, 1.0, 1.0)


def _set_euler_deg(arm: bpy.types.Object, bone_name: str, rx: float, ry: float, rz: float) -> bool:
    pb = arm.pose.bones.get(bone_name)
    if pb is None:
        return False
    pb.rotation_mode = "XYZ"
    pb.rotation_euler = (math.radians(rx), math.radians(ry), math.radians(rz))
    return True


def _set_rope_bones_deg(arm: bpy.types.Object, rx: float, ry: float = 0.0, rz: float = 0.0) -> int:
    count = 0
    rad = (math.radians(rx), math.radians(ry), math.radians(rz))
    for pb in arm.pose.bones:
        if pb.name.lower().startswith("rope"):
            pb.rotation_mode = "XYZ"
            pb.rotation_euler = rad
            count += 1
    return count


def apply_pose_preset(arm: bpy.types.Object, preset: str) -> int:
    """Apply one of POSE_PRESETS to `arm` in-place (works while hide_select=True). Returns posed bone count."""
    if preset not in POSE_PRESETS:
        raise ValueError(f"Unknown pose preset {preset!r}; expected one of {POSE_PRESETS}")

    reset_pose(arm)
    posed = 0

    if preset == "BIND":
        return 0

    if preset == "RUN":
        bone_angles = {
            "Bip01 Spine1": (-10.0, 0.0, 0.0),
            "Bip01 L Thigh": (40.0, 0.0, 0.0),
            "Bip01 R Thigh": (-30.0, 0.0, 0.0),
            "Bip01 L Calf": (-35.0, 0.0, 0.0),
            "Bip01 R Calf": (-45.0, 0.0, 0.0),
            "Bip01 L UpperArm": (-35.0, 0.0, 0.0),
            "Bip01 R UpperArm": (35.0, 0.0, 0.0),
            "Bip01 L Forearm": (-25.0, 0.0, 0.0),
            "Bip01 R Forearm": (-35.0, 0.0, 0.0),
        }
        for name, (rx, ry, rz) in bone_angles.items():
            if _set_euler_deg(arm, name, rx, ry, rz):
                posed += 1
        posed += _set_rope_bones_deg(arm, -15.0)
        return posed

    if preset == "SIT":
        bone_angles = {
            "Bip01 L Thigh": (80.0, 0.0, 0.0),
            "Bip01 R Thigh": (80.0, 0.0, 0.0),
            "Bip01 L Calf": (-80.0, 0.0, 0.0),
            "Bip01 R Calf": (-80.0, 0.0, 0.0),
        }
        for name, (rx, ry, rz) in bone_angles.items():
            if _set_euler_deg(arm, name, rx, ry, rz):
                posed += 1
        return posed

    if preset == "ARMS_UP":
        bone_angles = {
            "Bip01 L UpperArm": (0.0, 0.0, -70.0),
            "Bip01 R UpperArm": (0.0, 0.0, 70.0),
        }
        for name, (rx, ry, rz) in bone_angles.items():
            if _set_euler_deg(arm, name, rx, ry, rz):
                posed += 1
        return posed

    if preset == "ROPE_SWING":
        posed += _set_rope_bones_deg(arm, 25.0)
        return posed

    return posed


class AACM_OT_apply_pose(bpy.types.Operator):
    bl_idname = "aacm.apply_pose"
    bl_label = "Apply Pose"
    bl_description = "Apply a non-destructive viewport test pose to the locked reference armature"

    pose: EnumProperty(
        name="Pose",
        description="Pose preset to apply to the reference armature",
        items=_POSE_ITEMS,
        default="BIND",
    )

    def execute(self, context):
        arm = scene_ops.find_scene_armature()
        if arm is None:
            self.report({"ERROR"}, "No reference armature found in scene (scaffold a variant first)")
            return {"CANCELLED"}

        posed = apply_pose_preset(arm, self.pose)
        context.view_layer.update()
        common.redraw_viewports(context)
        if hasattr(context.scene, "aacm"):
            context.scene.aacm.active_pose = self.pose
            context.scene.aacm.last_status = f"Pose: {self.pose}"
        self.report({"INFO"}, f"Applied pose {self.pose} ({posed} bones posed)")
        return {"FINISHED"}


CLASSES = (AACM_OT_apply_pose,)
