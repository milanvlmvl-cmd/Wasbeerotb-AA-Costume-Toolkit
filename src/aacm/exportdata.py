"""The mesh a Blender export hands to the core (written by aacm.blender.exporter, read by the .chr builder).

Everything is in the skin frame (Blender's frame; the .chr's render streams are this rotated 180 deg about Z).
- Welded vertices carry positions and skin weights.
- Render vertices are the unique (welded vertex, UV, normal, tangent, material) corners; the .chr's render
  streams are written per render vertex, grouped by material so each subset owns a contiguous range.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

FORMAT_VERSION = 1


@dataclass
class ExportMesh:
    positions: np.ndarray  # (V, 3) float64, welded vertices
    weight_bones: np.ndarray  # (V, 4) int64, indices into bone_names (0 where the weight is 0)
    weights: np.ndarray  # (V, 4) float64, sorted descending, sum 1
    bone_names: list[str]
    rv_vertex: np.ndarray  # (R,) int64, welded vertex of each render vertex
    rv_uv: np.ndarray  # (R, 2) float64, game convention (v = 0 at the top of the image)
    rv_normal: np.ndarray  # (R, 3) float64, unit
    rv_tangent: np.ndarray  # (R, 4) float64, unit xyz + bitangent sign (+1/-1), MikkTSpace
    rv_material: np.ndarray  # (R,) int64, material slot (sorted ascending)
    triangles: np.ndarray  # (F, 3) int64, render vertex indices, grouped by material
    tri_material: np.ndarray  # (F,) int64, sorted ascending
    material_names: list[str]

    def check(self) -> list[str]:
        p = []
        V, R, F = len(self.positions), len(self.rv_vertex), len(self.triangles)
        if R > 65535:
            p.append(f"{R} render vertices; the 16-bit index limit is 65,535")
        if F and (self.triangles.min() < 0 or self.triangles.max() >= R):
            p.append("triangle index out of range")
        if R and (self.rv_vertex.min() < 0 or self.rv_vertex.max() >= V):
            p.append("render vertex points past the welded vertices")
        if not np.allclose(self.weights.sum(1), 1.0, atol=1e-5):
            p.append("weights do not sum to 1")
        if (np.diff(self.tri_material) < 0).any() or (np.diff(self.rv_material) < 0).any():
            p.append("triangles / render vertices are not grouped by material")
        if F and not (self.rv_material[self.triangles] == self.tri_material[:, None]).all():
            p.append("a triangle uses a render vertex of another material")
        if self.weight_bones.size and self.weight_bones.max() >= len(self.bone_names):
            p.append("weight refers to a bone past bone_names")
        return p

    def save(self, path) -> None:
        np.savez_compressed(
            path, format_version=FORMAT_VERSION,
            positions=self.positions, weight_bones=self.weight_bones, weights=self.weights,
            bone_names=np.array(self.bone_names, dtype=object), rv_vertex=self.rv_vertex, rv_uv=self.rv_uv,
            rv_normal=self.rv_normal, rv_tangent=self.rv_tangent, rv_material=self.rv_material,
            triangles=self.triangles, tri_material=self.tri_material,
            material_names=np.array(self.material_names, dtype=object),
        )

    @classmethod
    def load(cls, path) -> "ExportMesh":
        with np.load(Path(path), allow_pickle=True) as d:
            if int(d["format_version"]) != FORMAT_VERSION:
                raise ValueError(f"export format {int(d['format_version'])}, expected {FORMAT_VERSION}")
            return cls(
                positions=d["positions"], weight_bones=d["weight_bones"], weights=d["weights"],
                bone_names=[str(x) for x in d["bone_names"]], rv_vertex=d["rv_vertex"], rv_uv=d["rv_uv"],
                rv_normal=d["rv_normal"], rv_tangent=d["rv_tangent"], rv_material=d["rv_material"],
                triangles=d["triangles"], tri_material=d["tri_material"],
                material_names=[str(x) for x in d["material_names"]],
            )


def split_corners(corner_vertex, corner_uv, corner_normal, corner_tangent, corner_material, decimals: int = 6):
    """Unique render vertices from per-corner data. Returns (rv indices per corner, first corner of each rv).

    Render vertices are ordered by material, then by first use, so each material's range is contiguous.
    """
    key = np.concatenate(
        [corner_material[:, None].astype(np.float64), corner_vertex[:, None].astype(np.float64),
         np.round(corner_uv, decimals), np.round(corner_normal, decimals), np.round(corner_tangent, decimals)],
        axis=1,
    )
    _, first, inverse = np.unique(key, axis=0, return_index=True, return_inverse=True)
    inverse = inverse.ravel()
    # np.unique sorts lexicographically (material first); renumber by (material, first use) for stable output.
    order = np.lexsort((first, corner_material[first]))
    rank = np.empty_like(order)
    rank[order] = np.arange(len(order))
    return rank[inverse], first[order]


def clean_weights(bone_ids: np.ndarray, weights: np.ndarray, min_weight: float = 0.5 / 255):
    """Top 4 influences per vertex, tiny weights pruned, normalised. Returns (ids, weights, dropped share).

    `dropped share` is the weight each vertex lost (callers flag > 10%). Vertices left with no weight raise.
    """
    w = np.asarray(weights, np.float64).copy()
    ids = np.asarray(bone_ids, np.int64).copy()
    total = w.sum(1)
    order = np.argsort(-w, axis=1, kind="stable")
    w = np.take_along_axis(w, order, 1)
    ids = np.take_along_axis(ids, order, 1)
    if w.shape[1] < 4:
        pad = 4 - w.shape[1]
        w = np.pad(w, ((0, 0), (0, pad)))
        ids = np.pad(ids, ((0, 0), (0, pad)))
    w, ids = w[:, :4], ids[:, :4]
    w[w < min_weight] = 0
    kept = w.sum(1)
    if (kept <= 0).any():
        raise ValueError(f"{int((kept <= 0).sum())} vertices have no bone weight")
    dropped = np.where(total > 0, 1 - kept / np.where(total > 0, total, 1), 0)
    w /= kept[:, None]
    ids[w == 0] = 0
    return ids, w, dropped
