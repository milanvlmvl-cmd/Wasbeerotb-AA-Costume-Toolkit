"""Headless Blender checks for the browseable AAClassic Donor Browser and all 8 auto-configure features."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import bpy

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "addon"))

import aa_costume_maker  # noqa: E402
from aa_costume_maker.panels import _slug_from_name  # noqa: E402


def main() -> None:
    aa_costume_maker.register()
    try:
        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "donor_browser_demo"
            bpy.ops.aacm.new_costume(
                directory=str(proj_dir),
                code="sk_alice_demo001",
                name="Alice Donor Demo",
                auto_id=True,
            )
            p = bpy.context.scene.aacm

            # 1. Load all AAClassic donors & verify English display names
            ref_res = bpy.ops.aacm.refresh_donors(target="aac35")
            donor_count = len(p.donors)
            lib_item = next((d for d in p.donors if d.code == "sk_library001"), None)
            lib_display_name = lib_item.display_name if lib_item else ""
            has_alice = any(d.code == "sk_alice001" for d in p.donors)

            # 2. Extract & auto-fill an AAClassic-only donor (`sk_alice001`)
            use_res = bpy.ops.aacm.use_selected_donor(donor_code="sk_alice001")
            nu_f = next(v for v in p.variants if v.prefix == "nu_f")
            alice_mesh_set = "sk_alice001" in (nu_f.mesh or "")
            alice_mtl_set = "sk_alice001" in (p.gender_f.template_mtl or "")
            alice_df_set = "sk_alice001" in (p.gender_f.diffuse or "")
            alice_slots = len(p.gender_f.slots)
            alice_heels = {v.prefix: round(v.heel_offset_height, 4) for v in p.variants}

            # 3. Load nu_f into viewport & test live Auto-Measure Heel from mesh
            load_res = bpy.ops.aacm.load_variant(variant="nu_f")
            cos_obj = bpy.data.objects.get("nu_f_costume")
            verts = len(cos_obj.data.vertices) if cos_obj else 0
            nu_f.heel_offset_height = 0.0
            bpy.ops.aacm.measure_heel_from_mesh(variant="nu_f")
            measured_heel = round(nu_f.heel_offset_height, 4)

            # 4. Switch donor to sk_library001 -> exact 1.2 DB heels, detail, type_id, analyzed material sliders
            bpy.ops.aacm.use_selected_donor(donor_code="sk_library001")
            lib_heels = {v.prefix: round(v.heel_offset_height, 4) for v in p.variants}
            lib_type_id = p.type_id
            lib_skin_kind = p.skin_kind_id
            cos_slot = next((s for s in p.gender_f.slots if not s.is_skin), None)
            analyzed_base = round(cos_slot.base, 4) if cos_slot else 0.0

            # 5. Test alpha cut-out auto-detection on nu_f_sk_library001_df.dds (has 3.5% cutout alpha)
            cos_slot.alpha_test = 0.0
            p.gender_f.diffuse = str(
                REPO_ROOT / "refs/1.2/game/objects/characters/nuian/female/costume/nu_f_sk_library001/nu_f_sk_library001_df.dds"
            )
            alpha_after_cutout = round(cos_slot.alpha_test, 2)

            # 6. Test auto-save active mesh & auto-render missing 40x40 icon on Test on 1.2 (dry-run)
            for row in p.variants:
                row.enabled = row.prefix == "nu_f"
            p.gender_f.icon = ""
            p.target_12 = True
            p.target_aac35 = False
            p.fast_test_skip_lods = True
            p.auto_save_mesh_on_build = True
            p.auto_render_missing_icon = True
            bpy.ops.aacm.load_variant(variant="nu_f")
            out_dir = proj_dir / "release"
            bpy.ops.aacm.test_on_12(out_dir=str(out_dir), patch_pak=False)
            auto_icon_created = (proj_dir / "textures" / "icon_f.png").is_file()
            auto_mesh_saved = (proj_dir / "meshes" / "nu_f.npz").is_file()
            rows_12 = json.loads((out_dir / "1.2" / "db" / "rows.json").read_text(encoding="utf-8"))
            female_only_gender_id = rows_12["items"][0]["char_gender_id"]

            result = {
                "ref_res": list(ref_res),
                "donor_count": donor_count,
                "lib_display_name": lib_display_name,
                "has_alice": has_alice,
                "use_res": list(use_res),
                "alice_mesh_set": alice_mesh_set,
                "alice_mtl_set": alice_mtl_set,
                "alice_df_set": alice_df_set,
                "alice_slots": alice_slots,
                "alice_heels": alice_heels,
                "measured_heel": measured_heel,
                "lib_heels": lib_heels,
                "lib_type_id": lib_type_id,
                "lib_skin_kind": lib_skin_kind,
                "analyzed_base": analyzed_base,
                "alpha_after_cutout": alpha_after_cutout,
                "auto_icon_created": auto_icon_created,
                "auto_mesh_saved": auto_mesh_saved,
                "female_only_gender_id": female_only_gender_id,
                "slug_test": _slug_from_name("Forest Spirit"),
                "load_res": list(load_res),
                "verts": verts,
            }
    finally:
        aa_costume_maker.unregister()

    print("AACM_RESULT " + json.dumps(result))


if __name__ == "__main__":
    main()
