"""Renders the P2.4 reference picture: nu_m_sk_library001 with the test normal map, sun from the upper left.
    blender -b out/p2.1/nu_m.blend --python scripts/blender_p2_4_preview.py"""
import math
from pathlib import Path
import bpy

out = Path("out/p2.4").resolve()
obj = bpy.data.objects["nu_m_sk_library001"]
bpy.data.objects["nu_m_nude"].hide_render = True
for o in bpy.data.objects:
    if o.name.endswith("_lod1"):
        o.hide_render = True
mat = obj.data.materials[0]  # the costume submaterial (Illum)
nt = mat.node_tree
bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
bsdf.inputs["Roughness"].default_value = 0.45
img = nt.nodes.new("ShaderNodeTexImage")
img.image = bpy.data.images.load(str(out / "normal_map.png"))
img.image.colorspace_settings.name = "Non-Color"
nmap = nt.nodes.new("ShaderNodeNormalMap")
nmap.space = "TANGENT"; nmap.uv_map = "UVMap"; nmap.inputs["Strength"].default_value = 1.0
nt.links.new(img.outputs["Color"], nmap.inputs["Color"])
nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 24
scene.cycles.use_denoising = False
scene.render.resolution_x, scene.render.resolution_y = 800, 1000
world = bpy.data.worlds.new("w"); scene.world = world
world.use_nodes = True; world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.15
sun_data = bpy.data.lights.new("sun", "SUN"); sun_data.energy = 4.0
sun = bpy.data.objects.new("sun", sun_data); scene.collection.objects.link(sun)
cam_data = bpy.data.cameras.new("cam"); cam_data.type = "ORTHO"; cam_data.ortho_scale = 1.9
cam = bpy.data.objects.new("cam", cam_data); scene.collection.objects.link(cam); scene.camera = cam
for label, cam_loc, cam_rot, sun_rot in (
    ("front", (0, -4, 0.95), (math.radians(90), 0, 0), (math.radians(50), 0, math.radians(-35))),
    ("back", (0, 4, 0.95), (math.radians(90), 0, math.radians(180)), (math.radians(-50), 0, math.radians(35))),
):
    cam.location, cam.rotation_euler = cam_loc, cam_rot
    sun.rotation_euler = sun_rot
    scene.render.filepath = str(out / f"expected_{label}.png")
    bpy.ops.render.render(write_still=True)
print("AACM_RENDERED", out)
