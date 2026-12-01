import numpy as np

from aacm import regions
from aacm.meshdata import SkinnedMesh


def mesh_with(tris, mats):
    tris = np.asarray(tris, float)
    n = len(tris)
    return SkinnedMesh(positions=np.zeros((3 * n, 3)), faces=np.arange(3 * n).reshape(n, 3),
                       face_material=np.asarray(mats), loop_uv=tris, loop_normal=np.zeros((n, 3, 3)),
                       bone_names=["b"], weight_bones=np.zeros((3 * n, 4), int), weights=np.zeros((3 * n, 4)))


SLOTS = [regions.Slot(0, "cos", "illum", 0x280100889C, {"diffuse": "game/a_df.dds"}),
         regions.Slot(1, "skin", "humanskin", 0xA002, {"diffuse": "game/nude_df.dds"}),
         regions.Slot(2, "cos2", "cloth", 0x100, {"diffuse": "game/a_df.dds"})]


def test_labels_skin_unused_and_padding():
    quad = lambda u0, v0, u1, v1: [[[u0, v0], [u1, v0], [u1, v1]], [[u0, v0], [u1, v1], [u0, v1]]]
    tris = quad(0.0, 0.0, 0.25, 0.5) + quad(0.5, 0.0, 0.75, 0.5) + quad(0.0, 0.75, 0.25, 1.0)
    m = mesh_with(tris, [0, 0, 2, 2, 1, 1])
    rm = regions.build(m, SLOTS, 64, 32, padding=3)
    assert rm.labels[5, 5] == 0 and rm.labels[5, 37] == 2
    assert rm.labels[29, 5] == regions.SKIN
    assert rm.labels[5, 56] == regions.UNUSED
    # Padding: 3 px beyond the cos island (which ends at x = 16) but not 5.
    assert rm.labels[5, 18] == 0 and not rm.core[5, 18]
    assert rm.labels[5, 21] == regions.UNUSED
    cov = rm.coverage()
    assert set(cov) == {"cos", "cos2", "skin (nude texture)", "unused"}
    assert abs(sum(cov.values()) - 1) < 1e-9


def test_pad_image_extends_values():
    img = np.zeros((5, 5)); img[2, 2] = 10
    valid = np.zeros((5, 5), bool); valid[2, 2] = True
    out = regions.pad_image(img, valid, 1, fill=-1)
    assert out[1, 1] == 10 and out[2, 3] == 10 and out[0, 0] == -1


def test_slots_from_mtl(tmp_path):
    f = tmp_path / "x.mtl"
    f.write_text('<Material><SubMaterials><Material Name="cos" Shader="Illum" GenMask="280100889c"><Textures>'
                 '<Texture Map="Diffuse" File="Game/Objects/A_df.dds"/></Textures></Material>'
                 '<Material Name="skin" Shader="HumanSkin" GenMask="a002"/></SubMaterials></Material>')
    s = regions.slots_from_mtl(f)
    assert [x.name for x in s] == ["cos", "skin"] and s[1].is_skin
    assert s[0].diffuse == "game/objects/a_df.dds" and s[0].genmask == 0x280100889C


def test_edge_distance_and_fill_holes():
    core = np.zeros((9, 9), bool); core[1:8, 1:8] = True
    d = regions.edge_distance(core, 2)
    assert d[0, 0] == 0 and d[1, 4] == 1 and d[2, 4] == 2 and d[4, 4] == 3
    img = np.zeros((9, 9)); img[core] = 5.0
    filled = regions.fill_holes(img, core)
    assert np.allclose(filled, 5.0)
