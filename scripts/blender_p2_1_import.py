"""P2.1 check, run inside Blender:
    blender -b --python scripts/blender_p2_1_import.py -- <variant e.g. nu_m> [target 1.2]
Imports the race's nude body and the sk_library001 donor with our reader, saves out/p2.1/<variant>.blend,
renders front/side previews and prints the checks as JSON."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import bpy
import numpy as np
from mathutils.kdtree import KDTree

from aacm import config
from aacm.blender.importer import import_chr
from aacm.chr import CostumeChr
from aacm.chunkfile import ChunkFile
from aacm.targets import Variant

args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
prefix = args[0] if args else "nu_m"
target = args[1] if len(args) > 1 else "1.2"
v = Variant(*prefix.split("_"))
refs = config.refs_dir() / target
out = Path("out/p2.1"); out.mkdir(parents=True, exist_ok=True)

bpy.ops.wm.read_factory_settings(use_empty=True)
nude_path = refs / v.folder / "nude" / f"{prefix}_nude.chr"
donor_path = refs / v.folder / "costume" / f"{prefix}_sk_library001" / f"{prefix}_sk_library001.chr"
base = CostumeChr(ChunkFile.read_file(refs / v.folder / "nude" / f"{prefix}_base.chr")).bones

nude, nude_arm = import_chr(nude_path, f"{prefix}_nude", refs_root=refs)
donor, donor_arm = import_chr(donor_path, f"{prefix}_sk_library001", refs_root=refs)
lod1_path = donor_path.with_name(donor_path.stem + "_lod1.chr")
if lod1_path.exists():  # wa_m_sk_library001 ships without LODs
    lod1, _ = import_chr(lod1_path, f"{prefix}_sk_library001_lod1",
                         bone_names=list(donor_arm.data.bones.keys()), with_armature=False, refs_root=refs)
    lod1.hide_render = True

# Checks
checks = {"variant": prefix, "target": target}
bnames = [b.name for b in donor_arm.data.bones]
checks["bones"] = len(bnames)
checks["bone_names_missing_from_base"] = [n for n in bnames if n not in base.names]
checks["bone_names_with_spaces"] = sum(" " in n for n in bnames)
checks["vertex_groups_not_bones"] = [g.name for g in donor.vertex_groups if g.name not in bnames]

src = CostumeChr.read_file(donor_path).skin_vertices.verts["pos"]
co = np.zeros(len(donor.data.vertices) * 3); donor.data.vertices.foreach_get("co", co)
checks["max_position_error_m"] = float(np.abs(co.reshape(-1, 3) - src).max())

# Does the costume's exposed skin sit on the nude body?
kd = KDTree(len(nude.data.vertices))
for i, vert in enumerate(nude.data.vertices):
    kd.insert(vert.co, i)
kd.balance()
skin_slot = next((i for i, m in enumerate(donor.data.materials) if m.name.lower().startswith("skin")), None)
skin_verts = {lv for p in donor.data.polygons if p.material_index == skin_slot for lv in p.vertices}
d = np.array([kd.find(donor.data.vertices[i].co)[2] for i in skin_verts])
checks["skin_to_nude_distance_m"] = {"median": round(float(np.median(d)), 4), "p95": round(float(np.percentile(d, 95)), 4),
                                     "count": int(len(d))}
# Armature vs mesh: the donor's skin verts vs the bones they are weighted to
heads = {b.name: b.head_local for b in donor_arm.data.bones}
pelvis = heads["Bip01 Pelvis"]
checks["pelvis_height_m"] = round(pelvis.z, 3)
checks["mesh_height_m"] = round(float(co.reshape(-1, 3)[:, 2].max()), 3)

bpy.ops.wm.save_as_mainfile(filepath=str((out / f"{prefix}.blend").resolve()))

# Previews (Workbench, textured)
scene = bpy.context.scene
scene.render.engine = "BLENDER_WORKBENCH"
scene.display.shading.color_type = "TEXTURE"
scene.display.shading.light = "STUDIO"
scene.render.resolution_x, scene.render.resolution_y = 900, 1100
scene.render.film_transparent = False
nude.location.x = 0.8  # side by side: body on the right
cam_data = bpy.data.cameras.new("cam"); cam_data.type = "ORTHO"; cam_data.ortho_scale = 2.4
cam = bpy.data.objects.new("cam", cam_data); scene.collection.objects.link(cam); scene.camera = cam
for label, loc, rot in (("front", (0.4, -4, 0.9), (1.5708, 0, 0)), ("back", (0.4, 4, 0.9), (1.5708, 0, 3.1416))):
    cam.location, cam.rotation_euler = loc, rot
    scene.render.filepath = str((out / f"{prefix}_{label}.png").resolve())
    bpy.ops.render.render(write_still=True)
nude.location.x = 0.0
print("AACM_CHECKS " + json.dumps(checks))
