"""Overhaul regression tests: Blender Studio checks + pure Python MTL/region/extras tests."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from aacm import (
    config,
    dds,
    mtl,
    normalgen as ng,
    package,
    project as proj,
    regions,
    specgen as sg,
)
from aacm.meshdata import SkinnedMesh

REPO_ROOT = Path(__file__).resolve().parent.parent
BLENDER_SCRIPT = REPO_ROOT / "tests" / "blender" / "addon_overhaul_checks.py"


@pytest.mark.skipif(shutil.which("blender") is None, reason="blender not installed")
def test_overhaul_blender_checks():
    proc = subprocess.run(
        ["blender", "-b", "--factory-startup", "--python", str(BLENDER_SCRIPT)],
        capture_output=True,
        text=True,
        check=False,
        timeout=240,
    )
    assert proc.returncode == 0, f"blender failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("AACM_RESULT ")), None)
    assert line is not None, f"missing AACM_RESULT:\n{proc.stdout}\n{proc.stderr}"
    data = json.loads(line.split(" ", 1)[1])

    # 1. nu_f_sk_prisoner001 (Cut / NoDraw)
    c1 = data["c1_prisoner"]
    if not c1.get("skipped_prisoner"):
        assert c1["cut_slot_is_cut"] is True
        assert c1["hidden_transparent"] is True
        assert c1["hidden_no_emission"] is True
        assert c1["shown_has_cyan_mix"] is True
        assert c1["rehidden_no_emission"] is True
        assert c1["bbox_excludes_cut"] is True
        assert c1["bbox_excl_max_z"] < c1["full_max_z"]
        assert c1["heel_res"] == ["FINISHED"]
        assert c1["tpl_cut_genmask_zero"] is True
        assert c1["tpl_cut_xml_empty_textures"] is True
        assert c1["scan_res"] == ["FINISHED"]
        assert c1["cut_part_tagged"] is True

    # 2. nu_f_sk_yata002 (cross-gender diffuse & D10 skinless)
    c2 = data["c2_yata"]
    assert c2["diffuse_exists"] is True
    assert c2["diffuse_is_male_yata"] is True
    assert c2["mat_count_matches_slots"] is True
    assert c2["has_bogus_skin"] is False
    assert c2["valid"] is True
    assert c2["errors"] == 0

    # 3. Project reopen roundtrip
    c3 = data["c3_roundtrip"]
    assert c3["slots_repopulated"] is True
    assert c3["slot_preset"] == "leather"
    assert c3["slot_normal_strength"] == pytest.approx(1.65, abs=1e-3)
    assert c3["slot_base"] == pytest.approx(0.22, abs=1e-3)
    assert c3["variant_detail"] == 0xF000
    assert c3["colour_variant_count"] == 1
    assert c3["colour_variant_suffix"] == "v100"
    assert c3["loc_de_name"] == "Testkostuem"
    assert c3["material_id_map"] == "textures/material_id.png"
    assert c3["json_region_strength"] == pytest.approx(1.65, abs=1e-3)
    assert c3["json_spec_base"] == pytest.approx(0.22, abs=1e-3)

    # 4. Preview shader, unified cache & UV layout
    c4 = data["c4_preview"]
    assert c4["decoded_png_exists"] is True
    assert c4["decoded_mode"] == "RGBA"
    assert c4["prev_cache_ok"] is True
    assert c4["skin_tex_loaded"] is True
    assert c4["channels_visited"] == ["LIT", "DIFFUSE", "NORMAL", "SPEC_R", "REGIONS", "LIT"]
    assert c4["has_spec_intensity_colour"] is True
    assert c4["spec_intensity_updated"] == pytest.approx(2.75, abs=1e-3)
    assert c4["uv_res"] == ["FINISHED"]
    assert c4["uv_layout_exists"] is True

    # 5. Parts mask -> Auto-Fit propagation
    c5 = data["c5_autofit"]
    assert c5["af_res"] == ["FINISHED"]
    assert c5["tris_masked"] < c5["tris_full"]
    assert c5["nu_npz_exists"] is True
    assert c5["el_npz_exists"] is True
    assert c5["nu_exported_tris"] == c5["tris_masked"]
    assert c5["el_exported_tris"] == c5["nu_exported_tris"]
    assert c5["el_mesh_mtime"] > 0.0

    # 6. Pre-flight checks, diagnostics & rope bones
    c6 = data["c6_preflight"]
    assert c6["pf_res"] == ["FINISHED"]
    assert c6["all_three_flagged"] is True
    assert c6["diagnostics_complete"] is True
    assert c6["fix_safe_res"] == ["FINISHED"]
    assert c6["transforms_resolved"] is True
    assert c6["armature_mod_resolved"] is True
    assert c6["rope_res"] == ["FINISHED"]
    assert c6["rope_in_donor_type"] is True
    if c6["rope_count"] > 0:
        assert c6["rope_chain_added"] is True
        assert c6["rope_vg_added"] is True

    # 7. Registrations & Blender icon validation
    c7 = data["c7_registrations"]
    assert c7["uilist_ok"] is True
    assert c7["missing_ops"] == []
    assert c7["invalid_icons"] == []

    # 8. Unregister cleanup
    c8 = data["c8_unregister"]
    assert c8["scene_prop_removed"] is True
    assert c8["debounce_timer_stopped"] is True
    assert c8["bg_poll_timer_stopped"] is True


def test_non_destructive_mtl_and_cut_preservation():
    env_cubemap = "game/textures/cubemaps/beach_blur2.dds"
    tpl = mtl.MaterialFile(
        attrs={"MtlFlags": "524544", "SpecularLevel": "1"},
        public_params={"FresnelScale": "1", "AmbientMultiplier": "1", "FresnelBias": "0", "ReflectAmount": "0.25"},
        submaterials=[
            mtl.SubMaterial(
                name="armor_metal",
                shader="Metal",
                genmask=0x100,
                attrs={"MtlFlags": "524416", "SpecularLevel": "2", "sRGB": "2", "Shininess": "32"},
                textures=[
                    mtl.TextureSlot("Diffuse", "game/old_df.dds"),
                    mtl.TextureSlot("Specular", "game/old_sp.dds"),
                    mtl.TextureSlot("Bumpmap", "game/old_ddn.dds"),
                    mtl.TextureSlot("Environment", env_cubemap),
                ],
                public_params={"FresnelScale": "1.5", "ReflectAmount": "0.6"},
            ),
            mtl.SubMaterial(
                name="cut_volume",
                shader="Cut",
                genmask=0,
                attrs={"MtlFlags": "524416", "SpecularLevel": "1", "sRGB": "2"},
                textures=[],
                has_textures_elem=True,
            ),
            mtl.SubMaterial(
                name="skin",
                shader="Humanskin",
                genmask=0xA002,
            ),
        ],
    )

    res = mtl.generate(
        tpl,
        "1.2",
        "nu_f",
        src_target="aac35",
        textures={
            "Diffuse": "game/new_df.dds",
            "Specular": "game/new_sp.dds",
            "Normalmap": "game/new_ddn.dds",
        },
    )

    metal_sub = res.material.submaterials[0]
    cut_sub = res.material.submaterials[1]
    assert metal_sub.shader == "Metal"
    assert metal_sub.attrs.get("sRGB") == "2"
    assert metal_sub.public_params == {"FresnelScale": "1.5", "ReflectAmount": "0.6"}
    tex_by_map = {t.map: t.file for t in metal_sub.textures}
    assert tex_by_map["Environment"] == env_cubemap
    assert tex_by_map["Bumpmap"] == "game/new_ddn.dds"
    assert tex_by_map["Diffuse"] == "game/new_df.dds"
    assert tex_by_map["Specular"] == "game/new_sp.dds"

    assert cut_sub.shader == "Cut"
    assert cut_sub.genmask == 0
    assert cut_sub.textures == []
    assert res.material.public_params == tpl.public_params
    assert 'sRGB="2"' in res.xml
    assert "<PublicParams " in res.xml
    assert 'GenMask="0"' in res.xml
    assert "<Textures />" in res.xml


def test_material_id_subregions_preview_and_release(tmp_path):
    w, h = 96, 32
    # Full-sheet quad on slot 0 ("cos", Illum split+glossz)
    tris = np.array(
        [
            [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0]],
            [[0.0, 0.0], [1.0, 1.0], [0.0, 1.0]],
        ],
        dtype=float,
    )
    mesh = SkinnedMesh(
        positions=np.zeros((6, 3)),
        faces=np.arange(6).reshape(2, 3),
        face_material=np.array([0, 0]),
        loop_uv=tris,
        loop_normal=np.zeros((2, 3, 3)),
        bone_names=["Bip01 Pelvis"],
        weight_bones=np.zeros((6, 4), int),
        weights=np.zeros((6, 4)),
    )
    slots = [
        regions.Slot(0, "cos", "illum", sg.SPLIT_GLOSS_MAP | sg.GLOSSNESS_GLOSSZ, {"diffuse": "game/a_df.dds"}),
    ]

    # Painted Material-ID PNG: cloth [0..32), metal [32..64), skin_flat [64..96)
    id_arr = np.zeros((h, w, 3), dtype=np.uint8)
    id_arr[:, :32] = regions.PAINTED_REGION_PALETTE["cloth"]
    id_arr[:, 32:64] = regions.PAINTED_REGION_PALETTE["metal"]
    id_arr[:, 64:] = regions.PAINTED_REGION_PALETTE["skin_flat"]
    id_png = tmp_path / "material_id.png"
    Image.fromarray(id_arr, "RGB").save(id_png)
    loaded_id = np.asarray(Image.open(id_png).convert("RGB"))

    rm = regions.build(mesh, slots, w, h, padding=2)
    rm2 = regions.apply_material_id_map(rm, loaded_id)
    assert any(s.name == "id:metal" for s in rm2.slots)
    assert (rm2.labels[:, 80] == regions.SKIN).all()
    assert not rm2.core[:, 80].any()

    # Non-flat diffuse pattern so normalgen produces clear tilt differences across strength overrides
    xx = np.linspace(0, 6 * np.pi, w)[None, :]
    yy = np.linspace(0, 2 * np.pi, h)[:, None]
    pattern = 128.0 + 60.0 * np.sin(xx) * np.cos(yy)
    diffuse = np.repeat(pattern[..., None], 3, axis=-1).clip(0, 255)

    n_spec = dds.MapSpec(w, h, 1, b"DXT1", dds.CRY_NORMALMAP)
    s_spec = dds.MapSpec(w, h, 1, b"DXT1", dds.CRY_SRGB)

    n_settings = ng.NormalSettings(
        diffuse=ng.DiffuseDetailLayer(enabled=True, strength=2.0),
        region_strength={"cos": 0.4, "metal": 2.2},
        padding=2,
        seam_fade=0,
    )
    n_res = ng.generate(diffuse, rm2, n_settings, spec=n_spec)

    s_settings = sg.SpecularSettings(
        regions={"cos": sg.preset("cloth")},
        padding=2,
    )
    s_res = sg.generate(diffuse, n_res.normals, rm2, s_settings, spec=s_spec)

    # Normal tilt magnitude: metal (2.2x) > cloth (0.4x) > skin_flat (0, flat)
    tilt = np.linalg.norm(n_res.normals[..., :2], axis=-1)
    cloth_tilt = float(tilt[8:24, 8:24].mean())
    metal_tilt = float(tilt[8:24, 40:56].mean())
    skin_tilt = float(tilt[8:24, 72:88].mean())
    assert metal_tilt > cloth_tilt * 2.0
    assert skin_tilt < 1e-6

    # Specular R/G/B: metal has high R/G/B (base 0.30, refl 0.6, shin 0.9), cloth low, skin_flat zero
    cloth_sp = s_res.rgb[16, 16]
    metal_sp = s_res.rgb[16, 48]
    skin_sp = s_res.rgb[16, 80]
    assert metal_sp[0] > cloth_sp[0] + 0.15
    assert metal_sp[1] == pytest.approx(0.6, abs=0.05)
    assert metal_sp[2] == pytest.approx(0.9, abs=0.02)
    assert np.allclose(skin_sp, 0.0)


def test_extras_binary_packaging(tmp_path):
    refs = config.refs_dir()
    nu_f = refs / "1.2/game/objects/characters/nuian/female/costume/nu_f_sk_library001"

    dye_mask_p = tmp_path / "dye_mask.png"
    Image.new("RGB", (64, 32), (255, 0, 0)).save(dye_mask_p)
    v100_df_p = tmp_path / "v100_df.png"
    Image.new("RGBA", (64, 32), (180, 40, 40, 255)).save(v100_df_p)

    p = proj.CostumeProject(
        code="sk_expkg001",
        name="Extras Packaging Test",
        targets=["1.2"],
        lods=proj.LodConfig(enabled=False),
        genders={
            "f": proj.GenderConfig(
                diffuse=str(nu_f / "nu_f_sk_library001_df.dds"),
                template_mtl=str(nu_f / "nu_f_sk_library001.mtl"),
                dye_mask=str(dye_mask_p),
            )
        },
        variants={
            "nu_f": proj.VariantConfig(mesh=str(nu_f / "nu_f_sk_library001.chr"), heel_offset_height=0.09),
        },
        extras=proj.ExtrasConfig(
            dyeing=True,
            colour_variants=[proj.ColourVariant(suffix="v100", diffuse_f=str(v100_df_p), name="Crimson")],
            hood=proj.HoodVariant(enabled=True, meshes={"nu_f": str(nu_f / "nu_f_sk_library001.chr")}),
        ),
    )

    rel = package.build_release(p, "1.2", tmp_path / "rel12", base_dir=tmp_path)
    assert rel.apply_list is not None and rel.apply_list.is_file()
    apply_txt = rel.apply_list.read_text(encoding="utf-8")

    expected_suffixes = (
        "nu_f_sk_expkg001_dyeing_df.dds",
        "nu_f_sk_expkg001_mask.dds",
        "nu_f_sk_expkg001_v100_df.dds",
        "nu_f_sk_expkg001_h.chr",
    )
    for suf in expected_suffixes:
        assert any(k.endswith(suf) for k in rel.pak_files), f"missing {suf} in rel.pak_files"
        assert suf in apply_txt, f"missing {suf} in apply.txt"


def test_build_chr_accepts_stock_donors_with_skin_pos_drift():
    from aacm import build, exportdata
    from aacm.chr import CostumeChr, SKIN_FRAME
    from aacm.chunkfile import ChunkFile
    from aacm.chunks import STREAM_NORMALS, STREAM_TANGENTS, STREAM_TEXCOORDS

    refs = config.refs_dir()
    wa_m_chr = refs / "aac35/game/objects/characters/warborn/male/costume/wa_m_sk_prisoner001/wa_m_sk_prisoner001.chr"
    if not wa_m_chr.is_file():
        pytest.skip("wa_m_sk_prisoner001 ref not extracted")

    donor = CostumeChr.read_file(wa_m_chr)
    # Confirm the stock asset itself exhibits the historical >2e-5m skin-position rounding drift
    assert any("skin vertex positions" in p for p in donor.check())

    sv, e = donor.skin_vertices.verts, donor.ext2int.map.astype(np.int64)
    t = donor.stream(STREAM_TANGENTS).data
    tan = t["tangent"][:, :3] / 32767.0 * SKIN_FRAME
    sign = -np.sign(t["tangent"][:, 3]).astype(np.float64)
    rv_mat = np.zeros(len(e), np.int64)
    tri_mat = np.zeros(len(donor.indices) // 3, np.int64)
    for s in donor.subsets.subsets:
        rv_mat[s["first_vert"] : s["first_vert"] + s["num_verts"]] = s["mat_id"]
        tri_mat[s["first_index"] // 3 : (s["first_index"] + s["num_indices"]) // 3] = s["mat_id"]
    c_rv = donor.indices.astype(np.int64)
    c_uv = donor.stream(STREAM_TEXCOORDS).data.astype(np.float64)[c_rv]
    c_n = (donor.stream(STREAM_NORMALS).data.astype(np.float64) * SKIN_FRAME)[c_rv]
    c_t = np.concatenate([tan, sign[:, None]], 1)[c_rv]
    c_v = e[c_rv]
    c_mat = np.repeat(tri_mat, 3)

    new_c_idx, first = exportdata.split_corners(c_v, c_uv, c_n, c_t, c_mat)
    order = np.argsort(tri_mat, kind="stable")
    em = exportdata.ExportMesh(
        positions=sv["pos"].astype(np.float64),
        weight_bones=sv["bone_ids"].astype(np.int64),
        weights=sv["weights"].astype(np.float64),
        bone_names=list(donor.bones.names),
        rv_vertex=c_v[first],
        rv_uv=c_uv[first],
        rv_normal=c_n[first],
        rv_tangent=c_t[first],
        rv_material=c_mat[first],
        triangles=new_c_idx.reshape(-1, 3)[order],
        tri_material=tri_mat[order],
        material_names=[f"slot_{i}" for i in range(int(rv_mat.max()) + 1)],
    )

    built, rep = build.build_chr(em, CostumeChr.read_file(wa_m_chr), mtl_name="wa_m_sk_test001")
    back = CostumeChr(ChunkFile.read(built.to_bytes()))
    assert rep["triangles"] == len(em.triangles)
    assert back.check() == []

    # Structural defects on donor still raise BuildError fast
    broken = CostumeChr.read_file(wa_m_chr)
    broken.mesh.stream_chunk_ids[STREAM_NORMALS] = 0
    with pytest.raises(build.BuildError, match="the donor breaks the file rules"):
        build.build_chr(em, broken, mtl_name="wa_m_sk_test001")


def test_skin_atlas_reserved_uv_warning(tmp_path):
    from aacm import exportdata, validate
    from aacm.chr import CostumeChr

    # Unit check on regions.uv_in_skin_reserved_zone (game V=0 top, V=1 bottom)
    assert bool(regions.uv_in_skin_reserved_zone(np.array([0.80]), np.array([0.20]))[0]) is True   # top-right 512x512
    assert bool(regions.uv_in_skin_reserved_zone(np.array([0.80]), np.array([0.75]))[0]) is False  # usable bottom [0.75..0.875]
    assert bool(regions.uv_in_skin_reserved_zone(np.array([0.92]), np.array([0.75]))[0]) is True   # bottom-right 256x512
    assert bool(regions.uv_in_skin_reserved_zone(np.array([0.50]), np.array([0.20]))[0]) is False  # usable left area

    refs = config.refs_dir()
    base_chr = refs / "1.2/game/objects/characters/nuian/female/nude/nu_f_base.chr"
    bone_names = list(CostumeChr.read_file(base_chr).bones.names)
    pelvis_idx = bone_names.index("Bip01 Pelvis")

    # Build a tiny 2-triangle mesh: slot 0 = cos (non-skin), slot 1 = skin (Humanskin)
    pos = np.array(
        [[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [0, 1, 1]],
        dtype=np.float64,
    )
    wb = np.zeros((6, 4), dtype=np.int64)
    wb[:, 0] = pelvis_idx
    w = np.zeros((6, 4), dtype=np.float64)
    w[:, 0] = 1.0
    nrm = np.tile([0.0, -1.0, 0.0], (6, 1))
    tan = np.tile([1.0, 0.0, 0.0, 1.0], (6, 1))
    tris = np.array([[0, 1, 2], [3, 4, 5]], dtype=np.int64)

    df_png = tmp_path / "df.png"
    Image.new("RGBA", (2048, 1024), (120, 120, 120, 255)).save(df_png)
    tpl_mtl = tmp_path / "tpl.mtl"
    mtl.write(
        mtl.MaterialFile(
            attrs={"MtlFlags": "524544"},
            submaterials=[
                mtl.SubMaterial(name="cos", shader="Illum", genmask=0x2801008094),
                mtl.SubMaterial(name="skin", shader="Humanskin", genmask=0x2000100001),
            ],
        ),
        tpl_mtl,
    )

    # 1. Non-skin triangle in top-right (U=0.82, V_game=0.15) -> must emit WARNING (not error)
    uv_bad = np.array(
        [[0.80, 0.15], [0.85, 0.15], [0.82, 0.25], [0.90, 0.20], [0.95, 0.20], [0.92, 0.30]],
        dtype=np.float64,
    )
    bad_npz = tmp_path / "bad.npz"
    exportdata.ExportMesh(
        positions=pos, weight_bones=wb, weights=w, bone_names=bone_names,
        rv_vertex=np.arange(6), rv_uv=uv_bad, rv_normal=nrm, rv_tangent=tan,
        rv_material=np.array([0, 0, 0, 1, 1, 1]),
        triangles=tris, tri_material=np.array([0, 1]),
        material_names=["cos", "skin"],
    ).save(bad_npz)

    proj_obj = proj.CostumeProject(
        code="sk_uvzone001",
        name="UV Zone Test",
        targets=["1.2"],
        genders={"f": proj.GenderConfig(diffuse=str(df_png), template_mtl=str(tpl_mtl))},
        variants={"nu_f": proj.VariantConfig(mesh=str(bad_npz), enabled=True)},
    )
    rep_bad = validate.validate(proj_obj, base_dir=tmp_path, refs_root=refs)
    assert rep_bad.ok is True
    uv_warns = [i for i in rep_bad.warnings if i.check == "uv_in_skin_reserved_zone"]
    assert len(uv_warns) == 1 and "1 non-skin triangle" in uv_warns[0].message

    # 2. Move non-skin triangle out (left of U=0.75) while keeping Humanskin on the right -> zero warning
    uv_good = uv_bad.copy()
    uv_good[:3, 0] = [0.20, 0.25, 0.22]
    good_npz = tmp_path / "good.npz"
    exportdata.ExportMesh(
        positions=pos, weight_bones=wb, weights=w, bone_names=bone_names,
        rv_vertex=np.arange(6), rv_uv=uv_good, rv_normal=nrm, rv_tangent=tan,
        rv_material=np.array([0, 0, 0, 1, 1, 1]),
        triangles=tris, tri_material=np.array([0, 1]),
        material_names=["cos", "skin"],
    ).save(good_npz)
    proj_obj.variants["nu_f"].mesh = str(good_npz)
    rep_good = validate.validate(proj_obj, base_dir=tmp_path, refs_root=refs)
    assert not any(i.check == "uv_in_skin_reserved_zone" for i in rep_good.warnings)
