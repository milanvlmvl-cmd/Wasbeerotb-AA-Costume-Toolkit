"""P5.2 Scene scaffolding and locks: nude reference, locked armature, no root weighting, locked skin slot."""

from __future__ import annotations

import tempfile
from pathlib import Path

import bpy
from bpy.props import BoolProperty, IntProperty, StringProperty

from . import cli_bridge, common, sync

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
        if obj.name == "AACM_HeelFloorPlane":
            continue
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


def ensure_locked_skin_material(
    mesh_obj: bpy.types.Object,
    gender_props=None,
    *,
    force_add: bool = False,
) -> bpy.types.Material | None:
    """Tag existing skin/cut materials from `gender_props.slots` or name, only adding `AA_Skin_Locked` when `force_add=True`."""
    skin_mat = None
    slots = gender_props.slots if gender_props is not None else None

    for idx, mat in enumerate(mesh_obj.data.materials):
        if mat is None:
            continue
        slot = slots[idx] if (slots is not None and idx < len(slots)) else None
        if common.is_cut_slot(mat, slot):
            mat["aacm_cut_volume"] = True
            mat["aacm_shader"] = "Cut"
        elif common.is_skin_slot(mat, slot):
            mat["aacm_locked_skin"] = True
            mat["aacm_shader"] = "Humanskin"
            if skin_mat is None:
                skin_mat = mat
        elif slot is not None:
            mat["aacm_shader"] = slot.shader

    if skin_mat is None:
        if not force_add:
            return None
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


def find_variant_costume_meshes(variant: str | None = None) -> list[bpy.types.Object]:
    """Return all MESH objects in `AA Costume` matching `variant` (or untagged), or all if `variant is None`."""
    col = bpy.data.collections.get("AA Costume")
    if col is None:
        return []
    meshes = [obj for obj in col.objects if obj.type == "MESH"]
    if variant:
        return [o for o in meshes if o.get("aacm_variant") == variant or not o.get("aacm_variant")]
    return meshes


def find_scene_costume_mesh(variant: str | None = None) -> bpy.types.Object | None:
    """Find the primary costume mesh in `AA Costume` (never falling back to a different `aacm_variant`)."""
    matches = find_variant_costume_meshes(variant)
    if matches:
        matches.sort(
            key=lambda o: (
                bool(o.get("aacm_skin_edit")),
                bool(variant) and o.get("aacm_variant") != variant,
            )
        )
        return matches[0]
    active = getattr(bpy.context, "active_object", None)
    if (
        active
        and active.type == "MESH"
        and not active.get("aacm_nude_ref")
        and (active.get("aacm_costume_mesh") or any(m.type == "ARMATURE" for m in active.modifiers))
        and (not variant or active.get("aacm_variant") == variant or not active.get("aacm_variant"))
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
    refs = refs_dir or common.get_cli_env()[1]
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
        ensure_locked_skin_material(costume_obj, gp, force_add=False)
        set_nude_reference_visible(False)

    with sync.suppress_sync():
        scene.aacm.active_variant = variant
        scene.aacm.active_gender = variant.split("_", 1)[1]
        for idx, row in enumerate(scene.aacm.variants):
            if row.prefix == variant:
                scene.aacm.active_variant_index = idx
                break
        scene.aacm.last_status = f"Scaffolded {variant} ({target})"

    from . import live_preview, parts_ops
    parts_ops._clear_highlight()
    live_preview.sync_heel_plane(scene)
    common.redraw_viewports()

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
        _, refs = common.get_cli_env(context)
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
            gp = common.active_gender_props(context.scene)
            ensure_locked_skin_material(mesh_obj, gp, force_add=False)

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
        common.redraw_viewports(context)
        self.report({"INFO"}, "Nude reference shown" if show else "Nude reference hidden")
        return {"FINISHED"}


class AACM_OT_extract_exposed_skin(bpy.types.Operator):
    bl_idname = "aacm.extract_exposed_skin"
    bl_label = "Extract Exposed Skin Mesh"
    bl_description = (
        "Duplicate the locked nude reference into AA Costume as an editable <variant>_skin_edit mesh "
        "keeping original nude UVs, Humanskin slot, and armature parenting"
    )
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        p = context.scene.aacm
        nudes = nude_reference_objects()
        if not nudes:
            self.report({"ERROR"}, "No nude reference mesh found in scene (Load Nude + Rig first)")
            return {"CANCELLED"}
        v = p.active_variant or ""
        nude = next((o for o in nudes if o.get("aacm_variant") == v), nudes[0])
        v = str(nude.get("aacm_variant") or v or "nu_f")
        arm = find_scene_armature()
        cos_col = _get_or_create_collection("AA Costume")

        edit_name = f"{v}_skin_edit"
        existing = bpy.data.objects.get(edit_name)
        if existing is not None:
            me_old = existing.data
            bpy.data.objects.remove(existing, do_unlink=True)
            if me_old and me_old.users == 0:
                bpy.data.meshes.remove(me_old)

        skin_obj = nude.copy()
        skin_obj.data = nude.data.copy()
        skin_obj.name = edit_name
        skin_obj.data.name = edit_name
        cos_col.objects.link(skin_obj)

        skin_obj.lock_location = (False, False, False)
        skin_obj.lock_rotation = (False, False, False)
        skin_obj.lock_scale = (False, False, False)
        skin_obj.hide_select = False
        skin_obj.hide_viewport = False
        skin_obj.hide_render = False
        try:
            skin_obj.hide_set(False)
        except RuntimeError:
            pass
        if "aacm_nude_ref" in skin_obj:
            del skin_obj["aacm_nude_ref"]
        skin_obj["aacm_variant"] = v
        skin_obj["aacm_costume_mesh"] = True
        skin_obj["aacm_skin_edit"] = True

        # Keep original nude UVs and ensure Humanskin slot tagging
        if len(skin_obj.data.materials) == 0:
            ensure_locked_skin_material(skin_obj, force_add=True)
        else:
            for mat in skin_obj.data.materials:
                if mat is not None:
                    mat["aacm_locked_skin"] = True
                    mat["aacm_shader"] = "Humanskin"

        root_bone = arm.get("aacm_root_bone", ROOT_BONE_DEFAULT) if arm is not None else ROOT_BONE_DEFAULT
        strip_root_weights(skin_obj, root_bone)

        if arm is not None:
            skin_obj.parent = arm
            skin_obj.matrix_parent_inverse = nude.matrix_parent_inverse.copy()
            arm_mod = next((m for m in skin_obj.modifiers if m.type == "ARMATURE"), None)
            if arm_mod is None:
                arm_mod = skin_obj.modifiers.new("Armature", "ARMATURE")
            arm_mod.object = arm

        if context.mode != "OBJECT":
            try:
                bpy.ops.object.mode_set(mode="OBJECT")
            except Exception:
                pass
        for o in context.view_layer.objects:
            o.select_set(False)
        skin_obj.select_set(True)
        context.view_layer.objects.active = skin_obj

        p.last_status = f"Extracted editable skin: {skin_obj.name}"
        self.report({"INFO"}, f"Created editable skin mesh {skin_obj.name} in AA Costume")
        return {"FINISHED"}


class AACM_OT_apply_costume_transforms(bpy.types.Operator):
    bl_idname = "aacm.apply_costume_transforms"
    bl_label = "Apply Costume Transforms"
    bl_description = "Apply Location, Rotation, and Scale transforms cleanly on the active costume mesh"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        active = getattr(context, "active_object", None)
        obj = (
            active
            if (active is not None and active.type == "MESH" and not active.get("aacm_nude_ref"))
            else find_scene_costume_mesh()
        )
        if obj is None or obj.type != "MESH":
            self.report({"ERROR"}, "No costume mesh found in scene")
            return {"CANCELLED"}

        prev_active = context.view_layer.objects.active
        prev_selected = [o for o in context.view_layer.objects if o.select_get()]
        prev_mode = prev_active.mode if prev_active is not None else "OBJECT"

        try:
            if prev_active is not None and prev_mode != "OBJECT":
                bpy.ops.object.mode_set(mode="OBJECT")
            for o in context.view_layer.objects:
                o.select_set(False)
            obj.select_set(True)
            context.view_layer.objects.active = obj
            bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
        except Exception as exc:
            self.report({"ERROR"}, f"Failed to apply transforms: {exc}")
            return {"CANCELLED"}
        finally:
            try:
                for o in context.view_layer.objects:
                    o.select_set(False)
                for o in prev_selected:
                    if o.name in bpy.data.objects and o.name in context.view_layer.objects:
                        o.select_set(True)
                if prev_active is not None and prev_active.name in bpy.data.objects:
                    context.view_layer.objects.active = prev_active
            except Exception:
                pass

        context.scene.aacm.last_status = f"Applied transforms on {obj.name}"
        self.report({"INFO"}, f"Applied Location/Rotation/Scale on {obj.name}")
        return {"FINISHED"}


class AACM_OT_export_uv_layout(bpy.types.Operator):
    bl_idname = "aacm.export_uv_layout"
    bl_label = "Export UV Layout PNG"
    bl_description = "Export a 2048x1024 UV wireframe PNG to textures/uv_layout_<g>.png with the reserved skin-atlas keep-out guide"

    width: IntProperty(name="Width", default=2048, min=64, max=8192)
    height: IntProperty(name="Height", default=1024, min=64, max=8192)
    show_skin_reserved_zone: BoolProperty(name="Show Reserved Skin-Atlas Zone", default=True)

    def execute(self, context):
        scene = context.scene
        p = scene.aacm
        g = p.active_gender or "f"
        mesh_obj = find_scene_costume_mesh()
        if mesh_obj is None or not mesh_obj.data.uv_layers:
            self.report({"ERROR"}, "No UV-mapped costume mesh found in scene")
            return {"CANCELLED"}

        if p.costume_json:
            out_dir = Path(p.costume_json).resolve().parent / "textures"
        else:
            out_dir = Path(tempfile.gettempdir())
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"uv_layout_{g}.png"

        exported = False
        prev_active = context.view_layer.objects.active
        prev_selected = [o for o in context.view_layer.objects if o.select_get()]
        prev_mode = prev_active.mode if prev_active is not None else "OBJECT"

        try:
            if not getattr(bpy.app, "background", False):
                if prev_active is not None and prev_mode != "OBJECT":
                    bpy.ops.object.mode_set(mode="OBJECT")
                for o in context.view_layer.objects:
                    o.select_set(False)
                mesh_obj.select_set(True)
                context.view_layer.objects.active = mesh_obj
                bpy.ops.uv.export_layout(
                    filepath=str(out_path),
                    export_all=True,
                    mode="PNG",
                    size=(int(self.width), int(self.height)),
                    opacity=0.25,
                )
                exported = out_path.is_file()
        except Exception:
            exported = False
        finally:
            try:
                for o in context.view_layer.objects:
                    o.select_set(False)
                for o in prev_selected:
                    if o.name in bpy.data.objects and o.name in context.view_layer.objects:
                        o.select_set(True)
                if prev_active is not None and prev_active.name in bpy.data.objects:
                    context.view_layer.objects.active = prev_active
                    if prev_mode != "OBJECT":
                        bpy.ops.object.mode_set(mode=prev_mode)
            except Exception:
                pass

        if not exported:
            from PIL import Image, ImageDraw

            w, h = int(self.width), int(self.height)
            im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw = ImageDraw.Draw(im)
            uv_layer = mesh_obj.data.uv_layers.active or mesh_obj.data.uv_layers[0]
            for poly in mesh_obj.data.polygons:
                pts = [
                    (
                        float(uv_layer.data[li].uv[0]) * w,
                        (1.0 - float(uv_layer.data[li].uv[1])) * h,
                    )
                    for li in poly.loop_indices
                ]
                if len(pts) >= 2:
                    draw.polygon(pts, outline=(255, 255, 255, 220))
            im.save(out_path)

        if self.show_skin_reserved_zone and out_path.is_file():
            from PIL import Image, ImageDraw

            with Image.open(out_path) as base_im:
                base_rgba = base_im.convert("RGBA")
            w, h = base_rgba.size
            overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw = ImageDraw.Draw(overlay)
            top_x = int(round(w * 0.75))
            bot_x = int(round(w * 0.875))
            split_y = int(round(h * 0.50))
            fill_col = (220, 40, 40, 72)
            draw.rectangle([top_x, 0, w - 1, split_y - 1], fill=fill_col)
            draw.rectangle([bot_x, split_y, w - 1, h - 1], fill=fill_col)
            # Subtle diagonal hatch lines across the reserved L-zone
            step = max(16, w // 64)
            hatch_col = (255, 70, 70, 110)
            for off in range(-h, w, step):
                if off + split_y >= top_x:
                    x0 = max(top_x, off)
                    y0 = max(0, x0 - off)
                    y1 = min(split_y - 1, (w - 1) - off)
                    x1 = y1 + off
                    if x1 >= x0 and y1 >= y0:
                        draw.line([(x0, y0), (x1, y1)], fill=hatch_col, width=1)
                if off + h >= bot_x:
                    x0 = max(bot_x, off + split_y)
                    y0 = max(split_y, x0 - off)
                    y1 = min(h - 1, (w - 1) - off)
                    x1 = y1 + off
                    if x1 >= x0 and y1 >= y0:
                        draw.line([(x0, y0), (x1, y1)], fill=hatch_col, width=1)
            border_col = (255, 60, 60, 230)
            draw.line(
                [(top_x, 0), (top_x, split_y), (bot_x, split_y), (bot_x, h - 1)],
                fill=border_col,
                width=max(2, w // 512),
            )
            if w >= 256 and h >= 128:
                draw.text(
                    (top_x + max(8, w // 128), max(8, h // 64)),
                    "RESERVED: SKIN ATLAS\n(NO COSTUME UVs)",
                    fill=(255, 220, 220, 235),
                )
            Image.alpha_composite(base_rgba, overlay).save(out_path)

        p.last_status = f"Exported UV layout -> {out_path.name}"
        self.report({"INFO"}, f"Exported UV layout ({self.width}x{self.height}) -> {out_path}")
        return {"FINISHED"}


class AACM_OT_join_costume_meshes(bpy.types.Operator):
    bl_idname = "aacm.join_costume_meshes"
    bl_label = "Join Meshes in AA Costume"
    bl_description = "Join multiple meshes for the active variant in 'AA Costume' into a single clean rigged mesh"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        from mathutils import Matrix

        scene = context.scene
        p = scene.aacm
        v = p.active_variant or "nu_f"
        meshes = find_variant_costume_meshes(v)
        if len(meshes) <= 1:
            self.report({"INFO"}, "Only one mesh present; nothing to join")
            return {"FINISHED"}

        if context.mode != "OBJECT":
            try:
                bpy.ops.object.mode_set(mode="OBJECT")
            except Exception:
                pass

        primary = next((m for m in meshes if not m.get("aacm_skin_edit")), meshes[0])
        ident = Matrix.Identity(4)

        for m in meshes:
            m.hide_viewport = False
            try:
                m.hide_set(False)
            except RuntimeError:
                pass
            if m.data.users > 1:
                m.data = m.data.copy()

            for mod in [mod for mod in m.modifiers if mod.type == "ARMATURE"]:
                m.modifiers.remove(mod)

            mask_mod = m.modifiers.get("AACM_PartsMask")
            if mask_mod is not None:
                for o in context.view_layer.objects:
                    o.select_set(False)
                m.select_set(True)
                context.view_layer.objects.active = m
                bpy.ops.object.modifier_apply(modifier=mask_mod.name)

            uvs = m.data.uv_layers
            if len(uvs) == 0:
                uvs.new(name="UVMap")
            elif len(uvs) > 1:
                active_uv = uvs.active or uvs[0]
                for uv in list(uvs):
                    if uv != active_uv:
                        uvs.remove(uv)
            uvs[0].name = "UVMap"

            is_non_identity = any(
                abs(a - b) > 1e-6
                for row_a, row_b in zip(m.matrix_basis, ident)
                for a, b in zip(row_a, row_b)
            )
            if is_non_identity:
                for o in context.view_layer.objects:
                    o.select_set(False)
                m.select_set(True)
                context.view_layer.objects.active = m
                bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

        for o in context.view_layer.objects:
            o.select_set(False)
        for m in meshes:
            m.select_set(True)
        context.view_layer.objects.active = primary
        bpy.ops.object.join()

        primary.name = f"{v}_costume"
        primary["aacm_variant"] = v
        primary["aacm_costume_mesh"] = True
        if "aacm_skin_edit" in primary:
            del primary["aacm_skin_edit"]

        arm = find_scene_armature()
        root_bone = arm.get("aacm_root_bone", ROOT_BONE_DEFAULT) if arm is not None else ROOT_BONE_DEFAULT
        if arm is not None:
            if primary.parent != arm:
                primary.parent = arm
                primary.matrix_parent_inverse = arm.matrix_world.inverted()
            for mod in [mod for mod in primary.modifiers if mod.type == "ARMATURE"]:
                primary.modifiers.remove(mod)
            arm_mod = primary.modifiers.new("Armature", "ARMATURE")
            arm_mod.object = arm

        strip_root_weights(primary, root_bone)
        ensure_locked_skin_material(primary, common.active_gender_props(scene), force_add=False)

        try:
            bpy.ops.aacm.scan_mesh_parts()
        except Exception:
            pass

        row = common.active_variant_row(scene)
        if row is not None:
            row.mesh_dirty = True

        p.last_status = f"Joined {len(meshes)} meshes into {primary.name}"
        common.redraw_viewports(context)
        self.report({"INFO"}, p.last_status)
        return {"FINISHED"}


CLASSES = (
    AACM_OT_scaffold_scene,
    AACM_OT_enforce_locks,
    AACM_OT_toggle_nude_reference,
    AACM_OT_extract_exposed_skin,
    AACM_OT_apply_costume_transforms,
    AACM_OT_export_uv_layout,
    AACM_OT_join_costume_meshes,
)
