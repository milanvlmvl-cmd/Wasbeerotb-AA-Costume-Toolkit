"""Costume-level view of a skinned .chr: the render mesh, its skin data and the rules that keep them in sync.

Rules measured on every costume .chr in both paks (96-99% follow each; our writer always does):
- Skin vertices (CompiledIntSkinVertices) are the render mesh's positions rotated 180 degrees about Z:
  int_pos[ext2int[i]] == positions[i] * (-1, -1, 1).
- CompiledIntFaces holds the same triangles as the index stream, mapped through Ext2IntMap (order differs).
- Bone-mapping ids are per subset: subset.bone_ids[local id] is the bone index the skin vertex uses.
- Mesh.stream_chunk_ids[t] is the chunk id of the stream of type t; the bbox bounds the positions stream.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from aacm.chunkfile import ChunkFile
from aacm.chunks import STREAM_BONEMAPPING, STREAM_INDICES, STREAM_POSITIONS, DataStream

SKIN_FRAME = np.array([-1.0, -1.0, 1.0], dtype=np.float32)  # render frame -> skin frame


@dataclass
class CostumeChr:
    cf: ChunkFile

    @classmethod
    def read_file(cls, path) -> "CostumeChr":
        return cls(ChunkFile.read_file(path))

    # Views (each returns the live parsed object, so edits go into the file)
    @property
    def mesh(self):
        return self.cf.one("Mesh").parsed

    def stream(self, stream_type: int) -> DataStream | None:
        cid = self.mesh.stream_chunk_ids[stream_type]
        return self.cf.get(cid).parsed if cid > 0 else None

    @property
    def positions(self) -> np.ndarray:
        return self.stream(STREAM_POSITIONS).data

    @property
    def indices(self) -> np.ndarray:
        return self.stream(STREAM_INDICES).data

    @property
    def subsets(self):
        return self.cf.get(self.mesh.subsets_chunk_id).parsed

    def _optional(self, name):
        found = self.cf.by_type(name)
        return found[0].parsed if found else None

    @property
    def bones(self):
        return self._optional("CompiledBones")

    @property
    def skin_vertices(self):
        return self._optional("CompiledIntSkinVertices")

    @property
    def ext2int(self):
        return self._optional("CompiledExt2IntMap")

    @property
    def int_faces(self):
        return self._optional("CompiledIntFaces")

    # Summary and checks
    def summary(self) -> dict:
        m = self.mesh
        out = {
            "vertices": len(self.positions),
            "triangles": len(self.indices) // 3,
            "subsets": [
                {"mat_id": int(s["mat_id"]), "triangles": int(s["num_indices"]) // 3, "vertices": int(s["num_verts"])}
                for s in self.subsets.subsets
            ],
            "streams": sorted(self.cf.get(c).parsed.name for c in m.stream_chunk_ids if c > 0),
            "bbox_min": [round(x, 4) for x in m.bbox_min],
            "bbox_max": [round(x, 4) for x in m.bbox_max],
            "bones": len(self.bones.bones) if self.bones else None,
            "skin_vertices": len(self.skin_vertices.verts) if self.skin_vertices else None,
            "physics_proxies": bool(self.cf.by_type("CompiledPhysicalProxies")),
            "chunks": len(self.cf.chunks),
        }
        return out

    def check(self, atol: float = 2e-5) -> list[str]:
        """Rule violations; an empty list means the file is internally consistent."""
        problems = []
        m, pos, ind = self.mesh, self.positions, self.indices.astype(np.int64)
        if m.num_verts != len(pos):
            problems.append(f"Mesh.num_verts {m.num_verts} != {len(pos)} positions")
        if m.num_indices != len(ind):
            problems.append(f"Mesh.num_indices {m.num_indices} != {len(ind)} indices")
        if len(ind) and ind.max() >= len(pos):
            problems.append("index out of range")
        for t, cid in enumerate(m.stream_chunk_ids):
            if cid > 0:
                s = self.cf.get(cid).parsed
                if s.stream_type != t:
                    problems.append(f"stream slot {t} holds a type {s.stream_type} stream")
                elif t != STREAM_INDICES and len(s.data) != len(pos) and s.element_size:
                    problems.append(f"{s.name} stream has {len(s.data)} entries for {len(pos)} vertices")
        if len(pos) and not (np.allclose(pos.min(0), m.bbox_min, atol=1e-4) and np.allclose(pos.max(0), m.bbox_max, atol=1e-4)):
            problems.append("bbox does not bound the positions")
        subs = self.subsets.subsets
        if int(subs["num_indices"].sum()) != len(ind):
            problems.append("subsets do not cover the index stream")

        sv, e2i, faces = self.skin_vertices, self.ext2int, self.int_faces
        if sv is not None and e2i is not None and faces is not None:
            e = e2i.map.astype(np.int64)
            if len(e) != len(pos):
                problems.append(f"Ext2IntMap has {len(e)} entries for {len(pos)} vertices")
                return problems
            if len(e) and e.max() >= len(sv.verts):
                problems.append("Ext2IntMap points past the skin vertices")
                return problems
            if not np.allclose(sv.verts["pos"][e], pos * SKIN_FRAME, atol=atol):
                problems.append("skin vertex positions are not the mesh positions rotated 180 deg about Z")
            a = np.sort(faces.faces.astype(np.int64), 1)
            b = np.sort(e[ind].reshape(-1, 3), 1)
            if a.shape != b.shape or not np.array_equal(a[np.lexsort(a.T[::-1])], b[np.lexsort(b.T[::-1])]):
                problems.append("CompiledIntFaces is not the index stream mapped through Ext2IntMap")
            if not np.allclose(sv.verts["weights"].sum(1), 1.0, atol=1e-3):
                problems.append("skin weights do not sum to 1")
            if self.bones is not None and sv.verts["bone_ids"].max() >= len(self.bones.bones):
                problems.append("skin vertex uses a bone id past the bone list")
            bm = self.stream(STREAM_BONEMAPPING)
            if bm is not None and self.subsets.bone_ids is not None:
                glob = np.zeros(bm.data["ids"].shape, dtype=np.int64)
                for i, s in enumerate(subs):
                    vs = slice(int(s["first_vert"]), int(s["first_vert"] + s["num_verts"]))
                    glob[vs] = self.subsets.bone_ids["ids"][i][bm.data["ids"][vs]]
                if ((glob != sv.verts["bone_ids"][e]) & (bm.data["weights"] > 0)).any():
                    problems.append("bone-mapping ids disagree with the skin vertices")
        return problems

    # Edits
    def translate(self, offset) -> None:
        """Moves the whole mesh by `offset` (metres, render frame) relative to its skeleton."""
        off = np.asarray(offset, dtype=np.float32)
        self.positions[:] += off
        m = self.mesh
        m.bbox_min = [float(a + b) for a, b in zip(m.bbox_min, off)]
        m.bbox_max = [float(a + b) for a, b in zip(m.bbox_max, off)]
        self.subsets.subsets["center"] += off
        if self.skin_vertices is not None:
            self.skin_vertices.verts["pos"] += off * SKIN_FRAME

    def to_bytes(self) -> bytes:
        return self.cf.to_bytes()

    def write_file(self, path) -> None:
        self.cf.write_file(path)
