"""Headless Blender checks for unified Studio UI, bug fixes, and all 7 improvements."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import bpy
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "addon"))
sys.path.insert(0, str(REPO_ROOT / "src"))

import aa_costume_maker  # noqa: E402
from aa_costume_maker import common, scene_ops, workspace_ops  # noqa: E402
from aacm.exportdata import ExportMesh  # noqa: E402


def _eval_tri_count(obj: bpy.types.Object) -> int:
    deps = bpy.context.evaluated_depsgraph_get()
    eo = obj.evaluated_get(deps)
    me = eo.to_mesh()
    try:
        return sum(max(1, len(p.vertices) - 2) for p in me.polygons)
    finally:
        eo.to_mesh_clear()


def main() -> None:
    aa_costume_maker.register()
    try:
        # 1. Verify unified 6 panels, removal of old split panels, & FileHandlers
        unified_panels = (
            "AACM_PT_project",
            "AACM_PT_mesh_rig",
            "AACM_PT_materials",
            "AACM_PT_variants",
            "AACM_PT_release",
            "AACM_PT_config",
        )
        old_split_panels = (
            "AACM_PT_modify_parts",
            "AACM_PT_modify_look",
            "AACM_PT_modify_export",
            "AACM_PT_scratch_ref",
            "AACM_PT_scratch_model",
            "AACM_PT_scratch_mat",
            "AACM_PT_scratch_rig",
            "AACM_PT_scratch_races",
            "AACM_PT_scratch_export",
            "AACM_PT_scene_rig",
            "AACM_PT_preflight",
        )
        panels_ok = all(hasattr(bpy.types, name) for name in unified_panels)
        old_panels_removed = all(not hasattr(bpy.types, name) for name in old_split_panels)
        file_handlers_ok = (not hasattr(bpy.types, "FileHandler")) or all(
            hasattr(bpy.types, name)
            for name in ("AACM_FH_drop_texture", "AACM_FH_drop_mesh", "AACM_FH_drop_project")
        )

        # 2. Auto-config detection
        setup = workspace_ops.detect_setup_status(bpy.context)

        # 3. Focus preset switching & progressive-disclosure drawer state
        p = bpy.context.scene.aacm
        modes_seen = []
        for m in ("START", "MODIFY", "SCRATCH", "CLASSIC", "MODIFY"):
            bpy.ops.aacm.set_workflow_mode(mode=m)
            modes_seen.append(p.workflow_mode)

        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "studio_test"
            bpy.ops.aacm.new_costume(
                directory=str(proj_dir),
                code="sk_studio_test001",
                name="Studio Test",
                auto_id=False,
            )

            # 4. Load nude + donor mesh & test SH Studio Mesh Parts checklist
            bpy.ops.aacm.scaffold_scene(variant="nu_f", import_donor=True)
            costume = scene_ops.find_scene_costume_mesh()
            assert costume is not None
            tris_full = _eval_tri_count(costume)

            scan_res = bpy.ops.aacm.scan_mesh_parts()
            parts_count = len(p.mesh_parts)
            assert parts_count > 1

            # Hide a non-skin part (pick the second non-skin part)
            non_skin = [it for it in p.mesh_parts if not it.is_skin]
            assert len(non_skin) >= 2
            victim = non_skin[1]
            victim.visible = False
            tris_after_hide = _eval_tri_count(costume)

            # Export .npz and verify removed part is excluded
            bpy.ops.aacm.export_active_variant(variant="nu_f")
            nu_f_row = next(v for v in p.variants if v.prefix == "nu_f")
            em = ExportMesh.load(proj_dir / nu_f_row.mesh)
            exported_tris = int(len(em.triangles))

            # Improvement 1: Parts persistence across Race switch (nu_f -> el_f -> nu_f)
            # Re-hide victim cleanly after export (simulate user hiding part then switching race)
            victim.visible = False
            bpy.ops.aacm.switch_race(race="el")
            bpy.ops.aacm.switch_race(race="nu")
            costume_back = scene_ops.find_scene_costume_mesh("nu_f")
            assert costume_back is not None
            tris_after_switch_back = _eval_tri_count(costume_back)
            hidden_persisted = any(not it.visible for it in p.mesh_parts)

            # Restore all parts and verify full tri count returns even after switching races!
            bpy.ops.aacm.restore_all_parts()
            tris_restored = _eval_tri_count(costume_back)

            # 5. Test drop_texture operator
            dummy_png = proj_dir / "textures" / "dropped_df.png"
            Image.new("RGBA", (64, 32), (180, 90, 90, 255)).save(dummy_png)
            drop_res = bpy.ops.aacm.drop_texture(filepath=str(dummy_png))
            dropped_diffuse = p.gender_f.diffuse

            # 6. Improvement 4: Smarter Finish Presets update .mtl shininess/spec & shader immediately
            ref_mtl = REPO_ROOT / "refs/1.2/game/objects/characters/nuian/female/costume/nu_f_sk_library001/nu_f_sk_library001.mtl"
            p.gender_f.template_mtl = str(ref_mtl)
            bpy.ops.aacm.load_slots_from_mtl()
            bpy.ops.aacm.apply_preview_shader(generate_maps=False)
            bpy.ops.aacm.set_finish_preset(preset="metal")
            edit_slot = next(s for s in p.gender_f.slots if not s.is_skin and not s.is_cut)
            non_skin_mat = next(m for m in costume_back.data.materials if m and not common.is_skin_slot(m) and not common.is_cut_slot(m))
            preset_shininess = float(edit_slot.shininess)
            preset_spec_level = float(edit_slot.specular_level)
            shader_shininess_prop = float(non_skin_mat.get("aacm_preview_shininess", 0.0))

            # 7. Bug #6: Full-res DDS decode for UV Editor vs 256px thumbnail for UI previews
            dds_path = REPO_ROOT / "refs/1.2/game/objects/characters/nuian/female/costume/nu_f_sk_library001/nu_f_sk_library001_df.dds"
            full_png = common.decode_dds_cached(dds_path, max_size=None)
            thumb_png = common.decode_dds_cached(dds_path, max_size=256)
            with Image.open(full_png) as im_full:
                full_size = list(im_full.size)
            with Image.open(thumb_png) as im_thumb:
                thumb_size = list(im_thumb.size)

            # 8. Test 1-click Auto-Copy Body Weights from Nude
            xfer_res = bpy.ops.aacm.auto_transfer_nude_weights()
            has_root_vg = scene_ops.ROOT_BONE_DEFAULT in costume_back.vertex_groups

            # 9. Improvement 2: Multi-object Scratch Join + Preflight Auto-Fix
            bpy.ops.aacm.extract_exposed_skin()
            skin_edit = bpy.data.objects.get("nu_f_skin_edit")
            assert skin_edit is not None and len(skin_edit.data.uv_layers) >= 1
            skin_edit.data.uv_layers[0].name = "uv_custom"
            bpy.ops.aacm.run_preflight()
            multi_flagged = "scene_multiple_costume_objects" in {it.check for it in p.issues}
            bpy.ops.aacm.fix_all_safe_issues()
            joined_count = len(scene_ops.find_variant_costume_meshes("nu_f"))
            joined_obj = scene_ops.find_scene_costume_mesh("nu_f")
            joined_uv_names = [uv.name for uv in joined_obj.data.uv_layers] if joined_obj else []
            multi_cleared = "scene_multiple_costume_objects" not in {it.check for it in p.issues}

            # 10. Improvement 7: Preflight Deduplication & Disk .npz Re-Save on Fix
            p.target_12 = True
            p.target_aac35 = False
            for row in p.variants:
                row.enabled = row.prefix == "nu_f"
            bpy.ops.aacm.export_active_variant(variant="nu_f")
            # Inject Bip01 root weight on scene mesh AND save corrupt .npz via raw ExportMesh?
            # Re-export isn't needed for scene check; save nu_f.npz with Bip01 or check live+disk dedup:
            vg_root = joined_obj.vertex_groups.new(name="Bip01")
            vg_root.add([0, 1], 0.5, "REPLACE")
            bpy.ops.aacm.run_preflight()
            root_issue_checks = [it.check for it in p.issues if "root" in it.check]
            bpy.ops.aacm.fix_issue(check="scene_root_weighted")
            root_issues_after = [it.check for it in p.issues if "root" in it.check]

            # 10b. Skin-atlas reserved UV zone live warning + Select Problem Verts + Export UV keep-out overlay
            uv_layer = joined_obj.data.uv_layers[0]
            cos_poly = next(pl for pl in joined_obj.data.polygons if not common.is_skin_slot(joined_obj.data.materials[pl.material_index]))
            cos_verts = list(cos_poly.vertices)
            saved_uvs = [(uv_layer.data[li].uv[0], uv_layer.data[li].uv[1]) for li in cos_poly.loop_indices]
            for li in cos_poly.loop_indices:
                uv_layer.data[li].uv = (0.85, 0.85)  # top-right 512x512 in Blender V-up
            bpy.ops.aacm.run_preflight()
            skin_uv_warn_flagged = "scene_uv_in_skin_zone" in {it.check for it in p.issues}
            skin_uv_sel_res = list(bpy.ops.aacm.select_issue(check="scene_uv_in_skin_zone"))
            bpy.ops.object.mode_set(mode="OBJECT")
            skin_uv_selected_match = set(cos_verts).issubset({v.index for v in joined_obj.data.vertices if v.select})
            for li, (su, sv) in zip(cos_poly.loop_indices, saved_uvs):
                uv_layer.data[li].uv = (su, sv)
            bpy.ops.aacm.export_uv_layout(width=256, height=128)
            uv_out_png = proj_dir / "textures" / "uv_layout_f.png"
            with Image.open(uv_out_png) as uvim:
                tr_px = uvim.getpixel((int(256 * 0.85), int(128 * 0.25)))
                bl_px = uvim.getpixel((int(256 * 0.25), int(128 * 0.25)))
            uv_overlay_red_top_right = (tr_px[0] > tr_px[1] + 20 and tr_px[3] > 30 and abs(bl_px[0] - bl_px[1]) <= 2)

            # 11. Bug #2: studio_load_donor creates a new project folder for a different donor
            fake_home = Path(td) / "fake_home"
            fake_home.mkdir(parents=True, exist_ok=True)
            orig_home = Path.home
            Path.home = classmethod(lambda cls: fake_home)  # type: ignore[assignment]
            try:
                p.costume_json = ""
                op_inst = None
                bpy.ops.aacm.studio_load_donor(code="sk_library001")
                proj1 = p.costume_json
                bpy.ops.aacm.studio_load_donor(code="sk_prisoner001")
                proj2 = p.costume_json
                donor_projects_distinct = bool(proj1 and proj2 and Path(proj1).parent != Path(proj2).parent)
            finally:
                Path.home = orig_home  # type: ignore[assignment]
                _ = op_inst

        result = {
            "panels_ok": panels_ok,
            "old_panels_removed": old_panels_removed,
            "file_handlers_ok": file_handlers_ok,
            "setup_configured": setup["configured"],
            "modes_seen": modes_seen,
            "scan_res": list(scan_res),
            "parts_count": parts_count,
            "tris_full": tris_full,
            "tris_after_hide": tris_after_hide,
            "exported_tris": exported_tris,
            "tris_after_switch_back": tris_after_switch_back,
            "hidden_persisted": hidden_persisted,
            "tris_restored": tris_restored,
            "drop_res": list(drop_res),
            "dropped_diffuse": dropped_diffuse,
            "preset_shininess": preset_shininess,
            "preset_spec_level": preset_spec_level,
            "shader_shininess_prop": shader_shininess_prop,
            "full_size": full_size,
            "thumb_size": thumb_size,
            "xfer_res": list(xfer_res),
            "has_root_vg": has_root_vg,
            "multi_flagged": multi_flagged,
            "joined_count": joined_count,
            "joined_uv_names": joined_uv_names,
            "multi_cleared": multi_cleared,
            "root_issue_checks": root_issue_checks,
            "root_issues_after": root_issues_after,
            "skin_uv_warn_flagged": skin_uv_warn_flagged,
            "skin_uv_sel_res": skin_uv_sel_res,
            "skin_uv_selected_match": skin_uv_selected_match,
            "uv_overlay_red_top_right": uv_overlay_red_top_right,
            "donor_projects_distinct": donor_projects_distinct,
        }
    finally:
        aa_costume_maker.unregister()

    result["unregistered_clean"] = not hasattr(bpy.types.Scene, "aacm")
    print("AACM_RESULT " + json.dumps(result))


if __name__ == "__main__":
    main()
