"""Headless Blender checks for live viewport updates: gender switching, female-only fallback, shader params, diffuse, heel plane."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import bpy

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "addon"))
sys.path.insert(0, str(REPO_ROOT / "src"))

import aa_costume_maker  # noqa: E402
from aa_costume_maker import scene_ops  # noqa: E402


def main() -> None:
    aa_costume_maker.register()
    try:
        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "vp_test"
            bpy.ops.aacm.new_costume(
                directory=str(proj_dir),
                code="sk_vp_test001",
                name="Viewport Test",
                auto_id=False,
            )
            p = bpy.context.scene.aacm
            p.workflow_mode = "MODIFY"

            # Set distinct heel heights on nu_f and nu_m and show heel floor plane
            nu_f = next(v for v in p.variants if v.prefix == "nu_f")
            nu_m = next(v for v in p.variants if v.prefix == "nu_m")
            nu_f.heel_offset_height = 0.09
            nu_m.heel_offset_height = 0.03

            # 1. Load female variant (nu_f) & show heel floor plane
            bpy.ops.aacm.load_variant(variant="nu_f")
            bpy.ops.aacm.toggle_heel_plane()
            cos_f = scene_ops.find_scene_costume_mesh()
            arm_f = scene_ops.find_scene_armature()
            plane = bpy.data.objects.get("AACM_HeelFloorPlane")
            assert cos_f is not None and arm_f is not None and plane is not None
            f_mesh_name = cos_f.name
            f_arm_name = arm_f.name
            f_verts = len(cos_f.data.vertices)
            f_plane_z = round(float(plane.location.z), 4)
            f_parts_count = len(p.mesh_parts)

            # 2. Switch active_gender -> Male ("m") and verify viewport updates to male model, rig, parts & heel plane
            p.active_gender = "m"
            cos_m = scene_ops.find_scene_costume_mesh()
            arm_m = scene_ops.find_scene_armature()
            assert cos_m is not None and arm_m is not None
            m_variant = p.active_variant
            m_idx_prefix = p.variants[p.active_variant_index].prefix
            m_mesh_name = cos_m.name
            m_mesh_variant = cos_m.get("aacm_variant")
            m_arm_name = arm_m.name
            m_verts = len(cos_m.data.vertices)
            m_plane_z = round(float(plane.location.z), 4)
            m_parts_count = len(p.mesh_parts)

            # 3. Switch active_gender back -> Female ("f") and verify viewport returns to female model
            p.active_gender = "f"
            cos_f2 = scene_ops.find_scene_costume_mesh()
            arm_f2 = scene_ops.find_scene_armature()
            assert cos_f2 is not None and arm_f2 is not None
            f2_variant = p.active_variant
            f2_mesh_name = cos_f2.name
            f2_plane_z = round(float(plane.location.z), 4)

            # 4. Female-only donor test: point nu_m to nonexistent donor -> switching to Male falls back to nu_m nude+rig,
            #    then switching back to Female restores nu_f costume
            nu_m.donor = "sk_nonexistent_donor999"
            nu_m.mesh = ""
            p.active_gender = "m"
            cos_m_missing = scene_ops.find_scene_costume_mesh()
            arm_m_missing = scene_ops.find_scene_armature()
            m_missing_arm = arm_m_missing.name if arm_m_missing else None
            m_missing_has_costume = cos_m_missing is not None
            m_missing_nude_visible = scene_ops.nude_reference_visible()
            m_missing_parts = len(p.mesh_parts)

            p.active_gender = "f"
            cos_f3 = scene_ops.find_scene_costume_mesh()
            f3_restored_costume = cos_f3.name if cos_f3 else None

            # 5. Shader parameter live updates (shininess, double_sided, specular_level) + diffuse update
            ref_dir = REPO_ROOT / "refs/1.2/game/objects/characters/nuian/female/costume/nu_f_sk_library001"
            p.gender_f.template_mtl = str(ref_dir / "nu_f_sk_library001.mtl")
            bpy.ops.aacm.load_slots_from_mtl()
            p.gender_f.diffuse = str(ref_dir / "nu_f_sk_library001_df.dds")

            # Verify diffuse applied immediately to preview shader on costume mesh
            cos_f3 = scene_ops.find_scene_costume_mesh()
            non_skin_mat = next((m for m in cos_f3.data.materials if m and not m.get("aacm_locked_skin")), None)
            assert non_skin_mat is not None
            df_node = non_skin_mat.node_tree.nodes.get("AA_Diffuse") if non_skin_mat.use_nodes else None
            diffuse_applied = bool(df_node and df_node.image is not None)

            # Update double_sided and shininess and verify material updates immediately
            slot = next(s for s in p.gender_f.slots if not s.is_skin)
            slot.double_sided = True
            backface_after_ds_true = bool(non_skin_mat.use_backface_culling)
            slot.double_sided = False
            backface_after_ds_false = bool(non_skin_mat.use_backface_culling)
            slot.shininess = 128.0
            shininess_prop_on_mat = float(non_skin_mat.get("aacm_preview_shininess", 0.0))

            result = {
                "f_mesh_name": f_mesh_name,
                "f_arm_name": f_arm_name,
                "f_verts": f_verts,
                "f_plane_z": f_plane_z,
                "f_parts_count": f_parts_count,
                "m_variant": m_variant,
                "m_idx_prefix": m_idx_prefix,
                "m_mesh_name": m_mesh_name,
                "m_mesh_variant": m_mesh_variant,
                "m_arm_name": m_arm_name,
                "m_verts": m_verts,
                "m_plane_z": m_plane_z,
                "m_parts_count": m_parts_count,
                "f2_variant": f2_variant,
                "f2_mesh_name": f2_mesh_name,
                "f2_plane_z": f2_plane_z,
                "m_missing_arm": m_missing_arm,
                "m_missing_has_costume": m_missing_has_costume,
                "m_missing_nude_visible": m_missing_nude_visible,
                "m_missing_parts": m_missing_parts,
                "f3_restored_costume": f3_restored_costume,
                "diffuse_applied": diffuse_applied,
                "backface_after_ds_true": backface_after_ds_true,
                "backface_after_ds_false": backface_after_ds_false,
                "shininess_prop_on_mat": shininess_prop_on_mat,
            }
    finally:
        aa_costume_maker.unregister()

    print("AACM_RESULT " + json.dumps(result))


if __name__ == "__main__":
    main()
