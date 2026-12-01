"""P5.4 Material slots (restricted shaders, D6 split/colour switch), template .mtl I/O, and texture/slider sync."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import bpy
from bpy.props import BoolProperty, StringProperty

from . import scene_ops, sync, variant_ops

# CryEngine GenMask bits (from aacm/specgen.py and refs .ext tables)
GENMASK_SPLIT_GLOSS = 0x8
GENMASK_GLOSSNESS_GLOSSZ = 0x800000000
GENMASK_ILLUM_BASE = 0x2801008094  # standard character Illum base flags (normal + gloss + alpha)
GENMASK_CLOTH_BASE = 0x2000000090
MTL_FLAG_DOUBLE_SIDED = 0x100
MTL_FLAG_DEFAULT = 0x10000000

VALID_SHADERS = {"Illum", "Cloth", "Glass", "Cut", "Layeredmaterial", "Humanskin"}


def active_gender_props(scene):
    return scene.aacm.gender_f if scene.aacm.active_gender == "f" else scene.aacm.gender_m


def _shader_enum_value(raw: str) -> str:
    low = (raw or "Illum").lower()
    for name in VALID_SHADERS:
        if name.lower() == low:
            return name
    return "Illum"


def load_slots_from_mtl_file(gp, mtl_path: Path) -> int:
    """Parse CryEngine `.mtl` XML into `gp.slots`, preserving D6 split/colour flags and locked skin."""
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
            genmask = int(el.get("StringGenMask") or el.get("GenMask") or "0", 16) if (
                (el.get("GenMask") or "").strip()
            ) else 0
            try:
                genmask = int(el.get("GenMask", "0"), 16)
            except ValueError:
                genmask = 0
            if sh == "Cloth" or slot.is_skin:
                slot.split_gloss = False
                slot.use_glossz = False
            else:
                slot.split_gloss = bool(genmask & GENMASK_SPLIT_GLOSS)
                slot.use_glossz = bool(genmask & GENMASK_GLOSSNESS_GLOSSZ)
            try:
                slot.shininess = float(el.get("Shininess", "32"))
            except ValueError:
                slot.shininess = 32.0
            try:
                slot.alpha_test = float(el.get("AlphaTest", "0.5"))
            except ValueError:
                slot.alpha_test = 0.5
            try:
                mflags = int(el.get("MtlFlags", "0"))
                slot.double_sided = bool(mflags & MTL_FLAG_DOUBLE_SIDED)
            except ValueError:
                slot.double_sided = False
            slot.preset = "skin" if slot.is_skin else ("cloth" if sh == "Cloth" else "cloth")
        gp.active_slot_index = 0
    return len(gp.slots)


def write_template_mtl_file(scene, gender: str, out_path: Path) -> Path:
    """Serialize `gender` material slots to a CryEngine template `.mtl` XML file."""
    p = scene.aacm
    gp = p.gender_f if gender == "f" else p.gender_m
    code = p.code or "sk_custom001"

    root = ET.Element("Material", {"MtlFlags": "524544"})
    subs = ET.SubElement(root, "SubMaterials")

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

    tex_dir = f"objects/characters/nuian/{'female' if gender == 'f' else 'male'}/costume/nu_{gender}_{code}"
    df_rel = f"{tex_dir}/nu_{gender}_{code}_df.dds"
    ddn_rel = f"{tex_dir}/nu_{gender}_{code}_ddn.dds"
    sp_rel = f"{tex_dir}/nu_{gender}_{code}_sp.dds"

    for slot in gp.slots:
        mflags = MTL_FLAG_DEFAULT | (MTL_FLAG_DOUBLE_SIDED if slot.double_sided else 0)
        if slot.is_skin or slot.shader == "Humanskin":
            mat_el = ET.SubElement(subs, "Material", {
                "Name": slot.name or "skin",
                "MtlFlags": "524416",
                "Shader": "Humanskin",
                "GenMask": "2000100001",
                "SurfaceType": "",
                "Diffuse": "1,1,1",
                "Specular": "1,1,1",
                "Emissive": "0,0,0",
                "Shininess": "10",
                "Opacity": "1",
            })
            ET.SubElement(mat_el, "Textures")
            continue

        if slot.shader == "Cloth":
            genmask = GENMASK_CLOTH_BASE
        else:
            genmask = GENMASK_ILLUM_BASE
            if slot.split_gloss:
                genmask |= GENMASK_SPLIT_GLOSS
            if slot.split_gloss and slot.use_glossz:
                genmask |= GENMASK_GLOSSNESS_GLOSSZ

        mat_el = ET.SubElement(subs, "Material", {
            "Name": slot.name or "cos",
            "MtlFlags": str(mflags),
            "Shader": slot.shader,
            "GenMask": f"{genmask:x}",
            "SurfaceType": "",
            "Diffuse": "1,1,1",
            "Specular": f"{slot.specular_level:.3g},{slot.specular_level:.3g},{slot.specular_level:.3g}",
            "Emissive": "0,0,0",
            "Shininess": f"{slot.shininess:.3g}",
            "Opacity": "1",
            "AlphaTest": f"{slot.alpha_test:.3g}",
        })
        texs = ET.SubElement(mat_el, "Textures")
        ET.SubElement(texs, "Texture", {"Map": "Diffuse", "File": df_rel})
        ET.SubElement(texs, "Texture", {"Map": "Specular", "File": sp_rel})
        ET.SubElement(texs, "Texture", {"Map": "Normalmap", "File": ddn_rel})
        if gp.dye_mask:
            ET.SubElement(texs, "Texture", {"Map": "Custom", "File": f"objects/characters/nuian/{'female' if gender == 'f' else 'male'}/costume/mask/nu_{gender}_{code}_mask.dds"})

    out_path.parent.mkdir(parents=True, exist_ok=True)
    ET.indent(root, space=" ")
    xml_text = ET.tostring(root, encoding="unicode")
    out_path.write_text(xml_text + "\n", encoding="utf-8")
    return out_path


class AACM_UL_material_slots(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.label(text="", icon="LOCKED" if item.is_skin else "MATERIAL")
        row.label(text=item.name)
        mode = "Skin" if item.is_skin else ("Split RGB" if (item.shader != "Cloth" and item.split_gloss) else "Colour")
        row.label(text=f"{item.shader} · {mode}")


class AACM_OT_add_material_slot(bpy.types.Operator):
    bl_idname = "aacm.add_material_slot"
    bl_label = "Add Material Slot"
    bl_description = "Add a new costume material slot (restricted to ArcheAge shaders)"

    name: StringProperty(name="Slot Name", default="")
    shader: StringProperty(name="Shader", default="Illum")

    def execute(self, context):
        gp = active_gender_props(context.scene)
        with sync.suppress_sync():
            slot = gp.slots.add()
            idx = len(gp.slots) - 1
            slot.name = self.name or f"cos{idx + 1}"
            sh = _shader_enum_value(self.shader)
            slot.shader = sh
            slot.is_skin = False
            slot.split_gloss = sh != "Cloth"
            slot.use_glossz = sh != "Cloth"
            gp.active_slot_index = idx
        sync.on_property_updated(context.scene)
        return {"FINISHED"}


class AACM_OT_remove_material_slot(bpy.types.Operator):
    bl_idname = "aacm.remove_material_slot"
    bl_label = "Remove Material Slot"
    bl_description = "Remove the selected material slot (locked skin slot requires allow_skin)"

    allow_skin: BoolProperty(name="Allow Removing Skin Slot (D10)", default=False)

    def execute(self, context):
        gp = active_gender_props(context.scene)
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
        sync.on_property_updated(context.scene)
        return {"FINISHED"}


class AACM_OT_load_slots_from_mtl(bpy.types.Operator):
    bl_idname = "aacm.load_slots_from_mtl"
    bl_label = "Load Slots from .mtl"
    bl_description = "Read material slots, shaders, and D6 split/colour flags from the gender's template .mtl"

    def execute(self, context):
        gp = active_gender_props(context.scene)
        mtl_p = variant_ops.resolve_project_path(context.scene, gp.template_mtl)
        if not (mtl_p and mtl_p.is_file()):
            self.report({"ERROR"}, f"Template .mtl not found: {gp.template_mtl!r}")
            return {"CANCELLED"}
        count = load_slots_from_mtl_file(gp, mtl_p)
        sync.on_property_updated(context.scene)
        context.scene.aacm.last_status = f"Loaded {count} slots from {mtl_p.name}"
        self.report({"INFO"}, f"Loaded {count} material slots from {mtl_p.name}")
        return {"FINISHED"}


class AACM_OT_write_template_mtl(bpy.types.Operator):
    bl_idname = "aacm.write_template_mtl"
    bl_label = "Write Template .mtl"
    bl_description = "Write current material slots (with D6 split/colour GenMask flags) to template .mtl"

    def execute(self, context):
        p = context.scene.aacm
        if not p.costume_json:
            self.report({"ERROR"}, "Create or open a costume.json project first")
            return {"CANCELLED"}
        g = p.active_gender
        gp = active_gender_props(context.scene)
        proj_dir = Path(p.costume_json).resolve().parent
        out_mtl = proj_dir / "materials" / f"template_{g}.mtl"
        write_template_mtl_file(context.scene, g, out_mtl)
        gp.template_mtl = variant_ops.make_relative_to_project(context.scene, out_mtl)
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
        gp = active_gender_props(context.scene)
        mesh_obj.data.materials.clear()
        for slot in gp.slots:
            mat = bpy.data.materials.get(slot.name) or bpy.data.materials.new(slot.name)
            mat.use_nodes = True
            mat["aacm_shader"] = slot.shader
            mat["aacm_split_gloss"] = bool(slot.split_gloss)
            mat["aacm_locked_skin"] = bool(slot.is_skin)
            mesh_obj.data.materials.append(mat)
        self.report({"INFO"}, f"Synced {len(gp.slots)} material slots to {mesh_obj.name}")
        return {"FINISHED"}


CLASSES = (
    AACM_UL_material_slots,
    AACM_OT_add_material_slot,
    AACM_OT_remove_material_slot,
    AACM_OT_load_slots_from_mtl,
    AACM_OT_write_template_mtl,
    AACM_OT_sync_slots_to_mesh,
)
