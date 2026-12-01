"""Typed views of the chunks a costume edit touches. Each class decodes a chunk body (after its 16-byte
header) and `encode()`s it back to the same bytes when nothing was changed.

Layouts were measured on every costume .chr in the 1.2 and AAClassic paks (see tests/test_chunkfile.py).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

import numpy as np

from aacm.chunkfile import Chunk, ChunkFileError

# CompiledBones 0x801 (ArcheAge): 32 reserved bytes, then 324-byte bone records.
PHYS_DTYPE = np.dtype(
    [
        ("geom_id", "<i4"),
        ("flags", "<u4"),
        ("min", "<f4", 3),
        ("max", "<f4", 3),
        ("spring_angle", "<f4", 3),
        ("spring_tension", "<f4", 3),
        ("damping", "<f4", 3),
        ("frame", "<f4", (3, 3)),
    ]
)
BONE_DTYPE = np.dtype(
    [
        ("phys", PHYS_DTYPE, 2),  # LOD0, LOD1
        ("controller_id", "<u4"),  # CRC32 of the bone name
        ("mass", "<f4"),
        ("name", "u1", 48),  # zero-terminated; bytes after the terminator are kept as they were
        ("parent_offset", "<i4"),  # relative index of the parent, 0 = root
        ("num_children", "<u4"),
        ("child_offset", "<i4"),  # relative index of the first child
        ("bone_to_world", "<f4", (3, 4)),  # rotation 3x3 + translation in column 4
    ]
)
assert BONE_DTYPE.itemsize == 324

# CompiledIntSkinVertices 0x801 (ArcheAge): 32 reserved bytes, then 40-byte vertices.
SKIN_VERTEX_DTYPE = np.dtype(
    [("pos", "<f4", 3), ("bone_ids", "<u2", 4), ("weights", "<f4", 4), ("color", "<u4")]
)
assert SKIN_VERTEX_DTYPE.itemsize == 40

SUBSET_DTYPE = np.dtype(
    [
        ("first_index", "<i4"),
        ("num_indices", "<i4"),
        ("first_vert", "<i4"),
        ("num_verts", "<i4"),
        ("mat_id", "<i4"),
        ("radius", "<f4"),
        ("center", "<f4", 3),
    ]
)
SUBSET_BONE_IDS_DTYPE = np.dtype([("count", "<u4"), ("ids", "<u2", 128)])

# Data stream types (ECgfStreamType)
STREAM_POSITIONS, STREAM_NORMALS, STREAM_TEXCOORDS, STREAM_COLORS = 0, 1, 2, 3
STREAM_INDICES, STREAM_TANGENTS, STREAM_BONEMAPPING, STREAM_QTANGENTS = 5, 6, 9, 12
STREAM_NAMES = {0: "positions", 1: "normals", 2: "texcoords", 3: "colors", 4: "colors2", 5: "indices",
                6: "tangents", 7: "shcoeffs", 8: "shape_deformation", 9: "bone_mapping", 10: "face_map",
                11: "vert_mats", 12: "qtangents", 13: "skin_data", 15: "p3s_c4b_t2s"}
STREAM_DTYPES = {
    (STREAM_POSITIONS, 12): np.dtype(("<f4", 3)),
    (STREAM_NORMALS, 12): np.dtype(("<f4", 3)),
    (STREAM_TEXCOORDS, 8): np.dtype(("<f4", 2)),
    (STREAM_COLORS, 4): np.dtype(("u1", 4)),
    (STREAM_INDICES, 2): np.dtype("<u2"),
    (STREAM_INDICES, 4): np.dtype("<u4"),
    (STREAM_TANGENTS, 16): np.dtype([("tangent", "<i2", 4), ("bitangent", "<i2", 4)]),
    (STREAM_BONEMAPPING, 8): np.dtype([("ids", "u1", 4), ("weights", "u1", 4)]),
    (STREAM_BONEMAPPING, 12): np.dtype([("ids", "<u2", 4), ("weights", "u1", 4)]),
    (STREAM_QTANGENTS, 8): np.dtype(("<i2", 4)),
}


def _array(body: bytes, offset: int, dtype: np.dtype, count: int, what: str) -> np.ndarray:
    end = offset + dtype.itemsize * count
    if end > len(body):
        raise ChunkFileError(f"{what}: needs {end} bytes, chunk has {len(body)}")
    return np.frombuffer(body, dtype=dtype, count=count, offset=offset).copy()


@dataclass
class CompiledBones:
    reserved: bytes
    bones: np.ndarray  # BONE_DTYPE

    @classmethod
    def decode(cls, body: bytes) -> "CompiledBones":
        if (len(body) - 32) % BONE_DTYPE.itemsize:
            raise ChunkFileError(f"CompiledBones: {len(body)} bytes is not 32 + n*324")
        n = (len(body) - 32) // BONE_DTYPE.itemsize
        return cls(body[:32], _array(body, 32, BONE_DTYPE, n, "CompiledBones"))

    def encode(self) -> bytes:
        return self.reserved + self.bones.tobytes()

    @property
    def names(self) -> list[str]:
        return [bytes(n).split(b"\0", 1)[0].decode("latin-1") for n in self.bones["name"]]

    @property
    def parents(self) -> list[int | None]:
        return [i + int(o) if o else None for i, o in enumerate(self.bones["parent_offset"])]


@dataclass
class IntSkinVertices:
    reserved: bytes
    verts: np.ndarray  # SKIN_VERTEX_DTYPE

    @classmethod
    def decode(cls, body: bytes) -> "IntSkinVertices":
        if (len(body) - 32) % SKIN_VERTEX_DTYPE.itemsize:
            raise ChunkFileError(f"IntSkinVertices: {len(body)} bytes is not 32 + n*40")
        n = (len(body) - 32) // SKIN_VERTEX_DTYPE.itemsize
        return cls(body[:32], _array(body, 32, SKIN_VERTEX_DTYPE, n, "IntSkinVertices"))

    def encode(self) -> bytes:
        return self.reserved + self.verts.tobytes()


@dataclass
class IntFaces:
    faces: np.ndarray  # (n, 3) uint16, indices into IntSkinVertices

    @classmethod
    def decode(cls, body: bytes) -> "IntFaces":
        if len(body) % 6:
            raise ChunkFileError(f"IntFaces: {len(body)} bytes is not n*6")
        return cls(np.frombuffer(body, dtype="<u2").reshape(-1, 3).copy())

    def encode(self) -> bytes:
        return self.faces.astype("<u2").tobytes()


@dataclass
class Ext2IntMap:
    map: np.ndarray  # uint16 per mesh vertex: its IntSkinVertices index

    @classmethod
    def decode(cls, body: bytes) -> "Ext2IntMap":
        if len(body) % 2:
            raise ChunkFileError(f"Ext2IntMap: odd length {len(body)}")
        return cls(np.frombuffer(body, dtype="<u2").copy())

    def encode(self) -> bytes:
        return self.map.astype("<u2").tobytes()


@dataclass
class DataStream:
    HEAD = struct.Struct("<IIII8s")  # flags, stream type, count, element size, reserved[2]

    flags: int
    stream_type: int
    element_size: int
    reserved: bytes
    data: np.ndarray  # typed when the (type, size) pair is known, else (count, element_size) uint8

    @classmethod
    def decode(cls, body: bytes) -> "DataStream":
        flags, stype, count, esize, reserved = cls.HEAD.unpack_from(body)
        if len(body) != cls.HEAD.size + count * esize:
            raise ChunkFileError(f"DataStream type {stype}: {len(body)} bytes, expected {cls.HEAD.size + count * esize}")
        if esize == 0:  # an empty stream some exporters left behind (seen in NPC/armour meshes)
            return cls(flags, stype, esize, reserved, np.empty((count, 0), dtype="u1"))
        dtype = STREAM_DTYPES.get((stype, esize), np.dtype(("u1", esize)))
        return cls(flags, stype, esize, reserved, _array(body, cls.HEAD.size, dtype, count, "DataStream"))

    def encode(self) -> bytes:
        return self.HEAD.pack(self.flags, self.stream_type, len(self.data), self.element_size, self.reserved) + self.data.tobytes()

    @property
    def name(self) -> str:
        return STREAM_NAMES.get(self.stream_type, str(self.stream_type))


@dataclass
class MeshSubsets:
    HEAD = struct.Struct("<II8s")  # flags, count, reserved[2]
    HAS_DECOMPRESSION_MATRIX = 0x1
    HAS_BONE_IDS = 0x2

    flags: int
    reserved: bytes
    subsets: np.ndarray  # SUBSET_DTYPE
    decompression: bytes  # count * 64 bytes when flagged, kept raw
    bone_ids: np.ndarray | None  # SUBSET_BONE_IDS_DTYPE when flagged
    tail: bytes

    @classmethod
    def decode(cls, body: bytes) -> "MeshSubsets":
        flags, count, reserved = cls.HEAD.unpack_from(body)
        pos = cls.HEAD.size
        subsets = _array(body, pos, SUBSET_DTYPE, count, "MeshSubsets")
        pos += SUBSET_DTYPE.itemsize * count
        decompression = b""
        if flags & cls.HAS_DECOMPRESSION_MATRIX:
            decompression = body[pos : pos + 64 * count]
            pos += 64 * count
        bone_ids = None
        if flags & cls.HAS_BONE_IDS:
            bone_ids = _array(body, pos, SUBSET_BONE_IDS_DTYPE, count, "MeshSubsets bone ids")
            pos += SUBSET_BONE_IDS_DTYPE.itemsize * count
        return cls(flags, reserved, subsets, decompression, bone_ids, body[pos:])

    def encode(self) -> bytes:
        out = self.HEAD.pack(self.flags, len(self.subsets), self.reserved) + self.subsets.tobytes() + self.decompression
        if self.bone_ids is not None:
            out += self.bone_ids.tobytes()
        return out + self.tail


@dataclass
class Mesh:
    HEAD = struct.Struct("<7i16i4i3f3f")
    # flags, flags2, num_verts, num_indices, num_subsets, subsets_chunk_id, vert_anim_id,
    # stream_chunk_ids[16] (indexed by stream type), physics_chunk_ids[4], bbox_min[3], bbox_max[3]

    flags: int
    flags2: int
    num_verts: int
    num_indices: int
    num_subsets: int
    subsets_chunk_id: int
    vert_anim_id: int
    stream_chunk_ids: list[int]
    physics_chunk_ids: list[int]
    bbox_min: list[float]
    bbox_max: list[float]
    rest: bytes  # texture mapping density, mean face area and reserved words, kept as they are

    @classmethod
    def decode(cls, body: bytes) -> "Mesh":
        v = cls.HEAD.unpack_from(body)
        return cls(*v[:7], list(v[7:23]), list(v[23:27]), list(v[27:30]), list(v[30:33]), body[cls.HEAD.size :])

    def encode(self) -> bytes:
        return self.HEAD.pack(
            self.flags, self.flags2, self.num_verts, self.num_indices, self.num_subsets,
            self.subsets_chunk_id, self.vert_anim_id, *self.stream_chunk_ids, *self.physics_chunk_ids,
            *self.bbox_min, *self.bbox_max,
        ) + self.rest


PARSERS = {
    (0xACDC0000, 0x801): CompiledBones,
    (0xACDC0005, 0x801): IntSkinVertices,
    (0xACDC0004, 0x800): IntFaces,
    (0xACDC0006, 0x800): Ext2IntMap,
    (0xCCCC0016, 0x800): DataStream,
    (0xCCCC0017, 0x800): MeshSubsets,
    (0xCCCC0000, 0x800): Mesh,
}


def parse_chunk(chunk: Chunk):
    parser = PARSERS.get((chunk.type, chunk.version))
    if parser is None:
        return None
    try:
        return parser.decode(chunk.body)
    except (struct.error, ValueError) as e:
        raise ChunkFileError(f"{chunk.name} id {chunk.id}: {e}") from e
