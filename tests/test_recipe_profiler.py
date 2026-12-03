"""Gate 1: recipe schema, IR contracts, and the Phase 0 profiler on synthetic trees."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import numpy as np
import pytest

from aacm.chunkfile import NAME_TO_TYPE, Chunk, ChunkFile
from aacm.chunks import BONE_DTYPE, STREAM_TEXCOORDS, CompiledBones, DataStream
from aacm.dds import encode_bc1, write_dds

from kitbash.ir import (
    VARIANTS_12,
    VARIANTS_AAC,
    AtlasTransformManifest,
    CatalogAsset,
    IslandTransform,
    NormalizedPartIR,
    PartSelector,
    ToolkitAdapter,
    ValidationIssue,
    ValidationReport,
    VariantBuildResult,
)
from kitbash.profiler import (
    ProfilerError,
    build_parser,
    main,
    profile,
    read_json,
    read_sqlite,
    resolve_settings,
    write_json,
    write_sqlite,
)
from kitbash.recipe import RecipeError, load_recipe, parse_recipe


def _metadata(**overrides):
    data = {
        "heel_source": "boots",
        "detail_source": None,
        "item_id": 9_000_001,
        "armor_asset_id": 9_000_001,
        "icon_id_f": 9_000_001,
        "icon_id_m": 9_000_002,
        "item_asset_id_start": 9_000_003,
    }
    data.update(overrides)
    return data


def _part(pid, source_type, asset, selector, **extra):
    data = {"id": pid, "source_type": source_type, "asset": asset, "selector": selector}
    data.update(extra)
    return data


def _base_recipe(**overrides):
    data = {
        "costume_code": "sk_kitbash001",
        "name": "Kitbash Test",
        "target_client": "1.2",
        "genders": ["f", "m"],
        "parts": [
            _part("chest", "armor_part", "parts/ar/metal/plate.cdf", "all", slot="ar", layer_order=20),
            _part("legs", "armor_part", "parts/pt/cloth/pants.chr", "all", slot="pt"),
        ],
        "metadata": _metadata(),
    }
    data.update(overrides)
    return data


def test_parse_mode_a_b_c(tmp_path: Path):
    mode_a = parse_recipe(_base_recipe())
    assert mode_a.mode == "A"
    assert mode_a.target_client == "1.2"
    assert mode_a.target_aacm == "1.2"
    assert mode_a.char_gender_id == 0
    assert mode_a.variants == VARIANTS_12
    assert mode_a.parts[1].layer_order == 10  # pants slot default
    assert mode_a.parts[0].selector.kind == "all"
    assert mode_a.metadata.item_id == 9_000_001

    mode_b = {
        "costume_code": "sk_sliced001",
        "name": "Sliced",
        "target_client": "aaclassic",
        "genders": ["f", "m"],
        "parts": [
            _part(
                "bodice",
                "costume",
                "costume/nu_f_sk_library001/nu_f_sk_library001.chr",
                {"kind": "by_bones", "bones": ["Bip01 Spine", "Bip01 Spine1"]},
                shader_override="Illum",
            ),
            _part(
                "skirt",
                "costume",
                "costume/nu_f_sk_other/nu_f_sk_other.chr",
                {
                    "kind": "by_plane",
                    "plane_anchor_bone": "Bip01 Spine",
                    "plane_offset_m": -0.02,
                    "plane_normal": [0, 0, 1],
                },
            ),
            _part(
                "trim",
                "costume",
                "costume/nu_f_sk_other/nu_f_sk_other.chr",
                {"kind": "by_islands", "island_ids": [2, 4]},
            ),
        ],
        "skin_culling": {"cutoff_m": 0.06, "safety_rings": 2, "keep_skin_zones": ["neck"]},
        "metadata": _metadata(heel_source="skirt", detail_source="hood"),
    }
    yaml_path = tmp_path / "mode_b.yaml"
    yaml_path.write_text(
        "costume_code: sk_sliced001\n"
        "name: Sliced\n"
        "target_client: aaclassic\n"
        "genders: [f, m]\n"
        "parts:\n"
        "  - id: bodice\n"
        "    source_type: costume\n"
        "    asset: costume/nu_f_sk_library001/nu_f_sk_library001.chr\n"
        "    selector:\n"
        "      kind: by_bones\n"
        "      bones: [Bip01 Spine, Bip01 Spine1]\n"
        "    shader_override: Illum\n"
        "  - id: skirt\n"
        "    source_type: costume\n"
        "    asset: costume/nu_f_sk_other/nu_f_sk_other.chr\n"
        "    selector:\n"
        "      kind: by_plane\n"
        "      plane_anchor_bone: Bip01 Spine\n"
        "      plane_offset_m: -0.02\n"
        "  - id: trim\n"
        "    source_type: costume\n"
        "    asset: costume/nu_f_sk_other/nu_f_sk_other.chr\n"
        "    selector:\n"
        "      kind: by_islands\n"
        "      island_ids: [2, 4]\n"
        "metadata:\n"
        "  heel_source: skirt\n"
        "  detail_source: hood\n"
        "  item_id: 9000001\n"
        "  armor_asset_id: 9000001\n"
        "  icon_id_f: 9000001\n"
        "  icon_id_m: 9000002\n"
        "  item_asset_id_start: 9000003\n",
        encoding="utf-8",
    )
    spec_b = load_recipe(yaml_path)
    assert spec_b.mode == "B"
    assert spec_b.target_client == "aaclassic"
    assert spec_b.target_aacm == "aac35"
    assert spec_b.variants == VARIANTS_AAC
    assert len(spec_b.variants) == 12
    assert spec_b.parts[0].selector.bones == ("Bip01 Spine", "Bip01 Spine1")
    assert spec_b.parts[1].selector.plane_offset_m == pytest.approx(-0.02)
    assert spec_b.skin_culling.cutoff_m == pytest.approx(0.06)

    mode_c_path = tmp_path / "mode_c.json"
    mode_c = _base_recipe(
        target_client="1.2",
        genders=["f"],
        parts=[
            _part("bodice", "costume", "nu_f_sk_a.chr", {"kind": "by_bones", "bones": ["Bip01 Spine"]}),
            _part(
                "gauntlet",
                "armor_part",
                "parts/gv/metal/gauntlet.cdf",
                {"kind": "mask_file", "mask_file": "masks/gauntlet.png"},
                slot="gv",
                invert_normal_y=True,
            ),
        ],
    )
    mode_c_path.write_text(json.dumps(mode_c), encoding="utf-8")
    spec_c = load_recipe(mode_c_path)
    assert spec_c.mode == "C"
    assert spec_c.char_gender_id == 2
    assert spec_c.variants == tuple(v for v in VARIANTS_12 if v.endswith("_f"))
    assert spec_c.parts[1].invert_normal_y is True
    assert spec_c.parts[1].selector.mask_file == "masks/gauntlet.png"
    # The in-memory Mode B mapping parses the same way as the YAML file.
    assert parse_recipe(mode_b).costume_code == spec_b.costume_code


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (lambda d: d.update(costume_code="SK_Bad"), "F1"),
        (lambda d: d.update(costume_code="costume_x"), "F1"),
        (lambda d: d.update(target_client="aac35"), "target_client"),
        (lambda d: d.update(target_client="1.20"), "target_client"),
        (lambda d: d.update(genders=["f"], char_gender_id=1), "char_gender_id"),
        (lambda d: d.update(genders=["m"], char_gender_id=2), "char_gender_id"),
        (lambda d: d["metadata"].update(item_id=8_999_999), "9000000"),
        (lambda d: d.update(variants=["nu_f", "dw_f"]), "R2"),
    ],
)
def test_recipe_rejections(mutate, match):
    data = copy.deepcopy(_base_recipe())
    mutate(data)
    with pytest.raises(RecipeError, match=match):
        parse_recipe(data)


def test_ir_records_construct_and_adapter_is_abstract():
    selector = PartSelector(kind="by_bones", bones=("Bip01 Pelvis",))
    part = NormalizedPartIR(
        part_id="chest",
        source_type="armor_part",
        mode="A",
        target_client="1.2",
        variant="nu_f",
        source_chr="parts/ar/metal/plate.chr",
        selector=selector,
        layer_order=20,
    )
    assert part.bind_normalized is False
    island = IslandTransform(
        island_id=1,
        donor_part_id="chest",
        src_bounds=(0.0, 0.0, 0.2, 0.4),
        tx=0.0,
        ty=0.0,
        scale_u=0.5,
        scale_v=1.0,
        rot90=1,
        tile="left",
    )
    manifest = AtlasTransformManifest(master_variant="nu_f", target_client="1.2", islands=(island,))
    assert manifest.width == 2048 and manifest.height == 1024
    report = ValidationReport(
        errors=(ValidationIssue("error", "M4", "vertex ceiling", "nu_f"),),
        warnings=(ValidationIssue("warning", "M5", "triangle band", "nu_f"),),
    )
    assert report.ok is False
    built = VariantBuildResult(
        variant="nu_f",
        target_client="aaclassic",
        chr_path="nu_f_sk_kitbash001.chr",
        report=ValidationReport(),
        strategy="master_refit",
    )
    assert built.report.ok is True
    row = CatalogAsset(client="1.2", kind="part", race="nu", gender="f", variant="nu_f", asset_key="parts/a.chr")
    assert row.cross_race_uv_match is None
    with pytest.raises(TypeError, match="abstract"):
        ToolkitAdapter()


def _write_chr(path: Path, z: float) -> None:
    bones = np.zeros(1, dtype=BONE_DTYPE)
    raw = b"Bip01"
    bones["name"][0][: len(raw)] = np.frombuffer(raw, dtype=np.uint8)
    matrix = np.eye(3, 4, dtype=np.float32)
    matrix[2, 3] = np.float32(z)
    bones["bone_to_world"][0] = matrix
    bone_chunk = Chunk(NAME_TO_TYPE["CompiledBones"], 0x801, 1, CompiledBones(b"\x00" * 32, bones).encode())
    uvs = np.array([[0.0, 0.0], [1.0, 0.25], [0.5, 0.5]], dtype=np.float32)
    stream = DataStream(0, STREAM_TEXCOORDS, 8, b"\x00" * 8, uvs)
    uv_chunk = Chunk(NAME_TO_TYPE["DataStream"], 0x800, 2, stream.encode())
    cf = ChunkFile(chunks=[bone_chunk, uv_chunk], file_order=[1, 2])
    path.parent.mkdir(parents=True, exist_ok=True)
    cf.write_file(path)


def _write_dds(path: Path, rgb: np.ndarray, cry_flags: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(write_dds(rgb.shape[1], rgb.shape[0], 1, b"DXT1", cry_flags, encode_bc1(rgb)))


def _plant_race(root: Path, race_folder: str, variant: str, z_part: float) -> None:
    folder = root / "game" / "objects" / "characters" / race_folder / "female" / "parts" / "gv" / "metal"
    _write_chr(folder / "gauntlet.chr", z_part)
    _write_chr(root / "game" / "objects" / "characters" / race_folder / "female" / "nude" / f"{variant}_base.chr", 0.0)
    diffuse = np.full((4, 4, 3), 180, np.uint8)
    normal = np.zeros((4, 4, 3), np.uint8)
    normal[..., 0] = 128
    normal[..., 1] = 128
    normal[..., 2] = 255
    _write_dds(folder / "gauntlet_df.dds", diffuse, 0x800)
    _write_dds(folder / "gauntlet_ddn.dds", normal, 0x40)
    (folder / "gauntlet.mtl").write_text(
        "<Material>"
        "<SubMaterials><Material Name=\"cos\" Shader=\"Illum\">"
        "<Textures>"
        "<Texture Map=\"Diffuse\" File=\"gauntlet_df.dds\"/>"
        "<Texture Map=\"Bumpmap\" File=\"gauntlet_ddn.dds\"/>"
        "</Textures></Material></SubMaterials></Material>\n",
        encoding="utf-8",
    )
    (folder / "gauntlet.cdf").write_text(
        "<CharacterDefinition><Model File=\"gauntlet.chr\" Material=\"gauntlet.mtl\"/></CharacterDefinition>\n",
        encoding="utf-8",
    )


def test_profiler_synthetic_tree_roundtrip_and_missing_root(tmp_path: Path):
    root = tmp_path / "unpacked" / "1.2"
    _plant_race(root, "nuian", "nu_f", 0.25)
    _plant_race(root, "elf", "el_f", 0.25)

    result = profile({"1.2": root})
    parts = [a for a in result.assets if a.kind == "part"]
    assert len(parts) == 2
    nu = next(a for a in parts if a.variant == "nu_f")
    assert nu.slot == "gv" and nu.subtype == "metal"
    assert nu.cdf_path and nu.cdf_path.endswith("gauntlet.cdf")
    assert nu.chr_path and nu.chr_path.endswith("gauntlet.chr")
    assert nu.mtl_path and nu.mtl_path.endswith("gauntlet.mtl")
    assert any(p.endswith("gauntlet_df.dds") for p in nu.dds_paths)
    assert any(p.endswith("gauntlet_ddn.dds") for p in nu.dds_paths)
    assert nu.file_version == 0x745
    assert ("CompiledBones", 0x801) in nu.chunk_versions
    assert ("DataStream", 0x800) in nu.chunk_versions
    assert nu.texture_width == 4 and nu.texture_height == 4
    assert nu.normal_polarity == "unclear"
    assert nu.uv_bounds == (0.0, 0.0, 1.0, 0.5)
    assert nu.bind_pose_max_delta_m == pytest.approx(0.25)
    assert nu.bind_pose_base and nu.bind_pose_base.endswith("nu_f_base.chr")
    assert nu.cross_race_uv_match is True
    assert all(a.cross_race_uv_match is True for a in parts)

    db = tmp_path / "catalog.sqlite"
    js = tmp_path / "catalog.json"
    write_sqlite(db, result)
    write_json(js, result)
    assert read_sqlite(db) == result
    assert read_json(js) == result

    missing = tmp_path / "no-such-unpack"
    with pytest.raises(ProfilerError, match="does not exist"):
        profile({"1.2": missing})
    assert main(["profile", "--root-1.2", str(missing)]) == 2

    empty = tmp_path / "empty-root"
    empty.mkdir()
    with pytest.raises(ProfilerError, match="Refusing to fabricate"):
        profile({"aaclassic": empty})


def test_profiler_env_unpack_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root = tmp_path / "1.2"
    _plant_race(root, "nuian", "nu_f", 0.0)
    _plant_race(root, "elf", "el_f", 0.0)
    monkeypatch.delenv("KITBASH_CONFIG", raising=False)
    monkeypatch.setenv("KITBASH_ROOT_12", str(root))
    monkeypatch.delenv("KITBASH_ROOT_AAC", raising=False)
    monkeypatch.delenv("KITBASH_UNPACK_ROOT", raising=False)
    settings = resolve_settings(build_parser().parse_args(["profile"]))
    assert settings.roots["1.2"] == root
    scanned = profile(settings.roots)
    assert any(a.kind == "part" and a.variant == "nu_f" for a in scanned.assets)
