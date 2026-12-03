"""Headless Blender regression checks covering the AACM Studio overhaul scenarios."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import bpy
from mathutils import Vector

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "addon"))
sys.path.insert(0, str(REPO_ROOT / "src"))

import aa_costume_maker  # noqa: E402
from aa_costume_maker import (  # noqa: E402
    cli_bridge,
    icon_ops,
    live_preview,
    material_ops,
    preview_shader,
    scene_ops,
    sync,
    variant_ops,
    wizard_ops,
)


def _reset_scene_data() -> None:
    """Clear Blender objects, meshes, armatures, materials, and images between scenarios."""
    if bpy.context.mode != "OBJECT":
        try:
            bpy.ops.object.mode_set(mode="OBJECT")
        except Exception:
            pass
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for col in list(bpy.data.collections):
        if col.name in ("AA Reference", "AA Costume"):
            bpy.data.collections.remove(col)
    for me in list(bpy.data.meshes):
        if me.users == 0:
            bpy.data.meshes.remove(me)
    for arm in list(bpy.data.armatures):
        if arm.users == 0:
            bpy.data.armatures.remove(arm)
    for mat in list(bpy.data.materials):
        if mat.users == 0:
            bpy.data.materials.remove(mat)
    for img in list(bpy.data.images):
        if img.users == 0:
            bpy.data.images.remove(img)
    p = bpy.context.scene.aacm
    with sync.suppress_sync():
        p.active_gender = "f"
        p.active_variant = "nu_f"
        p.show_cut_volumes = False
        p.preview_channel = "LIT"
        p.target_12 = True
        p.target_aac35 = True
        p.issues.clear()
        p.mesh_parts.clear()
        p.rope_bones.clear()
        p.colour_variants.clear()


def _tri_count(obj: bpy.types.Object) -> int:
    deps = bpy.context.evaluated_depsgraph_get()
    eo = obj.evaluated_get(deps)
    me = eo.to_mesh()
    try:
        return sum(max(1, len(poly.vertices) - 2) for poly in me.polygons)
    finally:
        eo.to_mesh_clear()


def _check_1_prisoner_cut(refs_dir: Path) -> dict:
    pris_dir = refs_dir / "aac35/game/objects/characters/nuian/female/costume/nu_f_sk_prisoner001"
    if not pris_dir.is_dir():
        return {"skipped_prisoner": True}

    _reset_scene_data()
    with tempfile.TemporaryDirectory() as td:
        proj_dir = Path(td) / "prisoner_proj"
        bpy.ops.aacm.new_costume(directory=str(proj_dir), code="sk_pris_test001", name="Prisoner Test", auto_id=False)
        wizard_ops.autofill_from_donor(bpy.context.scene, "sk_prisoner001", refs_dir=refs_dir, donor_target="aac35")
        p = bpy.context.scene.aacm
        with sync.suppress_sync():
            p.active_gender = "f"
            p.active_variant = "nu_f"
        bpy.ops.aacm.load_variant(variant="nu_f")

        cos_obj = scene_ops.find_scene_costume_mesh("nu_f")
        assert cos_obj is not None
        cut_idx = next((i for i, s in enumerate(p.gender_f.slots) if s.shader == "Cut"), None)
        assert cut_idx is not None
        cut_slot = p.gender_f.slots[cut_idx]
        cut_mat = cos_obj.data.materials[cut_idx]
        assert cut_mat is not None

        nodes_hidden = cut_mat.node_tree.nodes
        hidden_transparent = any(n.bl_idname == "ShaderNodeBsdfTransparent" for n in nodes_hidden)
        hidden_no_emission = not any(n.bl_idname == "ShaderNodeEmission" for n in nodes_hidden)

        p.show_cut_volumes = True
        nodes_shown = cut_mat.node_tree.nodes
        emit_node = next((n for n in nodes_shown if n.bl_idname == "ShaderNodeEmission"), None)
        shown_has_cyan_mix = bool(
            emit_node is not None
            and any(n.bl_idname == "ShaderNodeMixShader" for n in nodes_shown)
            and emit_node.inputs["Color"].default_value[2] > 0.8
        )

        p.show_cut_volumes = False
        rehidden_no_emission = not any(n.bl_idname == "ShaderNodeEmission" for n in cut_mat.node_tree.nodes)

        full_max_z = max((cos_obj.matrix_world @ Vector(c)).z for c in cos_obj.bound_box)
        _, excl_max = icon_ops._compute_world_bbox(cos_obj)

        heel_res = list(bpy.ops.aacm.measure_heel_from_mesh(variant="nu_f"))

        tpl_out = proj_dir / "materials" / "test_cut.mtl"
        material_ops.write_template_mtl_file(bpy.context.scene, "f", tpl_out)
        from aacm import mtl

        parsed_tpl = mtl.parse(tpl_out)
        cut_sub = next((s for s in parsed_tpl.submaterials if s.shader.lower() == "cut"), None)
        tpl_xml = tpl_out.read_text(encoding="utf-8")

        scan_res = list(bpy.ops.aacm.scan_mesh_parts())
        cut_part_tagged = any(pt.is_cut for pt in p.mesh_parts)

        return {
            "skipped_prisoner": False,
            "cut_slot_is_cut": bool(cut_slot.is_cut),
            "hidden_transparent": hidden_transparent,
            "hidden_no_emission": hidden_no_emission,
            "shown_has_cyan_mix": shown_has_cyan_mix,
            "rehidden_no_emission": rehidden_no_emission,
            "full_max_z": round(float(full_max_z), 4),
            "bbox_excl_max_z": round(float(excl_max.z), 4),
            "bbox_excludes_cut": float(excl_max.z) < float(full_max_z),
            "heel_res": heel_res,
            "tpl_cut_genmask_zero": bool(cut_sub is not None and cut_sub.genmask == 0 and len(cut_sub.textures) == 0),
            "tpl_cut_xml_empty_textures": ('GenMask="0"' in tpl_xml and "<Textures />" in tpl_xml),
            "scan_res": scan_res,
            "cut_part_tagged": cut_part_tagged,
        }


def _check_2_yata_unisex_skinless(refs_dir: Path) -> dict:
    _reset_scene_data()
    with tempfile.TemporaryDirectory() as td:
        proj_dir = Path(td) / "yata_proj"
        bpy.ops.aacm.new_costume(directory=str(proj_dir), code="sk_yata_test001", name="Yata Test", auto_id=False)
        wizard_ops.autofill_from_donor(bpy.context.scene, "sk_yata002", refs_dir=refs_dir, donor_target="aac35")
        p = bpy.context.scene.aacm
        df_p = variant_ops.resolve_project_path(bpy.context.scene, p.gender_f.diffuse)

        with sync.suppress_sync():
            p.active_gender = "f"
            p.active_variant = "nu_f"
        bpy.ops.aacm.load_variant(variant="nu_f")
        cos_obj = scene_ops.find_scene_costume_mesh("nu_f")
        assert cos_obj is not None

        mat_count = len(cos_obj.data.materials)
        slot_count = len(p.gender_f.slots)
        has_bogus_skin = any(m and m.name == "AA_Skin_Locked" for m in cos_obj.data.materials)

        bpy.ops.aacm.export_active_variant(variant="nu_f")
        sync.save_to_json(bpy.context.scene)
        vres = cli_bridge.validate_project(proj_dir / "costume.json", refs_dir=str(refs_dir))

        return {
            "diffuse_exists": bool(df_p and df_p.is_file()),
            "diffuse_is_male_yata": bool(df_p and "nu_m_sk_yata002_df.dds" in df_p.name),
            "mat_count_matches_slots": mat_count == slot_count,
            "mat_count": mat_count,
            "slot_count": slot_count,
            "has_bogus_skin": has_bogus_skin,
            "valid": bool(vres.ok and isinstance(vres.data, dict) and vres.data.get("ok")),
            "errors": int(vres.data.get("counts", {}).get("errors", -1)) if isinstance(vres.data, dict) else -1,
        }


def _check_3_project_reopen_roundtrip(refs_dir: Path) -> dict:
    _reset_scene_data()
    with tempfile.TemporaryDirectory() as td:
        proj_dir = Path(td) / "roundtrip_proj"
        bpy.ops.aacm.new_costume(directory=str(proj_dir), code="sk_rt_test001", name="Roundtrip Test", auto_id=False)
        wizard_ops.autofill_from_donor(bpy.context.scene, "sk_library001", refs_dir=refs_dir, donor_target="1.2")
        p = bpy.context.scene.aacm
        gp = p.gender_f
        material_ops.ensure_project_template_mtl(bpy.context.scene, "f", force=True)

        from PIL import Image

        id_map_path = proj_dir / "textures" / "material_id.png"
        id_map_path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (32, 16), (51, 115, 217)).save(id_map_path)

        target_slot = next(s for s in gp.slots if not s.is_skin and not s.is_cut)
        target_slot_name = target_slot.name
        target_slot.preset = "leather"
        target_slot.normal_strength = 1.65
        target_slot.base = 0.22

        nu_f_row = next(v for v in p.variants if v.prefix == "nu_f")
        nu_f_row.detail_preset = "0xF000"
        gp.material_id_map = "textures/material_id.png"

        cv = p.colour_variants.add()
        cv.suffix = "v100"
        cv.name = "Crimson"
        p.loc_de_name = "Testkostuem"

        json_path = sync.save_to_json(bpy.context.scene, proj_dir / "costume.json")

        with sync.suppress_sync():
            gp.slots.clear()
            gp.material_id_map = ""
            p.colour_variants.clear()
            p.loc_de_name = ""
            nu_f_row.detail = 0xE000
            nu_f_row.detail_preset = "0xE000"

        sync.load_from_json(bpy.context.scene, json_path)
        reloaded_slot = next((s for s in gp.slots if s.name == target_slot_name), None)
        reloaded_row = next(v for v in p.variants if v.prefix == "nu_f")

        sync.save_to_json(bpy.context.scene, json_path)
        saved_dict = json.loads(json_path.read_text(encoding="utf-8"))
        gf_saved = saved_dict["genders"]["f"]

        return {
            "slots_repopulated": len(gp.slots) > 0,
            "slot_preset": reloaded_slot.preset if reloaded_slot else None,
            "slot_normal_strength": round(float(reloaded_slot.normal_strength), 4) if reloaded_slot else None,
            "slot_base": round(float(reloaded_slot.base), 4) if reloaded_slot else None,
            "variant_detail": int(reloaded_row.detail),
            "colour_variant_count": len(p.colour_variants),
            "colour_variant_suffix": p.colour_variants[0].suffix if p.colour_variants else None,
            "loc_de_name": p.loc_de_name,
            "material_id_map": gp.material_id_map,
            "json_region_strength": gf_saved["normal"]["region_strength"].get(target_slot_name),
            "json_spec_base": gf_saved["specular"]["regions"].get(target_slot_name, {}).get("base"),
        }


def _check_4_preview_and_uv(refs_dir: Path) -> dict:
    _reset_scene_data()
    with tempfile.TemporaryDirectory() as td:
        proj_dir = Path(td) / "preview_proj"
        bpy.ops.aacm.new_costume(directory=str(proj_dir), code="sk_prev_test001", name="Preview Test", auto_id=False)
        wizard_ops.autofill_from_donor(bpy.context.scene, "sk_library001", refs_dir=refs_dir, donor_target="1.2")
        p = bpy.context.scene.aacm
        gp = p.gender_f

        raw_dds = variant_ops.resolve_project_path(bpy.context.scene, gp.diffuse)
        assert raw_dds is not None
        decoded_png = preview_shader._ensure_decoded_image_path(raw_dds)
        from PIL import Image

        with Image.open(decoded_png) as im:
            decoded_mode = im.mode
            decoded_non_empty = decoded_png.stat().st_size > 0 and im.size[0] > 0

        bpy.ops.aacm.load_variant(variant="nu_f")
        bpy.ops.aacm.export_active_variant(variant="nu_f")
        bpy.ops.aacm.apply_preview_shader(generate_maps=True)

        cos_obj = scene_ops.find_scene_costume_mesh("nu_f")
        assert cos_obj is not None

        skin_mat = next((m for m in cos_obj.data.materials if m and m.get("aacm_locked_skin")), None)
        skin_tex_loaded = bool(
            skin_mat is not None
            and "AA_SkinDiffuse" in skin_mat.node_tree.nodes
            and skin_mat.node_tree.nodes["AA_SkinDiffuse"].image is not None
        )

        channels_visited: list[str] = []
        for ch in ("LIT", "DIFFUSE", "NORMAL", "SPEC_R", "REGIONS", "LIT"):
            p.preview_channel = ch
            channels_visited.append(p.preview_channel)

        # Colour mode (Cloth cos2 has split_gloss=False) quick_update_material_params -> AA_SpecIntensity
        cloth_idx = next(i for i, s in enumerate(gp.slots) if not s.is_skin and not s.split_gloss)
        cloth_slot = gp.slots[cloth_idx]
        cloth_mat = cos_obj.data.materials[cloth_idx]
        has_spec_intensity_colour = "AA_SpecIntensity" in cloth_mat.node_tree.nodes
        with sync.suppress_sync():
            cloth_slot.specular_level = 2.75
        preview_shader.quick_update_material_params(cos_obj, gp)
        spec_intensity_updated = float(cloth_mat.node_tree.nodes["AA_SpecIntensity"].inputs[1].default_value)

        uv_res = list(bpy.ops.aacm.export_uv_layout())
        uv_png = proj_dir / "textures" / "uv_layout_f.png"
        prev_dir = proj_dir / ".preview"
        prev_cache_ok = (
            (prev_dir / "preview_f_df.png").is_file()
            and (prev_dir / "preview_f_ddn.png").is_file()
            and (prev_dir / "preview_f_sp.png").is_file()
        )

        return {
            "decoded_png_exists": bool(decoded_png and decoded_png.is_file() and decoded_non_empty),
            "decoded_mode": decoded_mode,
            "prev_cache_ok": prev_cache_ok,
            "skin_tex_loaded": skin_tex_loaded,
            "channels_visited": channels_visited,
            "has_spec_intensity_colour": has_spec_intensity_colour,
            "spec_intensity_updated": round(spec_intensity_updated, 3),
            "uv_res": uv_res,
            "uv_layout_exists": uv_png.is_file() and uv_png.stat().st_size > 0,
        }


def _check_5_parts_autofit(refs_dir: Path) -> dict:
    _reset_scene_data()
    with tempfile.TemporaryDirectory() as td:
        proj_dir = Path(td) / "autofit_proj"
        bpy.ops.aacm.new_costume(directory=str(proj_dir), code="sk_af_test001", name="Autofit Test", auto_id=False)
        wizard_ops.autofill_from_donor(bpy.context.scene, "sk_library001", refs_dir=refs_dir, donor_target="1.2")
        p = bpy.context.scene.aacm

        bpy.ops.aacm.load_variant(variant="nu_f")
        cos_obj = scene_ops.find_scene_costume_mesh("nu_f")
        assert cos_obj is not None
        tris_full = _tri_count(cos_obj)

        bpy.ops.aacm.scan_mesh_parts()
        non_skin = [pt for pt in p.mesh_parts if not pt.is_skin]
        assert len(non_skin) >= 2
        non_skin[-1].visible = False
        tris_masked = _tri_count(cos_obj)

        af_res = list(bpy.ops.aacm.autofit_same_gender(source_variant="", target_variants="el_f"))

        from aacm.exportdata import ExportMesh

        nu_npz = proj_dir / "meshes" / "nu_f.npz"
        el_npz = proj_dir / "meshes" / "el_f.npz"
        nu_em = ExportMesh.load(nu_npz)
        el_em = ExportMesh.load(el_npz)
        el_row = next(r for r in p.variants if r.prefix == "el_f")

        return {
            "af_res": af_res,
            "tris_full": tris_full,
            "tris_masked": tris_masked,
            "nu_npz_exists": nu_npz.is_file(),
            "el_npz_exists": el_npz.is_file(),
            "nu_exported_tris": int(len(nu_em.triangles)),
            "el_exported_tris": int(len(el_em.triangles)),
            "el_mesh_mtime": float(el_row.mesh_mtime),
        }


def _check_6_preflight_diagnostics_rope(refs_dir: Path) -> dict:
    _reset_scene_data()
    with tempfile.TemporaryDirectory() as td:
        proj_dir = Path(td) / "preflight_proj"
        bpy.ops.aacm.new_costume(directory=str(proj_dir), code="sk_pf_test001", name="Preflight Test", auto_id=False)
        wizard_ops.autofill_from_donor(bpy.context.scene, "sk_library001", refs_dir=refs_dir, donor_target="1.2")
        p = bpy.context.scene.aacm

        bpy.ops.aacm.load_variant(variant="nu_f")
        cos_obj = scene_ops.find_scene_costume_mesh("nu_f")
        assert cos_obj is not None

        cos_obj.scale = (1.2, 1.0, 1.0)
        cos_obj.data.uv_layers.new(name="UV2")
        for mod in list(cos_obj.modifiers):
            if mod.type == "ARMATURE":
                cos_obj.modifiers.remove(mod)

        pf_res = list(bpy.ops.aacm.run_preflight())
        flagged_checks = {it.check for it in p.issues}
        target_checks = {"scene_unapplied_transforms", "scene_multiple_uvs", "scene_missing_armature_mod"}
        diagnostics_complete = all(
            bool(it.title.strip() and it.impact.strip() and it.fix_hint.strip())
            for it in p.issues
            if it.check in target_checks
        )

        fix_safe_res = list(bpy.ops.aacm.fix_all_safe_issues())
        remaining_checks = {it.check for it in p.issues}

        rope_res = list(bpy.ops.aacm.refresh_rope_bones())
        rope_count = len(p.rope_bones)
        rope_in_donor_type = all(isinstance(rb.in_donor, bool) for rb in p.rope_bones)
        rope_chain_added = False
        rope_vg_added = False
        if rope_count > 0:
            first_rope = p.rope_bones[0].name
            chain_res = list(bpy.ops.aacm.add_rope_chain(bone_name=first_rope))
            rope_chain_added = chain_res == ["FINISHED"]
            rope_vg_added = first_rope in cos_obj.vertex_groups

        return {
            "pf_res": pf_res,
            "all_three_flagged": target_checks.issubset(flagged_checks),
            "diagnostics_complete": diagnostics_complete,
            "fix_safe_res": fix_safe_res,
            "transforms_resolved": "scene_unapplied_transforms" not in remaining_checks,
            "armature_mod_resolved": "scene_missing_armature_mod" not in remaining_checks,
            "rope_res": rope_res,
            "rope_count": rope_count,
            "rope_in_donor_type": rope_in_donor_type,
            "rope_chain_added": rope_chain_added,
            "rope_vg_added": rope_vg_added,
        }


def _check_7_registrations() -> dict:
    uilist_ok = hasattr(bpy.types, "AACM_UL_colour_variants")
    expected_ops = (
        "extract_exposed_skin",
        "apply_costume_transforms",
        "export_uv_layout",
        "switch_race",
        "isolate_part",
        "invert_parts",
        "open_external_texture",
        "reload_textures",
        "generate_dye_mask_from_regions",
        "add_skin_slot",
        "add_colour_variant",
        "remove_colour_variant",
        "fix_all_safe_issues",
        "add_rope_chain",
        "open_release_folder",
    )
    missing_ops: list[str] = []
    for op_name in expected_ops:
        op = getattr(bpy.ops.aacm, op_name, None)
        try:
            if op is None or op.get_rna_type() is None:
                missing_ops.append(op_name)
        except Exception:
            missing_ops.append(op_name)
    valid_icons = {it.identifier for it in bpy.types.UILayout.bl_rna.functions["operator"].parameters["icon"].enum_items}
    import ast
    invalid_icons: list[list] = []

    def _collect_icon_strings(expr: ast.AST) -> list[str]:
        if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
            return [expr.value]
        if isinstance(expr, ast.IfExp):
            return _collect_icon_strings(expr.body) + _collect_icon_strings(expr.orelse)
        return []

    addon_dir = REPO_ROOT / "addon" / "aa_costume_maker"
    for py_path in sorted(addon_dir.glob("*.py")):
        tree = ast.parse(py_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.keyword) and node.arg == "icon":
                for val in _collect_icon_strings(node.value):
                    if val not in valid_icons:
                        invalid_icons.append([py_path.name, int(node.value.lineno), val])

    return {"uilist_ok": uilist_ok, "missing_ops": missing_ops, "invalid_icons": invalid_icons}


def main() -> None:
    refs_dir = REPO_ROOT / "refs"
    aa_costume_maker.register()
    result: dict = {}
    try:
        result["c1_prisoner"] = _check_1_prisoner_cut(refs_dir)
        result["c2_yata"] = _check_2_yata_unisex_skinless(refs_dir)
        result["c3_roundtrip"] = _check_3_project_reopen_roundtrip(refs_dir)
        result["c4_preview"] = _check_4_preview_and_uv(refs_dir)
        result["c5_autofit"] = _check_5_parts_autofit(refs_dir)
        result["c6_preflight"] = _check_6_preflight_diagnostics_rope(refs_dir)
        result["c7_registrations"] = _check_7_registrations()
    finally:
        aa_costume_maker.unregister()

    result["c8_unregister"] = {
        "scene_prop_removed": not hasattr(bpy.types.Scene, "aacm"),
        "debounce_timer_stopped": not bpy.app.timers.is_registered(live_preview._debounced_preview_tick),
        "bg_poll_timer_stopped": not bpy.app.timers.is_registered(live_preview._poll_bg_preview_tick),
    }
    print("AACM_RESULT " + json.dumps(result))


if __name__ == "__main__":
    main()
