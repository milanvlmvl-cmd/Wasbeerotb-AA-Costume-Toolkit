"""A neutral skinned-mesh representation between .chr files and Blender.

Frame: the skin frame of the .chr (the render mesh rotated 180 degrees about Z). Characters face -Y, which is
Blender's front view, and the bones' bind matrices already live in it, so mesh and armature line up without
the 180-degree fix-up other importers need.

Vertices are the .chr's skin vertices (welded: one per position); UVs, normals and material are per face
corner / per face, as the render streams store them.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from aacm.chr import SKIN_FRAME, CostumeChr
from aacm.chunks import STREAM_NORMALS, STREAM_TEXCOORDS


@dataclass
class SkinnedMesh:
    positions: np.ndarray  # (V, 3) float, skin frame, metres
    faces: np.ndarray  # (F, 3) int, indices into positions
    face_material: np.ndarray  # (F,) int, the .mtl submaterial index
    loop_uv: np.ndarray  # (F, 3, 2) float, game convention (v = 0 at the top of the image)
    loop_normal: np.ndarray  # (F, 3, 3) float, skin frame
    bone_names: list[str]  # names indexed by weight_bones
    weight_bones: np.ndarray  # (V, 4) int, indices into bone_names
    weights: np.ndarray  # (V, 4) float, sum 1 (zero for unused slots)
    material_names: list[str] = field(default_factory=list)

    @property
    def triangle_count(self) -> int:
        return len(self.faces)

    def vertex_groups(self) -> dict[str, tuple[np.ndarray, np.ndarray]]:
        """bone name -> (vertex indices, weights), skipping zero weights."""
        out: dict[str, tuple[list[int], list[float]]] = {}
        for slot in range(self.weights.shape[1]):
            w = self.weights[:, slot]
            for v in np.nonzero(w > 0)[0]:
                name = self.bone_names[int(self.weight_bones[v, slot])]
                ids, ws = out.setdefault(name, ([], []))
                ids.append(int(v))
                ws.append(float(w[v]))
        return {k: (np.array(a), np.array(b)) for k, (a, b) in out.items()}


def from_chr(chr_: CostumeChr, bone_names: list[str] | None = None, material_names: list[str] | None = None) -> SkinnedMesh:
    """Builds a SkinnedMesh from a .chr. LOD files have no bone list: pass LOD0's names."""
    if bone_names is None:
        if chr_.bones is None:
            raise ValueError("this .chr has no bone list; pass the LOD0 bone names")
        bone_names = chr_.bones.names
    sv, e = chr_.skin_vertices.verts, chr_.ext2int.map.astype(np.int64)
    ind = chr_.indices.astype(np.int64).reshape(-1, 3)
    face_mat = np.zeros(len(ind), np.int64)
    for s in chr_.subsets.subsets:
        first = int(s["first_index"]) // 3
        face_mat[first : first + int(s["num_indices"]) // 3] = int(s["mat_id"])
    normals = chr_.stream(STREAM_NORMALS).data.astype(np.float64) * SKIN_FRAME
    uvs = chr_.stream(STREAM_TEXCOORDS).data.astype(np.float64)
    weights = sv["weights"].astype(np.float64)
    bones = sv["bone_ids"].astype(np.int64)
    bones[weights == 0] = 0
    return SkinnedMesh(
        positions=sv["pos"].astype(np.float64),
        faces=e[ind],
        face_material=face_mat,
        loop_uv=uvs[ind],
        loop_normal=normals[ind],
        bone_names=list(bone_names),
        weight_bones=bones,
        weights=weights,
        material_names=list(material_names or []),
    )


def mtl_submaterial_names(mtl_path) -> list[str]:
    import xml.etree.ElementTree as ET

    root = ET.parse(mtl_path).getroot()
    subs = root.find("SubMaterials")
    return [m.get("Name", f"mat{i}") for i, m in enumerate(subs if subs is not None else [])]
