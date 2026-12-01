"""Headless Blender checks for P5.7: Test on 1.2 (dry-run) and Export Release (1.2 + AAClassic handoff) via panel."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import bpy

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "addon"))

import aa_costume_maker  # noqa: E402

ICONS_DIR = Path("/home/milanvl/Documents/AAEmu/work/extracted/witchcraft_disciple/game/ui/icon/costume_set")


def main() -> None:
    aa_costume_maker.register()
    try:
        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "panel_release"
            bpy.ops.aacm.new_costume(
                directory=str(proj_dir),
                code="sk_aacm_panel001",
                name="AACM Panel Test",
                description="Built entirely from the Blender AA Costume N-panel.",
            )
            p = bpy.context.scene.aacm
            p.target_12 = True
            p.target_aac35 = True
            p.non_temperable = True
            p.item_id = 9_000_011
            p.armor_asset_id = 9_000_011
            p.icon_id_f = 9_000_011
            p.icon_id_m = 9_000_012
            p.item_asset_id_start = 9_000_011

            refs12 = REPO_ROOT / "refs" / "1.2"
            nu_f_dir = refs12 / "game/objects/characters/nuian/female/costume/nu_f_sk_library001"
            nu_m_dir = refs12 / "game/objects/characters/nuian/male/costume/nu_m_sk_library001"

            p.gender_f.diffuse = str(nu_f_dir / "nu_f_sk_library001_df.dds")
            p.gender_f.template_mtl = str(nu_f_dir / "nu_f_sk_library001.mtl")
            if (ICONS_DIR / "nu_f_sk_library001.dds").is_file():
                p.gender_f.icon = str(ICONS_DIR / "nu_f_sk_library001.dds")

            p.gender_m.diffuse = str(nu_m_dir / "nu_m_sk_library001_df.dds")
            p.gender_m.template_mtl = str(nu_m_dir / "nu_m_sk_library001.mtl")
            if (ICONS_DIR / "nu_m_sk_library001.dds").is_file():
                p.gender_m.icon = str(ICONS_DIR / "nu_m_sk_library001.dds")

            # Enable nu_f and nu_m and export them through the panel
            for row in p.variants:
                row.enabled = row.prefix in ("nu_f", "nu_m")
                if row.prefix == "nu_f":
                    row.heel_offset_height = 0.09
                elif row.prefix == "nu_m":
                    row.heel_offset_height = 0.03

            for v in ("nu_f", "nu_m"):
                bpy.ops.aacm.load_variant(variant=v)
                bpy.ops.aacm.export_active_variant(variant=v)

            bpy.ops.aacm.run_preflight()
            pf_errors = p.preflight_errors

            out_dir = proj_dir / "release"
            test12_res = bpy.ops.aacm.test_on_12(out_dir=str(out_dir), patch_pak=False, no_lods=True)
            export_res = bpy.ops.aacm.export_release(out_dir=str(out_dir), no_lods=True)

            rows_12 = json.loads((out_dir / "1.2" / "db" / "rows.json").read_text(encoding="utf-8"))
            aac_handoff = out_dir / "aaclassic_handoff"

            result = {
                "pf_errors": pf_errors,
                "test12_res": list(test12_res),
                "export_res": list(export_res),
                "has_12_apply": (out_dir / "1.2" / "apply.txt").is_file(),
                "has_12_report": (out_dir / "1.2" / "report.md").is_file(),
                "has_aac_handoff": (aac_handoff / "db" / "rows.json").is_file() and (aac_handoff / "report.md").is_file(),
                "item_name": rows_12["items"][0]["name"],
                "item_desc": rows_12["items"][0]["description"],
                "item_id": rows_12["items"][0]["id"],
                "non_temperable_forbids": len(rows_12["item_cap_scale_forbids"]),
                "pak_lines_12": len((out_dir / "1.2" / "apply.txt").read_text(encoding="utf-8").splitlines()),
            }
    finally:
        aa_costume_maker.unregister()

    print("AACM_RESULT " + json.dumps(result))


if __name__ == "__main__":
    main()
