"""CryEngine 0x745 chunk files as ArcheAge uses them (.chr, .cgf).

File layout: a 20-byte header ("CryTek\\0\\0", file type, version 0x745, chunk-table offset), the chunk table
(count + 20-byte entries: type, version, offset, id, size), then the chunks, each 4-byte aligned. Every chunk
except SourceInfo starts with its own 16-byte header (type, version, offset, id).

Known chunks are parsed into numpy record arrays (see `chunks.py`); every other chunk is kept as raw bytes,
so `ChunkFile.read(x).to_bytes() == x` for files we don't edit.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

SIGNATURE = b"CryTek\0\0"
FILE_VERSION = 0x745
FILE_TYPE_GEOM = 0xFFFF0000  # .chr / .cgf
CHUNK_HEADER = struct.Struct("<IIII")  # type, version, offset, id
TABLE_ENTRY = struct.Struct("<IIIII")  # type, version, offset, id, size

CHUNK_NAMES = {
    0xCCCC0000: "Mesh",
    0xCCCC0001: "Helper",
    0xCCCC0002: "VertAnim",
    0xCCCC0003: "BoneAnim",
    0xCCCC0004: "GeomNameList",
    0xCCCC0005: "BoneNameList",
    0xCCCC0006: "MtlList",
    0xCCCC0007: "MRM",
    0xCCCC0008: "SceneProps",
    0xCCCC0009: "Light",
    0xCCCC000A: "PatchMesh",
    0xCCCC000B: "Node",
    0xCCCC000C: "Mtl",
    0xCCCC000D: "Controller",
    0xCCCC000E: "Timing",
    0xCCCC000F: "BoneMesh",
    0xCCCC0010: "BoneLightBinding",
    0xCCCC0011: "MeshMorphTarget",
    0xCCCC0012: "BoneInitialPos",
    0xCCCC0013: "SourceInfo",
    0xCCCC0014: "MtlName",
    0xCCCC0015: "ExportFlags",
    0xCCCC0016: "DataStream",
    0xCCCC0017: "MeshSubsets",
    0xCCCC0018: "MeshPhysicsData",
    0xACDC0000: "CompiledBones",
    0xACDC0001: "CompiledPhysicalBones",
    0xACDC0002: "CompiledMorphTargets",
    0xACDC0003: "CompiledPhysicalProxies",
    0xACDC0004: "CompiledIntFaces",
    0xACDC0005: "CompiledIntSkinVertices",
    0xACDC0006: "CompiledExt2IntMap",
    0xAAFC0000: "BreakablePhysics",
    0xAAFC0001: "FaceMap",
    0xAAFC0002: "MotionParameters",
    0xAAFC0003: "FootPlantInfo",
    0xAAFC0004: "BonesBoxes",
    0xAAFC0005: "FoliageInfo",
    0xAAFC0006: "Timestamp",
    0xAAFC0007: "GlobalAnimationHeaderCAF",
    0xAAFC0008: "GlobalAnimationHeaderAIM",
    0xAAFC0009: "BspTreeData",
}
NAME_TO_TYPE = {v: k for k, v in CHUNK_NAMES.items()}

# Chunk types stored without their own 16-byte header.
HEADERLESS = {0xCCCC0013}


class ChunkFileError(ValueError):
    pass


@dataclass
class Chunk:
    type: int
    version: int
    id: int
    body: bytes  # the chunk's bytes after its 16-byte header (all bytes for headerless chunks)
    has_header: bool = True
    offset: int = 0  # where it was in the file it was read from (informational)
    # Some exporters left a stale offset in the chunk's own header (Controller 0x826: 20 bytes short).
    # We keep that difference so such files still round-trip byte for byte.
    header_offset_delta: int = 0
    parsed: object | None = None  # typed view, see chunks.py; serialised back by `encode()`

    @property
    def name(self) -> str:
        return CHUNK_NAMES.get(self.type, f"0x{self.type:08X}")

    def encode_body(self) -> bytes:
        if self.parsed is not None:
            return self.parsed.encode()
        return self.body

    def __repr__(self) -> str:
        return f"<Chunk {self.name} v{self.version:x} id={self.id} {len(self.body)}B>"


@dataclass
class ChunkFile:
    file_type: int = FILE_TYPE_GEOM
    version: int = FILE_VERSION
    chunks: list[Chunk] = field(default_factory=list)  # in chunk-table order
    file_order: list[int] = field(default_factory=list)  # chunk ids in the order their data is stored

    # Reading
    @classmethod
    def read(cls, data: bytes, parse: bool = True) -> "ChunkFile":
        if data[:8] != SIGNATURE:
            raise ChunkFileError("not a CryTek chunk file")
        file_type, version, table_offset = struct.unpack_from("<III", data, 8)
        if version != FILE_VERSION:
            raise ChunkFileError(f"unsupported chunk file version 0x{version:x}")
        if table_offset != 20:
            raise ChunkFileError(f"chunk table at {table_offset}, expected 20")
        (count,) = struct.unpack_from("<I", data, table_offset)
        entries = [TABLE_ENTRY.unpack_from(data, table_offset + 4 + i * TABLE_ENTRY.size) for i in range(count)]

        cf = cls(file_type=file_type, version=version)
        for ctype, cver, offset, cid, size in entries:
            if offset + size > len(data):
                raise ChunkFileError(f"chunk id {cid} runs past the end of the file")
            raw = data[offset : offset + size]
            if ctype in HEADERLESS:
                chunk = Chunk(ctype, cver, cid, raw, has_header=False, offset=offset)
            else:
                htype, hver, hoff, hid = CHUNK_HEADER.unpack_from(raw)
                if (htype, hver, hid) != (ctype, cver, cid):
                    raise ChunkFileError(
                        f"chunk id {cid}: header ({htype:x}, {hver:x}, id {hid}) "
                        f"disagrees with table ({ctype:x}, {cver:x}, id {cid})"
                    )
                chunk = Chunk(ctype, cver, cid, raw[CHUNK_HEADER.size :], offset=offset,
                              header_offset_delta=hoff - offset)
            cf.chunks.append(chunk)
        cf.file_order = [c.id for c in sorted(cf.chunks, key=lambda c: c.offset)]
        if len(set(cf.file_order)) != len(cf.file_order):
            raise ChunkFileError("duplicate chunk ids")

        expected = cf._layout()
        actual = {c.id: c.offset for c in cf.chunks}
        if expected != actual:
            raise ChunkFileError("chunk layout is not the standard packed, 4-byte aligned layout")
        end = max(c.offset + len(c.body) + (CHUNK_HEADER.size if c.has_header else 0) for c in cf.chunks)
        if end != len(data):
            raise ChunkFileError(f"{len(data) - end} unexpected bytes after the last chunk")

        if parse:
            from aacm.chunks import parse_chunk

            for c in cf.chunks:
                c.parsed = parse_chunk(c)
        return cf

    @classmethod
    def read_file(cls, path, parse: bool = True) -> "ChunkFile":
        with open(path, "rb") as f:
            return cls.read(f.read(), parse)

    # Writing
    def _sizes(self) -> dict[int, int]:
        return {c.id: len(c.encode_body()) + (CHUNK_HEADER.size if c.has_header else 0) for c in self.chunks}

    def _layout(self, sizes: dict[int, int] | None = None) -> dict[int, int]:
        """Offsets of every chunk: right after the table, in file order, each 4-byte aligned."""
        if sizes is None:
            sizes = {c.id: len(c.body) + (CHUNK_HEADER.size if c.has_header else 0) for c in self.chunks}
        pos = 20 + 4 + TABLE_ENTRY.size * len(self.chunks)
        offsets = {}
        for cid in self.file_order:
            pos = (pos + 3) & ~3
            offsets[cid] = pos
            pos += sizes[cid]
        return offsets

    def to_bytes(self) -> bytes:
        bodies = {c.id: c.encode_body() for c in self.chunks}
        sizes = {c.id: len(bodies[c.id]) + (CHUNK_HEADER.size if c.has_header else 0) for c in self.chunks}
        offsets = self._layout(sizes)
        out = bytearray(SIGNATURE)
        out += struct.pack("<III", self.file_type, self.version, 20)
        out += struct.pack("<I", len(self.chunks))
        for c in self.chunks:
            out += TABLE_ENTRY.pack(c.type, c.version, offsets[c.id], c.id, sizes[c.id])
        by_id = {c.id: c for c in self.chunks}
        for cid in self.file_order:
            c = by_id[cid]
            out += b"\0" * (offsets[cid] - len(out))
            if c.has_header:
                out += CHUNK_HEADER.pack(c.type, c.version, offsets[cid] + c.header_offset_delta, c.id)
            out += bodies[cid]
        return bytes(out)

    def write_file(self, path) -> None:
        with open(path, "wb") as f:
            f.write(self.to_bytes())

    # Lookup
    def by_type(self, name_or_type) -> list[Chunk]:
        t = NAME_TO_TYPE[name_or_type] if isinstance(name_or_type, str) else name_or_type
        return [c for c in self.chunks if c.type == t]

    def one(self, name_or_type) -> Chunk:
        found = self.by_type(name_or_type)
        if len(found) != 1:
            raise ChunkFileError(f"expected one {name_or_type} chunk, found {len(found)}")
        return found[0]

    def get(self, cid: int) -> Chunk:
        for c in self.chunks:
            if c.id == cid:
                return c
        raise KeyError(cid)
