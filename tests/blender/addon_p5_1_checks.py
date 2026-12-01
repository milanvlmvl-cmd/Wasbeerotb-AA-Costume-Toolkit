"""Headless Blender checks for P5.1: add-on shell, New Costume, CLI subprocess, two-way costume.json sync."""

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
        panel_ok = hasattr(bpy.types, "AACM_PT_project") and bpy.types.AACM_PT_project.bl_category == "AA Costume"
        cli_res = bpy.ops.aacm.check_cli()
        cli_status = bpy.context.scene.aacm.last_status

        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "demo_costume"
            new_res = bpy.ops.aacm.new_costume(
                directory=str(proj_dir),
                code="sk_panel_demo001",
                name="Panel Demo",
                description="Built via N-panel",
            )
            cj = proj_dir / "costume.json"
            p = bpy.context.scene.aacm

            # Edit properties in Blender -> verify automatic sync to costume.json
            p.name = "Updated Panel Name"
            p.description = "Custom designer tooltip"
            p.item_id = 9_000_042
            p.non_temperable = True
            nu_f = next(v for v in p.variants if v.prefix == "nu_f")
            nu_f.heel_offset_height = 0.085

            disk_after_edit = json.loads(cj.read_text(encoding="utf-8"))

            # Edit costume.json externally -> reload into Blender
            disk_after_edit["name"] = "External JSON Edit"
            disk_after_edit["ids"]["icon_id_m"] = 9_000_099
            disk_after_edit["variants"]["nu_f"]["heel_offset_height"] = 0.045
            cj.write_text(json.dumps(disk_after_edit, indent=2), encoding="utf-8")

            reload_res = bpy.ops.aacm.reload_project()
            reloaded = {
                "name": p.name,
                "icon_id_m": p.icon_id_m,
                "nu_f_heel": round(nu_f.heel_offset_height, 4),
            }

        result = {
            "panel_ok": panel_ok,
            "cli_res": list(cli_res),
            "cli_status": cli_status,
            "new_res": list(new_res),
            "disk_name": disk_after_edit["name"],
            "disk_description": disk_after_edit["description"],
            "disk_item_id": disk_after_edit["ids"]["item_id"],
            "disk_non_temperable": disk_after_edit["non_temperable"],
            "disk_nu_f_heel": round(disk_after_edit["variants"]["nu_f"]["heel_offset_height"], 4),
            "reload_res": list(reload_res),
            "reloaded": reloaded,
        }
    finally:
        aa_costume_maker.unregister()

    result["unregistered_clean"] = not hasattr(bpy.types.Scene, "aacm")
    print("AACM_RESULT " + json.dumps(result))


if __name__ == "__main__":
    main()
