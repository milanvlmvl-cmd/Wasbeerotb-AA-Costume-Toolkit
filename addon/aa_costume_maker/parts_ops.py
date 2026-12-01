"""Phase U3: SH Studio-style Mesh Parts checklist — loose-island detection, live viewport highlight, and non-destructive removal."""

from __future__ import annotations

import json
from collections import defaultdict

import bpy
from bpy.props import BoolProperty, IntProperty, StringProperty

from . import scene_ops, sync

MASK_VGROUP = "AACM_VisibleParts"
MASK_MODIFIER = "AACM_PartsMask"
HIGHLIGHT_OBJ_NAME = "AACM_PartHighlight"
HIGHLIGHT_MAT_NAME = "AACM_PartHighlightMat"


def _clear_highlight() -> None:
    obj = bpy.data.objects.get(HIGHLIGHT_OBJ_NAME)
    if obj is not None:
        me = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if me and me.users == 0:
            bpy.data.meshes.remove(me)


def _get_highlight_material() -> bpy.types.Material:
    mat = bpy.data.materials.get(HIGHLIGHT_MAT_NAME)
    if mat is None:
        mat = bpy.data.materials.new(HIGHLIGHT_MAT_NAME)
        mat.use_nodes = True
        nt = mat.node_tree
        nt.nodes.clear()
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        emit = nt.nodes.new("ShaderNodeEmission")
        emit.inputs["Color"].default_value = (0.15, 0.85, 1.0, 1.0)
        emit.inputs["Strength"].default_value = 2.0
        nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
        mat.diffuse_color = (0.15, 0.85, 1.0, 0.8)
    return mat


def compute_mesh_parts(mesh_obj: bpy.types.Object) -> list[dict]:
    """Decompose `mesh_obj` into connected loose face islands grouped by material slot."""
    me = mesh_obj.data
    n_verts = len(me.vertices)
    n_polys = len(me.polygons)
    if n_verts == 0 or n_polys == 0:
        return []

    # Union-Find over vertices per material slot so distinct material slots never merge
    # Key each vertex by (mat_idx, vert_idx) via flat mapping per material slot
    polys_by_mat: dict[int, list[int]] = defaultdict(list)
    for poly in me.polygons:
        polys_by_mat[int(poly.material_index)].append(poly.index)

    parts: list[dict] = []
    for mat_idx, poly_indices in sorted(polys_by_mat.items()):
        mat = me.materials[mat_idx] if mat_idx < len(me.materials) else None
        mat_name = mat.name if mat else f"slot_{mat_idx}"
        is_skin = bool(mat and (mat.get("aacm_locked_skin") or mat_name.lower().startswith("skin")))

        parent: dict[int, int] = {}

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a: int, b: int) -> None:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        for pi in poly_indices:
            verts = me.polygons[pi].vertices
            v0 = int(verts[0])
            if v0 not in parent:
                parent[v0] = v0
            for v in verts[1:]:
                vi = int(v)
                if vi not in parent:
                    parent[vi] = vi
                union(v0, vi)

        comp_polys: dict[int, list[int]] = defaultdict(list)
        comp_verts: dict[int, set[int]] = defaultdict(set)
        for pi in poly_indices:
            verts = me.polygons[pi].vertices
            root = find(int(verts[0]))
            comp_polys[root].append(pi)
            for v in verts:
                comp_verts[root].add(int(v))

        for root, plist in comp_polys.items():
            parts.append({
                "mat_idx": mat_idx,
                "mat_name": mat_name,
                "is_skin": is_skin,
                "poly_count": len(plist),
                "vert_indices": sorted(comp_verts[root]),
                "poly_indices": plist,
            })

    # Sort largest first so Main Body is always at the top
    parts.sort(key=lambda d: (d["is_skin"], -d["poly_count"]))
    for idx, part in enumerate(parts):
        part["part_id"] = idx
        if part["is_skin"]:
            part["label"] = f"Skin ({part['mat_name']} · {part['poly_count']} tris)"
        elif idx == 0:
            part["label"] = f"Main Piece ({part['mat_name']} · {part['poly_count']} tris)"
        else:
            part["label"] = f"Part {idx + 1} ({part['mat_name']} · {part['poly_count']} tris)"
    return parts


def apply_parts_visibility_mask(mesh_obj: bpy.types.Object, scene) -> int:
    """Apply non-destructive MASK modifier hiding any unchecked parts. Returns hidden part count."""
    p = scene.aacm
    raw = mesh_obj.get("aacm_parts_data")
    if not raw:
        return 0
    try:
        parts_data = json.loads(raw)
    except Exception:
        return 0

    visible_ids = {item.part_id for item in p.mesh_parts if item.visible}
    hidden_count = sum(1 for item in p.mesh_parts if not item.visible)

    mod = mesh_obj.modifiers.get(MASK_MODIFIER)
    if hidden_count == 0:
        if mod is not None:
            mesh_obj.modifiers.remove(mod)
        vg = mesh_obj.vertex_groups.get(MASK_VGROUP)
        if vg is not None:
            mesh_obj.vertex_groups.remove(vg)
        return 0

    visible_verts: set[int] = set()
    for part in parts_data:
        if part["part_id"] in visible_ids:
            visible_verts.update(part["vert_indices"])

    vg = mesh_obj.vertex_groups.get(MASK_VGROUP)
    if vg is not None:
        mesh_obj.vertex_groups.remove(vg)
    vg = mesh_obj.vertex_groups.new(name=MASK_VGROUP)
    if visible_verts:
        vg.add(sorted(visible_verts), 1.0, "REPLACE")

    if mod is None:
        mod = mesh_obj.modifiers.new(name=MASK_MODIFIER, type="MASK")
    mod.mode = "VERTEX_GROUP"
    mod.vertex_group = MASK_VGROUP
    mod.invert_vertex_group = False
    mod.show_viewport = True
    mod.show_render = True
    return hidden_count


def highlight_part_in_viewport(mesh_obj: bpy.types.Object, part_id: int) -> bool:
    """Create a bright temporary wireframe ghost over `part_id` so the user sees which piece it is."""
    _clear_highlight()
    raw = mesh_obj.get("aacm_parts_data")
    if not raw:
        return False
    try:
        parts_data = json.loads(raw)
    except Exception:
        return False

    target = next((d for d in parts_data if d["part_id"] == part_id), None)
    if target is None:
        return False

    me = mesh_obj.data
    old_to_new: dict[int, int] = {}
    coords: list[tuple[float, float, float]] = []
    faces: list[tuple[int, ...]] = []
    for pi in target["poly_indices"]:
        poly = me.polygons[pi]
        face_vs = []
        for vi in poly.vertices:
            vi = int(vi)
            if vi not in old_to_new:
                old_to_new[vi] = len(coords)
                v = me.vertices[vi]
                # Tiny 1.5mm push along normal so highlight never z-fights
                co = v.co + v.normal * 0.0015
                coords.append((float(co.x), float(co.y), float(co.z)))
            face_vs.append(old_to_new[vi])
        faces.append(tuple(face_vs))

    hl_me = bpy.data.meshes.new(HIGHLIGHT_OBJ_NAME)
    hl_me.from_pydata(coords, [], faces)
    hl_me.materials.append(_get_highlight_material())
    hl_me.update()

    hl_obj = bpy.data.objects.new(HIGHLIGHT_OBJ_NAME, hl_me)
    hl_obj.matrix_world = mesh_obj.matrix_world.copy()
    hl_obj.display_type = "WIRE"
    hl_obj.show_in_front = True
    hl_obj.hide_select = True
    hl_obj.hide_render = True
    hl_obj["aacm_part_highlight"] = True

    ref_col = bpy.data.collections.get("AA Reference") or bpy.context.scene.collection
    ref_col.objects.link(hl_obj)
    return True


def on_part_visible_changed(self, context):
    if sync.is_syncing() or not context or not getattr(context, "scene", None):
        return
    mesh_obj = scene_ops.find_scene_costume_mesh()
    if mesh_obj is not None:
        hidden = apply_parts_visibility_mask(mesh_obj, context.scene)
        context.scene.aacm.last_status = (
            f"{hidden} mesh part(s) hidden (will be removed on export)" if hidden else "All mesh parts visible"
        )


def on_active_part_index_changed(self, context):
    if sync.is_syncing() or not context or not getattr(context, "scene", None):
        return
    if getattr(bpy.app, "background", False):
        return
    p = context.scene.aacm
    mesh_obj = scene_ops.find_scene_costume_mesh()
    if mesh_obj is None or not (0 <= p.active_part_index < len(p.mesh_parts)):
        _clear_highlight()
        return
    item = p.mesh_parts[p.active_part_index]
    if item.visible:
        highlight_part_in_viewport(mesh_obj, item.part_id)
    else:
        _clear_highlight()


class AACM_UL_mesh_parts(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        vis_icon = "HIDE_OFF" if item.visible else "HIDE_ON"
        if item.is_skin:
            row.prop(item, "visible", text="", icon="LOCKED" if item.visible else "UNLOCKED", emboss=False)
        else:
            row.prop(item, "visible", text="", icon=vis_icon, emboss=False)
        sub = row.row()
        sub.enabled = item.visible
        sub.label(text=item.label)


class AACM_OT_scan_mesh_parts(bpy.types.Operator):
    bl_idname = "aacm.scan_mesh_parts"
    bl_label = "Scan Mesh Parts"
    bl_description = "List all loose pieces on the active costume mesh so you can highlight or remove parts like SH Studio"

    def execute(self, context):
        scene = context.scene
        p = scene.aacm
        mesh_obj = scene_ops.find_scene_costume_mesh()
        if mesh_obj is None:
            self.report({"WARNING"}, "No costume mesh found in scene")
            return {"CANCELLED"}

        _clear_highlight()
        parts = compute_mesh_parts(mesh_obj)
        mesh_obj["aacm_parts_data"] = json.dumps(parts)

        with sync.suppress_sync():
            p.mesh_parts.clear()
            for part in parts:
                row = p.mesh_parts.add()
                row.part_id = part["part_id"]
                row.label = part["label"]
                row.mat_name = part["mat_name"]
                row.poly_count = part["poly_count"]
                row.is_skin = part["is_skin"]
                row.visible = True
            p.active_part_index = 0

        apply_parts_visibility_mask(mesh_obj, scene)
        p.last_status = f"Found {len(parts)} mesh part(s)"
        self.report({"INFO"}, f"Found {len(parts)} mesh parts on {mesh_obj.name}")
        return {"FINISHED"}


class AACM_OT_restore_all_parts(bpy.types.Operator):
    bl_idname = "aacm.restore_all_parts"
    bl_label = "Restore All Parts"
    bl_description = "Make all hidden/removed mesh parts visible again"

    def execute(self, context):
        scene = context.scene
        p = scene.aacm
        with sync.suppress_sync():
            for item in p.mesh_parts:
                item.visible = True
        mesh_obj = scene_ops.find_scene_costume_mesh()
        if mesh_obj is not None:
            apply_parts_visibility_mask(mesh_obj, scene)
        _clear_highlight()
        p.last_status = "Restored all mesh parts"
        self.report({"INFO"}, "All mesh parts restored")
        return {"FINISHED"}


class AACM_OT_clear_part_highlight(bpy.types.Operator):
    bl_idname = "aacm.clear_part_highlight"
    bl_label = "Clear Highlight"
    bl_description = "Remove the temporary cyan highlight overlay from the viewport"

    def execute(self, context):
        _clear_highlight()
        return {"FINISHED"}


CLASSES = (
    AACM_UL_mesh_parts,
    AACM_OT_scan_mesh_parts,
    AACM_OT_restore_all_parts,
    AACM_OT_clear_part_highlight,
)
