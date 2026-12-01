"""Headless Blender checks for Studio UI overhaul: workspace/auto-config, FileHandlers, Mesh Parts, two-mode panels."""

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
from aa_costume_maker import scene_ops, workspace_ops  # noqa: E402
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
        # 1. Verify panels & FileHandlers registered
        panels_ok = all(
            hasattr(bpy.types, name)
            for name in (
                "AACM_PT_project",
                "AACM_PT_modify_parts",
                "AACM_PT_modify_look",
                "AACM_PT_modify_export",
                "AACM_PT_scratch_ref",
                "AACM_PT_scratch_model",
                "AACM_PT_scratch_mat",
                "AACM_PT_scratch_rig",
                "AACM_PT_scratch_races",
                "AACM_PT_scratch_export",
                "AACM_PT_config",
            )
        )
        file_handlers_ok = (not hasattr(bpy.types, "FileHandler")) or all(
            hasattr(bpy.types, name)
            for name in ("AACM_FH_drop_texture", "AACM_FH_drop_mesh", "AACM_FH_drop_project")
        )

        # 2. Auto-config detection
        setup = workspace_ops.detect_setup_status(bpy.context)

        # 3. Mode switching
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

            # Restore all parts and verify full tri count returns
            bpy.ops.aacm.restore_all_parts()
            tris_restored = _eval_tri_count(costume)

            # 5. Test drop_texture operator
            dummy_png = proj_dir / "textures" / "dropped_df.png"
            from PIL import Image
            Image.new("RGBA", (64, 32), (180, 90, 90, 255)).save(dummy_png)
            drop_res = bpy.ops.aacm.drop_texture(filepath=str(dummy_png))
            dropped_diffuse = p.gender_f.diffuse

            # 6. Test 1-click Auto-Copy Body Weights from Nude
            xfer_res = bpy.ops.aacm.auto_transfer_nude_weights()
            has_root_vg = scene_ops.ROOT_BONE_DEFAULT in costume.vertex_groups

        result = {
            "panels_ok": panels_ok,
            "file_handlers_ok": file_handlers_ok,
            "setup_configured": setup["configured"],
            "modes_seen": modes_seen,
            "scan_res": list(scan_res),
            "parts_count": parts_count,
            "tris_full": tris_full,
            "tris_after_hide": tris_after_hide,
            "exported_tris": exported_tris,
            "tris_restored": tris_restored,
            "drop_res": list(drop_res),
            "dropped_diffuse": dropped_diffuse,
            "xfer_res": list(xfer_res),
            "has_root_vg": has_root_vg,
        }
    finally:
        aa_costume_maker.unregister()

    result["unregistered_clean"] = not hasattr(bpy.types.Scene, "aacm")
    print("AACM_RESULT " + json.dumps(result))


if __name__ == "__main__":
    main()
