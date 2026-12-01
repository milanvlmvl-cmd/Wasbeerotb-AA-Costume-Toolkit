"""Imports .chr files into Blender with our own reader (runs inside Blender; needs bpy).

The armature keeps every bone's exact bind matrix as a custom property ("aacm_bone_to_world"), so an export
never depends on how Blender stores bone rolls. Bone names keep their spaces.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

from aacm.chr import CostumeChr
from aacm.chunks import CompiledBones
from aacm.meshdata import SkinnedMesh, from_chr, mtl_submaterial_names
from aacm.refs import normalize_game_path

DEFAULT_BONE_LENGTH = 0.04


def _collection(name: str) -> bpy.types.Collection:
    col = bpy.data.collections.get(name) or bpy.data.collections.new(name)
    if col.name not in bpy.context.scene.collection.children:
        bpy.context.scene.collection.children.link(col)
    return col


def build_armature(name: str, bones: CompiledBones, collection: bpy.types.Collection) -> bpy.types.Object:
    arm = bpy.data.armatures.new(name)
    obj = bpy.data.objects.new(name, arm)
    collection.objects.link(obj)
    arm.display_type = "STICK"
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")

    names, parents = bones.names, bones.parents
    m = bones.bones["bone_to_world"].astype(np.float64)
    heads = m[:, :, 3]
    kids: dict[int, list[int]] = {}
    for i, p in enumerate(parents):
        if p is not None:
            kids.setdefault(p, []).append(i)
    edit = []
    for i, name_ in enumerate(names):
        rot = m[i, :, :3]
        # Blender bones point along local Y; CryEngine bones along local X. Columns (Z, X, Y) keep det +1.
        x_b, y_b, z_b = rot[:, 2], rot[:, 0], rot[:, 1]
        length = DEFAULT_BONE_LENGTH
        for k in kids.get(i, []):
            along = float(np.dot(heads[k] - heads[i], y_b))
            if along > 0.005:
                length = along
                break
        eb = arm.edit_bones.new(name_)
        eb.head = Vector(heads[i])
        eb.tail = Vector(heads[i] + y_b * length)
        mat = Matrix((tuple(x_b) + (0,), tuple(y_b) + (0,), tuple(z_b) + (0,), (0, 0, 0, 1))).transposed()
        mat.translation = Vector(heads[i])
        eb.matrix = mat
        eb.length = length
        edit.append(eb)
    for i, p in enumerate(parents):
        if p is not None:
            edit[i].parent = edit[p]
    bpy.ops.object.mode_set(mode="OBJECT")
    for i, name_ in enumerate(names):
        arm.bones[name_]["aacm_bone_to_world"] = [float(x) for x in m[i].ravel()]
        arm.bones[name_]["aacm_index"] = i
    obj["aacm_bone_count"] = len(names)
    return obj


def _texture_for(mtl_path: Path, refs_root: Path, sub_index: int) -> Path | None:
    root = ET.parse(mtl_path).getroot()
    subs = root.find("SubMaterials")
    if subs is None or sub_index >= len(subs):
        return None
    for tex in subs[sub_index].iter("Texture"):
        if tex.get("Map") == "Diffuse" and tex.get("File"):
            p = refs_root / normalize_game_path(tex.get("File"))
            return p if p.exists() else None
    return None


def build_materials(names: list[str], mtl_path: Path | None, refs_root: Path | None) -> list[bpy.types.Material]:
    mats = []
    for i, n in enumerate(names):
        mat = bpy.data.materials.new(n)
        mat.use_nodes = True
        tex = _texture_for(mtl_path, refs_root, i) if mtl_path and refs_root else None
        if tex is not None:
            nodes = mat.node_tree.nodes
            bsdf = next(nd for nd in nodes if nd.type == "BSDF_PRINCIPLED")
            img = nodes.new("ShaderNodeTexImage")
            img.image = bpy.data.images.load(str(tex), check_existing=True)
            mat.node_tree.links.new(img.outputs["Color"], bsdf.inputs["Base Color"])
            mat["aacm_diffuse"] = str(tex)
        mats.append(mat)
    return mats


def build_mesh(name: str, sm: SkinnedMesh, collection: bpy.types.Collection,
               armature: bpy.types.Object | None = None,
               materials: list[bpy.types.Material] | None = None) -> bpy.types.Object:
    me = bpy.data.meshes.new(name)
    me.from_pydata(sm.positions.tolist(), [], sm.faces.tolist())
    uv = sm.loop_uv.reshape(-1, 2).copy()
    uv[:, 1] = 1.0 - uv[:, 1]  # game v runs down the image, Blender's up
    layer = me.uv_layers.new(name="UVMap")
    layer.data.foreach_set("uv", uv.ravel())
    me.polygons.foreach_set("material_index", sm.face_material.astype(np.int32))
    me.polygons.foreach_set("use_smooth", np.ones(len(sm.faces), dtype=bool))
    me.normals_split_custom_set(sm.loop_normal.reshape(-1, 3).tolist())
    me.update()

    obj = bpy.data.objects.new(name, me)
    collection.objects.link(obj)
    for mat in materials or []:
        me.materials.append(mat)
    for bone, (ids, ws) in sorted(sm.vertex_groups().items()):
        vg = obj.vertex_groups.new(name=bone)
        for v, w in zip(ids.tolist(), ws.tolist()):
            vg.add([v], w, "REPLACE")
    if armature is not None:
        obj.parent = armature
        mod = obj.modifiers.new("Armature", "ARMATURE")
        mod.object = armature
    return obj


def import_chr(path, name: str | None = None, bone_names: list[str] | None = None, with_armature: bool = True,
               refs_root=None, collection: str = "AA Reference") -> tuple[bpy.types.Object, bpy.types.Object | None]:
    """Imports one .chr (mesh + optional armature). LOD files need `bone_names` from their LOD0."""
    path = Path(path)
    chr_ = CostumeChr.read_file(path)
    mtl = path.with_suffix(".mtl") if path.with_suffix(".mtl").exists() else None
    if mtl is None and "_lod" in path.stem:
        guess = path.with_name(path.stem.split("_lod")[0] + ".mtl")
        mtl = guess if guess.exists() else None
    mat_names = mtl_submaterial_names(mtl) if mtl else []
    sm = from_chr(chr_, bone_names, mat_names)
    if not mat_names:
        mat_names = [f"mat{i}" for i in range(int(sm.face_material.max()) + 1)]
    col = _collection(collection)
    name = name or path.stem
    arm = None
    if with_armature and chr_.bones is not None:
        arm = build_armature(name + "_skeleton", chr_.bones, col)
    mats = build_materials(mat_names, mtl, Path(refs_root) if refs_root else None)
    obj = build_mesh(name, sm, col, arm, mats)
    obj["aacm_source"] = str(path)
    return obj, arm
