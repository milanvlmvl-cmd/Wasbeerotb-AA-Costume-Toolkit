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
    ("Glass", "Glass", "Translucent glass / crystal shader"),
    ("Cut", "Cut", "Alpha-cutout shader"),
    ("Layeredmaterial", "Layeredmaterial (AAC)", "AAClassic layered shader (auto-converted to Illum on 1.2, D9)"),
    ("Humanskin", "Humanskin (Locked)", "Race skin slot (automatically replaced per race)"),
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


def _on_prop_changed(self, context):
    from . import sync

    if context and getattr(context, "scene", None):
        sync.on_property_updated(context.scene)


def _on_preset_changed(self, context):
    from . import sync

    presets = {
        "cloth": (0.04, 0.3, 1.0, 0.5, 0.0, 0.0, 0.2),
        "leather": (0.08, 0.5, 1.0, 0.5, 0.0, 0.1, 0.4),
        "metal": (0.30, 0.6, 1.0, 0.5, 0.0, 0.6, 0.9),
        "skin": (0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0),
    }
    vals = presets.get(self.preset)
    if vals and not sync.is_syncing():
        with sync.suppress_sync():
            self.base, self.diffuse_amount, self.gamma, self.cavity, self.tint, self.reflection, self.spec_shininess = vals
    _on_prop_changed(self, context)
    if context and getattr(context, "scene", None) and not sync.is_syncing():
        from . import live_preview
        live_preview.schedule_live_preview(context.scene, delay=0.2)
    if context and getattr(context, "scene", None):
        from . import live_preview
        live_preview.schedule_live_preview(context.scene)


def _on_shader_changed(self, context):
    from . import sync

    # Decision D6: Cloth is always colour mode (split_gloss=False)
    if self.shader == "Cloth" and self.split_gloss and not sync.is_syncing():
        with sync.suppress_sync():
            self.split_gloss = False
            self.use_glossz = False
    _on_prop_changed(self, context)
    if context and getattr(context, "scene", None) and not sync.is_syncing():
        from . import live_preview
        live_preview.schedule_live_preview(context.scene, delay=0.2)


def _on_heel_changed(self, context):
    _on_prop_changed(self, context)
    if context and getattr(context, "scene", None):
        plane = bpy.data.objects.get("AACM_HeelFloorPlane")
        if plane is not None and context.scene.aacm.active_variant == self.prefix:
            plane.location.z = -float(self.heel_offset_height)


def _detect_alpha_cutout(path_str: str, scene) -> bool | None:
    """Return True if PNG/DDS diffuse has transparent pixels (alpha < 250), False if opaque, None if unreadable."""
    from pathlib import Path
    import numpy as np
    from . import cli_bridge, variant_ops

    p = variant_ops.resolve_project_path(scene, path_str) if scene else Path(path_str)
    if not p or not p.is_file():
        return None
    try:
        if p.suffix.lower() == ".dds":
            cli_bridge.ensure_aacm_importable()
            from aacm import dds
            px = dds.read_level0(p.read_bytes())
            return bool((px[..., 3] < 250).any())
        img = bpy.data.images.load(str(p), check_existing=True)
        if img.channels < 4:
            return False
        arr = np.empty(len(img.pixels), dtype=np.float32)
        img.pixels.foreach_get(arr)
        alpha = arr[3::4]
        return bool((alpha < 0.98).any())
    except Exception:
        return None


def _on_diffuse_changed(self, context):
    from . import sync

    if not sync.is_syncing() and self.diffuse and context and getattr(context, "scene", None):
        has_cutout = _detect_alpha_cutout(self.diffuse, context.scene)
        if has_cutout is not None and len(self.slots) > 0:
            with sync.suppress_sync():
                for slot in self.slots:
                    if not slot.is_skin:
                        slot.alpha_test = 0.5 if has_cutout else 0.0
    _on_prop_changed(self, context)
    if context and getattr(context, "scene", None) and not sync.is_syncing():
        from . import live_preview
        live_preview.schedule_live_preview(context.scene, delay=0.2)


class AACMVariantItem(bpy.types.PropertyGroup):
    prefix: StringProperty(name="Prefix")
    label: StringProperty(name="Label")
    gender: StringProperty(name="Gender")
    in_12: BoolProperty(name="In 1.2", default=True)
    enabled: BoolProperty(name="Enabled", default=True, update=_on_prop_changed)
    mesh: StringProperty(name="Mesh (.npz/.chr)", subtype="FILE_PATH", update=_on_prop_changed)
    lod1: StringProperty(name="Custom LOD1", subtype="FILE_PATH", update=_on_prop_changed)
    lod2: StringProperty(name="Custom LOD2", subtype="FILE_PATH", update=_on_prop_changed)
    donor: StringProperty(name="Donor", default="sk_library001", update=_on_prop_changed)
    heel_offset_height: FloatProperty(
        name="Heel Height (m)", default=0.0, min=0.0, max=0.5, precision=3, step=0.5, update=_on_heel_changed
    )
    detail: IntProperty(name="Detail Flags", default=0xE000, min=0, update=_on_prop_changed)
    status: StringProperty(name="Status", default="empty")  # empty, ready, warning, error


class AACMMaterialSlotItem(bpy.types.PropertyGroup):
    name: StringProperty(name="Slot Name", default="cos", update=_on_prop_changed)
    shader: EnumProperty(name="Shader", items=RESTRICTED_SHADERS, default="Illum", update=_on_shader_changed)
    is_skin: BoolProperty(name="Locked Skin Slot", default=False)
    split_gloss: BoolProperty(
        name="Split Specular (R/G/B)",
        description="D6: Illum %SPLIT_GLOSS_MAP (R=spec, G=reflection, B=shininess). Disabled for Cloth.",
        default=True,
        update=_on_prop_changed,
    )
    use_glossz: BoolProperty(
        name="Per-Pixel Shininess (B)",
        description="Illum %GLOSSNESS_GLOSSZ: B channel multiplies material Shininess",
        default=True,
        update=_on_prop_changed,
    )
    shininess: FloatProperty(name="Shininess", default=32.0, min=1.0, max=255.0, update=_on_prop_changed)
    specular_level: FloatProperty(name="Specular Level", default=1.0, min=0.0, max=5.0, update=_on_prop_changed)
    alpha_test: FloatProperty(name="Alpha Test", default=0.5, min=0.0, max=1.0, update=_on_prop_changed)
    double_sided: BoolProperty(name="Double Sided", default=False, update=_on_prop_changed)
    # Per-slot normal strength multiplier
    normal_strength: FloatProperty(name="Normal Multiplier", default=1.0, min=0.0, max=3.0, update=_on_prop_changed)
    # Per-slot specular preset & sliders
    preset: EnumProperty(name="Preset", items=SPEC_PRESETS, default="cloth", update=_on_preset_changed)
    base: FloatProperty(name="Base Level", default=0.04, min=0.0, max=1.0, update=_on_prop_changed)
    diffuse_amount: FloatProperty(name="Diffuse Contrib", default=0.3, min=0.0, max=2.0, update=_on_prop_changed)
    gamma: FloatProperty(name="Contrast / Gamma", default=1.0, min=0.1, max=4.0, update=_on_prop_changed)
    cavity: FloatProperty(name="Cavity Darkening", default=0.5, min=0.0, max=2.0, update=_on_prop_changed)
    tint: FloatProperty(name="Colour Tint", default=0.0, min=0.0, max=1.0, update=_on_prop_changed)
    reflection: FloatProperty(name="Reflection (G)", default=0.0, min=0.0, max=1.0, update=_on_prop_changed)
    spec_shininess: FloatProperty(name="Shininess (B)", default=0.2, min=0.0, max=1.0, update=_on_prop_changed)


class AACMGenderProps(bpy.types.PropertyGroup):
    diffuse: StringProperty(name="Diffuse (_df)", subtype="FILE_PATH", update=_on_diffuse_changed)
    icon: StringProperty(name="Icon (40x40)", subtype="FILE_PATH", update=_on_prop_changed)
    template_mtl: StringProperty(name="Template .mtl", subtype="FILE_PATH", update=_on_prop_changed)
    dye_mask: StringProperty(name="Dye Mask", subtype="FILE_PATH", update=_on_prop_changed)

    # Normal map settings
    ddn_bypass_path: StringProperty(name="Bypass _ddn", subtype="FILE_PATH", update=_on_prop_changed)
    ddn_bypass_flip_green: BoolProperty(name="Flip Green (DX->GL)", default=False, update=_on_prop_changed)
    ddn_bypass_strength: FloatProperty(name="Bypass Strength", default=1.0, min=0.0, max=3.0, update=_on_prop_changed)

    ddn_bake_enabled: BoolProperty(name="Bake Layer", default=True, update=_on_prop_changed)
    ddn_bake_path: StringProperty(name="Baked Normal", subtype="FILE_PATH", update=_on_prop_changed)
    ddn_bake_strength: FloatProperty(name="Bake Strength", default=1.0, min=0.0, max=3.0, update=_on_prop_changed)

    ddn_height_enabled: BoolProperty(name="Height Layer", default=True, update=_on_prop_changed)
    ddn_height_path: StringProperty(name="Height Map", subtype="FILE_PATH", update=_on_prop_changed)
    ddn_height_strength: FloatProperty(name="Height Strength", default=4.0, min=0.0, max=20.0, update=_on_prop_changed)
    ddn_height_blur: FloatProperty(name="Height Blur", default=0.0, min=0.0, max=10.0, update=_on_prop_changed)
    ddn_height_invert: BoolProperty(name="Invert Height", default=False, update=_on_prop_changed)

    ddn_diffuse_enabled: BoolProperty(name="Diffuse Detail", default=True, update=_on_prop_changed)
    ddn_diffuse_fine: FloatProperty(name="Fine", default=0.6, min=0.0, max=2.0, update=_on_prop_changed)
    ddn_diffuse_medium: FloatProperty(name="Medium", default=0.3, min=0.0, max=2.0, update=_on_prop_changed)
    ddn_diffuse_large: FloatProperty(name="Large", default=0.0, min=0.0, max=2.0, update=_on_prop_changed)
    ddn_diffuse_blur: FloatProperty(name="Pre-Blur", default=0.5, min=0.0, max=5.0, update=_on_prop_changed)
    ddn_diffuse_contrast: FloatProperty(name="Contrast", default=1.0, min=0.1, max=4.0, update=_on_prop_changed)
    ddn_diffuse_invert: BoolProperty(name="Invert", default=False, update=_on_prop_changed)
    ddn_diffuse_ignore_colour: FloatProperty(
        name="Ignore Colour Edges", default=0.7, min=0.0, max=1.0, update=_on_prop_changed
    )
    ddn_diffuse_strength: FloatProperty(name="Strength", default=1.8, min=0.0, max=10.0, update=_on_prop_changed)

    ddn_override_enabled: BoolProperty(name="Override Mask", default=True, update=_on_prop_changed)
    ddn_override_path: StringProperty(name="Override PNG", subtype="FILE_PATH", update=_on_prop_changed)
    ddn_override_opacity: FloatProperty(name="Opacity", default=1.0, min=0.0, max=1.0, update=_on_prop_changed)

    # Specular global settings
    sp_bypass_path: StringProperty(name="Bypass _sp", subtype="FILE_PATH", update=_on_prop_changed)
    sp_bypass_r: StringProperty(name="Bypass R (Spec)", subtype="FILE_PATH", update=_on_prop_changed)
    sp_bypass_g: StringProperty(name="Bypass G (Refl)", subtype="FILE_PATH", update=_on_prop_changed)
    sp_bypass_b: StringProperty(name="Bypass B (Shin)", subtype="FILE_PATH", update=_on_prop_changed)
    sp_override_enabled: BoolProperty(name="Spec Override", default=True, update=_on_prop_changed)
    sp_override_path: StringProperty(name="Override PNG", subtype="FILE_PATH", update=_on_prop_changed)
    sp_override_mode: EnumProperty(name="Mode", items=OVERRIDE_MODES, default="normal", update=_on_prop_changed)
    sp_override_opacity: FloatProperty(name="Opacity", default=1.0, min=0.0, max=1.0, update=_on_prop_changed)
    sp_full_res: BoolProperty(name="Full Res 2048x1024", default=False, update=_on_prop_changed)

    # Material slots for this gender
    slots: CollectionProperty(type=AACMMaterialSlotItem)
    active_slot_index: IntProperty(name="Active Slot", default=0)


class AACMPreflightIssueItem(bpy.types.PropertyGroup):
    level: StringProperty(name="Level")  # error, autofix, warning
    check: StringProperty(name="Check")
    scope: StringProperty(name="Scope")
    message: StringProperty(name="Message")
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

    # Active working state
    active_gender: EnumProperty(
        name="Gender",
        items=[("f", "Female", "Edit female materials, textures & sliders"), ("m", "Male", "Edit male materials, textures & sliders")],
        default="f",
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
    preflight_errors: IntProperty(name="Errors", default=0)
    preflight_autofixes: IntProperty(name="Auto-Fixes", default=0)
    preflight_warnings: IntProperty(name="Warnings", default=0)
    rope_bones: CollectionProperty(type=AACMRopeBoneItem)
    active_rope_index: IntProperty(name="Selected Rope Bone", default=0)

    # Build / Release output & P5.8/P5.9/P5.11 UX controls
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
    build_in_progress: BoolProperty(name="Build Running", default=False)
    build_progress_msg: StringProperty(name="Build Status", default="Ready")
    pak_status_text: StringProperty(name="1.2 Pak Status", default="Unknown")
    pak_is_patched: BoolProperty(name="1.2 Pak Patched", default=False)

    # P5.9 collapsible advanced UI sections
    show_advanced_ids: BoolProperty(name="Advanced: IDs", default=False)
    show_advanced_lods: BoolProperty(name="Advanced: LODs & Extras", default=False)
    show_advanced_ddn: BoolProperty(name="Advanced: Normal Layers", default=False)
    show_advanced_sp: BoolProperty(name="Advanced: Specular Bypass/Override", default=False)

    # P5.11 fast half-res preview toggle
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

    # Studio UI overhaul: workflow mode, launch auto-config, live progress, Mesh Parts & power-user toggles
    workflow_mode: EnumProperty(
        name="Workflow Mode",
        items=[
            ("START", "Start", "Choose a workflow mode"),
            ("MODIFY", "Modify / Retexture", "Simplified SH Studio-style UI for retexturing & removing parts"),
            ("SCRATCH", "From Scratch", "Structured 6-step artist UI for modeling new costumes"),
            ("CLASSIC", "Classic (All Panels)", "Original developer-style panels"),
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

    # Configuration power-user toggles (all OFF by default for clean UI)
    cfg_show_advanced_ids: BoolProperty(name="Show Advanced IDs & DB Settings", default=False)
    cfg_show_advanced_materials: BoolProperty(name="Show Advanced Material / .mtl / Normal & Spec Layers", default=False)
    cfg_show_advanced_lods: BoolProperty(name="Show Advanced LODs & Extras", default=False)
    cfg_show_advanced_variants: BoolProperty(name="Show Raw Variant Paths & Diagnostics", default=False)


CLASSES = (
    AACMVariantItem,
    AACMMaterialSlotItem,
    AACMGenderProps,
    AACMPreflightIssueItem,
    AACMRopeBoneItem,
    AACMMeshPartItem,
    AACMDonorItem,
    AACMSceneProps,
)
