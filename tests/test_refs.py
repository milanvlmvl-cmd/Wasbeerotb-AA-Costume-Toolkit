import json
import xml.etree.ElementTree as ET

import pytest

from aacm import config, refs
from aacm.targets import TARGETS, Variant, get_target

MTL = """<Material MtlFlags="524544">
 <SubMaterials>
  <Material Name="cos" Shader="Illum"><Textures>
   <Texture File="Game/Objects/Characters/nuian/female/costume/x/x_df.dds" Map="Diffuse"/>
  </Textures></Material>
  <Material Name="skin" Shader="HumanSkin"><Textures>
   <Texture File="objects\\characters\\ferre\\female\\nude\\fe_f_nude_sp.dds" Map="Specular"/>
  </Textures></Material>
  <Material Name="fur" Shader="Humanskin"><Textures>
   <Texture File="d:/work/x2/trunk/game/objects/characters/ferre/female/nude/fe_f_nude_fur_ddn.dds" Map="Normalmap"/>
  </Textures></Material>
  <Material Name="cos2" Shader="Cloth"/>
 </SubMaterials>
</Material>
"""


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("game/a/b.dds", "game/a/b.dds"),
        ("Game/A/B.DDS", "game/a/b.dds"),
        ("objects\\x\\y.dds", "game/objects/x/y.dds"),
        ("/textures/cubemaps/beach_blur.dds", "game/textures/cubemaps/beach_blur.dds"),
        ("d:/work/x2/trunk/game/objects/a.dds", "game/objects/a.dds"),
    ],
)
def test_normalize_game_path(raw, expected):
    assert refs.normalize_game_path(raw) == expected


def test_mtl_textures_and_skin_block(tmp_path):
    mtl = tmp_path / "x.mtl"
    mtl.write_text(MTL)
    assert refs.mtl_textures(mtl) == [
        ("game/objects/characters/nuian/female/costume/x/x_df.dds", False),
        ("game/objects/characters/ferre/female/nude/fe_f_nude_sp.dds", True),
        ("game/objects/characters/ferre/female/nude/fe_f_nude_fur_ddn.dds", True),
    ]
    block = ET.fromstring(refs.skin_block(mtl))
    assert [(m.get("Name"), m.get("aacmSlotIndex")) for m in block] == [("skin", "1"), ("fur", "2")]


def test_skin_block_requires_humanskin(tmp_path):
    mtl = tmp_path / "x.mtl"
    mtl.write_text('<Material><SubMaterials><Material Name="cos" Shader="Illum"/></SubMaterials></Material>')
    with pytest.raises(ValueError, match="no Humanskin"):
        refs.skin_block(mtl)


def test_targets():
    assert [v.prefix for v in TARGETS["1.2"].variants] == ["nu_f", "nu_m", "el_f", "el_m", "ha_f", "ha_m", "fe_f", "fe_m"]
    assert len(TARGETS["aac35"].variants) == 12
    assert Variant("wa", "m").folder == "game/objects/characters/warborn/male"
    with pytest.raises(ValueError):
        get_target("2.0")


def test_variant_wants_paths():
    wants = {w.role: w for w in refs.variant_wants(Variant("el", "f"))}
    assert wants["base_skeleton"].path == "game/objects/characters/elf/female/nude/el_f_base.chr"
    assert wants["donor_chr"].path == (
        "game/objects/characters/elf/female/costume/el_f_sk_library001/el_f_sk_library001.chr"
    )
    assert not wants["donor_lod1"].required


def test_check_reports_missing_and_changed(tmp_path):
    target = TARGETS["1.2"]
    assert "no manifest" in refs.check(tmp_path, target)[0]

    out = tmp_path / "1.2"
    (out / "game").mkdir(parents=True)
    f = out / "game" / "a.ext"
    f.write_text("original")
    manifest = {
        "shared": [{"role": "shader_ext", "path": "game/a.ext", "required": True, "sha256": refs.sha256(f)}],
        "variants": {v.prefix: [] for v in target.variants if v.prefix != "fe_m"},
    }
    (out / "manifest.json").write_text(json.dumps(manifest))
    assert refs.check(tmp_path, target) == ["fe_m: variant missing from manifest"]

    f.write_text("tampered")
    assert any("changed since build" in p for p in refs.check(tmp_path, target))
    f.unlink()
    assert any("file gone" in p for p in refs.check(tmp_path, target))


@pytest.mark.parametrize("target", ["1.2", "aac35"])
def test_real_reference_library_is_complete(target):
    """Done check for P0.3: runs against refs/ when it has been built."""
    root = config.refs_dir()
    if not (root / target / "manifest.json").exists():
        pytest.skip(f"refs/{target} not built")
    assert refs.check(root, get_target(target)) == []
    manifest = json.loads((root / target / "manifest.json").read_text())
    for prefix, entries in manifest["variants"].items():
        roles = {e["role"] for e in entries if not e.get("missing_in_pak")}
        for needed in ("base_skeleton", "nude_mesh", "donor_chr", "donor_mtl", "skin_block", "master_cdf"):
            assert needed in roles, f"{prefix} lacks {needed}"
