"""Exports a Blender mesh object to an ExportMesh (runs inside Blender; needs bpy).

The mesh is evaluated with every modifier except Armature (so the bind pose is exported), triangulated on a
copy, and MikkTSpace tangents are taken from Blender's own `calc_tangents`, so a normal map baked in Blender
matches what the game sees.
"""

from __future__ import annotations

import bmesh
import bpy
import numpy as np

from aacm.exportdata import ExportMesh, clean_weights, split_corners


class ExportError(ValueError):
    pass


def _evaluated_mesh(obj: bpy.types.Object) -> bpy.types.Mesh:
    disabled = []
    for mod in obj.modifiers:
        if mod.type == "ARMATURE" and mod.show_viewport:
            mod.show_viewport = False
            disabled.append(mod)
    try:
        depsgraph = bpy.context.evaluated_depsgraph_get()
        depsgraph.update()
        eval_obj = obj.evaluated_get(depsgraph)
        me = bpy.data.meshes.new_from_object(eval_obj, preserve_all_data_layers=True, depsgraph=depsgraph)
    finally:
        for mod in disabled:
            mod.show_viewport = True
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.triangulate(bm, faces=bm.faces[:], quad_method="BEAUTY", ngon_method="BEAUTY")
    bm.to_mesh(me)
    bm.free()
    return me


def export_object(obj: bpy.types.Object, bone_names: list[str], uv_map: str | None = None) -> tuple[ExportMesh, dict]:
    """Returns (mesh, report). `bone_names` is the skeleton the weights refer to (e.g. the donor's)."""
    if obj.type != "MESH":
        raise ExportError(f"{obj.name} is not a mesh")
    me = _evaluated_mesh(obj)
    try:
        if len(me.uv_layers) == 0:
            raise ExportError(f"{obj.name} has no UV map")
        if len(me.uv_layers) > 1 and uv_map is None:
            raise ExportError(f"{obj.name} has {len(me.uv_layers)} UV maps; the game uses exactly one")
        uv_name = uv_map or me.uv_layers[0].name
        me.calc_tangents(uvmap=uv_name)
        n_loops, n_tris, n_verts = len(me.loops), len(me.polygons), len(me.vertices)

        corner_vertex = np.zeros(n_loops, np.int64)
        me.loops.foreach_get("vertex_index", corner_vertex)
        uv = np.zeros(n_loops * 2)
        me.uv_layers[uv_name].data.foreach_get("uv", uv)
        uv = uv.reshape(-1, 2)
        uv[:, 1] = 1.0 - uv[:, 1]  # back to game convention
        normal = np.zeros(n_loops * 3)
        me.corner_normals.foreach_get("vector", normal)
        normal = normal.reshape(-1, 3)
        tangent = np.zeros(n_loops * 3)
        me.loops.foreach_get("tangent", tangent)
        sign = np.zeros(n_loops)
        me.loops.foreach_get("bitangent_sign", sign)
        tangent4 = np.concatenate([tangent.reshape(-1, 3), sign[:, None]], axis=1)
        poly_mat = np.zeros(n_tris, np.int64)
        me.polygons.foreach_get("material_index", poly_mat)
        loop_start = np.zeros(n_tris, np.int64)
        me.polygons.foreach_get("loop_start", loop_start)
        tri_loops = loop_start[:, None] + np.arange(3)[None, :]
        corner_material = np.repeat(poly_mat, 3)[np.argsort(tri_loops.ravel())]  # loops are stored in order
        positions = np.zeros(n_verts * 3)
        me.vertices.foreach_get("co", positions)
        positions = positions.reshape(-1, 3)

        # Weights from vertex groups that name a bone. Other groups are ignored (and reported).
        index_of = {n: i for i, n in enumerate(bone_names)}
        group_bone = {g.index: index_of.get(g.name) for g in obj.vertex_groups}
        ignored = sorted(g.name for g in obj.vertex_groups if g.name not in index_of)
        raw_ids = np.zeros((n_verts, 8), np.int64)
        raw_w = np.zeros((n_verts, 8))
        too_many = 0
        for v in me.vertices:
            infl = sorted(((g.weight, group_bone[g.group]) for g in v.groups
                           if group_bone.get(g.group) is not None and g.weight > 0), reverse=True)
            if len(infl) > 4:
                too_many += 1
            for slot, (w, b) in enumerate(infl[:8]):
                raw_ids[v.index, slot], raw_w[v.index, slot] = b, w
        unweighted = np.nonzero(raw_w.sum(1) <= 0)[0]
        if len(unweighted):
            raise ExportError(f"{len(unweighted)} vertices have no bone weight (first: {unweighted[:10].tolist()})")
        ids, weights, dropped = clean_weights(raw_ids, raw_w)

        # Group triangles by material, then split corners into render vertices.
        tri_order = np.argsort(poly_mat, kind="stable")
        loops_sorted = tri_loops[tri_order].ravel()
        rv_of_corner, first = split_corners(corner_vertex[loops_sorted], uv[loops_sorted], normal[loops_sorted],
                                            tangent4[loops_sorted], corner_material[loops_sorted])
        corners = loops_sorted[first]
        mesh = ExportMesh(
            positions=positions, weight_bones=ids, weights=weights, bone_names=list(bone_names),
            rv_vertex=corner_vertex[corners], rv_uv=uv[corners], rv_normal=normal[corners],
            rv_tangent=tangent4[corners], rv_material=corner_material[corners],
            triangles=rv_of_corner.reshape(-1, 3), tri_material=poly_mat[tri_order],
            material_names=[m.name if m else f"mat{i}" for i, m in enumerate(obj.data.materials)],
        )
        report = {
            "object": obj.name, "welded_vertices": n_verts, "render_vertices": len(mesh.rv_vertex),
            "triangles": n_tris, "vertices_over_4_weights": too_many,
            "vertices_lost_over_10pct_weight": int((dropped > 0.10).sum()), "ignored_vertex_groups": ignored,
        }
        problems = mesh.check()
        if problems:
            raise ExportError("; ".join(problems))
        return mesh, report
    finally:
        bpy.data.meshes.remove(me)
