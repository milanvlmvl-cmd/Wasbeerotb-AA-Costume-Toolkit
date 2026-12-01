"""Headless Blender checks for P5.4: material slots, restricted shaders, D6 split/colour switch, textures, sliders."""

from __future__ import annotations

import json
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import bpy

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "addon"))

import aa_costume_maker  # noqa: E402


def main() -> None:
    aa_costume_maker.register()
    try:
        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "mat_demo"
            bpy.ops.aacm.new_costume(directory=str(proj_dir), code="sk_mat_demo001", name="Mat Demo")
            p = bpy.context.scene.aacm
            p.active_gender = "f"
            gp = p.gender_f

            # 1. Load slots from real sk_library001 .mtl
            ref_mtl = REPO_ROOT / "refs/1.2/game/objects/characters/nuian/female/costume/nu_f_sk_library001/nu_f_sk_library001.mtl"
            gp.template_mtl = str(ref_mtl)
            load_res = bpy.ops.aacm.load_slots_from_mtl()
            loaded_slots = [
                {"name": s.name, "shader": s.shader, "split": s.split_gloss, "glossz": s.use_glossz, "is_skin": s.is_skin}
                for s in gp.slots
            ]

            # 2. Verify locked skin slot cannot be deleted by default
            skin_idx = next(i for i, s in enumerate(gp.slots) if s.is_skin)
            gp.active_slot_index = skin_idx
            try:
                bpy.ops.aacm.remove_material_slot()
                skin_delete_blocked = False
            except RuntimeError:
                skin_delete_blocked = True

            # 3. Switch cos2 to Illum + split_gloss=True, then back to Cloth -> must force split_gloss=False (D6)
            cos2 = next(s for s in gp.slots if s.name.lower() == "cos2")
            cos2.shader = "Illum"
            cos2.split_gloss = True
            cos2.shader = "Cloth"
            cloth_forces_colour = not cos2.split_gloss

            # 4. Apply metal preset on cos & tweak normal sliders -> verify sync to costume.json
            cos = next(s for s in gp.slots if s.name.lower() == "cos")
            cos.preset = "metal"
            cos.normal_strength = 1.4
            gp.ddn_diffuse_fine = 0.85
            gp.ddn_diffuse_strength = 2.5

            # 5. Write template_f.mtl and inspect GenMask bits
            write_res = bpy.ops.aacm.write_template_mtl()
            written_mtl = proj_dir / "materials" / "template_f.mtl"
            xml_root = ET.parse(written_mtl).getroot()
            written_subs = []
            for m in xml_root.find("SubMaterials").findall("Material"):
                gm = int(m.get("GenMask", "0"), 16)
                written_subs.append({
                    "name": m.get("Name"),
                    "shader": m.get("Shader"),
                    "has_split_bit": bool(gm & 0x8),
                    "has_glossz_bit": bool(gm & 0x800000000),
                })

            disk = json.loads((proj_dir / "costume.json").read_text(encoding="utf-8"))
            cos_disk_spec = disk["genders"]["f"]["specular"]["regions"][cos.name]
            disk_ddn_fine = disk["genders"]["f"]["normal"]["diffuse"]["fine"]
            disk_cos_nstr = disk["genders"]["f"]["normal"]["region_strength"][cos.name]

            result = {
                "load_res": list(load_res),
                "loaded_slots": loaded_slots,
                "skin_delete_blocked": skin_delete_blocked,
                "cloth_forces_colour": cloth_forces_colour,
                "write_res": list(write_res),
                "written_subs": written_subs,
                "cos_disk_spec": cos_disk_spec,
                "disk_ddn_fine": disk_ddn_fine,
                "disk_cos_nstr": disk_cos_nstr,
            }
    finally:
        aa_costume_maker.unregister()

    print("AACM_RESULT " + json.dumps(result))


if __name__ == "__main__":
    main()
