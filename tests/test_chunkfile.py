import glob
import struct
from pathlib import Path

import numpy as np
import pytest

from aacm import config
from aacm.chr import SKIN_FRAME, CostumeChr
from aacm.chunkfile import ChunkFile, ChunkFileError

CORPUS = Path("/home/milanvl/Documents/AAEmu/work/chr-corpus")
DONOR = "game/objects/characters/nuian/female/costume/nu_f_sk_library001/nu_f_sk_library001"


def donor_path(suffix=".chr", target="1.2") -> Path:
    p = config.refs_dir() / target / (DONOR + suffix)
    if not p.exists():
        pytest.skip(f"refs/{target} not built")
    return p


def make_file(chunks):
    """A minimal chunk file: chunks = [(type, version, id, body, has_header)]."""
    n = len(chunks)
    out = bytearray(b"CryTek\0\0" + struct.pack("<III", 0xFFFF0000, 0x745, 20) + struct.pack("<I", n))
    table_pos = len(out)
    out += b"\0" * (20 * n)
    for i, (t, v, cid, body, has_header) in enumerate(chunks):
        out += b"\0" * (-len(out) % 4)
        off = len(out)
        if has_header:
            out += struct.pack("<IIII", t, v, off, cid)
        out += body
        struct.pack_into("<IIIII", out, table_pos + 20 * i, t, v, off, cid, len(out) - off)
    return bytes(out)


def test_synthetic_round_trip_with_padding_and_headerless_chunk():
    data = make_file([(0xCCCC0013, 0, 0, b"D:\\source.max\0", False), (0xCCCC0015, 1, 1, b"abc", True),
                      (0xCCCC0014, 0x800, 2, b"x" * 7, True)])
    cf = ChunkFile.read(data)
    assert [c.name for c in cf.chunks] == ["SourceInfo", "ExportFlags", "MtlName"]
    assert cf.to_bytes() == data


def test_rejects_bad_files():
    with pytest.raises(ChunkFileError, match="not a CryTek"):
        ChunkFile.read(b"nope" * 10)
    bad = bytearray(make_file([(0xCCCC0015, 1, 1, b"abcd", True)]))
    struct.pack_into("<I", bad, 24 + 12, 9)  # table id no longer matches the chunk header
    with pytest.raises(ChunkFileError, match="disagrees"):
        ChunkFile.read(bytes(bad))
    with pytest.raises(ChunkFileError, match="unexpected bytes"):
        ChunkFile.read(make_file([(0xCCCC0015, 1, 1, b"abcd", True)]) + b"\0\0")


def test_stale_header_offset_round_trips():
    data = bytearray(make_file([(0xCCCC000D, 0x826, 5, b"\0" * 56, True)]))
    off = struct.unpack_from("<I", data, 24 + 8)[0]
    struct.pack_into("<I", data, off + 8, off - 20)  # like the Controller chunks in the game files
    cf = ChunkFile.read(bytes(data))
    assert cf.chunks[0].header_offset_delta == -20
    assert cf.to_bytes() == bytes(data)


def test_donor_spot_values():
    chr_ = CostumeChr.read_file(donor_path())
    s = chr_.summary()
    assert (s["bones"], s["triangles"], s["vertices"], s["skin_vertices"]) == (55, 9074, 6429, 5750)
    assert chr_.bones.names[0] == "Bip01"
    assert "Bip01 L Thigh" in chr_.bones.names  # spaces kept
    assert chr_.check() == []


def test_donor_lod1_has_no_bone_list():
    chr_ = CostumeChr.read_file(donor_path("_lod1.chr"))
    assert chr_.bones is None
    assert chr_.summary()["triangles"] == 5443
    assert chr_.check() == []


def test_shift_moves_mesh_and_skin_and_nothing_else():
    path = donor_path()
    original = ChunkFile.read_file(path)
    chr_ = CostumeChr.read_file(path)
    before_pos = chr_.positions.copy()
    before_skin = chr_.skin_vertices.verts["pos"].copy()
    chr_.translate((0.0, 0.0, 0.10))
    assert chr_.check() == []

    back = CostumeChr(ChunkFile.read(chr_.to_bytes()))
    assert len(back.to_bytes()) == path.stat().st_size
    assert np.allclose(back.positions - before_pos, [0, 0, 0.10], atol=1e-6)
    assert np.allclose(back.skin_vertices.verts["pos"] - before_skin, np.array([0, 0, 0.10]) * SKIN_FRAME, atol=1e-6)
    assert np.isclose(back.mesh.bbox_min[2] - original.one("Mesh").parsed.bbox_min[2], 0.10, atol=1e-6)
    changed = {c.name for c, o in zip(back.cf.chunks, original.chunks) if c.encode_body() != o.encode_body()}
    assert changed == {"Mesh", "MeshSubsets", "DataStream", "CompiledIntSkinVertices"}
    # Only the positions stream among the data streams.
    streams = [c.parsed for c, o in zip(back.cf.chunks, original.chunks)
               if c.name == "DataStream" and c.encode_body() != o.encode_body()]
    assert [s.name for s in streams] == ["positions"]


@pytest.mark.parametrize("target", ["1.2", "aac35"])
def test_corpus_round_trip(target):
    """Done check for P1.1/P1.2: every costume .chr parses and writes back byte for byte."""
    files = sorted(glob.glob(str(CORPUS / target / "**" / "*.chr"), recursive=True))
    if not files:
        pytest.skip(f"no corpus at {CORPUS / target}")
    failures = []
    for f in files:
        data = Path(f).read_bytes()
        if ChunkFile.read(data).to_bytes() != data:
            failures.append(f)
    assert failures == [], f"{len(failures)} of {len(files)} differ"
