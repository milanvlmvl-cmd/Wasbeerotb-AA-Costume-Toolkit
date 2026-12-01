"""Headless Blender decimation script for P4.3 LOD generation.

Usage:
  blender -b --factory-startup --python src/aacm/blender/decimate.py -- <in.npz> <ratio:out.npz> [...]

Builds a Blender mesh from the input ExportMesh (.npz), applies Blender's Collapse Decimate modifier at each
requested ratio (preserving UVs, material slots, and bone weights), and exports each LOD via aacm.blender.exporter.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Ensure src/ is importable inside Blender's system Python
SRC_DIR = str(Path(__file__).resolve().parents[2])
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import bpy
import numpy as np

from aacm.blender.exporter import export_object
from aacm.exportdata import ExportMesh


def _build_blender_object(mesh: ExportMesh, name: str = "AACM_LOD_SRC") -> bpy.types.Object:
    me = bpy.data.meshes.new(name)
    verts = mesh.positions.tolist()
    faces = mesh.rv_vertex[mesh.triangles].tolist()
    me.from_pydata(verts, [], faces)

    # Material slots in exact original order
    for mname in mesh.material_names:
        mat = bpy.data.materials.get(mname) or bpy.data.materials.new(mname)
        me.materials.append(mat)
    for poly, mi in zip(me.polygons, mesh.tri_material.tolist()):
        poly.material_index = mi
        poly.use_smooth = True

    # UV layer (flip v back to Blender's bottom-up convention)
    uv_layer = me.uv_layers.new(name="UVMap")
    tri_rvs = mesh.triangles.ravel()
    uvs = mesh.rv_uv[tri_rvs].copy()
    uvs[:, 1] = 1.0 - uvs[:, 1]
    uv_layer.data.foreach_set("uv", uvs.ravel().tolist())
    me.update()

    obj = bpy.data.objects.new(name, me)
    bpy.context.collection.objects.link(obj)

    # Vertex groups for bone weights
    groups = [obj.vertex_groups.new(name=bn) for bn in mesh.bone_names]
    for vi in range(len(mesh.positions)):
        for k in range(4):
            w = float(mesh.weights[vi, k])
            if w > 1e-6:
                bi = int(mesh.weight_bones[vi, k])
                if 0 <= bi < len(groups):
                    groups[bi].add([vi], w, "REPLACE")
    return obj


def _decimate_one(src_obj: bpy.types.Object, bone_names: list[str], ratio: float) -> ExportMesh:
    obj = src_obj.copy()
    obj.data = src_obj.data.copy()
    bpy.context.collection.objects.link(obj)
    try:
        dec = obj.modifiers.new("Decimate", "DECIMATE")
        dec.decimate_type = "COLLAPSE"
        dec.ratio = float(ratio)
        dec.use_collapse_triangulate = True

        # Transfer weights from original mesh for any vertex that lost all weights during collapse
        depsgraph = bpy.context.evaluated_depsgraph_get()
        depsgraph.update()
        eval_obj = obj.evaluated_get(depsgraph)
        me_eval = bpy.data.meshes.new_from_object(eval_obj, preserve_all_data_layers=True, depsgraph=depsgraph)
        has_unweighted = any(sum(g.weight for g in v.groups) <= 1e-6 for v in me_eval.vertices)
        bpy.data.meshes.remove(me_eval)
        if has_unweighted:
            dt = obj.modifiers.new("TransferWeights", "DATA_TRANSFER")
            dt.object = src_obj
            dt.use_vert_data = True
            dt.data_types_verts = {"VGROUP_WEIGHTS"}
            dt.vert_mapping = "POLYINTERP_NEAREST"

        em, _ = export_object(obj, bone_names)
        return em
    finally:
        me = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(me)


def main(argv: list[str]) -> int:
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    if len(argv) < 2:
        raise SystemExit("usage: decimate.py -- <in.npz> <ratio:out.npz> [...]")
    in_path = Path(argv[0])
    specs = []
    for item in argv[1:]:
        r_str, out_str = item.split(":", 1)
        specs.append((float(r_str), Path(out_str)))

    src_mesh = ExportMesh.load(in_path)
    src_obj = _build_blender_object(src_mesh)
    for ratio, out_path in specs:
        lod_mesh = _decimate_one(src_obj, src_mesh.bone_names, ratio)
        lod_mesh.save(out_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
