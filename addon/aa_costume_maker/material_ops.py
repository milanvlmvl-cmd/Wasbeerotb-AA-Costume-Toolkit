"""P5.4 Material slots (restricted shaders, D6 split/colour switch), non-destructive template .mtl I/O, and extras."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import bpy
from bpy.props import BoolProperty, StringProperty

from . import cli_bridge, common, scene_ops, sync

# CryEngine GenMask bits (from aacm/specgen.py and refs .ext tables)
GENMASK_SPLIT_GLOSS = 0x8
GENMASK_GLOSSNESS_GLOSSZ = 0x800000000
GENMASK_ILLUM_BASE = 0x2801008094  # standard character Illum base flags (normal + gloss + alpha)
GENMASK_CLOTH_BASE = 0x100  # %ANISO_SPECULAR (valid in cloth.ext; stock Cloth uses 0 or 0x100)
MTL_FLAG_DOUBLE_SIDED = 0x100
MTL_FLAG_DEFAULT = 524416  # standard CryEngine SubMaterial MtlFlags

VALID_SHADERS = {"Illum", "Cloth", "Metal", "Glass", "Cut", "Layeredmaterial", "Humanskin"}

# Backward-compatible alias
active_gender_props = common.active_gender_props


def _shader_enum_value(raw: str) -> str:
    low = (raw or "Illum").lower()
    for name in VALID_SHADERS:
        if name.lower() == low:
            return name
    return "Illum"


def mark_mtl_dirty(scene, gender: str = "") -> None:
    if not scene or not hasattr(scene, "aacm"):
        return
    p = scene.aacm
    g = gender or p.active_gender or "f"
    gp = p.gender_f if g == "f" else p.gender_m
    gp.mtl_dirty = True


def load_slots_from_mtl_file(gp, mtl_path: Path) -> int:
    """Parse CryEngine `.mtl` XML into `gp.slots`, preserving D6 split/colour flags, SpecularLevel, Cut, and Skin."""
    root = ET.parse(mtl_path).getroot()
    subs = root.find("SubMaterials")
    if subs is None:
        return 0

    with sync.suppress_sync():
        gp.slots.clear()
        for el in subs.findall("Material"):
            slot = gp.slots.add()
            slot.name = el.get("Name", "cos")
            sh = _shader_enum_value(el.get("Shader", "Illum"))
            slot.shader = sh
            slot.is_skin = sh == "Humanskin"
            slot.is_cut = sh == "Cut"
            try:
                genmask = int((el.get("GenMask") or "0").strip(), 16)
            except ValueError:
                genmask = 0
            if sh in ("Cloth", "Cut") or slot.is_skin:
                slot.split_gloss = False
                slot.use_glossz = False
            else:
                slot.split_gloss = bool(genmask & GENMASK_SPLIT_GLOSS)
                slot.use_glossz = bool(genmask & GENMASK_GLOSSNESS_GLOSSZ)
            try:
                slot.shininess = max(0.5, min(255.0, float(el.get("Shininess", "32"))))
            except ValueError:
                slot.shininess = 32.0
            try:
                slot.specular_level = max(0.0, min(30.0, float(el.get("SpecularLevel", "1"))))
            except ValueError:
                slot.specular_level = 1.0
            try:
                slot.alpha_test = max(0.0, min(1.0, float(el.get("AlphaTest", "0.0"))))
            except ValueError:
                slot.alpha_test = 0.0
            try:
                mflags = int(el.get("MtlFlags", "0"))
                slot.double_sided = bool(mflags & MTL_FLAG_DOUBLE_SIDED)
            except ValueError:
                slot.double_sided = False
            if slot.is_skin:
                slot.preset = "skin"
            elif sh == "Metal":
                slot.preset = "metal"
            else:
                slot.preset = "cloth"
        gp.active_slot_index = 0
        gp.mtl_dirty = False
    return len(gp.slots)


def _new_default_submaterial(slot, df_rel: str, sp_rel: str, ddn_rel: str, mask_rel: str | None) -> "mtl.SubMaterial":
    from aacm import mtl

    if common.is_skin_slot(slot=slot):
        return mtl.SubMaterial(
            name=slot.name or "skin",
            shader="Humanskin",
            genmask=0x2000100001,
            attrs={
                "MtlFlags": str(MTL_FLAG_DEFAULT),
                "SurfaceType": "",
                "Diffuse": "1,1,1",
                "Specular": "1,1,1",
                "Emissive": "0,0,0",
                "Shininess": "10",
                "Opacity": "1",
            },
            textures=[],
            has_textures_elem=True,
        )

    if common.is_cut_slot(slot=slot):
        return mtl.SubMaterial(
            name=slot.name or "cut",
            shader="Cut",
            genmask=0,
            attrs={
                "MtlFlags": str(MTL_FLAG_DEFAULT),
                "SpecularLevel": "1",
                "SurfaceType": "",
                "sRGB": "2",
                "Diffuse": "1,1,1",
                "Specular": "0,0,0",
                "Emissive": "0,0,0",
                "Shininess": "10",
                "Opacity": "1",
            },
            textures=[],
            has_textures_elem=True,
        )

    mflags = MTL_FLAG_DEFAULT | (MTL_FLAG_DOUBLE_SIDED if slot.double_sided else 0)
    if slot.shader == "Cloth":
        genmask = GENMASK_CLOTH_BASE
        pub = {
            "AnisotropicShape": "0.337",
            "FuzzynessSpread": "4.0",
            "FuzzynessStrength": "1.9",
            "FuzzynessSmoothness": "1.9",
            "FuzzynessSaturation": "0.95",
            "DiffuseExponent": "1",
        }
    else:
        genmask = GENMASK_ILLUM_BASE
        if slot.split_gloss:
            genmask |= GENMASK_SPLIT_GLOSS
            if slot.use_glossz:
                genmask |= GENMASK_GLOSSNESS_GLOSSZ
        pub = {
            "FresnelScale": "1",
            "AmbientMultiplier": "1",
            "FresnelBias": "0",
            "ReflectAmount": "0.25",
        }

    attrs = {
        "MtlFlags": str(mflags),
        "SpecularLevel": f"{slot.specular_level:.3g}",
        "SurfaceType": "",
        "sRGB": "2",
        "Diffuse": "0.5,0.5,0.5",
        "Specular": "1,1,1",
        "Emissive": "0,0,0",
        "Shininess": f"{slot.shininess:.3g}",
        "Opacity": "1",
    }
    if slot.alpha_test > 0.0:
        attrs["AlphaTest"] = f"{slot.alpha_test:.3g}"

    textures = [
        mtl.TextureSlot("Diffuse", df_rel, {}, {}),
        mtl.TextureSlot("Specular", sp_rel, {"TexType": "0"}, {}),
        mtl.TextureSlot("Normalmap", ddn_rel, {"TexType": "0"}, {}),
        mtl.TextureSlot("Environment", "game/textures/cubemaps/beach_blur2.dds", {"TexType": "0"}, {}),
    ]
    if mask_rel:
        textures.append(mtl.TextureSlot("Custom", mask_rel, {}, {}))

    return mtl.SubMaterial(
        name=slot.name or "cos",
        shader=slot.shader,
        genmask=genmask,
        attrs=attrs,
        textures=textures,
        public_params=pub,
        has_textures_elem=True,
    )


def write_template_mtl_file(scene, gender: str, out_path: Path) -> Path:
    """Serialize `gender` material slots non-destructively to a CryEngine template `.mtl` XML file."""
    cli_bridge.ensure_aacm_importable()
    from aacm import mtl

    p = scene.aacm
    gp = p.gender_f if gender == "f" else p.gender_m
    code = p.code or "sk_custom001"
    _, refs = common.get_cli_env()
    target_hint = "1.2" if p.target_12 else "aac35"

    if len(gp.slots) == 0:
        with sync.suppress_sync():
            s = gp.slots.add()
            s.name = "cos"
            s.shader = "Illum"
            s.split_gloss = True
            s.use_glossz = True
            sk = gp.slots.add()
            sk.name = "skin"
            sk.shader = "Humanskin"
            sk.is_skin = True
            sk.split_gloss = False
            sk.use_glossz = False

    tex_dir = f"game/objects/characters/nuian/{'female' if gender == 'f' else 'male'}/costume/nu_{gender}_{code}"
    df_rel = f"{tex_dir}/nu_{gender}_{code}_df.dds"
    sp_rel = f"{tex_dir}/nu_{gender}_{code}_sp.dds"
    ddn_rel = f"{tex_dir}/nu_{gender}_{code}_ddn.dds"
    mask_rel = (
        f"game/objects/characters/nuian/{'female' if gender == 'f' else 'male'}/costume/mask/nu_{gender}_{code}_mask.dds"
        if gp.dye_mask
        else None
    )

    # Load existing template .mtl if present on disk so we preserve cubemaps, PublicParams, sRGB, etc.
    base_mf = None
    existing_tpl = common.resolve_project_path(scene, gp.template_mtl) if gp.template_mtl else None
    if existing_tpl and existing_tpl.is_file():
        try:
            base_mf = mtl.parse(existing_tpl)
        except Exception:
            base_mf = None

    if base_mf is None:
        base_mf = mtl.MaterialFile(
            attrs={"MtlFlags": "524544", "SpecularLevel": "1"},
            submaterials=[],
            public_params={"FresnelScale": "1", "AmbientMultiplier": "1", "FresnelBias": "0", "ReflectAmount": "0.25"},
        )

    base_by_name = {sub.name: sub for sub in base_mf.submaterials}
    new_subs: list[mtl.SubMaterial] = []

    for idx, slot in enumerate(gp.slots):
        base_sub = None
        if idx < len(base_mf.submaterials):
            cand = base_mf.submaterials[idx]
            if cand.name == slot.name or (cand.is_skin and slot.is_skin) or (cand.shader.lower() == slot.shader.lower()):
                base_sub = cand
        if base_sub is None:
            base_sub = base_by_name.get(slot.name)

        if base_sub is None:
            sub = _new_default_submaterial(slot, df_rel, sp_rel, ddn_rel, mask_rel)
            new_subs.append(sub)
            continue

        import copy
        sub = copy.deepcopy(base_sub)
        sub.name = slot.name or sub.name
        if common.is_skin_slot(slot=slot):
            sub.shader = "Humanskin"
            new_subs.append(sub)
            continue

        if common.is_cut_slot(slot=slot):
            sub.shader = "Cut"
            sub.genmask = 0
            sub.textures = []
            sub.has_textures_elem = True
            sub.attrs.pop("AlphaTest", None)
            sub.attrs["MtlFlags"] = str(MTL_FLAG_DEFAULT)
            new_subs.append(sub)
            continue

        sub.shader = slot.shader
        try:
            old_flags = int(sub.attrs.get("MtlFlags", str(MTL_FLAG_DEFAULT)))
        except ValueError:
            old_flags = MTL_FLAG_DEFAULT
        if slot.double_sided:
            old_flags |= MTL_FLAG_DOUBLE_SIDED
        else:
            old_flags &= ~MTL_FLAG_DOUBLE_SIDED
        sub.attrs["MtlFlags"] = str(old_flags)
        sub.attrs["SpecularLevel"] = f"{slot.specular_level:.3g}"
        sub.attrs["Shininess"] = f"{slot.shininess:.3g}"
        if slot.alpha_test > 0.0:
            sub.attrs["AlphaTest"] = f"{slot.alpha_test:.3g}"
        else:
            sub.attrs.pop("AlphaTest", None)

        if slot.shader == "Cloth":
            # Ensure split/glossz bits are off for Cloth (D6)
            sub.genmask &= ~(GENMASK_SPLIT_GLOSS | GENMASK_GLOSSNESS_GLOSSZ)
        else:
            try:
                mtl.set_specular_mode(
                    sub,
                    bool(slot.split_gloss),
                    glossz=bool(slot.use_glossz),
                    target=target_hint,
                    refs_root=refs if refs.is_dir() else None,
                )
            except Exception:
                if slot.split_gloss:
                    sub.genmask |= GENMASK_SPLIT_GLOSS
                    if slot.use_glossz:
                        sub.genmask |= GENMASK_GLOSSNESS_GLOSSZ
                else:
                    sub.genmask &= ~(GENMASK_SPLIT_GLOSS | GENMASK_GLOSSNESS_GLOSSZ)

        # Ensure standard textures exist if switching from Cut or bare slot
        if not any(t.map.lower() == "diffuse" for t in sub.textures):
            sub.set_texture("Diffuse", df_rel)
        if not any(t.map.lower() == "specular" for t in sub.textures):
            sub.set_texture("Specular", sp_rel, {"TexType": "0"})
        if not any(t.map.lower() in ("normalmap", "bumpmap") for t in sub.textures):
            sub.set_texture("Normalmap", ddn_rel, {"TexType": "0"})
        if not any(t.map.lower() == "environment" for t in sub.textures):
            sub.set_texture("Environment", "game/textures/cubemaps/beach_blur2.dds", {"TexType": "0"})
        if mask_rel and not any(t.map.lower() in ("custom", "[1] custom") for t in sub.textures):
            sub.set_texture("Custom", mask_rel)

        new_subs.append(sub)

    base_mf.submaterials = new_subs
    out_path.parent.mkdir(parents=True, exist_ok=True)
    mtl.write(base_mf, out_path)
    gp.mtl_dirty = False
    return out_path


def ensure_project_template_mtl(scene, gender: str, *, force: bool = False) -> Path | None:
    """Ensure a project-local `materials/template_<g>.mtl` reflects current panel slots (never mutates refs/)."""
    p = scene.aacm
    if not p.costume_json:
        return None
    gp = p.gender_f if gender == "f" else p.gender_m
    cur_p = common.resolve_project_path(scene, gp.template_mtl) if gp.template_mtl else None
    need_write = bool(
        force
        or gp.mtl_dirty
        or ((cur_p is None or not cur_p.is_file()) and len(gp.slots) > 0)
    )
    if not need_write:
        return cur_p
    proj_dir = Path(p.costume_json).resolve().parent
    out_mtl = proj_dir / "materials" / f"template_{gender}.mtl"
    write_template_mtl_file(scene, gender, out_mtl)
    with sync.suppress_sync():
        gp.template_mtl = common.make_relative_to_project(scene, out_mtl)
        gp.mtl_dirty = False
    return out_mtl


class AACM_UL_material_slots(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        is_cut = common.is_cut_slot(slot=item)
        ic = "LOCKED" if item.is_skin else ("GHOST_ENABLED" if is_cut else "MATERIAL")
        row.label(text="", icon=ic)
        row.label(text=item.name)
        if item.is_skin:
            mode = "Skin"
        elif is_cut:
            mode = "NoDraw"
        elif item.shader != "Cloth" and item.split_gloss:
            mode = "Split RGB"
        else:
            mode = "Colour"
        row.label(text=f"{item.shader} · {mode}")


class AACM_OT_add_material_slot(bpy.types.Operator):
    bl_idname = "aacm.add_material_slot"
    bl_label = "Add Material Slot"
    bl_description = "Add a new costume material slot (restricted to ArcheAge shaders)"

    name: StringProperty(name="Slot Name", default="")
    shader: StringProperty(name="Shader", default="Illum")

    def execute(self, context):
        gp = common.active_gender_props(context.scene)
        with sync.suppress_sync():
            slot = gp.slots.add()
            idx = len(gp.slots) - 1
            sh = _shader_enum_value(self.shader)
            slot.name = self.name or ("skin" if sh == "Humanskin" else ("cut" if sh == "Cut" else f"cos{idx + 1}"))
            slot.shader = sh
            slot.is_skin = sh == "Humanskin"
            slot.is_cut = sh == "Cut"
            slot.split_gloss = sh not in ("Cloth", "Cut", "Humanskin")
            slot.use_glossz = sh not in ("Cloth", "Cut", "Humanskin")
            gp.active_slot_index = idx
            gp.mtl_dirty = True
        sync.on_property_updated(context.scene)
        return {"FINISHED"}


class AACM_OT_add_skin_slot(bpy.types.Operator):
    bl_idname = "aacm.add_skin_slot"
    bl_label = "Add Locked Skin Slot"
    bl_description = "Add a locked Humanskin slot for exposed neck/arms/legs (automatically swapped per race on build)"

    def execute(self, context):
        gp = common.active_gender_props(context.scene)
        if any(s.is_skin for s in gp.slots):
            self.report({"INFO"}, "Locked Humanskin slot already exists")
            return {"FINISHED"}
        with sync.suppress_sync():
            slot = gp.slots.add()
            slot.name = "skin"
            slot.shader = "Humanskin"
            slot.is_skin = True
            slot.is_cut = False
            slot.split_gloss = False
            slot.use_glossz = False
            slot.preset = "skin"
            gp.active_slot_index = len(gp.slots) - 1
            gp.mtl_dirty = True
        mesh_obj = scene_ops.find_scene_costume_mesh()
        if mesh_obj is not None:
            scene_ops.ensure_locked_skin_material(mesh_obj, gp, force_add=True)
        sync.on_property_updated(context.scene)
        self.report({"INFO"}, "Added locked Humanskin slot")
        return {"FINISHED"}


class AACM_OT_remove_material_slot(bpy.types.Operator):
    bl_idname = "aacm.remove_material_slot"
    bl_label = "Remove Material Slot"
    bl_description = "Remove the selected material slot (locked skin slot requires allow_skin)"

    allow_skin: BoolProperty(name="Allow Removing Skin Slot (D10)", default=False)

    def execute(self, context):
        gp = common.active_gender_props(context.scene)
        idx = gp.active_slot_index
        if not (0 <= idx < len(gp.slots)):
            return {"CANCELLED"}
        slot = gp.slots[idx]
        if slot.is_skin and not self.allow_skin:
            self.report({"ERROR"}, "Skin slot is locked (set allow_skin=True for fully covered D10 costume)")
            return {"CANCELLED"}
        with sync.suppress_sync():
            gp.slots.remove(idx)
            gp.active_slot_index = max(0, idx - 1)
            gp.mtl_dirty = True
        sync.on_property_updated(context.scene)
        return {"FINISHED"}


class AACM_OT_load_slots_from_mtl(bpy.types.Operator):
    bl_idname = "aacm.load_slots_from_mtl"
    bl_label = "Load Slots from .mtl"
    bl_description = "Read material slots, shaders, and D6 split/colour flags from the gender's template .mtl"

    def execute(self, context):
        gp = common.active_gender_props(context.scene)
        mtl_p = common.resolve_project_path(context.scene, gp.template_mtl)
        if not (mtl_p and mtl_p.is_file()):
            self.report({"ERROR"}, f"Template .mtl not found: {gp.template_mtl!r}")
            return {"CANCELLED"}
        count = load_slots_from_mtl_file(gp, mtl_p)
        sync.on_property_updated(context.scene)
        from . import live_preview
        if not getattr(bpy.app, "background", False):
            live_preview.apply_cached_or_direct_preview(context.scene)
            live_preview.schedule_live_preview(context.scene, delay=0.2)
            common.redraw_viewports(context)
        context.scene.aacm.last_status = f"Loaded {count} slots from {mtl_p.name}"
        self.report({"INFO"}, f"Loaded {count} material slots from {mtl_p.name}")
        return {"FINISHED"}


class AACM_OT_write_template_mtl(bpy.types.Operator):
    bl_idname = "aacm.write_template_mtl"
    bl_label = "Write Template .mtl"
    bl_description = "Write current material slots (preserving cubemaps & PublicParams) to template .mtl"

    def execute(self, context):
        p = context.scene.aacm
        if not p.costume_json:
            self.report({"ERROR"}, "Create or open a costume.json project first")
            return {"CANCELLED"}
        g = p.active_gender
        gp = common.active_gender_props(context.scene)
        proj_dir = Path(p.costume_json).resolve().parent
        out_mtl = proj_dir / "materials" / f"template_{g}.mtl"
        write_template_mtl_file(context.scene, g, out_mtl)
        gp.template_mtl = common.make_relative_to_project(context.scene, out_mtl)
        sync.save_to_json(context.scene)
        p.last_status = f"Wrote {out_mtl.name}"
        self.report({"INFO"}, f"Wrote {out_mtl}")
        return {"FINISHED"}


class AACM_OT_sync_slots_to_mesh(bpy.types.Operator):
    bl_idname = "aacm.sync_slots_to_mesh"
    bl_label = "Sync Slots to Mesh"
    bl_description = "Match the active costume mesh's Blender material slots to the AA Costume slot list"

    def execute(self, context):
        mesh_obj = scene_ops.find_scene_costume_mesh()
        if mesh_obj is None:
            self.report({"ERROR"}, "No costume mesh found in scene")
            return {"CANCELLED"}
        gp = common.active_gender_props(context.scene)
        mesh_obj.data.materials.clear()
        for slot in gp.slots:
            mat = bpy.data.materials.get(slot.name) or bpy.data.materials.new(slot.name)
            mat.use_nodes = True
            mat["aacm_shader"] = slot.shader
            mat["aacm_split_gloss"] = bool(slot.split_gloss)
            mat["aacm_locked_skin"] = bool(slot.is_skin)
            mat["aacm_cut_volume"] = bool(common.is_cut_slot(slot=slot))
            mesh_obj.data.materials.append(mat)
        from . import live_preview
        if not getattr(bpy.app, "background", False):
            live_preview.apply_cached_or_direct_preview(context.scene)
            common.redraw_viewports(context)
        self.report({"INFO"}, f"Synced {len(gp.slots)} material slots to {mesh_obj.name}")
        return {"FINISHED"}


class AACM_OT_add_colour_variant(bpy.types.Operator):
    bl_idname = "aacm.add_colour_variant"
    bl_label = "Add Colour Variant"
    bl_description = "Add an optional _vNNN colour variant entry (reuses .chr with alternate diffuse)"

    def execute(self, context):
        p = context.scene.aacm
        n = len(p.colour_variants)
        item = p.colour_variants.add()
        item.suffix = f"v{100 + n}"
        item.name = f"Variant {n + 1}"
        p.active_colour_variant_index = n
        sync.on_property_updated(context.scene)
        return {"FINISHED"}


class AACM_OT_remove_colour_variant(bpy.types.Operator):
    bl_idname = "aacm.remove_colour_variant"
    bl_label = "Remove Colour Variant"
    bl_description = "Remove the selected colour variant entry"

    def execute(self, context):
        p = context.scene.aacm
        idx = p.active_colour_variant_index
        if 0 <= idx < len(p.colour_variants):
            p.colour_variants.remove(idx)
            p.active_colour_variant_index = max(0, idx - 1)
            sync.on_property_updated(context.scene)
        return {"FINISHED"}


CLASSES = (
    AACM_UL_material_slots,
    AACM_OT_add_material_slot,
    AACM_OT_add_skin_slot,
    AACM_OT_remove_material_slot,
    AACM_OT_load_slots_from_mtl,
    AACM_OT_write_template_mtl,
    AACM_OT_sync_slots_to_mesh,
    AACM_OT_add_colour_variant,
    AACM_OT_remove_colour_variant,
)
