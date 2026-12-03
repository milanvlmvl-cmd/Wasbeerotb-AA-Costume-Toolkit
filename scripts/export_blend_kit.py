"""Export a donor costume as a Blender-ready kit (run inside Blender):

    blender -b --python scripts/export_blend_kit.py -- <code e.g. sk_prisoner001> <variant e.g. nu_m> <out_dir> [target aac35]

Writes into <out_dir>/<code>/<variant>/:
    <variant>_<code>.blend   every look (base, hood/colour/dye variants) in its own collection with its skeleton,
                             materials wired to PNG textures (relative paths), nude body as a hidden reference
    textures/*.png           every texture the .mtl files reference (diffuse, normal, specular, masks, skin)
    preview/<look>.glb       one glTF per look for the 3D viewer
    preview/<look>_{front,side,back}.png  renders
    kit.json                 what was exported and anything missing
"""
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import bpy
import numpy as np
from mathutils import Vector

from aacm import config, dds
from aacm.blender.importer import _collection, build_armature, build_mesh
from aacm.chr import CostumeChr
from aacm.meshdata import from_chr, mtl_submaterial_names
from aacm.refs import normalize_game_path

args = sys.argv[sys.argv.index("--") + 1:]
code, variant, out_root = args[0], args[1], Path(args[2]).resolve()
target = args[3] if len(args) > 3 else "aac35"
race, gender = variant.split("_")
RACES = {"nu": "nuian", "el": "elf", "ha": "hariharan", "fe": "ferre", "dw": "dwarf", "wa": "warborn"}
folder_rel = f"game/objects/characters/{RACES[race]}/{'female' if gender == 'f' else 'male'}"
refs = config.refs_dir() / target
src_dir = refs / folder_rel / "costume" / f"{variant}_{code}"
out = out_root / code / variant
tex_dir, prev_dir = out / "textures", out / "preview"
tex_dir.mkdir(parents=True, exist_ok=True)
prev_dir.mkdir(parents=True, exist_ok=True)
report = {"code": code, "variant": variant, "target": target, "looks": [], "missing_textures": [], "textures": []}


def game_file(p: str) -> Path:
    return refs / normalize_game_path(p)


# ---------- textures ----------
_png_cache: dict[str, Path | None] = {}


def dds_to_png(game_path: str, non_color: bool) -> Path | None:
    key = normalize_game_path(game_path)
    if key in _png_cache:
        return _png_cache[key]
    src = refs / key
    if not src.is_file():
        report["missing_textures"].append(key)
        _png_cache[key] = None
        return None
    data = src.read_bytes()
    info = dds.read_info(data)
    body = data[info.data_offset:]
    rgba = dds.decode_bc1(body, info.width, info.height) if info.fourcc == b"DXT1" else dds.decode_bc3(body, info.width, info.height)
    dst = tex_dir / (src.stem + ".png")
    img = bpy.data.images.new(src.stem, info.width, info.height, alpha=True)
    img.pixels.foreach_set((np.flipud(rgba).astype(np.float32) / 255.0).ravel())
    img.filepath_raw = str(dst)
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)
    report["textures"].append(dst.name)
    _png_cache[key] = dst
    return dst


# ---------- materials ----------
def parse_mtl(path: Path) -> list[dict]:
    root = ET.parse(path).getroot()
    subs = root.find("SubMaterials")
    elems = list(subs) if subs is not None else [root]
    res = []
    for el in elems:
        maps = {}
        for t in el.iter("Texture"):
            if t.get("File") and t.get("Map") != "Environment":
                maps.setdefault(t.get("Map"), t.get("File"))
        res.append({"name": el.get("Name", "mat"), "shader": el.get("Shader", ""),
                    "alpha_test": float(el.get("AlphaTest", "0") or 0), "maps": maps,
                    "opacity": float(el.get("Opacity", "1") or 1),
                    "diffuse": [float(x) for x in (el.get("Diffuse") or "0.8,0.8,0.8").split(",")][:3]})
    return res


def make_material(look: str, sub: dict) -> bpy.types.Material:
    mat = bpy.data.materials.new(f"{look}:{sub['name']}")
    mat.use_nodes = True
    mat["aa_shader"] = sub["shader"]
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Roughness"].default_value = 0.65
    if not sub["maps"]:  # texture-less helper: Cut = the engine's invisible hair/head-hide volume
        alpha = 0.0 if sub["shader"].lower() == "cut" else sub.get("opacity", 1.0)
        bsdf.inputs["Base Color"].default_value = (*sub.get("diffuse", [0.8] * 3), 1)
        bsdf.inputs["Alpha"].default_value = alpha
        mat.diffuse_color = (*sub.get("diffuse", [0.8] * 3), alpha)
        if sub["shader"].lower() == "cut":
            mat["aa_note"] = "Cut shader: invisible in game (hides hair/head). Keep it; do not texture it."
        return mat
    y = 300
    extra_x = -900
    for map_name, game_path in sub["maps"].items():
        non_color = map_name in ("Normalmap", "[1] Custom") or "mask" in game_path.lower()
        png = dds_to_png(game_path, non_color)
        if png is None:
            continue
        node = nt.nodes.new("ShaderNodeTexImage")
        node.image = bpy.data.images.load(str(png), check_existing=True)
        node.label = map_name
        if non_color or map_name == "Normalmap":
            node.image.colorspace_settings.name = "Non-Color"
        node.location = (-600, y)
        y -= 300
        if map_name == "Diffuse":
            nt.links.new(node.outputs["Color"], bsdf.inputs["Base Color"])
            if sub["shader"].lower() == "cut" or sub["alpha_test"] > 0:
                nt.links.new(node.outputs["Alpha"], bsdf.inputs["Alpha"])
                mat.blend_method = "CLIP" if hasattr(mat, "blend_method") else None
                mat.alpha_threshold = max(sub["alpha_test"], 0.3) if hasattr(mat, "alpha_threshold") else 0
        elif map_name == "Normalmap":
            nm = nt.nodes.new("ShaderNodeNormalMap")
            nm.location = (-300, node.location[1])
            nt.links.new(node.outputs["Color"], nm.inputs["Color"])
            nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
        elif map_name == "Specular":
            nt.links.new(node.outputs["Color"], bsdf.inputs["Specular Tint"])
        else:  # masks, SSS, custom maps: kept as labelled, unconnected nodes
            node.location = (extra_x, node.location[1])
    return mat


# ---------- import ----------
def import_look(look: str, chr_path: Path, mtl_path: Path | None, collection: str):
    chr_ = CostumeChr.read_file(chr_path)
    subs = parse_mtl(mtl_path) if mtl_path and mtl_path.is_file() else []
    names = mtl_submaterial_names(mtl_path) if subs else []
    sm = from_chr(chr_, None, names)
    if not subs:
        subs = [{"name": f"mat{i}", "shader": "", "alpha_test": 0, "maps": {}} for i in range(int(sm.face_material.max()) + 1)]
    col = _collection(collection)
    arm = build_armature(look + "_skeleton", chr_.bones, col)
    mats = [make_material(look, s) for s in subs]
    obj = build_mesh(look, sm, col, arm, mats)
    obj["aacm_source"] = str(chr_path)
    obj["aacm_mtl"] = str(mtl_path) if mtl_path else ""
    return obj, arm, col, subs


def collect_looks() -> list[tuple[str, Path, Path | None]]:
    looks, seen = [], set()
    chrs = sorted(p for p in src_dir.glob("*.chr") if "_lod" not in p.stem)
    chrs.sort(key=lambda p: (p.stem != f"{variant}_{code}", p.stem))
    for c in chrs:
        m = c.with_suffix(".mtl")
        pair = (c.name, m.name if m.is_file() else None)
        if pair not in seen:
            seen.add(pair)
            looks.append((c.stem, c, m if m.is_file() else None))
    for cdf in sorted(src_dir.glob("*.cdf")):
        model = ET.parse(cdf).getroot().find("Model")
        if model is None or not model.get("File"):
            continue
        c = game_file(model.get("File"))
        m = game_file(model.get("Material")) if model.get("Material") else c.with_suffix(".mtl")
        if not c.is_file():
            continue
        pair = (c.name, m.name if m.is_file() else None)
        if pair not in seen:
            seen.add(pair)
            name = cdf.stem
            if any(l[0] == name for l in looks):  # e.g. v101.cdf = base mesh + v101 colours, next to v101.chr
                name = f"{cdf.stem}_on_{c.stem.replace(f'{variant}_{code}', 'base') or 'base'}"
            looks.append((name, c, m if m.is_file() else None))
    return looks


bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
looks = collect_looks()
look_objs = []
for i, (look, c, m) in enumerate(looks):
    obj, arm, col, subs = import_look(look, c, m, f"Look: {look}")
    look_objs.append((look, obj, arm, col))
    report["looks"].append({"look": look, "chr": c.name, "mtl": m.name if m else None,
                            "materials": [{"name": s["name"], "shader": s["shader"]} for s in subs],
                            "triangles": len(obj.data.polygons), "vertices": len(obj.data.vertices),
                            "bones": len(arm.data.bones)})

# nude body as a hidden fit reference
nude = refs / folder_rel / "nude" / f"{variant}_nude.chr"
if nude.is_file():
    nobj, narm, ncol, _ = import_look(f"{variant}_nude", nude, nude.with_suffix(".mtl"), "Reference: nude body")
    for o in (nobj, narm):
        o.hide_set(True)
        o.hide_render = True
        o.hide_select = True

# ---------- previews ----------
scene.render.engine = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in {e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items} else "BLENDER_EEVEE"
scene.render.resolution_x, scene.render.resolution_y = 640, 1000
scene.render.film_transparent = True
world = bpy.data.worlds.new("World")
world.use_nodes = True
world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.55, 0.55, 0.6, 1)
world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.9
scene.world = world
sun = bpy.data.objects.new("Key", bpy.data.lights.new("Key", "SUN"))
sun.data.energy = 3.0
sun.rotation_euler = (0.9, 0.2, 0.6)
scene.collection.objects.link(sun)
cam = bpy.data.objects.new("Cam", bpy.data.cameras.new("Cam"))
cam.data.type = "ORTHO"
scene.collection.objects.link(cam)
scene.camera = cam


def frame(obj, yaw_deg):
    import math
    bb = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    lo = Vector((min(v.x for v in bb), min(v.y for v in bb), min(v.z for v in bb)))
    hi = Vector((max(v.x for v in bb), max(v.y for v in bb), max(v.z for v in bb)))
    ctr = (lo + hi) / 2
    h = hi.z - lo.z
    cam.data.ortho_scale = h * 1.08
    a = math.radians(yaw_deg)
    # game models face -Y
    d = Vector((math.sin(a), -math.cos(a), 0))
    cam.location = ctr + d * 6
    cam.rotation_euler = (d * -1).to_track_quat("-Z", "Y").to_euler()


for look, obj, arm, col in look_objs:
    for _, o2, a2, c2 in look_objs:
        for o in (o2, a2):
            o.hide_render = o2 is not obj
    for name, yaw in (("front", 0), ("side", 90), ("back", 180)):
        frame(obj, yaw)
        scene.render.filepath = str(prev_dir / f"{look}_{name}.png")
        bpy.ops.render.render(write_still=True)
    # glTF for the 3D viewer
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    arm.select_set(True)
    bpy.ops.export_scene.gltf(filepath=str(prev_dir / f"{look}.glb"), use_selection=True,
                              export_format="GLB", export_image_format="JPEG", export_jpeg_quality=85,
                              export_animations=False, export_skins=True, export_apply=False)

# leave only the first look visible in the saved file
for i, (look, obj, arm, col) in enumerate(look_objs):
    hide = i > 0
    for o in (obj, arm):
        o.hide_render = hide
    vl = bpy.context.view_layer.layer_collection.children.get(col.name)
    if vl:
        vl.hide_viewport = hide

blend = out / f"{variant}_{code}.blend"
bpy.ops.file.make_paths_relative()
bpy.ops.wm.save_as_mainfile(filepath=str(blend), relative_remap=True)
report["blend"] = blend.name
(out / "kit.json").write_text(json.dumps(report, indent=2))
print("KIT", json.dumps({"code": code, "variant": variant, "looks": [l["look"] for l in report["looks"]],
                          "missing": report["missing_textures"]}))
