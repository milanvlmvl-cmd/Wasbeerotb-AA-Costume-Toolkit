import numpy as np
from PIL import Image

from aacm import config, exportdata, mtl, project as proj, validate as val


def _make_mesh(path, *, n_verts=4, n_tris=2, n_mats=3, bone_names=None, bone_ids=None, weights=None):
    bone_names = bone_names or ["Bip01 Pelvis"]
    pos = np.zeros((n_verts, 3), np.float64)
    nrm = np.tile([0.0, 0.0, 1.0], (n_verts, 1))
    tan = np.tile([1.0, 0.0, 0.0, 1.0], (n_verts, 1))
    uv = np.zeros((n_verts, 2), np.float64)
    tris = np.zeros((n_tris, 3), np.int64)
    fmat = np.zeros(n_tris, np.int64)
    if bone_ids is None:
        bone_ids = np.zeros((n_verts, 4), np.int64)
    if weights is None:
        weights = np.zeros((n_verts, 4), np.float64)
        weights[:, 0] = 1.0
    m = exportdata.ExportMesh(
        positions=pos,
        weight_bones=bone_ids.astype(np.int64),
        weights=weights.astype(np.float64),
        bone_names=bone_names,
        rv_vertex=np.arange(n_verts, dtype=np.int64),
        rv_uv=uv,
        rv_normal=nrm,
        rv_tangent=tan,
        rv_material=np.zeros(n_verts, dtype=np.int64),
        triangles=tris,
        tri_material=fmat,
        material_names=[f"m{i}" for i in range(n_mats)],
    )
    m.save(path)


def test_project_json_round_trip(tmp_path):
    p = proj.CostumeProject(
        code="sk_test001",
        name="Test Costume",
        description="A test",
        genders={"f": proj.GenderConfig(diffuse="df.png", template_mtl="tpl.mtl")},
        variants={"nu_f": proj.VariantConfig(mesh="nu_f.npz", heel_offset_height=0.08)},
    )
    out = tmp_path / "costume.json"
    p.save(out)
    p2 = proj.CostumeProject.load(out)
    assert p2.to_dict() == p.to_dict()


def test_clean_real_variant_has_no_errors(tmp_path):
    ref_dir = config.refs_dir() / "1.2/game/objects/characters/nuian/female/costume/nu_f_sk_library001"
    p = proj.CostumeProject(
        code="sk_library_copy",
        name="Library Copy",
        targets=["1.2"],
        genders={
            "f": proj.GenderConfig(
                diffuse=str(ref_dir / "nu_f_sk_library001_df.dds"),
                template_mtl=str(ref_dir / "nu_f_sk_library001.mtl"),
            )
        },
        variants={"nu_f": proj.VariantConfig(mesh=str(ref_dir / "nu_f_sk_library001.chr"))},
    )
    rep = val.validate(p)
    assert rep.ok, rep.to_markdown()
    assert not rep.errors
    assert not rep.autofixes


def test_known_faults_trigger_all_three_levels(tmp_path):
    # Undersized diffuse (AUTOFIX texture_resize)
    diff = tmp_path / "df.png"
    Image.new("RGB", (512, 256), (128, 128, 128)).save(diff)

    # Template .mtl with Layeredmaterial + no skin slot (AUTOFIX mtl_12_translation, WARNING missing_skin_slot)
    tpl_mtl = tmp_path / "tpl.mtl"
    mtl.write(mtl.MaterialFile(submaterials=[mtl.SubMaterial("cos", "Layeredmaterial", 0)]), tpl_mtl)

    # Mesh with: root bone weighted (ERROR), AAC-only bone (AUTOFIX), unknown bone (ERROR),
    # unweighted vert (ERROR), unnormalised vert (AUTOFIX), material slot mismatch (ERROR), high tris (WARNING)
    mesh_p = tmp_path / "nu_f.npz"
    bids = np.zeros((5, 4), np.int32)
    wts = np.zeros((5, 4), np.float32)
    bids[0, 0], wts[0, 0] = 0, 1.0  # Bip01 root (or first bone in base)
    bids[1, 0], wts[1, 0] = 1, 1.0  # ropeTail01_01 (AAC-only -> AUTOFIX on 1.2)
    bids[2, 0], wts[2, 0] = 2, 1.0  # fake_bone_xyz (ERROR unknown_bone)
    bids[3, 0], wts[3, 0] = 3, 0.5  # unnormalised weight (AUTOFIX)
    # vert 4 unweighted (ERROR)
    _, root_name = val._base_bone_names("1.2", "nu_f", config.refs_dir())
    _make_mesh(
        mesh_p,
        n_verts=5,
        n_tris=12_500,
        n_mats=2,  # mismatch vs 1 in tpl_mtl
        bone_names=[root_name, "ropeTail01_01", "fake_bone_xyz", "Bip01 Pelvis"],
        bone_ids=bids,
        weights=wts,
    )

    p = proj.CostumeProject(
        code="BadCode!",
        name="Broken",
        ids=proj.IdsConfig(item_id=123),
        targets=["1.2", "bogus"],
        genders={"f": proj.GenderConfig(diffuse=str(diff), template_mtl=str(tpl_mtl))},
        variants={
            "nu_f": proj.VariantConfig(mesh=str(mesh_p), heel_offset_height=0.9),
            "el_f": proj.VariantConfig(mesh=str(tmp_path / "missing.npz")),
        },
    )
    rep = val.validate(p)
    assert not rep.ok
    checks = rep.check_ids()
    for expected in (
        "invalid_code",
        "id_below_minimum",
        "invalid_target",
        "texture_resize",
        "missing_icon",
        "missing_skin_slot",
        "mtl_12_translation",
        "missing_variant",
        "heel_height_range",
        "high_triangle_count",
        "unweighted_vertices",
        "unnormalised_weights",
        "material_slot_mismatch",
        "root_bone_weighted",
        "aac_bone_remap",
        "unknown_bone",
        "missing_variant_file",
    ):
        assert expected in checks, f"missing expected check {expected!r}; got {sorted(checks)}"

    # Strict mode turns mtl_12_translation into strict_mtl_error
    p.strict = True
    rep_strict = val.validate(p)
    assert "strict_mtl_error" in rep_strict.check_ids()

    # Report renders to markdown and JSON cleanly
    md_path, js_path = tmp_path / "report.md", tmp_path / "report.json"
    rep.save(md_path, js_path)
    assert "BLOCKED" in md_path.read_text()
    assert '"errors"' in js_path.read_text()


def _box_tris(lo=0.0, hi=1.0):
    c = np.array([[x, y, z] for x in (lo, hi) for y in (lo, hi) for z in (lo, hi)], np.float64)
    faces = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1),
             (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
    return c[np.array(faces)]


def test_open_edge_count_closed_and_open_cut_volumes():
    box = _box_tris()
    assert val.open_edge_count(box) == 0
    # Unwelded copy (duplicated corners, as split by UV seams) is still closed
    assert val.open_edge_count(box + 1e-6) == 0
    # Removing the lid leaves an open shell
    assert val.open_edge_count(box[:-2]) == 4
    assert val.open_edge_count(np.zeros((0, 3, 3))) == 0
