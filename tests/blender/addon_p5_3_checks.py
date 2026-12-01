"""Headless Blender checks for P5.3: variant matrix, status dots, Load Variant, Save Mesh, Transfer from Master (D7)."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import bpy

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "addon"))

import aa_costume_maker  # noqa: E402


def main() -> None:
    aa_costume_maker.register()
    try:
        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "var_demo"
            bpy.ops.aacm.new_costume(
                directory=str(proj_dir),
                code="sk_var_demo001",
                name="Variant Demo",
            )
            p = bpy.context.scene.aacm
            variant_count = len(p.variants)
            nu_f_row = next(v for v in p.variants if v.prefix == "nu_f")
            el_f_row = next(v for v in p.variants if v.prefix == "el_f")
            initial_status = nu_f_row.status

            # 1. Load nu_f (uses donor since empty) & export to meshes/nu_f.npz
            load_nu_f = bpy.ops.aacm.load_variant(variant="nu_f")
            save_nu_f = bpy.ops.aacm.export_active_variant(variant="nu_f")
            nu_f_status_after = nu_f_row.status
            nu_f_npz_exists = (proj_dir / "meshes" / "nu_f.npz").is_file()

            # 2. Load el_f & clear its vertex groups so we prove transfer writes them by bone name
            load_el_f = bpy.ops.aacm.load_variant(variant="el_f")
            el_obj = bpy.data.objects.get("el_f_costume")
            el_obj.vertex_groups.clear()
            assert len(el_obj.vertex_groups) == 0

            # 3. Cross-gender transfer MUST fail (D7)
            try:
                cross_gender = list(bpy.ops.aacm.transfer_from_master(source_variant="nu_m", target_variant="el_f"))
            except RuntimeError as exc:
                assert "Decision D7" in str(exc), str(exc)
                cross_gender = ["CANCELLED"]

            # 4. Same-gender transfer nu_f -> el_f MUST succeed (D7)
            same_gender = bpy.ops.aacm.transfer_from_master(source_variant="nu_f", target_variant="el_f")
            el_vgroups = [g.name for g in el_obj.vertex_groups]
            has_root_in_el = "Bip01" in el_vgroups
            el_has_uv = len(el_obj.data.uv_layers) == 1

            # 5. Export el_f and reload from its .npz to verify .npz import path too
            save_el_f = bpy.ops.aacm.export_active_variant(variant="el_f")
            reload_el_f = bpy.ops.aacm.load_variant(variant="el_f")
            el_status_after = el_f_row.status

            result = {
                "variant_count": variant_count,
                "initial_status": initial_status,
                "load_nu_f": list(load_nu_f),
                "save_nu_f": list(save_nu_f),
                "nu_f_status_after": nu_f_status_after,
                "nu_f_npz_exists": nu_f_npz_exists,
                "load_el_f": list(load_el_f),
                "cross_gender": list(cross_gender),
                "same_gender": list(same_gender),
                "el_vgroup_count": len(el_vgroups),
                "has_root_in_el": has_root_in_el,
                "el_has_uv": el_has_uv,
                "save_el_f": list(save_el_f),
                "reload_el_f": list(reload_el_f),
                "el_status_after": el_status_after,
            }
    finally:
        aa_costume_maker.unregister()

    print("AACM_RESULT " + json.dumps(result))


if __name__ == "__main__":
    main()
