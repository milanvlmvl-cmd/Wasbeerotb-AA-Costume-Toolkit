"""Scene PropertyGroups for the AA Costume Maker add-on (two-way synced with costume.json)."""

from __future__ import annotations

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)

# All 12 ArcheAge variants (8 in 1.2, 12 in AAClassic 3.5)
ALL_VARIANTS: list[tuple[str, str, str, bool]] = [
    # (prefix, label, gender, in_12)
    ("nu_f", "Nuian Female", "f", True),
    ("nu_m", "Nuian Male", "m", True),
    ("el_f", "Elf Female", "f", True),
    ("el_m", "Elf Male", "m", True),
    ("ha_f", "Harani Female", "f", True),
    ("ha_m", "Harani Male", "m", True),
    ("fe_f", "Ferre Female", "f", True),
    ("fe_m", "Ferre Male", "m", True),
    ("dw_f", "Dwarf Female (AAC)", "f", False),
    ("dw_m", "Dwarf Male (AAC)", "m", False),
    ("wa_f", "Warborn Female (AAC)", "f", False),
    ("wa_m", "Warborn Male (AAC)", "m", False),
]

RESTRICTED_SHADERS = [
    ("Illum", "Illum", "Standard CryEngine surface shader (supports split or colour specular)"),
    ("Cloth", "Cloth", "Fabric shader (always colour-mode specular, D6)"),
    ("Metal", "Metal", "Metallic surface shader (supported in 1.2 & AAClassic)"),
    ("Glass", "Glass", "Translucent glass / crystal shader"),
    ("Cut", "Cut (Invisible Hair-Cut Volume)", "CryEngine NoDraw volume — invisible in-game; clips hair under hats/hoods"),
    ("Layeredmaterial", "Layeredmaterial (AAC)", "AAClassic layered shader (auto-converted to Illum on 1.2, D9)"),
    ("Humanskin", "Humanskin (Locked)", "Race skin slot (automatically replaced per race)"),
]

DETAIL_PRESETS = [
    ("0xE000", "Full Body — Show Hair (0xE000)", "Standard costume; character hair stays visible"),
    ("0xF000", "Hood / Full Hat — Hide Hair (0xF000)", "Hides hair under hoods/helmets so hair does not clip"),
    ("0xE800", "Hat / Partial Hide (0xE800)", "Hides upper hair crown for hats/caps"),
    ("CUSTOM", "Custom Hex Mask", "Custom item_assets.detail bitmask"),
]

PREVIEW_CHANNELS = [
    ("LIT", "ArcheAge Lit", "Full ArcheAge Blinn-Phong + normal + specular preview"),
    ("DIFFUSE", "Diffuse + Alpha", "Inspect base diffuse colour & alpha cut-out"),
    ("NORMAL", "Normal (Y+)", "Inspect tangent-space normal map"),
    ("SPEC_RGB", "Specular (RGB)", "Inspect combined _sp map (sRGB)"),
    ("SPEC_R", "Spec Intensity (R)", "Inspect _sp Red channel (specular intensity)"),
    ("SPEC_G", "Reflection (G)", "Inspect _sp Green channel (env reflection)"),
    ("SPEC_B", "Shininess (B)", "Inspect _sp Blue channel (per-pixel gloss)"),
    ("REGIONS", "Material Regions", "Inspect rasterised & painted material-ID regions"),
]

PREVIEW_LIGHTING = [
    ("OUTDOOR", "Outdoor Sun", "Bright ArcheAge daylight studio HDRI"),
    ("SHADE", "Shade", "Soft overcast / shaded lighting"),
    ("STUDIO", "Studio", "Neutral 3-point look-dev lighting"),
]

SPEC_PRESETS = [
    ("cloth", "Cloth", "Low specular (base 0.04, diffuse 0.3, shininess 0.2)"),
    ("leather", "Leather", "Medium specular (base 0.08, diffuse 0.5, reflection 0.1, shininess 0.4)"),
    ("metal", "Metal", "High specular (base 0.30, diffuse 0.6, reflection 0.6, shininess 0.9)"),
    ("skin", "Skin", "Flattened skin region (uses nude texture)"),
]

OVERRIDE_MODES = [
    ("normal", "Normal", "Alpha-blend override over generated map"),
    ("add", "Add", "Add override onto generated map"),
    ("multiply", "Multiply", "Multiply generated map by override"),
]

_FINISH_SHADER_DEFAULTS: dict[str, tuple[float, float]] = {
    "cloth": (16.0, 0.8),
    "leather": (36.0, 1.0),
    "metal": (96.0, 1.8),
}


def _on_prop_changed(self, context):
    from . import sync

    if context and getattr(context, "scene", None):
        sync.on_property_updated(context.scene)


def _mark_active_mtl_dirty(scene) -> None:
    if not scene or not hasattr(scene, "aacm"):
        return
    from . import common

    common.active_gender_props(scene).mtl_dirty = True


def _quick_refresh_shader(scene) -> None:
    from . import common, preview_shader, scene_ops

    mesh_obj = scene_ops.find_scene_costume_mesh()
    if mesh_obj is not None:
        gp = common.active_gender_props(scene)
        try:
            preview_shader.quick_update_material_params(mesh_obj, gp)
        except Exception:
            pass
        common.redraw_viewports()


def _on_shader_param_changed(self, context):
    """Fast viewport update for shader-only parameters (shininess, specular_level, alpha_test, double_sided)."""
    from . import sync

    if not sync.is_syncing() and context and getattr(context, "scene", None):
        _mark_active_mtl_dirty(context.scene)
    _on_prop_changed(self, context)
    if sync.is_syncing() or not context or not getattr(context, "scene", None):
        return
    _quick_refresh_shader(context.scene)


def _on_look_prop_changed(self, context):
    """Persist look-dev property change and schedule debounced 3D preview map regeneration."""
    from . import live_preview, sync

    if not sync.is_syncing() and context and getattr(context, "scene", None):
        if hasattr(self, "split_gloss"):
            _mark_active_mtl_dirty(context.scene)
    _on_prop_changed(self, context)
    if context and getattr(context, "scene", None) and not sync.is_syncing():
        live_preview.schedule_live_preview(context.scene, delay=0.25)


def _on_active_gender_changed(self, context):
    """Switch active variant and reload viewport model/rig/materials when Female/Male is toggled."""
    from . import common, live_preview, scene_ops, sync, variant_ops

    if sync.is_syncing() or not context or not getattr(context, "scene", None):
        return
    scene = context.scene
    sync.ensure_variant_rows(self)

    new_g = self.active_gender or "f"
    cur_race = self.active_variant.split("_", 1)[0] if "_" in (self.active_variant or "") else "nu"
    preferred = f"{cur_race}_{new_g}"

    def _row_usable(r) -> bool:
        if r is None:
            return False
        if r.enabled:
            return True
        mp = common.resolve_project_path(scene, r.mesh) if r.mesh else None
        return bool(mp and mp.is_file())

    pref_row = next((r for r in self.variants if r.prefix == preferred), None)
    if _row_usable(pref_row):
        target_v = preferred
    else:
        nu_row = next((r for r in self.variants if r.prefix == f"nu_{new_g}"), None)
        if _row_usable(nu_row):
            target_v = nu_row.prefix
        else:
            any_row = next((r for r in self.variants if r.gender == new_g and _row_usable(r)), None)
            if any_row is not None:
                target_v = any_row.prefix
            elif pref_row is not None:
                target_v = preferred
            else:
                target_v = f"nu_{new_g}"

    variant_ops.preserve_current_variant_before_switch(scene)

    with sync.suppress_sync():
        self.active_variant = target_v
        for idx, r in enumerate(self.variants):
            if r.prefix == target_v:
                self.active_variant_index = idx
                break

    cur_costume = scene_ops.find_scene_costume_mesh()
    cur_arm = scene_ops.find_scene_armature()
    if cur_costume is None and cur_arm is None:
        live_preview.sync_uv_editor_image(scene)
        common.redraw_viewports(context)
        return

    cur_variant = (cur_costume or cur_arm).get("aacm_variant", "")
    if cur_variant == target_v:
        live_preview.sync_heel_plane(scene)
        live_preview.sync_uv_editor_image(scene)
        live_preview.apply_cached_or_direct_preview(scene)
        common.redraw_viewports(context)
        return

    target_row = next((r for r in self.variants if r.prefix == target_v), None)
    target_mesh_p = common.resolve_project_path(scene, target_row.mesh) if (target_row and target_row.mesh) else None
    has_target_mesh = bool(target_mesh_p and target_mesh_p.is_file())

    try:
        if cur_costume is not None or has_target_mesh or self.workflow_mode == "MODIFY":
            bpy.ops.aacm.load_variant(variant=target_v)
        else:
            bpy.ops.aacm.scaffold_scene(variant=target_v, import_donor=False)
    except Exception as exc:
        with sync.suppress_sync():
            self.last_status = f"Could not switch to {target_v}: {exc}"
    common.redraw_viewports(context)


def _on_preset_changed(self, context):
    from . import live_preview, sync

    presets = {
        "cloth": (0.04, 0.3, 1.0, 0.5, 0.0, 0.0, 0.2),
        "leather": (0.08, 0.5, 1.0, 0.5, 0.0, 0.1, 0.4),
        "metal": (0.30, 0.6, 1.0, 0.5, 0.0, 0.6, 0.9),
        "skin": (0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0),
    }
    vals = presets.get(self.preset)
    shader_changed = False
    if vals and not sync.is_syncing():
        with sync.suppress_sync():
            self.base, self.diffuse_amount, self.gamma, self.cavity, self.tint, self.reflection, self.spec_shininess = vals
            sh_defaults = _FINISH_SHADER_DEFAULTS.get(self.preset)
            if sh_defaults is not None and not self.is_skin and not self.is_cut:
                self.shininess, self.specular_level = sh_defaults
                shader_changed = True
        if shader_changed and context and getattr(context, "scene", None):
            _mark_active_mtl_dirty(context.scene)

    _on_prop_changed(self, context)
    if context and getattr(context, "scene", None) and not sync.is_syncing():
        if shader_changed:
            _quick_refresh_shader(context.scene)
        live_preview.schedule_live_preview(context.scene, delay=0.2)


def _on_shader_changed(self, context):
    from . import common, live_preview, sync

    if not sync.is_syncing():
        with sync.suppress_sync():
            self.is_skin = self.shader == "Humanskin"
            self.is_cut = self.shader == "Cut"
            # Decision D6: Cloth/Cut/Skin never use split_gloss
            if self.shader in ("Cloth", "Cut", "Humanskin"):
                self.split_gloss = False
                self.use_glossz = False
        if context and getattr(context, "scene", None):
            _mark_active_mtl_dirty(context.scene)
    _on_prop_changed(self, context)
    if context and getattr(context, "scene", None) and not sync.is_syncing():
        live_preview.apply_cached_or_direct_preview(context.scene)
        live_preview.schedule_live_preview(context.scene, delay=0.2)
        common.redraw_viewports(context)


def _on_detail_preset_changed(self, context):
    from . import sync

    if sync.is_syncing():
        return
    mapping = {"0xE000": 0xE000, "0xF000": 0xF000, "0xE800": 0xE800}
    if self.detail_preset in mapping:
        with sync.suppress_sync():
            self.detail = mapping[self.detail_preset]
    _on_prop_changed(self, context)


def _on_detail_int_changed(self, context):
    from . import sync

    if not sync.is_syncing():
        rev = {0xE000: "0xE000", 0xF000: "0xF000", 0xE800: "0xE800"}
        with sync.suppress_sync():
            self.detail_preset = rev.get(int(self.detail), "CUSTOM")
    _on_prop_changed(self, context)


def _on_preview_inspect_changed(self, context):
    from . import common, live_preview, sync

    if sync.is_syncing() or not context or not getattr(context, "scene", None):
        return
    live_preview.apply_cached_or_direct_preview(context.scene)
    common.redraw_viewports(context)


def _on_preview_lighting_changed(self, context):
    from . import common, preview_shader, sync

    if sync.is_syncing() or not context:
        return
    try:
        preview_shader.apply_viewport_lighting_preset(context, self.preview_lighting)
    except Exception:
        pass
    common.redraw_viewports(context)


def _on_heel_changed(self, context):
    from . import common

    _on_prop_changed(self, context)
    if context and getattr(context, "scene", None):
        plane = bpy.data.objects.get("AACM_HeelFloorPlane")
        if plane is not None and context.scene.aacm.active_variant == self.prefix:
            plane.location.z = -float(self.heel_offset_height)
            common.redraw_viewports(context)


def _on_diffuse_changed(self, context):
    from . import common, live_preview, sync

    if not sync.is_syncing() and self.diffuse and context and getattr(context, "scene", None):
        common.sync_alpha_cutout(context.scene, self)
    _on_prop_changed(self, context)
    if context and getattr(context, "scene", None) and not sync.is_syncing():
        live_preview.apply_cached_or_direct_preview(context.scene)
        live_preview.sync_uv_editor_image(context.scene)
        live_preview.schedule_live_preview(context.scene, delay=0.2)
        common.redraw_viewports(context)


class AACMVariantItem(bpy.types.PropertyGroup):
    prefix: StringProperty(name="Prefix")
    label: StringProperty(name="Label")
    gender: StringProperty(name="Gender")
    in_12: BoolProperty(name="In 1.2", default=True)
    enabled: BoolProperty(name="Enabled", default=True, update=_on_prop_changed)
    mesh: StringProperty(name="Mesh (.npz/.chr)", subtype="FILE_PATH", update=_on_prop_changed)
    lod1: StringProperty(name="Custom LOD1", subtype="FILE_PATH", update=_on_prop_changed)
    lod2: StringProperty(name="Custom LOD2", subtype="FILE_PATH", update=_on_prop_changed)
    hood_mesh: StringProperty(name="Hood Alt Mesh (_h)", subtype="FILE_PATH", update=_on_prop_changed)
    donor: StringProperty(name="Donor", default="sk_library001", update=_on_prop_changed)
    heel_offset_height: FloatProperty(
        name="Heel Height (m)", default=0.0, min=0.0, max=0.5, precision=3, step=0.5, update=_on_heel_changed
    )
    detail: IntProperty(name="Detail Flags", default=0xE000, min=0, update=_on_detail_int_changed)
    detail_preset: EnumProperty(
        name="Hair / Head Visibility",
        items=DETAIL_PRESETS,
        default="0xE000",
        update=_on_detail_preset_changed,
    )
    mesh_mtime: FloatProperty(name="Saved Mesh Timestamp", default=0.0)
    hidden_parts_json: StringProperty(name="Hidden Parts JSON", default="[]")
    mesh_dirty: BoolProperty(name="Unsaved Mesh Edits", default=False)
    status: StringProperty(name="Status", default="empty")  # empty, ready, warning, error


def _on_slot_name_changed(self, context):
    if context and getattr(context, "scene", None):
        from . import sync
        if not sync.is_syncing():
            _mark_active_mtl_dirty(context.scene)
    _on_prop_changed(self, context)


class AACMMaterialSlotItem(bpy.types.PropertyGroup):
    name: StringProperty(name="Slot Name", default="cos", update=_on_slot_name_changed)
    shader: EnumProperty(name="Shader", items=RESTRICTED_SHADERS, default="Illum", update=_on_shader_changed)
    is_skin: BoolProperty(name="Locked Skin Slot", default=False)
    is_cut: BoolProperty(name="Cut Volume (NoDraw)", default=False)
    split_gloss: BoolProperty(
        name="Split Specular (R/G/B)",
        description="D6: Illum %SPLIT_GLOSS_MAP (R=spec, G=reflection, B=shininess). Disabled for Cloth.",
        default=True,
        update=_on_look_prop_changed,
    )
    use_glossz: BoolProperty(
        name="Per-Pixel Shininess (B)",
        description="Illum %GLOSSNESS_GLOSSZ: B channel multiplies material Shininess",
        default=True,
        update=_on_look_prop_changed,
    )
    shininess: FloatProperty(name="Shininess", default=32.0, min=0.5, max=255.0, update=_on_shader_param_changed)
    specular_level: FloatProperty(name="Specular Level", default=1.0, min=0.0, max=30.0, update=_on_shader_param_changed)
    alpha_test: FloatProperty(name="Alpha Test", default=0.5, min=0.0, max=1.0, update=_on_shader_param_changed)
    double_sided: BoolProperty(name="Double Sided", default=False, update=_on_shader_param_changed)
    # Per-slot normal strength multiplier
    normal_strength: FloatProperty(name="Normal Multiplier", default=1.0, min=0.0, max=3.0, update=_on_look_prop_changed)
    # Per-slot specular preset & sliders
    preset: EnumProperty(name="Preset", items=SPEC_PRESETS, default="cloth", update=_on_preset_changed)
    base: FloatProperty(name="Base Level", default=0.04, min=0.0, max=1.0, update=_on_look_prop_changed)
    diffuse_amount: FloatProperty(name="Diffuse Contrib", default=0.3, min=0.0, max=2.0, update=_on_look_prop_changed)
    gamma: FloatProperty(name="Contrast / Gamma", default=1.0, min=0.1, max=4.0, update=_on_look_prop_changed)
    cavity: FloatProperty(name="Cavity Darkening", default=0.5, min=0.0, max=2.0, update=_on_look_prop_changed)
    tint: FloatProperty(name="Colour Tint", default=0.0, min=0.0, max=1.0, update=_on_look_prop_changed)
    reflection: FloatProperty(name="Reflection (G)", default=0.0, min=0.0, max=1.0, update=_on_look_prop_changed)
    spec_shininess: FloatProperty(name="Shininess (B)", default=0.2, min=0.0, max=1.0, update=_on_look_prop_changed)


class AACMColourVariantItem(bpy.types.PropertyGroup):
    suffix: StringProperty(name="Suffix", default="v100", update=_on_prop_changed)
    name: StringProperty(name="Display Name", default="", update=_on_prop_changed)
    diffuse_f: StringProperty(name="Female Diffuse", subtype="FILE_PATH", update=_on_prop_changed)
    diffuse_m: StringProperty(name="Male Diffuse", subtype="FILE_PATH", update=_on_prop_changed)


class AACMGenderProps(bpy.types.PropertyGroup):
    diffuse: StringProperty(name="Diffuse (_df)", subtype="FILE_PATH", update=_on_diffuse_changed)
    icon: StringProperty(name="Icon (40x40)", subtype="FILE_PATH", update=_on_prop_changed)
    template_mtl: StringProperty(name="Template .mtl", subtype="FILE_PATH", update=_on_prop_changed)
    dye_mask: StringProperty(name="Dye Mask", subtype="FILE_PATH", update=_on_prop_changed)
    material_id_map: StringProperty(
        name="Material Regions Map",
        description="Painted Material-ID map (cloth/leather/metal/gold_trim/skin_flat) driving sub-region normal/spec generation",
        subtype="FILE_PATH",
        update=_on_look_prop_changed,
    )
    mtl_dirty: BoolProperty(name="Template .mtl Dirty", default=False)
    last_tilt_median: FloatProperty(name="Last Normal Tilt Median", default=0.0)
    last_preview_warnings: StringProperty(name="Preview Warnings", default="")

    # Normal map settings
    ddn_bypass_path: StringProperty(name="Bypass _ddn", subtype="FILE_PATH", update=_on_look_prop_changed)
    ddn_bypass_flip_green: BoolProperty(name="Flip Green (DX->GL)", default=False, update=_on_look_prop_changed)
    ddn_bypass_strength: FloatProperty(name="Bypass Strength", default=1.0, min=0.0, max=3.0, update=_on_look_prop_changed)

    ddn_bake_enabled: BoolProperty(name="Bake Layer", default=True, update=_on_look_prop_changed)
    ddn_bake_path: StringProperty(name="Baked Normal", subtype="FILE_PATH", update=_on_look_prop_changed)
    ddn_bake_strength: FloatProperty(name="Bake Strength", default=1.0, min=0.0, max=3.0, update=_on_look_prop_changed)

    ddn_height_enabled: BoolProperty(name="Height Layer", default=True, update=_on_look_prop_changed)
    ddn_height_path: StringProperty(name="Height Map", subtype="FILE_PATH", update=_on_look_prop_changed)
    ddn_height_strength: FloatProperty(name="Height Strength", default=4.0, min=0.0, max=20.0, update=_on_look_prop_changed)
    ddn_height_blur: FloatProperty(name="Height Blur", default=0.0, min=0.0, max=10.0, update=_on_look_prop_changed)
    ddn_height_invert: BoolProperty(name="Invert Height", default=False, update=_on_look_prop_changed)

    ddn_diffuse_enabled: BoolProperty(name="Diffuse Detail", default=True, update=_on_look_prop_changed)
    ddn_diffuse_fine: FloatProperty(name="Fine", default=0.6, min=0.0, max=2.0, update=_on_look_prop_changed)
    ddn_diffuse_medium: FloatProperty(name="Medium", default=0.3, min=0.0, max=2.0, update=_on_look_prop_changed)
    ddn_diffuse_large: FloatProperty(name="Large", default=0.0, min=0.0, max=2.0, update=_on_look_prop_changed)
    ddn_diffuse_blur: FloatProperty(name="Pre-Blur", default=0.5, min=0.0, max=5.0, update=_on_look_prop_changed)
    ddn_diffuse_contrast: FloatProperty(name="Contrast", default=1.0, min=0.1, max=4.0, update=_on_look_prop_changed)
    ddn_diffuse_invert: BoolProperty(name="Invert", default=False, update=_on_look_prop_changed)
    ddn_diffuse_ignore_colour: FloatProperty(
        name="Ignore Colour Edges", default=0.7, min=0.0, max=1.0, update=_on_look_prop_changed
    )
    ddn_diffuse_strength: FloatProperty(name="Strength", default=1.8, min=0.0, max=10.0, update=_on_look_prop_changed)

    ddn_override_enabled: BoolProperty(name="Override Mask", default=True, update=_on_look_prop_changed)
    ddn_override_path: StringProperty(name="Override PNG", subtype="FILE_PATH", update=_on_look_prop_changed)
    ddn_override_opacity: FloatProperty(name="Opacity", default=1.0, min=0.0, max=1.0, update=_on_look_prop_changed)

    # Specular global settings
    sp_bypass_path: StringProperty(name="Bypass _sp", subtype="FILE_PATH", update=_on_look_prop_changed)
    sp_bypass_r: StringProperty(name="Bypass R (Spec)", subtype="FILE_PATH", update=_on_look_prop_changed)
    sp_bypass_g: StringProperty(name="Bypass G (Refl)", subtype="FILE_PATH", update=_on_look_prop_changed)
    sp_bypass_b: StringProperty(name="Bypass B (Shin)", subtype="FILE_PATH", update=_on_look_prop_changed)
    sp_override_enabled: BoolProperty(name="Spec Override", default=True, update=_on_look_prop_changed)
    sp_override_path: StringProperty(name="Override PNG", subtype="FILE_PATH", update=_on_look_prop_changed)
    sp_override_mode: EnumProperty(name="Mode", items=OVERRIDE_MODES, default="normal", update=_on_look_prop_changed)
    sp_override_opacity: FloatProperty(name="Opacity", default=1.0, min=0.0, max=1.0, update=_on_look_prop_changed)
    sp_full_res: BoolProperty(name="Full Res 2048x1024", default=False, update=_on_look_prop_changed)

    # Material slots for this gender
    slots: CollectionProperty(type=AACMMaterialSlotItem)
    active_slot_index: IntProperty(name="Active Slot", default=0)


class AACMPreflightIssueItem(bpy.types.PropertyGroup):
    level: StringProperty(name="Level")  # error, autofix, warning
    check: StringProperty(name="Check")
    scope: StringProperty(name="Scope")
    message: StringProperty(name="Message")
    title: StringProperty(name="Title", default="")
    impact: StringProperty(name="Impact", default="")
    fix_hint: StringProperty(name="How to Fix", default="")
    auto_fix_safe: BoolProperty(name="Auto-Fix Safe", default=False)
    fixable: BoolProperty(name="Fixable", default=False)
    selectable: BoolProperty(name="Selectable", default=False)


class AACMRopeBoneItem(bpy.types.PropertyGroup):
    name: StringProperty(name="Bone Name")
    in_donor: BoolProperty(name="In Donor", default=False)


def _on_part_visible(self, context):
    from . import parts_ops
    parts_ops.on_part_visible_changed(self, context)


def _on_active_part_index(self, context):
    from . import parts_ops
    parts_ops.on_active_part_index_changed(self, context)


class AACMMeshPartItem(bpy.types.PropertyGroup):
    part_id: IntProperty(name="Part ID", default=0)
    label: StringProperty(name="Part", default="")
    mat_name: StringProperty(name="Material", default="")
    poly_count: IntProperty(name="Triangles", default=0)
    is_skin: BoolProperty(name="Skin Part", default=False)
    is_cut: BoolProperty(name="Cut Volume", default=False)
    visible: BoolProperty(name="Keep / Visible", default=True, update=_on_part_visible)


class AACMDonorItem(bpy.types.PropertyGroup):
    code: StringProperty(name="Costume Code")
    display_name: StringProperty(name="Display Name", default="")
    variant_count: IntProperty(name="Variants", default=0)
    has_f: BoolProperty(name="Female", default=False)
    has_m: BoolProperty(name="Male", default=False)
    cached: BoolProperty(name="Extracted Locally", default=False)
    target_src: StringProperty(name="Source Target", default="aac35")


class AACMSceneProps(bpy.types.PropertyGroup):
    # Project path & sync state
    costume_json: StringProperty(name="costume.json", subtype="FILE_PATH")
    auto_sync: BoolProperty(name="Auto-Sync costume.json", default=True)
    last_status: StringProperty(name="Status", default="No project loaded")

    # Core metadata
    code: StringProperty(name="Costume Code", default="sk_custom001", update=_on_prop_changed)
    name: StringProperty(name="Item Name", default="Custom Costume", update=_on_prop_changed)
    description: StringProperty(name="Description", default="", update=_on_prop_changed)
    target_12: BoolProperty(name="1.2", default=True, update=_on_prop_changed)
    target_aac35: BoolProperty(name="AAClassic 3.5", default=True, update=_on_prop_changed)
    strict: BoolProperty(name="Strict 1.2 Mode", default=False, update=_on_prop_changed)
    non_temperable: BoolProperty(
        name="Non-Temperable",
        description="Removes 'Tempering Available' tooltip (item_cap_scale_forbids + base_enchantable=f)",
        default=True,
        update=_on_prop_changed,
    )
    type_id: IntProperty(name="Armor Type ID", default=5, min=0, update=_on_prop_changed)
    skin_kind_id: IntProperty(name="Skin Kind ID", default=3, min=0, update=_on_prop_changed)

    # IDs (floor 9,000,000 per D11)
    item_id: IntProperty(name="Item ID", default=9_000_001, min=1, update=_on_prop_changed)
    armor_asset_id: IntProperty(name="Armor Asset ID", default=9_000_001, min=1, update=_on_prop_changed)
    icon_id_f: IntProperty(name="Female Icon ID", default=9_000_001, min=1, update=_on_prop_changed)
    icon_id_m: IntProperty(name="Male Icon ID", default=9_000_002, min=1, update=_on_prop_changed)
    item_asset_id_start: IntProperty(name="Item Asset Start ID", default=9_000_001, min=1, update=_on_prop_changed)

    # LODs & extras
    lods_enabled: BoolProperty(name="Generate LOD1/LOD2", default=True, update=_on_prop_changed)
    lod1_ratio: FloatProperty(name="LOD1 Ratio", default=0.60, min=0.1, max=0.95, update=_on_prop_changed)
    lod2_ratio: FloatProperty(name="LOD2 Ratio", default=0.30, min=0.05, max=0.80, update=_on_prop_changed)
    extras_dyeing: BoolProperty(name="Dyeing Variant", default=False, update=_on_prop_changed)
    extras_hood: BoolProperty(name="Hood Variant", default=False, update=_on_prop_changed)
    colour_variants: CollectionProperty(type=AACMColourVariantItem)
    active_colour_variant_index: IntProperty(name="Selected Colour Variant", default=0)

    # Localization (optional overrides per language)
    loc_de_name: StringProperty(name="German Name", default="", update=_on_prop_changed)
    loc_de_desc: StringProperty(name="German Tooltip", default="", update=_on_prop_changed)
    loc_fr_name: StringProperty(name="French Name", default="", update=_on_prop_changed)
    loc_fr_desc: StringProperty(name="French Tooltip", default="", update=_on_prop_changed)
    loc_ko_name: StringProperty(name="Korean Name", default="", update=_on_prop_changed)
    loc_ko_desc: StringProperty(name="Korean Tooltip", default="", update=_on_prop_changed)

    # Active working state
    active_gender: EnumProperty(
        name="Gender",
        items=[("f", "Female", "Edit female materials, textures & sliders"), ("m", "Male", "Edit male materials, textures & sliders")],
        default="f",
        update=_on_active_gender_changed,
    )
    active_variant: StringProperty(name="Active Variant", default="nu_f")
    gender_f: PointerProperty(type=AACMGenderProps)
    gender_m: PointerProperty(type=AACMGenderProps)

    # Variants
    variants: CollectionProperty(type=AACMVariantItem)
    active_variant_index: IntProperty(name="Selected Variant", default=0)

    # Scene / preflight helpers
    show_heel_plane: BoolProperty(name="Heel Floor Plane", default=False)
    issues: CollectionProperty(type=AACMPreflightIssueItem)
    active_issue_index: IntProperty(name="Selected Issue", default=0)
    preflight_errors: IntProperty(name="Errors", default=0)
    preflight_autofixes: IntProperty(name="Auto-Fixes", default=0)
    preflight_warnings: IntProperty(name="Warnings", default=0)
    rope_bones: CollectionProperty(type=AACMRopeBoneItem)
    active_rope_index: IntProperty(name="Selected Rope Bone", default=0)

    # Build / Release output & UX controls
    release_out_dir: StringProperty(name="Release Output", subtype="DIR_PATH", default="")
    fast_test_skip_lods: BoolProperty(
        name="Fast Test (Skip LODs)",
        description="Skip LOD1/LOD2 decimation during quick 1.2 look-dev (~5-8s instead of ~60s)",
        default=False,
    )
    textures_meshes_only: BoolProperty(
        name="Textures/Meshes Only (Skip DB)",
        description="Re-patch game_pak without touching compact.sqlite3 (no server restart needed if ID already exists)",
        default=False,
    )
    auto_save_mesh_on_build: BoolProperty(
        name="Auto-Save Active Mesh on Build",
        description="Automatically export the active viewport costume mesh before Test on 1.2 / Export Release",
        default=True,
    )
    auto_render_missing_icon: BoolProperty(
        name="Auto-Render Missing Icon",
        description="If no icon is set on the active gender, render a 40x40 viewport snapshot automatically before Test on 1.2",
        default=True,
    )
    auto_save_on_switch: BoolProperty(
        name="Auto-Save Edits on Race/Gender Switch",
        description="Save modified active mesh & hidden parts before switching races or gender",
        default=True,
    )
    build_in_progress: BoolProperty(name="Build Running", default=False)
    build_progress_msg: StringProperty(name="Build Status", default="Ready")
    pak_status_text: StringProperty(name="1.2 Pak Status", default="Unknown")
    pak_is_patched: BoolProperty(name="1.2 Pak Patched", default=False)

    # Progressive-disclosure drawer toggles (all default False for a clean sidebar)
    show_advanced_ids: BoolProperty(name="Code, IDs & Strict Mode", default=False)
    show_advanced_lods: BoolProperty(name="LOD Generation Ratios", default=False)
    show_advanced_ddn: BoolProperty(name="Normal Map (_ddn) Layers", default=False)
    show_advanced_sp: BoolProperty(name="Specular (_sp) Bypass & Override", default=False)
    show_advanced_extras: BoolProperty(name="Extras (Dye / Colour / Hood)", default=False)
    show_advanced_loc: BoolProperty(name="Localization (de / fr / ko)", default=False)
    show_modeling_tools: BoolProperty(name="Modeling, Skin & Rope Physics", default=False)
    show_paint_bake: BoolProperty(name="Paint Regions & High-Poly Bake", default=False)
    show_variant_matrix: BoolProperty(name="All 12 Race Variants", default=False)
    show_build_options: BoolProperty(name="Build Options", default=False)

    # Viewport inspection & look-dev helpers
    preview_channel: EnumProperty(
        name="Inspect",
        items=PREVIEW_CHANNELS,
        default="LIT",
        update=_on_preview_inspect_changed,
    )
    preview_lighting: EnumProperty(
        name="Lighting",
        items=PREVIEW_LIGHTING,
        default="OUTDOOR",
        update=_on_preview_lighting_changed,
    )
    show_cut_volumes: BoolProperty(
        name="Show Hair-Cut Volumes",
        description="Highlight invisible CryEngine Shader='Cut' hair-clipping volumes in cyan wireframe (hidden by default like in-game)",
        default=False,
        update=_on_preview_inspect_changed,
    )
    autofit_recalc_heels: BoolProperty(
        name="Auto-Measure Per-Race Heels",
        description="Automatically compute each race's heel_offset_height against its nude sole when Auto-Fitting",
        default=True,
    )
    active_pose: StringProperty(name="Active Pose", default="BIND")
    last_build_summary: StringProperty(name="Last Build Summary", default="")
    last_build_restart_hint: StringProperty(name="Restart Hint", default="")
    last_release_dir: StringProperty(name="Last Release Dir", default="")

    preview_half_res: BoolProperty(
        name="Fast Half-Res Preview",
        description="Generate 1024x512 preview maps (~1s) for fast slider tuning; releases always use full resolution",
        default=True,
    )

    # Browseable AAClassic donor catalog
    donors: CollectionProperty(type=AACMDonorItem)
    active_donor_index: IntProperty(name="Selected Donor", default=0)
    donor_search: StringProperty(
        name="Search Costumes",
        default="",
        description="Filter donor costumes live by English name or sk_* code",
        options={"TEXTEDIT_UPDATE"},
    )
    show_donor_browser: BoolProperty(name="Donor Browser (AAClassic)", default=False)

    # Unified workflow quick-focus preset & workspace controls
    workflow_mode: EnumProperty(
        name="Focus Preset",
        items=[
            ("START", "Start", "Default progressive-disclosure layout"),
            ("MODIFY", "Modify / Retexture", "Focus on Donor Browser, Mesh Parts, Materials & Export"),
            ("SCRATCH", "From Scratch", "Auto-expand Modeling, Rigging, Paint & Variant Matrix drawers"),
            ("CLASSIC", "All Drawers Open", "Expand all advanced drawers"),
        ],
        default="START",
    )
    is_configured: BoolProperty(name="Configured", default=True)
    simplify_blender_ui: BoolProperty(name="Simplify Blender UI", default=True)
    auto_preview_on_change: BoolProperty(
        name="Auto-Preview on Texture / Slider Change",
        description="Automatically refresh the 3D ArcheAge viewport preview when changing textures or finish sliders",
        default=True,
    )
    uv_view_open: BoolProperty(name="UV View Open", default=False)

    # Non-blocking live visual progress banner
    busy_active: BoolProperty(name="Busy", default=False)
    busy_label: StringProperty(name="Activity", default="")
    busy_progress: FloatProperty(name="Progress", default=0.0, min=0.0, max=1.0)

    # SH Studio-style Mesh Parts checklist
    mesh_parts: CollectionProperty(type=AACMMeshPartItem)
    active_part_index: IntProperty(name="Selected Mesh Part", default=0, update=_on_active_part_index)


CLASSES = (
    AACMVariantItem,
    AACMMaterialSlotItem,
    AACMColourVariantItem,
    AACMGenderProps,
    AACMPreflightIssueItem,
    AACMRopeBoneItem,
    AACMMeshPartItem,
    AACMDonorItem,
    AACMSceneProps,
)
