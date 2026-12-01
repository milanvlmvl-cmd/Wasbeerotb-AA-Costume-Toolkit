"""Headless Blender checks for P5.5: ArcheAge viewport preview shader (Blinn-Phong, split gloss, sRGB spec, Y+ normals)."""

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
            proj_dir = Path(td) / "prev_demo"
            bpy.ops.aacm.new_costume(directory=str(proj_dir), code="sk_prev_demo001", name="Preview Demo")
            p = bpy.context.scene.aacm
            p.active_gender = "f"
            gp = p.gender_f

            ref_dir = REPO_ROOT / "refs/1.2/game/objects/characters/nuian/female/costume/nu_f_sk_library001"
            gp.diffuse = str(ref_dir / "nu_f_sk_library001_df.dds")
            gp.template_mtl = str(ref_dir / "nu_f_sk_library001.mtl")
            bpy.ops.aacm.load_slots_from_mtl()

            bpy.ops.aacm.load_variant(variant="nu_f")
            bpy.ops.aacm.export_active_variant(variant="nu_f")

            # Generate preview maps via CLI subprocess and apply ArcheAge viewport shader
            res = bpy.ops.aacm.apply_preview_shader(generate_maps=True)

            cos_obj = bpy.data.objects.get("nu_f_costume")
            mats = {}
            for mat in cos_obj.data.materials:
                if mat is None:
                    continue
                nodes = mat.node_tree.nodes if mat.use_nodes else {}
                sp_node = nodes.get("AA_Specular")
                ddn_node = nodes.get("AA_Normal")
                nmap_node = nodes.get("AA_NormalMap")
                mats[mat.name.lower()] = {
                    "is_preview": bool(mat.get("aacm_preview_shader")),
                    "locked_skin": bool(mat.get("aacm_locked_skin")),
                    "mode": mat.get("aacm_preview_mode"),
                    "has_split_node": "AA_SplitGloss" in nodes,
                    "has_blinn_roughness": "AA_BlinnPhongRoughness" in nodes,
                    "has_colour_luma": "AA_ColourSpecLuma" in nodes,
                    "spec_colorspace": sp_node.image.colorspace_settings.name if (sp_node and sp_node.image) else None,
                    "ddn_colorspace": ddn_node.image.colorspace_settings.name if (ddn_node and ddn_node.image) else None,
                    "normal_space": nmap_node.space if nmap_node else None,
                }

            result = {
                "apply_res": list(res),
                "preview_pngs_exist": (
                    (proj_dir / ".preview" / "preview_f_df.png").is_file()
                    and (proj_dir / ".preview" / "preview_f_ddn.png").is_file()
                    and (proj_dir / ".preview" / "preview_f_sp.png").is_file()
                ),
                "mats": mats,
            }
    finally:
        aa_costume_maker.unregister()

    print("AACM_RESULT " + json.dumps(result))


if __name__ == "__main__":
    main()
