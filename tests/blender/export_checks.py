"""Runs inside Blender (see tests/test_blender.py). Prints one JSON line: AACM_RESULT {...}."""
import json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

import bmesh
import bpy
import numpy as np

from aacm.blender.exporter import ExportError, export_object

res = {}


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def cube(smooth=False, materials=1):
    bpy.ops.mesh.primitive_cube_add(size=2)
    obj = bpy.context.active_object
    for i in range(materials):
        obj.data.materials.append(bpy.data.materials.new(f"m{i}"))
    if materials > 1:
        obj.data.polygons[0].material_index = 1
    if smooth:
        bpy.ops.object.shade_smooth()
    g = obj.vertex_groups.new(name="Bip01")
    g.add(list(range(len(obj.data.vertices))), 1.0, "REPLACE")
    return obj


def independent_count(obj):
    """Unique (vertex, uv, normal, material) corners, computed with bmesh on a triangulated copy."""
    me = obj.data.copy()
    bm = bmesh.new(); bm.from_mesh(me)
    bmesh.ops.triangulate(bm, faces=bm.faces[:]); bm.to_mesh(me); bm.free()
    uv = me.uv_layers.active.data
    keys = set()
    for p in me.polygons:
        for li in p.loop_indices:
            n = me.corner_normals[li].vector
            keys.add((me.loops[li].vertex_index, round(uv[li].uv[0], 6), round(uv[li].uv[1], 6),
                      round(n.x, 5), round(n.y, 5), round(n.z, 5), p.material_index))
    bpy.data.meshes.remove(me)
    return len(keys)


# 1. Flat cube: 6 faces x 4 corners
fresh(); o = cube()
m, rep = export_object(o, ["Bip01"])
res["flat_cube"] = {"welded": rep["welded_vertices"], "render": rep["render_vertices"], "tris": rep["triangles"],
                    "independent": independent_count(o)}

# 2. Smooth cube: splits only at UV seams
fresh(); o = cube(smooth=True)
m, rep = export_object(o, ["Bip01"])
res["smooth_cube"] = {"render": rep["render_vertices"], "independent": independent_count(o)}

# 3. Two materials: render vertices are duplicated where materials meet, and grouped per material
fresh(); o = cube(smooth=True, materials=2)
m, rep = export_object(o, ["Bip01"])
res["two_materials"] = {"render": rep["render_vertices"], "independent": independent_count(o),
                        "tri_materials": np.bincount(m.tri_material).tolist(),
                        "grouped": bool((np.diff(m.rv_material) >= 0).all())}

# 4. Subdivided smooth sphere: tangents orthogonal to normals, unit length
fresh(); bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=12); o = bpy.context.active_object
bpy.ops.object.shade_smooth(); o.data.materials.append(bpy.data.materials.new("m"))
o.vertex_groups.new(name="Bip01").add(list(range(len(o.data.vertices))), 1.0, "REPLACE")
m, rep = export_object(o, ["Bip01"])
t, n = m.rv_tangent[:, :3], m.rv_normal
res["sphere"] = {"render": rep["render_vertices"], "independent": independent_count(o),
                 "max_t_dot_n": float(np.abs((t * n).sum(1)).max()),
                 "tangent_len": [float(np.linalg.norm(t, axis=1).min()), float(np.linalg.norm(t, axis=1).max())],
                 "signs": sorted(set(np.round(m.rv_tangent[:, 3]).astype(int).tolist()))}

# 5. Weights: 6 groups -> top 4, an unknown group is ignored, a tiny weight is pruned
fresh(); o = cube()
names = ["Bip01", "A", "B", "C", "D", "E"]
o.vertex_groups["Bip01"].add([0], 0.0005, "REPLACE")
for i, nme in enumerate(names[1:], start=1):
    o.vertex_groups.new(name=nme).add([0], 0.1 * i, "REPLACE")
o.vertex_groups.new(name="not_a_bone").add([0], 0.9, "REPLACE")
m, rep = export_object(o, names)
res["weights"] = {"v0_bones": [names[i] for i in m.weight_bones[0]], "v0_weights": np.round(m.weights[0], 4).tolist(),
                  "over_4": rep["vertices_over_4_weights"], "ignored": rep["ignored_vertex_groups"]}

# 6. Unweighted vertex is an error
fresh(); o = cube(); o.vertex_groups["Bip01"].remove([3])
try:
    export_object(o, ["Bip01"]); res["unweighted_error"] = None
except ExportError as e:
    res["unweighted_error"] = str(e)

# 7. Armature modifier is ignored (bind pose exported)
fresh(); o = cube()
bpy.ops.object.armature_add(); arm = bpy.context.active_object; arm.data.bones[0].name = "Bip01"
mod = o.modifiers.new("Armature", "ARMATURE"); mod.object = arm
arm.pose.bones["Bip01"].location = (0, 3, 0)
bpy.context.view_layer.update()
m, rep = export_object(o, ["Bip01"])
res["armature_ignored"] = float(np.abs(m.positions).max())

print("AACM_RESULT " + json.dumps(res))
