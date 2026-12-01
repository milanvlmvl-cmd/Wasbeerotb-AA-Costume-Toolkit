"""Headless Blender checks for P5.14: Same-Gender Auto-Fit Across Races (D7) + Batch Export."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import bpy
import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "addon"))
sys.path.insert(0, str(REPO_ROOT / "src"))

import aa_costume_maker  # noqa: E402
from aa_costume_maker import autofit_ops, cli_bridge, sync  # noqa: E402
from aacm.exportdata import ExportMesh  # noqa: E402


def main() -> None:
    aa_costume_maker.register()
    registered_extra = []
    for cls in autofit_ops.CLASSES:
        if not hasattr(bpy.types, cls.__name__):
            bpy.utils.register_class(cls)
            registered_extra.append(cls)

    try:
        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "autofit_demo"
            bpy.ops.aacm.new_costume(
                directory=str(proj_dir),
                code="sk_autofit_demo001",
                name="Auto-Fit Demo",
            )
            p = bpy.context.scene.aacm
            refs = cli_bridge.find_refs_dir()

            # Enable nu_f, el_f, ha_f, fe_f (disable others so auto-fit & validate target these 4)
            target_set = {"nu_f", "el_f", "ha_f", "fe_f"}
            with sync.suppress_sync():
                p.target_12 = True
                p.target_aac35 = False
                for row in p.variants:
                    row.enabled = row.prefix in target_set
            sync.save_to_json(bpy.context.scene)

            # 1. Load + export nu_f master (meshes/nu_f.npz)
            load_res = bpy.ops.aacm.load_variant(variant="nu_f")
            export_res = bpy.ops.aacm.export_active_variant(variant="nu_f")
            nu_f_npz = proj_dir / "meshes" / "nu_f.npz"
            assert nu_f_npz.is_file(), "meshes/nu_f.npz not created"

            # 2. Verify cross-gender (nu_m -> el_f) is blocked per Decision D7 (API + operator)
            d7_api_blocked = False
            try:
                autofit_ops.autofit_export_mesh(nu_f_npz, "nu_m", "el_f", refs, target="1.2")
            except ValueError as exc:
                d7_api_blocked = "Decision D7" in str(exc)

            d7_op_blocked = False
            try:
                op_res = list(
                    bpy.ops.aacm.autofit_same_gender(
                        source_variant="nu_m",
                        target_variants="el_f",
                    )
                )
                d7_op_blocked = op_res == ["CANCELLED"]
            except RuntimeError as exc:
                d7_op_blocked = "Decision D7" in str(exc)

            # 3. Run same-gender auto-fit from nu_f -> el_f, ha_f, fe_f
            autofit_res = bpy.ops.aacm.autofit_same_gender(source_variant="nu_f")
            autofit_status = p.last_status

            variant_stats: dict[str, dict] = {}
            for v in ("nu_f", "el_f", "ha_f", "fe_f"):
                npz = proj_dir / "meshes" / f"{v}.npz"
                assert npz.is_file(), f"Missing {npz}"
                em = ExportMesh.load(npz)
                checks = em.check()
                bip01_idx = em.bone_names.index("Bip01") if "Bip01" in em.bone_names else -1
                bip01_weight_max = (
                    float(em.weights[em.weight_bones == bip01_idx].max())
                    if bip01_idx >= 0 and np.any(em.weight_bones == bip01_idx)
                    else 0.0
                )
                row = next(r for r in p.variants if r.prefix == v)
                variant_stats[v] = {
                    "exists": True,
                    "check_errors": checks,
                    "vertices": int(len(em.positions)),
                    "triangles": int(len(em.triangles)),
                    "z_min": float(em.positions[:, 2].min()),
                    "z_max": float(em.positions[:, 2].max()),
                    "z_span": float(em.positions[:, 2].max() - em.positions[:, 2].min()),
                    "bip01_weight_max": bip01_weight_max,
                    "row_mesh": row.mesh,
                    "row_status": row.status,
                }

            # 4. Verify UVs and topology are preserved identically across auto-fitted variants
            em_nu = ExportMesh.load(nu_f_npz)
            uv_preserved = {}
            for v in ("el_f", "ha_f", "fe_f"):
                em_v = ExportMesh.load(proj_dir / "meshes" / f"{v}.npz")
                uv_preserved[v] = bool(
                    np.array_equal(em_nu.triangles, em_v.triangles)
                    and np.allclose(em_nu.rv_uv, em_v.rv_uv, atol=1e-7)
                    and em_nu.material_names == em_v.material_names
                )

            # 5. Test batch_export_variants on the scene's AA Costume collection
            batch_res = bpy.ops.aacm.batch_export_variants()
            batch_status = p.last_status

            # 6. Set diffuse + template_mtl on gender_f and run `aacm validate`
            donor_dir = refs / "1.2" / "game/objects/characters/nuian/female/costume/nu_f_sk_library001"
            with sync.suppress_sync():
                p.gender_f.diffuse = str(donor_dir / "nu_f_sk_library001_df.dds")
                p.gender_f.template_mtl = str(donor_dir / "nu_f_sk_library001.mtl")
            sync.save_to_json(bpy.context.scene)

            val_res = cli_bridge.validate_project(p.costume_json, refs_dir=str(refs))
            val_data = val_res.data or {}
            val_issues = val_data.get("issues", [])
            mesh_skel_errors = [
                iss
                for iss in val_issues
                if iss.get("level") == "error"
                and (
                    "mesh" in iss.get("check", "")
                    or "bone" in iss.get("check", "")
                    or "weight" in iss.get("check", "")
                    or "skeleton" in iss.get("check", "")
                    or "root" in iss.get("check", "")
                    or iss.get("scope", "") in target_set
                )
            ]

            result = {
                "load_res": list(load_res),
                "export_res": list(export_res),
                "d7_api_blocked": d7_api_blocked,
                "d7_op_blocked": d7_op_blocked,
                "autofit_res": list(autofit_res),
                "autofit_status": autofit_status,
                "variant_stats": variant_stats,
                "uv_preserved": uv_preserved,
                "batch_res": list(batch_res),
                "batch_status": batch_status,
                "validate_ok": bool(val_data.get("ok", False)),
                "validate_error_count": int(val_data.get("counts", {}).get("errors", -1)),
                "mesh_skel_errors": mesh_skel_errors,
                "validate_issues": val_issues,
            }
    finally:
        for cls in reversed(registered_extra):
            bpy.utils.unregister_class(cls)
        aa_costume_maker.unregister()

    print("AACM_RESULT " + json.dumps(result))


if __name__ == "__main__":
    main()
