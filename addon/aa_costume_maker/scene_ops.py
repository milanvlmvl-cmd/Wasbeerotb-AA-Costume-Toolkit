"""P5.2 Scene scaffolding and locks: nude reference, locked armature, no root weighting, locked skin slot."""

from __future__ import annotations

from pathlib import Path

import bpy
from bpy.props import BoolProperty, StringProperty

from . import cli_bridge, sync

RACE_FOLDERS = {
    "nu": "nuian",
    "el": "elf",
    "ha": "hariharan",
    "fe": "ferre",
    "dw": "dwarf",
    "wa": "warborn",
}

GENDER_FOLDERS = {"f": "female", "m": "male"}
ROOT_BONE_DEFAULT = "Bip01"


def variant_folder(prefix: str) -> str:
    race, gender = prefix.split("_", 1)
    return f"game/objects/characters/{RACE_FOLDERS[race]}/{GENDER_FOLDERS[gender]}"


def pick_target_for_variant(scene, variant: str) -> str:
    race = variant.split("_", 1)[0]
    if race in ("dw", "wa"):
        return "aac35"
    return "1.2" if scene.aacm.target_12 else "aac35"


def _get_or_create_collection(name: str) -> bpy.types.Collection:
    col = bpy.data.collections.get(name) or bpy.data.collections.new(name)
    if col.name not in bpy.context.scene.collection.children:
        bpy.context.scene.collection.children.link(col)
    return col


def _clear_collection(col: bpy.types.Collection) -> None:
    for obj in list(col.objects):
        bpy.data.objects.remove(obj, do_unlink=True)


def lock_armature(arm_obj: bpy.types.Object, root_bone: str = ROOT_BONE_DEFAULT) -> None:
    """Lock armature transforms/selection and disable deform on root bone (no root weighting)."""
    arm_obj.lock_location = (True, True, True)
    arm_obj.lock_rotation = (True, True, True)
    arm_obj.lock_scale = (True, True, True)
    arm_obj.hide_select = True
    arm_obj["aacm_locked_armature"] = True
    arm_obj["aacm_root_bone"] = root_bone
    if arm_obj.type == "ARMATURE":
        for bone in arm_obj.data.bones:
            if bone.name == root_bone:
                bone.use_deform = False


def lock_nude_reference(nude_obj: bpy.types.Object) -> None:
    """Lock the nude reference mesh so it cannot be accidentally moved or edited."""
    nude_obj.lock_location = (True, True, True)
    nude_obj.lock_rotation = (True, True, True)
    nude_obj.lock_scale = (True, True, True)
    nude_obj.hide_select = True
    nude_obj["aacm_nude_ref"] = True


def nude_reference_objects() -> list[bpy.types.Object]:
    return [o for o in bpy.data.objects if o.type == "MESH" and o.get("aacm_nude_ref")]


def set_nude_reference_visible(visible: bool) -> int:
    """Show/hide the nude reference in the viewport and in renders. Returns how many objects changed.

    A costume .chr already carries its own skin, and in game it replaces the nude body. Drawing the nude
    reference under a loaded costume makes the body poke through it wherever the two surfaces touch or
    the costume sits slightly inside the skin, so it is hidden while a costume is loaded. Hiding only
    affects display (hide_set, not hide_viewport), so weight transfer and heel measurement still work.
    """
    count = 0
    for obj in nude_reference_objects():
        try:
            obj.hide_set(not visible)
        except RuntimeError:  # object not in the current view layer
            pass
        obj.hide_render = not visible
        count += 1
    return count


def nude_reference_visible() -> bool:
    objs = nude_reference_objects()
    return any(o.visible_get() for o in objs) if objs else False


def strip_root_weights(mesh_obj: bpy.types.Object, root_bone: str = ROOT_BONE_DEFAULT) -> int:
    """Remove any vertex weights on the root bone and lock/remove its vertex group. Returns affected vert count."""
    if mesh_obj.type != "MESH":
        return 0
    vg = mesh_obj.vertex_groups.get(root_bone)
    if vg is None:
        return 0
    affected = 0
    vg_idx = vg.index
    for v in mesh_obj.data.vertices:
        for g in v.groups:
            if g.group == vg_idx and g.weight > 1e-6:
                affected += 1
                break
    mesh_obj.vertex_groups.remove(vg)
    return affected


def ensure_locked_skin_material(mesh_obj: bpy.types.Object, gender_props=None) -> bpy.types.Material:
    """Ensure the costume mesh has a locked Humanskin material slot (and matching gender slot entry)."""
    skin_mat = None
    for mat in mesh_obj.data.materials:
        if mat and (mat.get("aacm_locked_skin") or mat.name.lower().startswith("skin")):
            skin_mat = mat
            break
    if skin_mat is None:
        skin_mat = bpy.data.materials.get("AA_Skin_Locked") or bpy.data.materials.new("AA_Skin_Locked")
        skin_mat.use_nodes = True
        mesh_obj.data.materials.append(skin_mat)
    skin_mat["aacm_locked_skin"] = True
    skin_mat["aacm_shader"] = "Humanskin"

    if gender_props is not None:
        has_skin_row = any(s.is_skin for s in gender_props.slots)
        if not has_skin_row:
            with sync.suppress_sync():
                if len(gender_props.slots) == 0:
                    cos_row = gender_props.slots.add()
                    cos_row.name = "cos"
                    cos_row.shader = "Illum"
                    cos_row.is_skin = False
                    cos_row.split_gloss = True
                    cos_row.use_glossz = True
                row = gender_props.slots.add()
                row.name = "skin"
                row.shader = "Humanskin"
                row.is_skin = True
                row.split_gloss = False
                row.use_glossz = False
                row.preset = "skin"
    return skin_mat


def find_scene_costume_mesh(variant: str | None = None) -> bpy.types.Object | None:
    col = bpy.data.collections.get("AA Costume")
    if col:
        for obj in col.objects:
            if obj.type == "MESH" and (variant is None or obj.get("aacm_variant") == variant):
                return obj
        for obj in col.objects:
            if obj.type == "MESH":
                return obj
    active = getattr(bpy.context, "active_object", None)
    if (
        active
        and active.type == "MESH"
        and not active.get("aacm_nude_ref")
        and (active.get("aacm_costume_mesh") or any(m.type == "ARMATURE" for m in active.modifiers))
    ):
        return active
    return None


def find_scene_armature() -> bpy.types.Object | None:
    col = bpy.data.collections.get("AA Reference")
    if col:
        for obj in col.objects:
            if obj.type == "ARMATURE":
                return obj
    for obj in bpy.data.objects:
        if obj.type == "ARMATURE" and obj.get("aacm_locked_armature"):
            return obj
    return None


def scaffold_variant_scene(
    scene,
    variant: str,
    *,
    refs_dir: Path | None = None,
    import_donor: bool = False,
    donor: str = "sk_library001",
    clear_existing: bool = True,
) -> dict:
    """Import nude reference + locked base armature + optional donor costume mesh for `variant`."""
    cli_bridge.ensure_aacm_importable()
    from aacm.blender.importer import build_armature, import_chr
    from aacm.chr import CostumeChr

    target = pick_target_for_variant(scene, variant)
    refs = refs_dir or cli_bridge.find_refs_dir()
    vfolder = variant_folder(variant)
    nude_dir = refs / target / vfolder / "nude"
    base_chr_path = nude_dir / f"{variant}_base.chr"
    nude_chr_path = nude_dir / f"{variant}_nude.chr"

    if not base_chr_path.is_file():
        raise FileNotFoundError(f"Base skeleton not found: {base_chr_path}")
    if not nude_chr_path.is_file():
        raise FileNotFoundError(f"Nude reference mesh not found: {nude_chr_path}")

    ref_col = _get_or_create_collection("AA Reference")
    cos_col = _get_or_create_collection("AA Costume")
    if clear_existing:
        _clear_collection(ref_col)
        _clear_collection(cos_col)

    # 1. Build full base skeleton armature and lock it
    base_chr = CostumeChr.read_file(base_chr_path)
    assert base_chr.bones is not None
    root_bone = base_chr.bones.names[0] if base_chr.bones.names else ROOT_BONE_DEFAULT
    arm_obj = build_armature(f"{variant}_skeleton", base_chr.bones, ref_col)
    arm_obj["aacm_variant"] = variant
    arm_obj["aacm_target"] = target
    lock_armature(arm_obj, root_bone)

    # 2. Import nude reference mesh parented to locked armature, and lock it
    nude_obj, _ = import_chr(
        nude_chr_path,
        name=f"{variant}_nude_ref",
        with_armature=False,
        refs_root=refs / target,
        collection="AA Reference",
    )
    nude_obj.parent = arm_obj
    mod = nude_obj.modifiers.new("Armature", "ARMATURE")
    mod.object = arm_obj
    nude_obj["aacm_variant"] = variant
    lock_nude_reference(nude_obj)

    # 3. Optionally import donor costume mesh into AA Costume collection
    costume_obj = None
    if import_donor:
        donor_target = target
        donor_chr_path = refs / donor_target / vfolder / "costume" / f"{variant}_{donor}" / f"{variant}_{donor}.chr"
        if not donor_chr_path.is_file() and donor_target != "aac35":
            alt = refs / "aac35" / vfolder / "costume" / f"{variant}_{donor}" / f"{variant}_{donor}.chr"
            if alt.is_file():
                donor_target = "aac35"
                donor_chr_path = alt
        if not donor_chr_path.is_file():
            raise FileNotFoundError(f"Donor costume not found: {donor_chr_path}")
        costume_obj, _ = import_chr(
            donor_chr_path,
            name=f"{variant}_costume",
            with_armature=False,
            refs_root=refs / donor_target,
            collection="AA Costume",
        )
        costume_obj.parent = arm_obj
        cmod = costume_obj.modifiers.new("Armature", "ARMATURE")
        cmod.object = arm_obj
        costume_obj["aacm_variant"] = variant
        costume_obj["aacm_costume_mesh"] = True
        strip_root_weights(costume_obj, root_bone)
        gender = variant.split("_", 1)[1]
        gp = scene.aacm.gender_f if gender == "f" else scene.aacm.gender_m
        ensure_locked_skin_material(costume_obj, gp)
        set_nude_reference_visible(False)

    with sync.suppress_sync():
        scene.aacm.active_variant = variant
        scene.aacm.active_gender = variant.split("_", 1)[1]
        scene.aacm.last_status = f"Scaffolded {variant} ({target})"

    return {
        "variant": variant,
        "target": target,
        "armature": arm_obj.name,
        "nude_ref": nude_obj.name,
        "costume_mesh": costume_obj.name if costume_obj else None,
        "root_bone": root_bone,
        "bone_count": len(base_chr.bones.names),
    }


class AACM_OT_scaffold_scene(bpy.types.Operator):
    bl_idname = "aacm.scaffold_scene"
    bl_label = "Scaffold Scene"
    bl_description = "Import locked nude reference and base skeleton for the active variant"

    variant: StringProperty(name="Variant", default="")
    import_donor: BoolProperty(name="Import Donor Mesh", default=False)

    def execute(self, context):
        p = context.scene.aacm
        v = self.variant or p.active_variant or "nu_f"
        donor = "sk_library001"
        for row in p.variants:
            if row.prefix == v and row.donor:
                donor = row.donor
                break
        addon = context.preferences.addons.get(__package__)
        refs_cfg = addon.preferences.refs_dir if addon else ""
        refs = cli_bridge.find_refs_dir(refs_cfg)
        try:
            info = scaffold_variant_scene(
                context.scene,
                v,
                refs_dir=refs,
                import_donor=self.import_donor,
                donor=donor,
            )
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, f"Scaffolded {info['variant']} ({info['bone_count']} bones, locked)")
        return {"FINISHED"}


class AACM_OT_enforce_locks(bpy.types.Operator):
    bl_idname = "aacm.enforce_locks"
    bl_label = "Enforce Scene Locks"
    bl_description = "Lock armature/nude reference, strip root bone weights, and lock skin slot"

    def execute(self, context):
        arm = find_scene_armature()
        root_bone = ROOT_BONE_DEFAULT
        if arm is not None:
            root_bone = arm.get("aacm_root_bone", ROOT_BONE_DEFAULT)
            lock_armature(arm, root_bone)

        nude_count = 0
        for obj in bpy.data.objects:
            if obj.get("aacm_nude_ref"):
                lock_nude_reference(obj)
                nude_count += 1

        stripped = 0
        mesh_obj = find_scene_costume_mesh()
        if mesh_obj is not None:
            stripped = strip_root_weights(mesh_obj, root_bone)
            gp = context.scene.aacm.gender_f if context.scene.aacm.active_gender == "f" else context.scene.aacm.gender_m
            ensure_locked_skin_material(mesh_obj, gp)

        context.scene.aacm.last_status = f"Locks enforced (root weights stripped: {stripped})"
        self.report({"INFO"}, f"Locks enforced: armature locked, {nude_count} nude ref locked, {stripped} root weights removed")
        return {"FINISHED"}


class AACM_OT_toggle_nude_reference(bpy.types.Operator):
    bl_idname = "aacm.toggle_nude_reference"
    bl_label = "Toggle Nude Reference"
    bl_description = (
        "Show or hide the nude reference body. It is hidden while a costume is loaded, because the "
        "costume carries its own skin and the nude body would otherwise poke through it"
    )

    def execute(self, context):
        if not nude_reference_objects():
            self.report({"WARNING"}, "No nude reference in the scene (Load Nude + Rig first)")
            return {"CANCELLED"}
        show = not nude_reference_visible()
        set_nude_reference_visible(show)
        self.report({"INFO"}, "Nude reference shown" if show else "Nude reference hidden")
        return {"FINISHED"}


CLASSES = (
    AACM_OT_scaffold_scene,
    AACM_OT_enforce_locks,
    AACM_OT_toggle_nude_reference,
)
