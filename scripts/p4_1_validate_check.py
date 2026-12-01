"""P4.1 done check: build a test project with known faults and verify every check fires across all 3 levels."""

from __future__ import annotations

import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

from aacm import config, exportdata, mtl, project as proj, validate as val


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        diff = tmp / "df.png"
        Image.new("RGB", (512, 256), (128, 128, 128)).save(diff)

        tpl_mtl = tmp / "tpl.mtl"
        mtl.write(mtl.MaterialFile(submaterials=[mtl.SubMaterial("cos", "Layeredmaterial", 0)]), tpl_mtl)

        _, root_name = val._base_bone_names("1.2", "nu_f", config.refs_dir())
        bids = np.zeros((5, 4), np.int32)
        wts = np.zeros((5, 4), np.float32)
        bids[0, 0], wts[0, 0] = 0, 1.0  # root bone
        bids[1, 0], wts[1, 0] = 1, 1.0  # AAC-only bone
        bids[2, 0], wts[2, 0] = 2, 1.0  # unknown bone
        bids[3, 0], wts[3, 0] = 3, 0.5  # unnormalised
        # vert 4 unweighted
        pos = np.zeros((5, 3), np.float64)
        m = exportdata.ExportMesh(
            positions=pos,
            weight_bones=bids.astype(np.int64),
            weights=wts.astype(np.float64),
            bone_names=[root_name, "ropeTail01_01", "fake_bone_xyz", "Bip01 Pelvis"],
            rv_vertex=np.arange(5, dtype=np.int64),
            rv_uv=np.zeros((5, 2), np.float64),
            rv_normal=np.tile([0.0, 0.0, 1.0], (5, 1)),
            rv_tangent=np.tile([1.0, 0.0, 0.0, 1.0], (5, 1)),
            rv_material=np.zeros(5, dtype=np.int64),
            triangles=np.zeros((12_500, 3), np.int64),
            tri_material=np.zeros(12_500, np.int64),
            material_names=["cos", "extra"],
        )
        mesh_p = tmp / "nu_f.npz"
        m.save(mesh_p)

        p = proj.CostumeProject(
            code="BadCode!",
            name="Faulty Test",
            ids=proj.IdsConfig(item_id=100),
            targets=["1.2", "bogus"],
            genders={"f": proj.GenderConfig(diffuse=str(diff), template_mtl=str(tpl_mtl))},
            variants={
                "nu_f": proj.VariantConfig(mesh=str(mesh_p), heel_offset_height=0.8),
                "el_f": proj.VariantConfig(mesh=str(tmp / "missing.npz")),
            },
        )
        p.save(tmp / "costume.json")
        loaded = proj.CostumeProject.load(tmp / "costume.json")
        rep = val.validate(loaded)
        out = Path("out/p4.1")
        out.mkdir(parents=True, exist_ok=True)
        rep.save(out / "report.md", out / "report.json")

        expected = {
            "invalid_code", "id_below_minimum", "invalid_target", "texture_resize",
            "missing_icon", "missing_skin_slot", "mtl_12_translation", "missing_variant",
            "heel_height_range", "high_triangle_count", "unweighted_vertices",
            "unnormalised_weights", "material_slot_mismatch", "root_bone_weighted",
            "aac_bone_remap", "unknown_bone", "missing_variant_file",
        }
        got = rep.check_ids()
        missing = expected - got
        ok = not missing and loaded.to_dict() == p.to_dict()
        print(f"errors={len(rep.errors)}, autofixes={len(rep.autofixes)}, warnings={len(rep.warnings)}")
        print(f"triggered checks ({len(got)}): {sorted(got)}")
        if missing:
            print(f"MISSING checks: {sorted(missing)}")
        print("P4.1 check:", "PASS" if ok else "FAIL")
        return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
