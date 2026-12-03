"""P5.14 Same-Gender Auto-Fit Across Races (Decision D7) and Batch Export Scene Variants."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import bpy
import numpy as np
from bpy.props import StringProperty

from . import cli_bridge, common, scene_ops, sync


def _parse_variant(variant: str) -> tuple[str, str]:
    if "_" not in variant:
        raise ValueError(f"Invalid variant prefix: {variant!r}")
    race, gender = variant.split("_", 1)
    if race not in scene_ops.RACE_FOLDERS or gender not in scene_ops.GENDER_FOLDERS:
        raise ValueError(f"Unknown variant prefix: {variant!r}")
    return race, gender


def _target_for_race(race: str, default_target: str) -> str:
    return "aac35" if race in ("dw", "wa") else default_target


def _bone_matrices(bones) -> dict[str, np.ndarray]:
    """Build 4x4 bone-to-world matrices keyed by bone name from CompiledBones."""
    mats: dict[str, np.ndarray] = {}
    m34 = bones.bones["bone_to_world"].astype(np.float64)
    for name, mat34 in zip(bones.names, m34):
        m44 = np.eye(4, dtype=np.float64)
        m44[:3, :] = mat34
        mats[name] = m44
    return mats


def _parent_name_map(bones) -> dict[str, str | None]:
    names = bones.names
    parents = bones.parents
    return {
        names[i]: (names[p] if p is not None else None)
        for i, p in enumerate(parents)
    }


def _nearest_ancestor(name: str, valid: set[str], parent_map: dict[str, str | None]) -> str | None:
    seen: set[str] = set()
    cur = parent_map.get(name)
    while cur is not None and cur not in seen:
        seen.add(cur)
        if cur in valid:
            return cur
        cur = parent_map.get(cur)
    return None


def _load_export_mesh(src_mesh_path: Path):
    cli_bridge.ensure_aacm_importable()
    from aacm.chr import CostumeChr
    from aacm.exportdata import ExportMesh
    from aacm.lod import export_mesh_from_chr

    suffix = src_mesh_path.suffix.lower()
    if suffix == ".npz":
        return ExportMesh.load(src_mesh_path)
    if suffix == ".chr":
        return export_mesh_from_chr(CostumeChr.read_file(src_mesh_path))
    raise ValueError(f"Unsupported mesh format for auto-fit: {src_mesh_path}")


def _renormalize_vectors(vecs: np.ndarray, fallback: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(vecs, axis=1, keepdims=True)
    safe = norms > 1e-12
    out = np.where(safe, vecs / np.where(safe, norms, 1.0), fallback)
    return out


def autofit_export_mesh(
    src_mesh_path: str | Path,
    src_variant: str,
    dst_variant: str,
    refs_dir: str | Path,
    target: str = "1.2",
) -> tuple[Any, dict[str, Any]]:
    """Retarget a same-gender ExportMesh from `src_variant` to `dst_variant` via LBS bind-pose bone retargeting (D7).

    Enforces Decision D7 (same gender only), retargets vertex positions/normals/tangents using
    `R[b] = M_dst[b] @ inv(M_src[b])`, remaps bone weights by bone name (dropping `Bip01` root
    and falling back missing bones to their nearest valid ancestor in `dst_base`), and verifies
    `out_mesh.check()` has zero errors.
    """
    src_race, src_gender = _parse_variant(src_variant)
    dst_race, dst_gender = _parse_variant(dst_variant)

    # Decision D7: same gender only
    if src_gender != dst_gender:
        raise ValueError("Decision D7: Auto-Fit is only allowed within the same gender")

    cli_bridge.ensure_aacm_importable()
    from aacm.chr import CostumeChr
    from aacm.exportdata import ExportMesh, clean_weights

    src_path = Path(src_mesh_path)
    if not src_path.is_file():
        raise FileNotFoundError(f"Source mesh not found: {src_path}")

    src_mesh = _load_export_mesh(src_path)

    refs = Path(refs_dir)
    src_target = _target_for_race(src_race, target)
    dst_target = _target_for_race(dst_race, target)

    src_base_path = refs / src_target / scene_ops.variant_folder(src_variant) / "nude" / f"{src_variant}_base.chr"
    dst_base_path = refs / dst_target / scene_ops.variant_folder(dst_variant) / "nude" / f"{dst_variant}_base.chr"
    if not src_base_path.is_file():
        raise FileNotFoundError(f"Source base skeleton not found: {src_base_path}")
    if not dst_base_path.is_file():
        raise FileNotFoundError(f"Destination base skeleton not found: {dst_base_path}")

    src_base = CostumeChr.read_file(src_base_path).bones
    dst_base = CostumeChr.read_file(dst_base_path).bones
    if src_base is None or dst_base is None:
        raise ValueError("Base .chr is missing CompiledBones")

    src_mats = _bone_matrices(src_base)
    dst_mats = _bone_matrices(dst_base)
    src_parent_map = _parent_name_map(src_base)

    dst_names = list(dst_base.names)
    dst_name_to_idx = {n: i for i, n in enumerate(dst_names)}
    root_bones = {scene_ops.ROOT_BONE_DEFAULT}
    if dst_names:
        root_bones.add(dst_names[0])
    if src_base.names:
        root_bones.add(src_base.names[0])
    valid_dst_bones = set(dst_names) - root_bones

    # Retarget transform R[b] = M_dst[b] @ inv(M_src[b]) for every shared bone
    retarget_by_name: dict[str, np.ndarray] = {}
    for bname, m_src in src_mats.items():
        m_dst = dst_mats.get(bname)
        if m_dst is not None:
            retarget_by_name[bname] = m_dst @ np.linalg.inv(m_src)

    retarget_valid = set(retarget_by_name.keys()) - root_bones

    # Per source-mesh bone: retarget 4x4 matrix + destination bone index (or None if dropped)
    src_bone_names = list(src_mesh.bone_names)
    n_src_bones = len(src_bone_names)
    retarget_mats = np.broadcast_to(np.eye(4, dtype=np.float64), (n_src_bones, 4, 4)).copy()
    src_to_dst_idx: list[int | None] = [None] * n_src_bones

    matched_bones = 0
    ancestor_fallback_bones = 0
    dropped_bones = 0

    for i, bname in enumerate(src_bone_names):
        if bname in retarget_by_name:
            retarget_mats[i] = retarget_by_name[bname]
        else:
            anc = _nearest_ancestor(bname, retarget_valid, src_parent_map)
            if anc is not None:
                retarget_mats[i] = retarget_by_name[anc]

        if bname in root_bones:
            src_to_dst_idx[i] = None
            dropped_bones += 1
        elif bname in valid_dst_bones:
            src_to_dst_idx[i] = dst_name_to_idx[bname]
            matched_bones += 1
        else:
            anc = _nearest_ancestor(bname, valid_dst_bones, src_parent_map)
            if anc is not None:
                src_to_dst_idx[i] = dst_name_to_idx[anc]
                ancestor_fallback_bones += 1
            else:
                src_to_dst_idx[i] = None
                dropped_bones += 1

    # Linear Blend Skinning retargeting on welded positions
    src_w = np.asarray(src_mesh.weights, dtype=np.float64)
    src_b = np.asarray(src_mesh.weight_bones, dtype=np.int64)
    blended_m = np.einsum("vk,vkij->vij", src_w, retarget_mats[src_b])  # (V, 4, 4)
    rot_v = blended_m[:, :3, :3]
    trans_v = blended_m[:, :3, 3]

    new_positions = np.einsum("vij,vj->vi", rot_v, src_mesh.positions.astype(np.float64)) + trans_v

    # Rotate render-vertex normals and tangents by upper 3x3 weighted rotation and renormalise
    rv_rot = rot_v[src_mesh.rv_vertex]  # (R, 3, 3)
    src_normals = src_mesh.rv_normal.astype(np.float64)
    new_normals = _renormalize_vectors(np.einsum("rij,rj->ri", rv_rot, src_normals), src_normals)

    src_tan_xyz = src_mesh.rv_tangent[:, :3].astype(np.float64)
    new_tan_xyz = _renormalize_vectors(np.einsum("rij,rj->ri", rv_rot, src_tan_xyz), src_tan_xyz)
    new_tangents = np.concatenate([new_tan_xyz, src_mesh.rv_tangent[:, 3:4].astype(np.float64)], axis=1)

    # Fallback bone if a vertex loses all weights (e.g. 100% on Bip01)
    fallback_bone_idx = dst_name_to_idx.get("Bip01 Pelvis")
    if fallback_bone_idx is None:
        fallback_bone_idx = next(
            (i for i, n in enumerate(dst_names) if n not in root_bones),
            0,
        )

    # Remap weights by bone name (never by index, D7), combining duplicate target bones per vertex
    n_verts = len(src_mesh.positions)
    n_slots = src_w.shape[1]
    mapped_ids = np.zeros((n_verts, n_slots), dtype=np.int64)
    mapped_w = np.zeros((n_verts, n_slots), dtype=np.float64)
    fallback_verts = 0

    for v in range(n_verts):
        acc: dict[int, float] = {}
        for k in range(n_slots):
            w = float(src_w[v, k])
            if w <= 0.0:
                continue
            sb = int(src_b[v, k])
            if 0 <= sb < n_src_bones:
                db = src_to_dst_idx[sb]
                if db is not None:
                    acc[db] = acc.get(db, 0.0) + w
        if not acc:
            acc[fallback_bone_idx] = 1.0
            fallback_verts += 1
        items = sorted(acc.items(), key=lambda kv: -kv[1])[:n_slots]
        for k, (db, w) in enumerate(items):
            mapped_ids[v, k] = db
            mapped_w[v, k] = w

    clean_ids, clean_w, dropped_share = clean_weights(mapped_ids, mapped_w)

    out_mesh = ExportMesh(
        positions=new_positions,
        weight_bones=clean_ids,
        weights=clean_w,
        bone_names=dst_names,
        rv_vertex=src_mesh.rv_vertex.astype(np.int64).copy(),
        rv_uv=src_mesh.rv_uv.astype(np.float64).copy(),
        rv_normal=new_normals,
        rv_tangent=new_tangents,
        rv_material=src_mesh.rv_material.astype(np.int64).copy(),
        triangles=src_mesh.triangles.astype(np.int64).copy(),
        tri_material=src_mesh.tri_material.astype(np.int64).copy(),
        material_names=list(src_mesh.material_names),
    )

    errors = out_mesh.check()
    if errors:
        raise ValueError(f"Auto-fit output failed ExportMesh.check(): {'; '.join(errors)}")

    report = {
        "source_variant": src_variant,
        "target_variant": dst_variant,
        "vertices": int(len(out_mesh.positions)),
        "render_vertices": int(len(out_mesh.rv_vertex)),
        "triangles": int(len(out_mesh.triangles)),
        "matched_bones": matched_bones,
        "ancestor_fallback_bones": ancestor_fallback_bones,
        "dropped_bones": dropped_bones,
        "fallback_verts": fallback_verts,
        "max_dropped_weight": float(dropped_share.max()) if len(dropped_share) else 0.0,
        "z_min": float(out_mesh.positions[:, 2].min()) if len(out_mesh.positions) else 0.0,
        "z_max": float(out_mesh.positions[:, 2].max()) if len(out_mesh.positions) else 0.0,
    }
    return out_mesh, report


def _bone_names_for_scene_variant(
    mesh_obj: bpy.types.Object,
    variant: str,
    scene,
    refs: Path,
) -> tuple[list[str], str]:
    """Resolve the bone list and root bone name for a scene mesh object."""
    arm = None
    if mesh_obj.parent and mesh_obj.parent.type == "ARMATURE":
        arm = mesh_obj.parent
    else:
        for mod in mesh_obj.modifiers:
            if mod.type == "ARMATURE" and mod.object and mod.object.type == "ARMATURE":
                arm = mod.object
                break
    if arm is None:
        scene_arm = scene_ops.find_scene_armature()
        if scene_arm is not None and scene_arm.get("aacm_variant") == variant:
            arm = scene_arm
    if arm is not None:
        names = [b.name for b in arm.data.bones]
        root = arm.get("aacm_root_bone", names[0] if names else scene_ops.ROOT_BONE_DEFAULT)
        return names, root

    cli_bridge.ensure_aacm_importable()
    from aacm.chr import CostumeChr

    target = scene_ops.pick_target_for_variant(scene, variant)
    base_chr = refs / target / scene_ops.variant_folder(variant) / "nude" / f"{variant}_base.chr"
    if not base_chr.is_file():
        raise FileNotFoundError(f"Base skeleton not found for {variant}: {base_chr}")
    bones = CostumeChr.read_file(base_chr).bones
    assert bones is not None
    names = list(bones.names)
    return names, (names[0] if names else scene_ops.ROOT_BONE_DEFAULT)


class AACM_OT_autofit_same_gender(bpy.types.Operator):
    bl_idname = "aacm.autofit_same_gender"
    bl_label = "Auto-Fit All Same-Gender"
    bl_description = "Auto-fit the master costume mesh to same-gender race variants using bind-pose LBS retargeting (D7)"

    source_variant: StringProperty(name="Source Variant", default="")
    target_variants: StringProperty(name="Target Variants", default="")

    def execute(self, context):
        p = context.scene.aacm
        sync.ensure_variant_rows(p)

        if not p.costume_json:
            self.report({"ERROR"}, "Create or open a costume.json project first")
            return {"CANCELLED"}

        gender = p.active_gender or (p.active_variant.split("_", 1)[1] if "_" in p.active_variant else "f")
        src_v = self.source_variant.strip()
        if not src_v:
            active_cos = scene_ops.find_scene_costume_mesh()
            active_v = str(active_cos.get("aacm_variant", "")) if active_cos is not None else ""
            if active_v and "_" in active_v and active_v.endswith(f"_{gender}"):
                src_v = active_v
            else:
                src_v = f"nu_{gender}"
        try:
            _, src_gender = _parse_variant(src_v)
        except ValueError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        if self.target_variants.strip():
            targets = [t.strip() for t in self.target_variants.split(",") if t.strip()]
        else:
            targets = [
                row.prefix
                for row in p.variants
                if row.enabled and row.gender == src_gender and row.prefix != src_v
            ]

        if not targets:
            self.report({"WARNING"}, f"No target variants enabled for gender '{src_gender}'")
            return {"CANCELLED"}

        # Enforce Decision D7 before doing any work
        for dst_v in targets:
            try:
                _, dst_gender = _parse_variant(dst_v)
            except ValueError as exc:
                self.report({"ERROR"}, str(exc))
                return {"CANCELLED"}
            if dst_gender != src_gender:
                self.report({"ERROR"}, "Decision D7: Auto-Fit is only allowed within the same gender")
                return {"CANCELLED"}

        # If a costume mesh for src_v is loaded in the viewport, export it first so hidden parts/edits propagate
        cos_col = bpy.data.collections.get("AA Costume")
        has_loaded_src = bool(
            cos_col and any(o.type == "MESH" and o.get("aacm_variant") == src_v for o in cos_col.objects)
        )
        if has_loaded_src and scene_ops.find_scene_armature() is not None:
            try:
                bpy.ops.aacm.export_active_variant(variant=src_v)
            except Exception as exc:
                self.report({"ERROR"}, f"Failed to export active {src_v} mesh before auto-fit: {exc}")
                return {"CANCELLED"}

        proj_dir = Path(p.costume_json).resolve().parent
        src_row = next((r for r in p.variants if r.prefix == src_v), None)
        src_mesh_p = common.resolve_project_path(context.scene, src_row.mesh) if (src_row and src_row.mesh) else None
        if not (src_mesh_p and src_mesh_p.is_file()):
            fallback_npz = proj_dir / "meshes" / f"{src_v}.npz"
            if fallback_npz.is_file():
                src_mesh_p = fallback_npz
        if not (src_mesh_p and src_mesh_p.is_file()):
            self.report({"ERROR"}, f"Source variant {src_v} has no saved mesh file yet")
            return {"CANCELLED"}

        _, refs = common.get_cli_env(context)
        base_target = "1.2" if p.target_12 else "aac35"
        recalc_heels = bool(p.autofit_recalc_heels)
        gp = p.gender_f if src_gender == "f" else p.gender_m
        cut_slot_indices = {i for i, s in enumerate(gp.slots) if common.is_cut_slot(slot=s)}
        if recalc_heels:
            cli_bridge.ensure_aacm_importable()
            from aacm.chr import CostumeChr

        fitted: list[str] = []
        for dst_v in targets:
            if dst_v == src_v:
                continue
            try:
                out_mesh, _ = autofit_export_mesh(
                    src_mesh_p,
                    src_v,
                    dst_v,
                    refs,
                    target=base_target,
                )
            except Exception as exc:
                self.report({"ERROR"}, str(exc))
                return {"CANCELLED"}

            out_npz = proj_dir / "meshes" / f"{dst_v}.npz"
            out_npz.parent.mkdir(parents=True, exist_ok=True)
            out_mesh.save(out_npz)

            row = next((r for r in p.variants if r.prefix == dst_v), None)
            if row is not None:
                with sync.suppress_sync():
                    row.mesh = common.make_relative_to_project(context.scene, out_npz)
                    row.status = "ready"
                    row.mesh_mtime = time.time()
                    if recalc_heels:
                        dst_race = dst_v.split("_", 1)[0]
                        dst_target = _target_for_race(dst_race, base_target)
                        nude_chr_p = (
                            refs
                            / dst_target
                            / scene_ops.variant_folder(dst_v)
                            / "nude"
                            / f"{dst_v}_nude.chr"
                        )
                        if not nude_chr_p.is_file() and dst_target != "1.2":
                            nude_chr_p = (
                                refs
                                / "1.2"
                                / scene_ops.variant_folder(dst_v)
                                / "nude"
                                / f"{dst_v}_nude.chr"
                            )
                        if nude_chr_p.is_file():
                            nude_min_z = float(CostumeChr.read_file(nude_chr_p).positions[:, 2].min())
                            mat_cuts = set(cut_slot_indices)
                            for i, mname in enumerate(out_mesh.material_names):
                                if i >= len(gp.slots) and mname.lower() == "cut":
                                    mat_cuts.add(i)
                            if mat_cuts and len(out_mesh.triangles):
                                keep_tris = ~np.isin(out_mesh.tri_material, list(mat_cuts))
                                if keep_tris.any():
                                    vert_ids = out_mesh.rv_vertex[out_mesh.triangles[keep_tris].ravel()]
                                    cos_min_z = float(out_mesh.positions[vert_ids, 2].min())
                                else:
                                    cos_min_z = float(out_mesh.positions[:, 2].min())
                            else:
                                cos_min_z = float(out_mesh.positions[:, 2].min())
                            row.heel_offset_height = round(max(0.0, min(0.25, nude_min_z - cos_min_z)), 3)
            fitted.append(dst_v)

        sync.save_to_json(context.scene)
        p.last_status = f"Auto-fitted {len(fitted)} variant(s) from {src_v}"
        self.report({"INFO"}, f"Auto-fitted {len(fitted)} variant(s) from {src_v}: {', '.join(fitted)}")
        return {"FINISHED"}


class AACM_OT_batch_export_variants(bpy.types.Operator):
    bl_idname = "aacm.batch_export_variants"
    bl_label = "Batch Export Scene Variants"
    bl_description = "Export every variant mesh in the 'AA Costume' collection to meshes/<variant>.npz"

    def execute(self, context):
        p = context.scene.aacm
        sync.ensure_variant_rows(p)

        if not p.costume_json:
            self.report({"ERROR"}, "Create or open a costume.json project first")
            return {"CANCELLED"}

        col = bpy.data.collections.get("AA Costume")
        if col is None:
            self.report({"ERROR"}, "No 'AA Costume' collection found in scene")
            return {"CANCELLED"}

        targets = [obj for obj in col.objects if obj.type == "MESH" and obj.get("aacm_variant")]
        if not targets:
            self.report({"ERROR"}, "No variant MESH objects with 'aacm_variant' found in 'AA Costume'")
            return {"CANCELLED"}

        seen_variants: set[str] = set()
        for obj in targets:
            v = str(obj["aacm_variant"])
            if v in seen_variants:
                self.report({"ERROR"}, f"Multiple unjoined meshes share variant '{v}' — click 'Join Meshes' first")
                return {"CANCELLED"}
            seen_variants.add(v)

        cli_bridge.ensure_aacm_importable()
        from aacm.blender.exporter import export_object

        _, refs = common.get_cli_env(context)
        proj_dir = Path(p.costume_json).resolve().parent

        exported: list[str] = []
        for obj in targets:
            v = str(obj["aacm_variant"])
            try:
                bone_names, root_bone = _bone_names_for_scene_variant(obj, v, context.scene, refs)
                scene_ops.strip_root_weights(obj, root_bone)
                em, _ = export_object(obj, bone_names)
            except Exception as exc:
                self.report({"ERROR"}, f"Batch export failed for {v}: {exc}")
                return {"CANCELLED"}

            out_npz = proj_dir / "meshes" / f"{v}.npz"
            out_npz.parent.mkdir(parents=True, exist_ok=True)
            em.save(out_npz)

            row = next((r for r in p.variants if r.prefix == v), None)
            if row is not None:
                with sync.suppress_sync():
                    row.mesh = common.make_relative_to_project(context.scene, out_npz)
                    row.status = "ready"
            exported.append(v)

        sync.save_to_json(context.scene)
        p.last_status = f"Batch exported {len(exported)} variant(s)"
        self.report({"INFO"}, f"Batch exported {len(exported)} variant(s): {', '.join(exported)}")
        return {"FINISHED"}


CLASSES = (
    AACM_OT_autofit_same_gender,
    AACM_OT_batch_export_variants,
)
