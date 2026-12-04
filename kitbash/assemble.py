"""Assemble a kitbash onto ``<r>_<g>_nude.chr`` and run skinning hygiene.

This module is the Phase 2 core: nude-base skin synthesis (Rules M7, M8),
opaque-clothing occlusion culling (Rule M9), layer-priority interior cull, and
the skinning hygiene pass (Rules S1–S6, S8–S11). Bind-pose normalization (S7)
stays in ingest; a part that carries a :class:`~kitbash.ir.NormalizedPartIR`
with ``bind_normalized`` false is rejected.

Blender is optional. :func:`hemisphere_occlusion` and
:func:`contract_deletion_mask` are pure NumPy. :func:`hemisphere_occlusion_bvh`
imports ``mathutils`` only when called. :func:`load_nude_base` imports
``aacm.chr`` only when called. Importing this module does not import ``bpy``.

Wave 3 hands :meth:`AssembledMesh.to_export_mesh` to
``aacm.build.build_chr``. Bone-name bytes come from ``CompiledBones.names``.
The 8-bit weight stream is ``aacm.skeleton.quantize_weights``.

Array contract (skin frame, metres)
------------------------------------
Positions are the ``.chr`` render positions multiplied by
``aacm.chr.SKIN_FRAME`` ``(-1, -1, 1)``. ``+Z`` is up. Characters face ``-Y``.

``loop_uv`` is copied verbatim from the nude chart (Rule M7). Do not repack it
here. ``face_material`` indexes ``material_names``. On the nude those slots are
the race skin submaterial and, on Ferre, the fur submaterial, in ``.mtl``
order (Rule M7). This module does not invent Humanskin XML.

``bone_names`` are CryEngine names with spaces preserved (``Bip01 L Thigh``),
the strings ``CompiledBones.names`` returns (Rules S1, S2, S8).

``weight_bones`` ``(V, K)`` indexes ``bone_names``. ``weights`` ``(V, K)`` are
non-negative floats. Hygiene caps ``K`` at 4 and makes each vertex sum to 1.

``neck_ring`` is a ``(V,)`` bool mask of the neck-boundary vertices. They are
never deleted and never moved (Rule M8). When the mask is omitted,
:func:`nude_base_from_arrays` locks the open boundary loop with the highest
mean ``Z``. A closed mesh raises :class:`AssembleError` instead of guessing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Mapping, Sequence

import numpy as np

from aacm.skeleton import quantize_weights
from kitbash.ir import DEFAULT_LAYER_ORDER, VARIANTS_BLOCKED_ON_12, NormalizedPartIR, variants_for
from kitbash.recipe import SkinCullingConfig

MIN_WEIGHT = 0.004  # S6: below this the 8-bit stream (sum 255) rounds to 0
MAX_INFLUENCES = 4  # S4
ROOT_BONE = "Bip01"
PELVIS_BONE = "Bip01 Pelvis"
LIMITED_FINGER_VARIANTS = frozenset({"nu_f", "el_f", "ha_f"})
ROPE_CHAIN_PREFIXES = (
    "ropeSkirt",
    "ropeRobe",
    "ropeCloak",
    "ropeBreast",
    "ropeCalf",
    "ropeArm",
)
# Longer prefixes first so a future overlapping name cannot steal a shorter one.
_ROPE_PREFIXES_BY_LENGTH = tuple(sorted(ROPE_CHAIN_PREFIXES, key=len, reverse=True))
_LEGAL_FINGER_NUMBERS = frozenset({0, 1, 2, 3, 11, 12, 21, 22, 31, 32})
_FINGER_TOKEN = re.compile(r"Finger(\d+)")
_EXPLICIT_12: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"bone_cover_fl_.*"), "Bip01 L Thigh"),
    (re.compile(r"ropeTail01_01"), PELVIS_BONE),
    (re.compile(r"ropeAccArm01_.*"), "Bip01 L UpperArm"),
)


class AssembleError(ValueError):
    """A Must-rule failure. Assembly stops; nothing is dropped quietly."""


class UnweightedVertexError(AssembleError):
    """Rule S5: at least one vertex has no bone influence after hygiene."""

    def __init__(self, vertex_indices: Sequence[int]):
        self.vertex_indices = [int(i) for i in vertex_indices]
        preview = self.vertex_indices[:16]
        extra = ""
        if len(self.vertex_indices) > 16:
            extra = f" ... (+{len(self.vertex_indices) - 16})"
        super().__init__(
            "S5: "
            f"{len(self.vertex_indices)} unweighted vertices after hygiene "
            f"(indices {preview}{extra}); refusing to drop the check or the vertices"
        )


@dataclass(frozen=True)
class RopeCollision:
    """Two donors weight overlapping cloth to one rope* chain (Rule S9)."""

    chain: str
    part_a: str
    part_b: str
    message: str


class RopeChainCollisionError(AssembleError):
    """Rule S9: rope-chain collision across donors."""

    def __init__(self, collisions: Sequence[RopeCollision]):
        self.collisions = tuple(collisions)
        detail = "; ".join(item.message for item in self.collisions)
        super().__init__(f"S9: rope-chain collision across donors: {detail}")


def _finite(label: str, array: np.ndarray) -> None:
    if array.size and not np.isfinite(array).all():
        raise AssembleError(f"{label} contains non-finite values")


def _as_positions(array: np.ndarray, label: str) -> np.ndarray:
    out = np.array(array, dtype=np.float64, copy=True)
    if out.ndim != 2 or out.shape[1] != 3:
        raise AssembleError(f"{label} must have shape (N, 3), got {out.shape}")
    _finite(label, out)
    return out


def _as_faces(array: np.ndarray, vertex_count: int) -> np.ndarray:
    out = np.array(array, dtype=np.int64, copy=True)
    if out.size == 0:
        return out.reshape(0, 3)
    if out.ndim != 2 or out.shape[1] != 3:
        raise AssembleError(f"faces must have shape (F, 3), got {out.shape}")
    if vertex_count == 0 or out.min() < 0 or out.max() >= vertex_count:
        raise AssembleError("face index is outside the vertex range")
    return out


def _unit_rows(array: np.ndarray, eps: float = 1e-12) -> np.ndarray:
    length = np.linalg.norm(array, axis=-1, keepdims=True)
    return array / np.maximum(length, eps)


def _neck_mask_from_spec(
    vertex_count: int,
    neck_ring: np.ndarray | None,
    neck_vertices: Sequence[int] | None,
) -> np.ndarray | None:
    if neck_ring is None and neck_vertices is None:
        return None
    if neck_ring is not None and neck_vertices is not None:
        raise AssembleError("M8: pass only one of neck_ring or neck_vertices")
    if neck_ring is not None:
        mask = np.array(neck_ring, dtype=bool, copy=True)
        if mask.shape != (vertex_count,):
            raise AssembleError(f"M8: neck_ring must have shape ({vertex_count},), got {mask.shape}")
        return mask
    assert neck_vertices is not None
    idx = np.array(list(neck_vertices), dtype=np.int64)
    if idx.size == 0:
        raise AssembleError("M8: neck_vertices is empty")
    if idx.min() < 0 or idx.max() >= vertex_count:
        raise AssembleError("M8: neck vertex index is outside the nude mesh")
    mask = np.zeros(vertex_count, dtype=bool)
    mask[idx] = True
    return mask


@dataclass
class _Mesh:
    """Skin-frame buffers shared by the nude base and each clothing part."""

    positions: np.ndarray
    faces: np.ndarray
    loop_uv: np.ndarray
    loop_normal: np.ndarray
    bone_names: list[str]
    weight_bones: np.ndarray
    weights: np.ndarray
    vertex_normals: np.ndarray | None = None
    material_names: list[str] | None = None
    face_material: np.ndarray | None = None
    face_alpha_test: np.ndarray | None = None
    neck_ring: np.ndarray | None = None
    zone_masks: dict[str, np.ndarray] | None = None
    part_id: str = "nude"
    slot: str | None = None
    layer_order: int | None = None
    enclosing: bool | None = None
    is_physical_proxy: bool = False
    source: NormalizedPartIR | None = None

    def __post_init__(self) -> None:
        positions = _as_positions(self.positions, f"{self.part_id}.positions")
        vertex_count = int(positions.shape[0])
        faces = _as_faces(self.faces, vertex_count)
        face_count = int(faces.shape[0])
        loop_uv = np.array(self.loop_uv, dtype=np.float64, copy=True)
        if loop_uv.shape != (face_count, 3, 2):
            raise AssembleError(
                f"{self.part_id}.loop_uv must have shape ({face_count}, 3, 2), got {loop_uv.shape}"
            )
        _finite(f"{self.part_id}.loop_uv", loop_uv)
        loop_normal = np.array(self.loop_normal, dtype=np.float64, copy=True)
        if loop_normal.shape != (face_count, 3, 3):
            raise AssembleError(
                f"{self.part_id}.loop_normal must have shape ({face_count}, 3, 3), got {loop_normal.shape}"
            )
        _finite(f"{self.part_id}.loop_normal", loop_normal)
        if not isinstance(self.bone_names, list) or any(not isinstance(n, str) or not n for n in self.bone_names):
            raise AssembleError(f"{self.part_id}.bone_names must be a list of non-empty strings")
        weight_bones = np.array(self.weight_bones, dtype=np.int64, copy=True)
        weights = np.array(self.weights, dtype=np.float64, copy=True)
        if weight_bones.shape != weights.shape or weight_bones.ndim != 2:
            raise AssembleError(f"{self.part_id} weight_bones and weights must share shape (V, K)")
        if weight_bones.shape[0] != vertex_count:
            raise AssembleError(
                f"{self.part_id} has {weight_bones.shape[0]} weight rows for {vertex_count} vertices"
            )
        if vertex_count and weight_bones.shape[1] < 1:
            raise AssembleError(f"{self.part_id} needs at least one influence column")
        if weight_bones.size and (weight_bones.min() < 0 or weight_bones.max() >= len(self.bone_names)):
            raise AssembleError(f"{self.part_id} weight index is outside bone_names")
        _finite(f"{self.part_id}.weights", weights)
        if (weights < 0).any():
            raise AssembleError(f"{self.part_id} has a negative bone weight")
        if self.vertex_normals is None:
            vertex_normals = vertex_normals_from_loops(positions, faces, loop_normal)
        else:
            vertex_normals = _as_positions(self.vertex_normals, f"{self.part_id}.vertex_normals")
            if len(vertex_normals) != vertex_count:
                raise AssembleError(f"{self.part_id}.vertex_normals must have one row per vertex")
        if self.face_material is None:
            face_material = np.zeros(face_count, dtype=np.int64)
        else:
            face_material = np.array(self.face_material, dtype=np.int64, copy=True)
            if face_material.shape != (face_count,):
                raise AssembleError(f"{self.part_id}.face_material must have shape ({face_count},)")
        names = list(self.material_names or [])
        if face_count and not names:
            count = int(face_material.max()) + 1 if face_count else 0
            names = [f"slot{i}" for i in range(count)]
        if face_count and (face_material.min() < 0 or face_material.max() >= len(names)):
            raise AssembleError(f"{self.part_id}.face_material indexes a missing material name")
        if self.face_alpha_test is None:
            face_alpha_test = np.zeros(face_count, dtype=bool)
        else:
            face_alpha_test = np.array(self.face_alpha_test, dtype=bool, copy=True)
            if face_alpha_test.shape != (face_count,):
                raise AssembleError(f"{self.part_id}.face_alpha_test must have shape ({face_count},)")
        if self.neck_ring is None:
            neck_ring = np.zeros(vertex_count, dtype=bool)
        else:
            neck_ring = np.array(self.neck_ring, dtype=bool, copy=True)
            if neck_ring.shape != (vertex_count,):
                raise AssembleError(f"{self.part_id}.neck_ring must have shape ({vertex_count},)")
        zones: dict[str, np.ndarray] = {}
        for zone_name, mask in (self.zone_masks or {}).items():
            if not isinstance(zone_name, str) or not zone_name:
                raise AssembleError("zone mask names must be non-empty strings")
            zone = np.array(mask, dtype=bool, copy=True)
            if zone.shape != (vertex_count,):
                raise AssembleError(f"zone {zone_name!r} mask must have shape ({vertex_count},)")
            zones[zone_name] = zone
        self.positions = positions
        self.faces = faces
        self.loop_uv = loop_uv
        self.loop_normal = loop_normal
        self.vertex_normals = vertex_normals
        self.weight_bones = weight_bones
        self.weights = weights
        self.material_names = names
        self.face_material = face_material
        self.face_alpha_test = face_alpha_test
        self.neck_ring = neck_ring
        self.zone_masks = zones
        self.bone_names = list(self.bone_names)

    @property
    def resolved_layer_order(self) -> int:
        """Recipe layer, otherwise :data:`kitbash.ir.DEFAULT_LAYER_ORDER` for ``slot``."""
        if self.layer_order is not None:
            return int(self.layer_order)
        if self.slot in DEFAULT_LAYER_ORDER:
            return int(DEFAULT_LAYER_ORDER[self.slot])
        return 0

    @property
    def resolved_enclosing(self) -> bool:
        """Capes (``cp``) default to non-enclosing so they do not delete the body."""
        if self.enclosing is not None:
            return bool(self.enclosing)
        return self.slot != "cp"

    def copy(self) -> _Mesh:
        payload = {item.name: getattr(self, item.name) for item in fields(self)}
        payload["bone_names"] = list(self.bone_names)
        payload["material_names"] = list(self.material_names or [])
        payload["zone_masks"] = {key: value.copy() for key, value in (self.zone_masks or {}).items()}
        return type(self)(**payload)


class NudeBaseMesh(_Mesh):
    """Nude ``<r>_<g>_nude.chr`` arrays with the neck ring locked (Rules M7, M8)."""


class PartMesh(_Mesh):
    """One clothing donor after ingest. ``part_id`` is the rope-audit and proxy key."""


def vertex_normals_from_loops(
    positions: np.ndarray,
    faces: np.ndarray,
    loop_normal: np.ndarray,
) -> np.ndarray:
    """Area-weighted vertex normals from loop normals, falling back to face geometry."""
    out = np.zeros((len(positions), 3), dtype=np.float64)
    if len(faces) == 0:
        return out
    tri = positions[faces]
    geom = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    loop = loop_normal.mean(axis=1)
    length = np.linalg.norm(loop, axis=1)
    use_geom = length < 1e-12
    loop = loop.copy()
    loop[use_geom] = geom[use_geom]
    for index, face in enumerate(faces):
        out[face] += loop[index]
    bad = np.linalg.norm(out, axis=1) < 1e-12
    if bad.any() and len(faces):
        out[bad] = 0.0
        out[bad, 2] = 1.0
    return _unit_rows(out)


def boundary_loops(faces: np.ndarray) -> list[list[int]]:
    """Open edge loops. An edge used by one triangle is boundary. Pure adjacency."""
    faces = np.asarray(faces, dtype=np.int64)
    if len(faces) == 0:
        return []
    counts: dict[tuple[int, int], int] = {}
    for a, b, c in faces.tolist():
        for u, v in ((int(a), int(b)), (int(b), int(c)), (int(c), int(a))):
            key = (u, v) if u < v else (v, u)
            counts[key] = counts.get(key, 0) + 1
    adj: dict[int, list[int]] = {}
    unused: set[tuple[int, int]] = set()
    for (u, v), count in counts.items():
        if count == 1:
            unused.add((u, v))
            adj.setdefault(u, []).append(v)
            adj.setdefault(v, []).append(u)
    for key in adj:
        adj[key].sort()
    loops: list[list[int]] = []
    while unused:
        start, nxt = min(unused)
        unused.remove((start, nxt))
        loop = [start, nxt]
        prev, cur = start, nxt
        while True:
            candidates = []
            for nbr in adj[cur]:
                if nbr == prev:
                    continue
                key = (cur, nbr) if cur < nbr else (nbr, cur)
                if key in unused:
                    candidates.append(nbr)
            if not candidates:
                break
            chosen = candidates[0]
            key = (cur, chosen) if cur < chosen else (chosen, cur)
            unused.remove(key)
            if chosen == loop[0]:
                break
            loop.append(chosen)
            prev, cur = cur, chosen
        loops.append(loop)
    return loops


def detect_neck_ring(positions: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """Lock the open boundary loop with the highest mean Z (Rule M8).

    Skin-frame ``+Z`` is up, so the neck seam is the top opening of
    ``<r>_<g>_nude.chr``. A closed mesh raises; this function does not invent
    a ring.
    """
    pos = _as_positions(positions, "positions")
    faces_a = _as_faces(faces, len(pos))
    loops = boundary_loops(faces_a)
    if not loops:
        raise AssembleError(
            "M8: nude mesh has no open boundary to lock; pass neck_ring vertex indices"
        )

    def sort_key(loop: list[int]) -> tuple[float, float, int]:
        pts = pos[np.array(loop, dtype=np.int64)]
        return (float(pts[:, 2].mean()), float(pts[:, 2].max()), -len(loop))

    chosen = max(loops, key=sort_key)
    mask = np.zeros(len(pos), dtype=bool)
    mask[np.array(chosen, dtype=np.int64)] = True
    return mask


def nude_base_from_arrays(
    positions: np.ndarray,
    faces: np.ndarray,
    loop_uv: np.ndarray,
    loop_normal: np.ndarray,
    bone_names: Sequence[str],
    weight_bones: np.ndarray,
    weights: np.ndarray,
    *,
    material_names: Sequence[str] | None = None,
    face_material: np.ndarray | None = None,
    vertex_normals: np.ndarray | None = None,
    neck_ring: np.ndarray | None = None,
    neck_vertices: Sequence[int] | None = None,
    zone_masks: Mapping[str, np.ndarray] | None = None,
    part_id: str = "nude",
) -> NudeBaseMesh:
    """Build the nude base from arrays extracted from ``<r>_<g>_nude.chr``.

    Preserves ``loop_uv`` and the material slot indices (race skin, plus fur
    on Ferre). Locks the neck ring (Rule M8). See the module docstring for the
    array layout. ``bone_names`` must already be ``CompiledBones.names``.
    """
    pos = np.array(positions, dtype=np.float64, copy=True)
    fac = np.array(faces, dtype=np.int64, copy=True)
    mask = _neck_mask_from_spec(len(pos), neck_ring, neck_vertices)
    if mask is None:
        mask = detect_neck_ring(pos, fac)
    if not mask.any():
        raise AssembleError("M8: neck ring is empty; refusing to assemble a nude base with an unlocked neck")
    return NudeBaseMesh(
        positions=pos,
        faces=fac,
        loop_uv=np.array(loop_uv, dtype=np.float64, copy=True),
        loop_normal=np.array(loop_normal, dtype=np.float64, copy=True),
        bone_names=list(bone_names),
        weight_bones=np.array(weight_bones, dtype=np.int64, copy=True),
        weights=np.array(weights, dtype=np.float64, copy=True),
        vertex_normals=None if vertex_normals is None else np.array(vertex_normals, dtype=np.float64, copy=True),
        material_names=list(material_names) if material_names is not None else None,
        face_material=None if face_material is None else np.array(face_material, dtype=np.int64, copy=True),
        neck_ring=mask,
        zone_masks=dict(zone_masks) if zone_masks is not None else None,
        part_id=part_id,
        slot="body",
        layer_order=DEFAULT_LAYER_ORDER["body"],
        enclosing=False,
        is_physical_proxy=False,
    )


def load_nude_base(
    path: str | Path,
    *,
    material_names: Sequence[str] | None = None,
    neck_ring: np.ndarray | None = None,
    neck_vertices: Sequence[int] | None = None,
) -> NudeBaseMesh:
    """Load ``<r>_<g>_nude.chr`` via ``CostumeChr.read_file``.

    Tests that have no nude file should call :func:`nude_base_from_arrays` and
    skip this function. The import of ``aacm.chr`` / ``aacm.meshdata`` happens
    here, not at module import.

    Positions and loop normals come back in the skin frame (``from_chr`` already
    applies ``SKIN_FRAME``). UVs are the file's texcoord stream. Bone names are
    ``CompiledBones.names``. Material *slot indices* are the subset ``mat_id``
    values (skin, and fur when the nude has that subset). Pass ``material_names``
    from the race ``.mtl`` when the caller has them; otherwise slots are named
    ``slot0``, ``slot1``, ... so this loader does not invent a Humanskin block.
    """
    from aacm.chr import CostumeChr
    from aacm.meshdata import from_chr

    nude_path = Path(path)
    if not nude_path.is_file():
        raise AssembleError(f"M7: nude chr does not exist: {nude_path}")
    costume = CostumeChr.read_file(nude_path)
    if costume.bones is None:
        raise AssembleError(f"M7: {nude_path} has no CompiledBones chunk")
    skinned = from_chr(costume, bone_names=costume.bones.names, material_names=list(material_names or []))
    names = list(material_names) if material_names is not None else list(skinned.material_names)
    return nude_base_from_arrays(
        positions=skinned.positions,
        faces=skinned.faces,
        loop_uv=skinned.loop_uv,
        loop_normal=skinned.loop_normal,
        bone_names=list(costume.bones.names),
        weight_bones=skinned.weight_bones,
        weights=skinned.weights,
        material_names=names,
        face_material=skinned.face_material,
        neck_ring=neck_ring,
        neck_vertices=neck_vertices,
        part_id=nude_path.stem,
    )


def face_centroids_and_normals(mesh: _Mesh) -> tuple[np.ndarray, np.ndarray]:
    """Face centroids and outward unit normals from loop normals."""
    if len(mesh.faces) == 0:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.float64)
    tri = mesh.positions[mesh.faces]
    centroids = tri.mean(axis=1)
    normals = mesh.loop_normal.mean(axis=1)
    geom = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    weak = np.linalg.norm(normals, axis=1) < 1e-12
    normals = normals.copy()
    normals[weak] = geom[weak]
    return centroids, _unit_rows(normals)


def _triangle_soup(mesh: _Mesh, face_mask: np.ndarray) -> np.ndarray:
    if not face_mask.any():
        return np.zeros((0, 3, 3), dtype=np.float64)
    return mesh.positions[mesh.faces[face_mask]]


def build_opaque_occluder(
    parts: Sequence[_Mesh],
    *,
    exclude_alpha_test: bool = True,
) -> np.ndarray:
    """Triangles that are allowed to hide skin or inner clothing (Rule M9).

    AlphaTest cut-out faces are omitted when ``exclude_alpha_test`` is true
    (lace, mesh, frayed hems). Non-enclosing parts (floating capes and ribbons;
    slot ``cp`` unless ``enclosing`` is set) are omitted. Physical proxies are
    omitted. Returns ``(T, 3, 3)`` float64 positions in the skin frame.
    """
    chunks: list[np.ndarray] = []
    for part in parts:
        if part.is_physical_proxy or not part.resolved_enclosing:
            continue
        keep = np.ones(len(part.faces), dtype=bool)
        if exclude_alpha_test:
            keep &= ~part.face_alpha_test
        soup = _triangle_soup(part, keep)
        if len(soup) == 0:
            continue
        edges = np.cross(soup[:, 1] - soup[:, 0], soup[:, 2] - soup[:, 0])
        area = np.linalg.norm(edges, axis=1)
        solid = area > 1e-12
        if solid.any():
            chunks.append(soup[solid])
    if not chunks:
        return np.zeros((0, 3, 3), dtype=np.float64)
    return np.concatenate(chunks, axis=0)


def ray_directions(normals: np.ndarray, ray_count: int, tilt_deg: float) -> np.ndarray:
    """``(F, ray_count, 3)`` unit directions: the normal, then a tilt ring around it."""
    normals = _unit_rows(np.array(normals, dtype=np.float64, copy=True))
    count = int(ray_count)
    if count < 1:
        raise AssembleError("ray_count must be at least 1")
    face_count = len(normals)
    directions = np.zeros((face_count, count, 3), dtype=np.float64)
    directions[:, 0] = normals
    if count == 1 or face_count == 0:
        return directions
    helper = np.zeros_like(normals)
    helper[:, 2] = 1.0
    parallel = np.abs(normals[:, 2]) > 0.9
    helper[parallel] = np.array([1.0, 0.0, 0.0])
    tangent = _unit_rows(np.cross(normals, helper))
    bitangent = np.cross(normals, tangent)
    tilt = np.deg2rad(float(tilt_deg))
    azimuth = np.linspace(0.0, 2.0 * np.pi, count - 1, endpoint=False)
    cosine = np.cos(tilt)
    sine = np.sin(tilt)
    for index, angle in enumerate(azimuth):
        spun = np.cos(angle) * tangent + np.sin(angle) * bitangent
        directions[:, index + 1] = _unit_rows(cosine * normals + sine * spun)
    return directions


def ray_triangle_hits(
    origins: np.ndarray,
    directions: np.ndarray,
    triangles: np.ndarray,
    *,
    t_min: float = 1e-8,
    t_max: float,
) -> np.ndarray:
    """Two-sided Möller–Trumbore. Returns ``(R,)`` bool, true when any triangle is hit.

    ``origins`` and ``directions`` are ``(R, 3)``. ``triangles`` is ``(T, 3, 3)``.
    """
    origins = np.asarray(origins, dtype=np.float64)
    directions = np.asarray(directions, dtype=np.float64)
    triangles = np.asarray(triangles, dtype=np.float64)
    ray_count = int(len(origins))
    hits = np.zeros(ray_count, dtype=bool)
    if ray_count == 0 or len(triangles) == 0:
        return hits
    chunk = 64
    for start in range(0, len(triangles), chunk):
        tri = triangles[start : start + chunk]
        v0 = tri[:, 0]
        edge1 = tri[:, 1] - v0
        edge2 = tri[:, 2] - v0
        pvec = np.cross(directions[:, None, :], edge2[None, :, :])
        det = np.sum(edge1[None, :, :] * pvec, axis=-1)
        valid = np.abs(det) > 1e-12
        inv = np.zeros_like(det)
        inv[valid] = 1.0 / det[valid]
        tvec = origins[:, None, :] - v0[None, :, :]
        u = np.sum(tvec * pvec, axis=-1) * inv
        qvec = np.cross(tvec, edge1[None, :, :])
        v = np.sum(directions[:, None, :] * qvec, axis=-1) * inv
        t = np.sum(edge2[None, :, :] * qvec, axis=-1) * inv
        hit = valid & (u >= -1e-6) & (v >= -1e-6) & (u + v <= 1.0 + 1e-5) & (t >= t_min) & (t <= t_max)
        hits |= hit.any(axis=1)
        if bool(hits.all()):
            break
    return hits


def nearest_points(points: np.ndarray, triangles: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Closest point on the triangle soup. Returns ``(distances (P,), points (P, 3))``.

    Distance is ``inf`` when ``triangles`` is empty. This is the NumPy stand-in
    for ``BVHTree.find_nearest``.
    """
    points = np.asarray(points, dtype=np.float64)
    triangles = np.asarray(triangles, dtype=np.float64)
    count = int(len(points))
    best_distance = np.full(count, np.inf, dtype=np.float64)
    best_point = np.zeros((count, 3), dtype=np.float64)
    if count == 0 or len(triangles) == 0:
        return best_distance, best_point
    chunk = 32
    for start in range(0, len(triangles), chunk):
        located = _closest_on_triangles(points, triangles[start : start + chunk])
        distance = np.linalg.norm(located - points[:, None, :], axis=-1)
        choice = np.argmin(distance, axis=1)
        chosen_distance = distance[np.arange(count), choice]
        closer = chosen_distance < best_distance
        best_distance[closer] = chosen_distance[closer]
        best_point[closer] = located[np.arange(count), choice][closer]
    return best_distance, best_point


def _closest_on_triangles(points: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    """Ericson closest-point. ``points`` ``(P, 3)``, triangles ``(T, 3, 3)`` -> ``(P, T, 3)``."""
    a = triangles[None, :, 0, :]
    b = triangles[None, :, 1, :]
    c = triangles[None, :, 2, :]
    query = points[:, None, :]
    ab = b - a
    ac = c - a
    ap = query - a
    d1 = np.sum(ab * ap, axis=-1)
    d2 = np.sum(ac * ap, axis=-1)
    mask_a = (d1 <= 0.0) & (d2 <= 0.0)
    bp = query - b
    d3 = np.sum(ab * bp, axis=-1)
    d4 = np.sum(ac * bp, axis=-1)
    mask_b = (d3 >= 0.0) & (d4 <= d3)
    cp = query - c
    d5 = np.sum(ab * cp, axis=-1)
    d6 = np.sum(ac * cp, axis=-1)
    mask_c = (d6 >= 0.0) & (d5 <= d6)
    vc = d1 * d4 - d3 * d2
    mask_ab = (vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0)
    v_ab = d1 / np.maximum(d1 - d3, 1e-20)
    vb = d5 * d2 - d1 * d6
    mask_ac = (vb <= 0.0) & (d2 >= 0.0) & (d6 <= 0.0)
    w_ac = d2 / np.maximum(d2 - d6, 1e-20)
    va = d3 * d6 - d5 * d4
    mask_bc = (va <= 0.0) & ((d4 - d3) >= 0.0) & ((d5 - d6) >= 0.0)
    w_bc = (d4 - d3) / np.maximum((d4 - d3) + (d5 - d6), 1e-20)
    denom = np.maximum(va + vb + vc, 1e-20)
    v_int = vb / denom
    w_int = vc / denom
    interior = ~(mask_a | mask_b | mask_c | mask_ab | mask_ac | mask_bc)
    v_coord = np.zeros_like(d1)
    w_coord = np.zeros_like(d1)
    v_coord = np.where(interior, v_int, v_coord)
    w_coord = np.where(interior, w_int, w_coord)
    v_coord = np.where(mask_ab, v_ab, v_coord)
    w_coord = np.where(mask_ab, 0.0, w_coord)
    v_coord = np.where(mask_ac, 0.0, v_coord)
    w_coord = np.where(mask_ac, w_ac, w_coord)
    v_coord = np.where(mask_bc, 1.0 - w_bc, v_coord)
    w_coord = np.where(mask_bc, w_bc, w_coord)
    v_coord = np.where(mask_b, 1.0, v_coord)
    w_coord = np.where(mask_b, 0.0, w_coord)
    v_coord = np.where(mask_c, 0.0, v_coord)
    w_coord = np.where(mask_c, 1.0, w_coord)
    v_coord = np.where(mask_a, 0.0, v_coord)
    w_coord = np.where(mask_a, 0.0, w_coord)
    return a + v_coord[..., None] * ab + w_coord[..., None] * ac


def classify_occlusion(
    hit_counts: np.ndarray,
    nearest_distance: np.ndarray,
    nearest_point: np.ndarray,
    centroids: np.ndarray,
    normals: np.ndarray,
    *,
    min_hits: int,
    proximity_m: float,
    cutoff_m: float,
    tilt_deg: float,
) -> np.ndarray:
    """Occluded when most hemisphere rays hit, or the shell sits a few millimetres off."""
    delta = nearest_point - centroids
    along = np.sum(delta * normals, axis=1)
    cosine_limit = float(np.cos(np.deg2rad(tilt_deg)))
    distance = np.asarray(nearest_distance, dtype=np.float64)
    tight = (
        (distance <= proximity_m)
        & (distance <= cutoff_m)
        & ((distance <= 1e-8) | (along >= distance * cosine_limit))
    )
    return (np.asarray(hit_counts) >= int(min_hits)) | tight


def hemisphere_occlusion(
    centroids: np.ndarray,
    normals: np.ndarray,
    triangles: np.ndarray,
    *,
    cutoff_m: float = 0.06,
    ray_count: int = 7,
    min_hits: int = 5,
    tilt_deg: float = 35.0,
    proximity_m: float = 0.005,
) -> np.ndarray:
    """NumPy hemisphere raycast plus nearest-point test (Rule M9).

    One ray along the outward normal and ``ray_count - 1`` rays tilted
    ``tilt_deg`` around it, out to ``cutoff_m``. A face is occluded when at
    least ``min_hits`` rays meet opaque clothing, or the closest point on that
    clothing lies inside ``proximity_m`` and inside the same tilt cone (tight
    shells 2–5 mm off the body). Tests call this function, not the BVH path.
    """
    centroids = np.asarray(centroids, dtype=np.float64)
    normals = _unit_rows(np.asarray(normals, dtype=np.float64))
    triangles = np.asarray(triangles, dtype=np.float64)
    face_count = int(len(centroids))
    if face_count == 0:
        return np.zeros(0, dtype=bool)
    if len(triangles) == 0:
        return np.zeros(face_count, dtype=bool)
    if min_hits > ray_count:
        raise AssembleError(f"min_hits {min_hits} exceeds ray_count {ray_count}")
    directions = ray_directions(normals, ray_count, tilt_deg)
    counts = np.zeros(face_count, dtype=np.int32)
    for ray_index in range(directions.shape[1]):
        counts += ray_triangle_hits(
            centroids,
            directions[:, ray_index],
            triangles,
            t_max=float(cutoff_m),
        ).astype(np.int32)
    distance, located = nearest_points(centroids, triangles)
    return classify_occlusion(
        counts,
        distance,
        located,
        centroids,
        normals,
        min_hits=min_hits,
        proximity_m=float(proximity_m),
        cutoff_m=float(cutoff_m),
        tilt_deg=float(tilt_deg),
    )


def hemisphere_occlusion_bvh(
    centroids: np.ndarray,
    normals: np.ndarray,
    triangles: np.ndarray,
    *,
    cutoff_m: float = 0.06,
    ray_count: int = 7,
    min_hits: int = 5,
    tilt_deg: float = 35.0,
    proximity_m: float = 0.005,
) -> np.ndarray:
    """Same classification as :func:`hemisphere_occlusion`, using Blender's BVHTree.

    Imports ``mathutils.bvhtree`` on call. Unit tests must not call this.
    """
    try:
        from mathutils.bvhtree import BVHTree
    except ImportError as exc:
        raise AssembleError(
            "mathutils.bvhtree is not available; call hemisphere_occlusion (the NumPy path)"
        ) from exc
    centroids = np.asarray(centroids, dtype=np.float64)
    normals = _unit_rows(np.asarray(normals, dtype=np.float64))
    triangles = np.asarray(triangles, dtype=np.float64)
    face_count = int(len(centroids))
    if face_count == 0 or len(triangles) == 0:
        return np.zeros(face_count, dtype=bool)
    vertices = triangles.reshape(-1, 3)
    polygons = [[index * 3, index * 3 + 1, index * 3 + 2] for index in range(len(triangles))]
    bvh = BVHTree.FromPolygons(vertices.tolist(), polygons, all_triangles=True)
    directions = ray_directions(normals, ray_count, tilt_deg)
    counts = np.zeros(face_count, dtype=np.int32)
    for ray_index in range(directions.shape[1]):
        for face_index in range(face_count):
            origin = centroids[face_index].tolist()
            direction = directions[face_index, ray_index].tolist()
            _location, _normal, index, distance = bvh.ray_cast(origin, direction, float(cutoff_m))
            if index is not None and distance is not None and 1e-8 <= float(distance) <= float(cutoff_m):
                counts[face_index] += 1
    nearest_distance = np.full(face_count, np.inf, dtype=np.float64)
    nearest_point = np.zeros((face_count, 3), dtype=np.float64)
    limit = max(float(cutoff_m), float(proximity_m))
    for face_index in range(face_count):
        location, _normal, index, distance = bvh.find_nearest(centroids[face_index].tolist(), limit)
        if index is None or location is None or distance is None:
            continue
        nearest_distance[face_index] = float(distance)
        nearest_point[face_index] = np.array(location, dtype=np.float64)
    return classify_occlusion(
        counts,
        nearest_distance,
        nearest_point,
        centroids,
        normals,
        min_hits=min_hits,
        proximity_m=float(proximity_m),
        cutoff_m=float(cutoff_m),
        tilt_deg=float(tilt_deg),
    )


def face_adjacency(faces: np.ndarray) -> list[list[int]]:
    """Faces that share an edge. Pure adjacency, no bmesh."""
    faces = np.asarray(faces, dtype=np.int64)
    edge_faces: dict[tuple[int, int], list[int]] = {}
    for face_index, (a, b, c) in enumerate(faces.tolist()):
        for u, v in ((int(a), int(b)), (int(b), int(c)), (int(c), int(a))):
            key = (u, v) if u < v else (v, u)
            edge_faces.setdefault(key, []).append(face_index)
    neighbors: list[list[int]] = [[] for _ in range(len(faces))]
    for incident in edge_faces.values():
        if len(incident) < 2:
            continue
        for face_index in incident:
            for other in incident:
                if other != face_index:
                    neighbors[face_index].append(other)
    return [sorted(set(row)) for row in neighbors]


def contract_deletion_mask(faces: np.ndarray, delete: np.ndarray, rings: int) -> np.ndarray:
    """Shrink a face-deletion mask by ``rings`` (inverse of ``bmesh.ops.region_extend``).

    A deleted face that touches a kept face is unmarked, once per ring. Fully
    enclosed islands with no kept neighbour stay deleted. ``rings`` of 0 returns
    a copy of ``delete``.
    """
    faces = np.asarray(faces, dtype=np.int64)
    mask = np.array(delete, dtype=bool, copy=True)
    if mask.shape != (len(faces),):
        raise AssembleError(f"deletion mask must have one entry per face, got {mask.shape}")
    steps = int(rings)
    if steps < 0:
        raise AssembleError("safety_rings must be >= 0")
    if steps == 0 or len(faces) == 0 or not mask.any():
        return mask
    neighbors = face_adjacency(faces)
    for _ in range(steps):
        border = np.zeros(len(faces), dtype=bool)
        for face_index, adjacent in enumerate(neighbors):
            if not mask[face_index]:
                continue
            if any(not mask[other] for other in adjacent):
                border[face_index] = True
        if not border.any():
            break
        mask[border] = False
    return mask


def _locked_faces(mesh: _Mesh, keep_skin_zones: Sequence[str]) -> np.ndarray:
    locked = np.zeros(len(mesh.faces), dtype=bool)
    if len(mesh.faces) == 0:
        return locked
    if mesh.neck_ring is not None and mesh.neck_ring.any():
        locked |= mesh.neck_ring[mesh.faces].any(axis=1)
    zones = mesh.zone_masks or {}
    for name in keep_skin_zones:
        if name not in zones:
            raise AssembleError(f"M8: keep_skin_zones entry {name!r} has no vertex mask on {mesh.part_id}")
        locked |= zones[name][mesh.faces].any(axis=1)
    return locked


def _cull_mesh_faces(
    mesh: _Mesh,
    triangles: np.ndarray,
    *,
    config: SkinCullingConfig,
    inset_mm: float,
    proximity_m: float,
    protect_locked: bool,
) -> _Mesh:
    """Delete occluded faces, keep a safety collar, inset that collar, lock the neck."""
    if protect_locked and config.protect_neck and not np.asarray(mesh.neck_ring).any():
        raise AssembleError(f"M8: {mesh.part_id} has no locked neck-ring vertices")
    centroids, normals = face_centroids_and_normals(mesh)
    raw = hemisphere_occlusion(
        centroids,
        normals,
        triangles,
        cutoff_m=config.cutoff_m,
        ray_count=config.ray_count,
        min_hits=config.min_hits,
        tilt_deg=config.tilt_deg,
        proximity_m=proximity_m,
    )
    locked = _locked_faces(mesh, config.keep_skin_zones) if protect_locked else np.zeros(len(mesh.faces), dtype=bool)
    deletable = raw & ~locked
    contracted = contract_deletion_mask(mesh.faces, deletable, config.safety_rings)
    contracted &= ~locked
    spared = deletable & ~contracted
    positions = mesh.positions.copy()
    if spared.any() and inset_mm > 0:
        spared_vertices = np.zeros(len(positions), dtype=bool)
        spared_vertices[mesh.faces[spared].reshape(-1)] = True
        if protect_locked:
            spared_vertices &= ~mesh.neck_ring
            for name in config.keep_skin_zones:
                spared_vertices &= ~mesh.zone_masks[name]
        movable = spared_vertices & (np.linalg.norm(mesh.vertex_normals, axis=1) > 1e-8)
        inset_m = float(inset_mm) / 1000.0
        positions[movable] -= _unit_rows(mesh.vertex_normals[movable]) * inset_m
    keep_faces = ~contracted
    keep_vertices = np.zeros(len(positions), dtype=bool)
    if keep_faces.any():
        keep_vertices[mesh.faces[keep_faces].reshape(-1)] = True
    if protect_locked:
        keep_vertices |= mesh.neck_ring
        for name in config.keep_skin_zones:
            keep_vertices |= mesh.zone_masks[name]
    return _compact_mesh(mesh, positions, keep_vertices, keep_faces)


def _compact_mesh(mesh: _Mesh, positions: np.ndarray, keep_vertices: np.ndarray, keep_faces: np.ndarray) -> _Mesh:
    index = np.full(len(positions), -1, dtype=np.int64)
    index[keep_vertices] = np.arange(int(keep_vertices.sum()), dtype=np.int64)
    faces = index[mesh.faces[keep_faces]] if keep_faces.any() else np.zeros((0, 3), dtype=np.int64)
    zones = {name: mask[keep_vertices] for name, mask in (mesh.zone_masks or {}).items()}
    return type(mesh)(
        positions=positions[keep_vertices],
        faces=faces,
        loop_uv=mesh.loop_uv[keep_faces] if keep_faces.any() else np.zeros((0, 3, 2), dtype=np.float64),
        loop_normal=mesh.loop_normal[keep_faces] if keep_faces.any() else np.zeros((0, 3, 3), dtype=np.float64),
        bone_names=list(mesh.bone_names),
        weight_bones=mesh.weight_bones[keep_vertices],
        weights=mesh.weights[keep_vertices],
        vertex_normals=mesh.vertex_normals[keep_vertices],
        material_names=list(mesh.material_names or []),
        face_material=mesh.face_material[keep_faces] if keep_faces.any() else np.zeros(0, dtype=np.int64),
        face_alpha_test=mesh.face_alpha_test[keep_faces] if keep_faces.any() else np.zeros(0, dtype=bool),
        neck_ring=mesh.neck_ring[keep_vertices],
        zone_masks=zones,
        part_id=mesh.part_id,
        slot=mesh.slot,
        layer_order=mesh.layer_order,
        enclosing=mesh.enclosing,
        is_physical_proxy=mesh.is_physical_proxy,
        source=mesh.source,
    )


def cull_skin(
    nude: NudeBaseMesh,
    occluder_triangles: np.ndarray,
    config: SkinCullingConfig | None = None,
    *,
    proximity_m: float = 0.005,
) -> NudeBaseMesh:
    """Cull nude faces hidden by opaque clothing. Neck-ring vertices stay put (M8, M9).

    ``occluder_triangles`` is the array from :func:`build_opaque_occluder`.
    Surviving tucked boundary vertices (occluded, then spared by safety-ring
    contraction) move inward by ``config.inset_mm`` along ``-vertex_normal``.
    Neck-ring and ``keep_skin_zones`` vertices are neither deleted nor moved.
    Nude UVs are sliced, never rewritten.
    """
    settings = config or SkinCullingConfig()
    culled = _cull_mesh_faces(
        nude,
        np.asarray(occluder_triangles, dtype=np.float64),
        config=settings,
        inset_mm=settings.inset_mm,
        proximity_m=proximity_m,
        protect_locked=True,
    )
    if not isinstance(culled, NudeBaseMesh):
        culled = NudeBaseMesh(**{item.name: getattr(culled, item.name) for item in fields(culled)})
    return culled


def cull_layered_clothing(
    parts: Sequence[PartMesh],
    config: SkinCullingConfig | None = None,
    *,
    layer_inset_mm: float = 3.0,
    proximity_m: float = 0.005,
) -> list[PartMesh]:
    """Cull lower-layer faces buried in a higher opaque layer and inset the collar (M9).

    Layer numbers come from each part, otherwise :data:`DEFAULT_LAYER_ORDER`
    (body 0, pt 10, ar 20, gv/bo 30, hm/cp 40). Only a strictly higher layer
    occludes. The inset is ``layer_inset_mm`` (default 3 mm, inside the 2–4 mm
    band) along ``-vertex_normal``.
    """
    if not 2.0 <= float(layer_inset_mm) <= 4.0:
        raise AssembleError(f"M9: layer inset must be 2–4 mm, got {layer_inset_mm}")
    settings = config or SkinCullingConfig()
    ordered = list(parts)
    culled: list[PartMesh] = []
    for index, part in enumerate(ordered):
        higher = [
            other
            for other_index, other in enumerate(ordered)
            if other_index != index and other.resolved_layer_order > part.resolved_layer_order
        ]
        triangles = build_opaque_occluder(higher, exclude_alpha_test=settings.exclude_alpha_test)
        result = _cull_mesh_faces(
            part,
            triangles,
            config=settings,
            inset_mm=float(layer_inset_mm),
            proximity_m=proximity_m,
            protect_locked=False,
        )
        if not isinstance(result, PartMesh):
            result = PartMesh(**{item.name: getattr(result, item.name) for item in fields(result)})
        culled.append(result)
    return culled


def omit_physical_proxy_parts(parts: Sequence[PartMesh]) -> tuple[list[PartMesh], tuple[str, ...]]:
    """Drop physical proxy geometry from the export set and record every omission (Rule S11).

    A part is a proxy when ``is_physical_proxy`` is true. Ragdoll proxies stay
    on ``<r>_<g>_base.chr``; they are not written into the costume.
    """
    kept: list[PartMesh] = []
    omitted: list[str] = []
    for part in parts:
        if part.is_physical_proxy:
            omitted.append(part.part_id)
        else:
            kept.append(part)
    return kept, tuple(omitted)


def restore_bone_name(name: str, target_names: set[str] | None = None) -> str:
    """Restore CryEngine spaces in an importer-underscored Bip01 name (Rules S1, S2, S8).

    ``Bip01_L_Thigh`` becomes ``Bip01 L Thigh`` when that spaced name is the
    target bone (or when no target list is supplied and the name starts with
    ``Bip01_``). Names that already match, and names whose underscores are
    significant (``ropeTail01_01``, ``bone_cover_fl_01``), are returned unchanged.
    """
    if target_names is not None and name in target_names:
        return name
    if "_" not in name:
        return name
    spaced = name.replace("_", " ")
    if target_names is None:
        if name.startswith("Bip01_"):
            return spaced
        return name
    if spaced in target_names:
        return spaced
    return name


def restore_mesh_bone_names(mesh: _Mesh, target_names: set[str] | None) -> tuple[_Mesh, dict[str, str]]:
    """Apply :func:`restore_bone_name` across a mesh. Returns the copy and the renames."""
    renamed: dict[str, str] = {}
    new_names = []
    for name in mesh.bone_names:
        restored = restore_bone_name(name, target_names)
        new_names.append(restored)
        if restored != name:
            renamed[name] = restored
    if not renamed:
        return mesh.copy(), {}
    cloned = mesh.copy()
    cloned.bone_names = new_names
    return cloned, renamed


def _distance(point: np.ndarray, positions: Mapping[str, np.ndarray] | None, name: str) -> float:
    if positions is None or name not in positions:
        return float("inf")
    return float(np.linalg.norm(np.asarray(positions[name], dtype=np.float64) - point))


def _nearest_named(
    point: np.ndarray,
    candidates: Sequence[str],
    positions: Mapping[str, np.ndarray] | None,
) -> str | None:
    located = [name for name in candidates if positions is not None and name in positions and name != ROOT_BONE]
    if not located:
        return None
    return min(located, key=lambda name: (_distance(point, positions, name), name))


def purge_root_weights(
    weight_bones: np.ndarray,
    weights: np.ndarray,
    bone_names: Sequence[str],
    vertex_positions: np.ndarray,
    bone_positions: Mapping[str, np.ndarray] | None = None,
    *,
    valid_bones: set[str] | None = None,
) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """Move ``Bip01`` root weight onto the nearest non-root bone (Rule S3).

    A vertex that already has other influences gives the root weight to the
    spatially nearest of those influences (largest weight when no positions are
    available). An orphaned vertex (root weight only) uses the nearest valid
    non-root bone, or ``Bip01 Pelvis`` when positions are missing.
    """
    names = list(bone_names)
    ids = np.array(weight_bones, dtype=np.int64, copy=True)
    values = np.array(weights, dtype=np.float64, copy=True)
    points = _as_positions(vertex_positions, "vertex_positions")
    if len(points) != len(values):
        raise AssembleError("S3: vertex_positions must have one row per weight row")
    if len(values) == 0:
        return ids, values, names
    root = names.index(ROOT_BONE) if ROOT_BONE in names else -1
    rows: list[dict[str, float]] = []
    width = 1
    for vertex in range(len(values)):
        accumulated: dict[str, float] = {}
        root_weight = 0.0
        for slot in range(values.shape[1]):
            weight = float(values[vertex, slot])
            if weight <= 0.0:
                continue
            bone_index = int(ids[vertex, slot])
            bone_name = names[bone_index]
            if bone_name == ROOT_BONE or bone_index == root:
                root_weight += weight
            else:
                accumulated[bone_name] = accumulated.get(bone_name, 0.0) + weight
        if root_weight > 0.0:
            if accumulated:
                spatial = _nearest_named(points[vertex], list(accumulated), bone_positions)
                if spatial is not None:
                    destination = spatial
                else:
                    destination = max(accumulated, key=lambda name: (accumulated[name], name))
            else:
                pool = [
                    name
                    for name in (valid_bones if valid_bones is not None else (bone_positions or {}))
                    if name != ROOT_BONE
                ]
                spatial = _nearest_named(points[vertex], pool, bone_positions)
                if spatial is not None:
                    destination = spatial
                elif PELVIS_BONE in pool or valid_bones is None or PELVIS_BONE in (valid_bones or set()):
                    destination = PELVIS_BONE
                else:
                    raise AssembleError(
                        f"S3: vertex {vertex} is weighted only to {ROOT_BONE} and has no non-root bone to inherit it"
                    )
            if destination == ROOT_BONE:
                raise AssembleError(f"S3: refusing to leave vertex {vertex} on root {ROOT_BONE}")
            accumulated[destination] = accumulated.get(destination, 0.0) + root_weight
        rows.append(accumulated)
        width = max(width, len(accumulated), values.shape[1])
    used: list[str] = []
    for name in names:
        if name == ROOT_BONE:
            continue
        if name not in used:
            used.append(name)
    for row in rows:
        for name in row:
            if name not in used:
                used.append(name)
    if not used:
        used = [PELVIS_BONE]
    index_of = {name: index for index, name in enumerate(used)}
    out_ids = np.zeros((len(rows), width), dtype=np.int64)
    out_w = np.zeros((len(rows), width), dtype=np.float64)
    for vertex, row in enumerate(rows):
        ordered = sorted(row.items(), key=lambda item: (-item[1], item[0]))
        for slot, (name, weight) in enumerate(ordered):
            out_ids[vertex, slot] = index_of[name]
            out_w[vertex, slot] = weight
    return out_ids, out_w, used


def is_extra_finger_bone(name: str) -> bool:
    """True for Finger4 / Finger02..Finger42-style extras, false for legal phalanges.

    Legal Nuian/Elf/Hariharan female fingers are Finger0, Finger01, Finger1,
    Finger11, Finger12, Finger2, Finger21, Finger22, Finger3, Finger31, Finger32
    (either side). ``Finger01`` is legal. ``Finger02`` (leading zero, not the
    thumb) and ``Finger4`` / ``Finger41`` / ``Finger42`` are extras.
    """
    match = _FINGER_TOKEN.search(name)
    if match is None:
        return False
    digits = match.group(1)
    number = int(digits)
    if len(digits) >= 2 and digits.startswith("0") and number != 1:
        return True
    return number not in _LEGAL_FINGER_NUMBERS


def explicit_12_destination(name: str) -> str | None:
    """Documented AAClassic-only bone to 1.2 ancestor, or None (Rules S10, R5)."""
    for pattern, destination in _EXPLICIT_12:
        if pattern.fullmatch(name):
            return destination
    return None


def nearest_ancestor(name: str, parents: Mapping[str, str | None], target_names: set[str]) -> str:
    """Walk parents to the nearest target bone that is not ``Bip01`` (Rule S10)."""
    current = parents.get(name)
    seen: set[str] = set()
    while current is not None and current not in seen:
        seen.add(current)
        if current in target_names and current != ROOT_BONE:
            return current
        current = parents.get(current)
    if PELVIS_BONE in target_names:
        return PELVIS_BONE
    raise AssembleError(f"S10: bone {name!r} has no non-root ancestor on the target skeleton")


def _finger_destination(
    name: str,
    parents: Mapping[str, str | None],
    target_names: set[str],
) -> str:
    """Nearest existing parent finger or hand, else the nearest non-root ancestor."""
    current = parents.get(name)
    seen: set[str] = set()
    fallback: str | None = None
    while current is not None and current not in seen:
        seen.add(current)
        if current in target_names and current != ROOT_BONE:
            if fallback is None:
                fallback = current
            if "Finger" in current or "Hand" in current:
                return current
        current = parents.get(current)
    if fallback is not None:
        return fallback
    side = "L" if " L " in name else "R" if " R " in name else None
    if side is not None:
        hand = f"Bip01 {side} Hand"
        if hand in target_names:
            return hand
    return nearest_ancestor(name, parents, target_names)


def build_client_bone_remap(
    bone_names: Sequence[str],
    *,
    target_client: str,
    variant: str,
    target_bone_names: Sequence[str],
    parents: Mapping[str, str | None],
) -> dict[str, str]:
    """Map donor bone names onto the target skeleton (Rules S1, S8, S10, R5).

    On ``target_client == "1.2"``, ``bone_cover_fl_*`` -> ``Bip01 L Thigh``,
    ``ropeTail01_01`` -> ``Bip01 Pelvis``, ``ropeAccArm01_*`` -> ``Bip01 L UpperArm``.
    Other unknown bones use the nearest non-root ancestor. On ``aaclassic`` those
    three patterns are left alone when the bone exists on the target skeleton.

    For ``nu_f`` / ``el_f`` / ``ha_f``, extra finger bones that are absent from
    the target collapse onto the nearest parent finger or hand. Legal finger
    bones that exist on the target are not rewritten.
    """
    if target_client not in ("1.2", "aaclassic"):
        raise AssembleError(f"target_client must be '1.2' or 'aaclassic', got {target_client!r}")
    target = set(target_bone_names)
    if ROOT_BONE not in target:
        raise AssembleError("S1: target skeleton is missing root bone Bip01")
    limited_fingers = variant in LIMITED_FINGER_VARIANTS
    mapping: dict[str, str] = {}
    for name in bone_names:
        if target_client == "1.2" and name not in target:
            explicit = explicit_12_destination(name)
            if explicit is not None:
                if explicit not in target:
                    raise AssembleError(
                        f"S10: remap destination {explicit!r} for {name!r} is not in the 1.2 skeleton"
                    )
                mapping[name] = explicit
                continue
        if name in target:
            # Present on this skeleton: keep it. That includes the three AAClassic
            # patterns when target_client is aaclassic, and legal finger bones.
            continue
        if limited_fingers and is_extra_finger_bone(name):
            destination = _finger_destination(name, parents, target)
        else:
            destination = nearest_ancestor(name, parents, target)
        if destination == ROOT_BONE or destination not in target:
            raise AssembleError(f"S10: bone {name!r} cannot be placed on the target skeleton (got {destination!r})")
        if destination != name:
            mapping[name] = destination
    return mapping


def apply_bone_remap(
    weight_bones: np.ndarray,
    bone_names: Sequence[str],
    mapping: Mapping[str, str],
) -> tuple[np.ndarray, list[str]]:
    """Rewrite influence indices through ``mapping`` (source name -> target name)."""
    destinations = [mapping.get(name, name) for name in bone_names]
    unique: list[str] = []
    index_of: dict[str, int] = {}
    for name in destinations:
        if name not in index_of:
            index_of[name] = len(unique)
            unique.append(name)
    table = np.array([index_of[name] for name in destinations], dtype=np.int64)
    ids = np.asarray(weight_bones, dtype=np.int64)
    if ids.size and (ids.min() < 0 or ids.max() >= len(bone_names)):
        raise AssembleError("weight index is outside bone_names during remap")
    if ids.size == 0:
        return ids.reshape(ids.shape), unique
    return table[ids], unique


def normalize_influences(
    weight_bones: np.ndarray,
    weights: np.ndarray,
    *,
    min_weight: float = MIN_WEIGHT,
    max_influences: int = MAX_INFLUENCES,
) -> tuple[np.ndarray, np.ndarray]:
    """Drop weights below ``min_weight``, keep the top 4, renormalise to 1 (Rules S4, S5, S6).

    Duplicate bone ids on one vertex are summed first. A vertex left with no
    weight raises :class:`UnweightedVertexError`. Zero-weight slots are bone 0
    with weight 0. Returned weights sum to 1 on every vertex.
    """
    ids = np.array(weight_bones, dtype=np.int64, copy=False)
    values = np.array(weights, dtype=np.float64, copy=True)
    if ids.shape != values.shape or ids.ndim != 2:
        raise AssembleError(f"influences must have shape (V, K), got ids {ids.shape} weights {values.shape}")
    if max_influences < 1:
        raise AssembleError("max_influences must be >= 1")
    values[values < min_weight] = 0.0
    vertex_count = int(values.shape[0])
    out_ids = np.zeros((vertex_count, max_influences), dtype=np.int64)
    out_w = np.zeros((vertex_count, max_influences), dtype=np.float64)
    unweighted: list[int] = []
    for vertex in range(vertex_count):
        accumulated: dict[int, float] = {}
        for slot in range(values.shape[1]):
            weight = float(values[vertex, slot])
            if weight <= 0.0:
                continue
            bone = int(ids[vertex, slot])
            accumulated[bone] = accumulated.get(bone, 0.0) + weight
        if not accumulated:
            unweighted.append(vertex)
            continue
        ranked = sorted(accumulated.items(), key=lambda item: (-item[1], item[0]))[:max_influences]
        total = float(sum(weight for _, weight in ranked))
        if total <= 0.0:
            unweighted.append(vertex)
            continue
        for slot, (bone, weight) in enumerate(ranked):
            out_ids[vertex, slot] = bone
            out_w[vertex, slot] = weight / total
    if unweighted:
        raise UnweightedVertexError(unweighted)
    return out_ids, out_w


def quantize_influence_weights(weights: np.ndarray) -> np.ndarray:
    """Bytes summing to 255 via :func:`aacm.skeleton.quantize_weights` (Rules S4, S6)."""
    values = np.asarray(weights, dtype=np.float64)
    if values.ndim != 2 or values.shape[1] != MAX_INFLUENCES:
        raise AssembleError(f"quantize_weights expects shape (V, 4), got {values.shape}")
    if len(values) == 0:
        return np.zeros((0, MAX_INFLUENCES), dtype=np.uint8)
    if not np.allclose(values.sum(axis=1), 1.0, atol=1e-5):
        raise AssembleError("S5: refusing to quantize weights that do not sum to 1")
    return np.asarray(quantize_weights(values), dtype=np.uint8)


def _compact_used_bones(
    weight_bones: np.ndarray,
    weights: np.ndarray,
    bone_names: Sequence[str],
) -> tuple[np.ndarray, np.ndarray, list[str]]:
    ids = np.array(weight_bones, dtype=np.int64, copy=True)
    values = np.array(weights, dtype=np.float64, copy=True)
    if len(values) == 0:
        empty_ids = np.zeros((0, MAX_INFLUENCES), dtype=np.int64)
        empty_w = np.zeros((0, MAX_INFLUENCES), dtype=np.float64)
        return empty_ids, empty_w, []
    used = np.zeros(len(bone_names), dtype=bool)
    positive = values > 0.0
    if positive.any():
        used[ids[positive]] = True
    if not used.any():
        raise UnweightedVertexError(list(range(len(values))))
    new_names = [name for name, keep in zip(bone_names, used) if keep]
    remap = np.full(len(bone_names), -1, dtype=np.int64)
    remap[np.flatnonzero(used)] = np.arange(int(used.sum()), dtype=np.int64)
    new_ids = np.where(positive, remap[ids], 0)
    return new_ids, values, new_names


def apply_skinning_hygiene(
    vertex_positions: np.ndarray,
    weight_bones: np.ndarray,
    weights: np.ndarray,
    bone_names: Sequence[str],
    *,
    target_client: str,
    variant: str,
    target_bone_names: Sequence[str],
    target_bone_parents: Mapping[str, str | None],
    bone_positions: Mapping[str, np.ndarray] | None = None,
) -> tuple[np.ndarray, np.ndarray, list[str], np.ndarray, dict[str, str]]:
    """Run Rules S1–S6 and S8/S10 on one influence table.

    Order: restore spaces, purge ``Bip01``, remap 1.2 / finger extras, assert
    every weighted name is on the target skeleton, prune, cap at 4, renormalise,
    quantize. Returns ``(ids, weights, names, weight_bytes, remap)``.
    """
    target = set(target_bone_names)
    restored = [restore_bone_name(name, target) for name in bone_names]
    renamed = {old: new for old, new in zip(bone_names, restored) if old != new}
    purged_ids, purged_w, purged_names = purge_root_weights(
        weight_bones,
        weights,
        restored,
        vertex_positions,
        bone_positions,
        valid_bones=target,
    )
    mapping = build_client_bone_remap(
        purged_names,
        target_client=target_client,
        variant=variant,
        target_bone_names=target_bone_names,
        parents=target_bone_parents,
    )
    remapped_ids, remapped_names = apply_bone_remap(purged_ids, purged_names, mapping)
    ids, values = normalize_influences(remapped_ids, purged_w)
    ids, values, names = _compact_used_bones(ids, values, remapped_names)
    unknown = [name for name in names if name not in target]
    if unknown:
        raise AssembleError(f"S1/S8: weighted bones are not in the target skeleton: {unknown}")
    if ROOT_BONE in names:
        raise AssembleError("S3: Bip01 root still has weight after the hygiene pass")
    report = dict(renamed)
    report.update(mapping)
    return ids, values, names, quantize_influence_weights(values), report


def rope_chain_of(bone_name: str) -> str | None:
    """Family name for an active cloth chain, or None (Rule S9)."""
    for prefix in _ROPE_PREFIXES_BY_LENGTH:
        if bone_name.startswith(prefix):
            return prefix
    return None


def _weighted_points(
    mesh: _Mesh,
    chain: str,
) -> np.ndarray:
    chosen: list[np.ndarray] = []
    for vertex in range(len(mesh.positions)):
        for slot in range(mesh.weights.shape[1]):
            if float(mesh.weights[vertex, slot]) <= 0.0:
                continue
            name = mesh.bone_names[int(mesh.weight_bones[vertex, slot])]
            if rope_chain_of(name) == chain:
                chosen.append(mesh.positions[vertex])
                break
    if not chosen:
        return np.zeros((0, 3), dtype=np.float64)
    return np.stack(chosen, axis=0)


def _boxes_overlap(a: np.ndarray, b: np.ndarray, pad: float = 0.001) -> bool:
    if len(a) == 0 or len(b) == 0:
        return False
    a_min = a.min(axis=0) - pad
    a_max = a.max(axis=0) + pad
    b_min = b.min(axis=0) - pad
    b_max = b.max(axis=0) + pad
    return bool(np.all(a_min <= b_max) and np.all(b_min <= a_max))


def audit_rope_chains(parts: Sequence[_Mesh]) -> tuple[RopeCollision, ...]:
    """Flag donors that weight overlapping panels to the same rope* chain (Rule S9).

    Chains scanned: ropeSkirt, ropeRobe, ropeCloak, ropeBreast, ropeArm, ropeCalf.
    Overlap is an AABB test of the vertices that carry that chain (1 mm pad).
    The caller raises :class:`RopeChainCollisionError` unless it asked to keep
    the report only.
    """
    membership: dict[str, list[tuple[str, np.ndarray]]] = {}
    for part in parts:
        seen: set[str] = set()
        for name in part.bone_names:
            chain = rope_chain_of(name)
            if chain is not None:
                seen.add(chain)
        for chain in seen:
            points = _weighted_points(part, chain)
            if len(points) == 0:
                continue
            membership.setdefault(chain, []).append((part.part_id, points))
    collisions: list[RopeCollision] = []
    for chain, users in membership.items():
        for index, (part_a, points_a) in enumerate(users):
            for part_b, points_b in users[index + 1 :]:
                if part_a == part_b:
                    continue
                if _boxes_overlap(points_a, points_b):
                    message = (
                        f"{part_a} and {part_b} both weight overlapping cloth to {chain}* "
                        "(remap one flap onto an unused chain or onto pelvis/thigh)"
                    )
                    collisions.append(RopeCollision(chain, part_a, part_b, message))
    return tuple(collisions)


def _hygiene_mesh(
    mesh: _Mesh,
    *,
    target_client: str,
    variant: str,
    target_bone_names: Sequence[str],
    target_bone_parents: Mapping[str, str | None],
    bone_positions: Mapping[str, np.ndarray] | None,
) -> tuple[_Mesh, dict[str, str]]:
    ids, values, names, _bytes, report = apply_skinning_hygiene(
        mesh.positions,
        mesh.weight_bones,
        mesh.weights,
        mesh.bone_names,
        target_client=target_client,
        variant=variant,
        target_bone_names=target_bone_names,
        target_bone_parents=target_bone_parents,
        bone_positions=bone_positions,
    )
    updated = mesh.copy()
    updated.weight_bones = ids
    updated.weights = values
    updated.bone_names = names
    return updated, report


def _reindex_weights(
    weight_bones: np.ndarray,
    bone_names: Sequence[str],
    global_names: list[str],
    index_of: dict[str, int],
) -> np.ndarray:
    table = np.empty(len(bone_names), dtype=np.int64)
    for local, name in enumerate(bone_names):
        if name not in index_of:
            index_of[name] = len(global_names)
            global_names.append(name)
        table[local] = index_of[name]
    ids = np.asarray(weight_bones, dtype=np.int64)
    if ids.size == 0:
        return ids.copy()
    return table[ids]


def _corner_tangents(positions: np.ndarray, faces: np.ndarray, loop_uv: np.ndarray) -> np.ndarray:
    """Per-corner tangent xyz plus bitangent sign. Length ``(F, 3, 4)``."""
    face_count = int(len(faces))
    if face_count == 0:
        return np.zeros((0, 3, 4), dtype=np.float64)
    tri = positions[faces]
    dp1 = tri[:, 1] - tri[:, 0]
    dp2 = tri[:, 2] - tri[:, 0]
    duv1 = loop_uv[:, 1] - loop_uv[:, 0]
    duv2 = loop_uv[:, 2] - loop_uv[:, 0]
    det = duv1[:, 0] * duv2[:, 1] - duv1[:, 1] * duv2[:, 0]
    safe = np.where(np.abs(det) < 1e-12, 1.0, det)
    tangent = (dp1 * duv2[:, 1:2] - dp2 * duv1[:, 1:2]) / safe[:, None]
    normal = _unit_rows(np.cross(dp1, dp2))
    tangent = tangent - normal * np.sum(tangent * normal, axis=1, keepdims=True)
    length = np.linalg.norm(tangent, axis=1, keepdims=True)
    tangent = tangent / np.maximum(length, 1e-12)
    sign = np.sign(det)
    sign = np.where(sign == 0.0, 1.0, sign)
    packed = np.concatenate([tangent, sign[:, None]], axis=1)
    return np.repeat(packed[:, None, :], 3, axis=1)


@dataclass
class AssembledMesh:
    """Welded skin-frame mesh Wave 3 passes to ``aacm.build.build_chr``.

    ``positions``, ``weight_bones``, ``weights``, and ``bone_names`` are the
    welded vertex stream (skin frame, weights sum to 1, at most 4 influences).
    ``weight_bytes`` is ``quantize_weights`` of those weights (each row sums to
    255). ``loop_uv`` still holds the exact nude UVs on nude faces.

    :meth:`to_export_mesh` builds the render-vertex ``ExportMesh`` ``build_chr``
    consumes (material-grouped corners, Mikk-style tangents from the current
    UVs). Pass that object as ``mesh``. Pass the target ``<r>_<g>_base.chr``
    bone list as ``base`` when the donor costume is missing a remapped bone.
    ``material_names[face_material]`` is the slot order materials.py will bind.
    """

    positions: np.ndarray
    faces: np.ndarray
    face_material: np.ndarray
    loop_uv: np.ndarray
    loop_normal: np.ndarray
    vertex_normals: np.ndarray
    bone_names: list[str]
    weight_bones: np.ndarray
    weights: np.ndarray
    weight_bytes: np.ndarray
    material_names: list[str]
    neck_ring: np.ndarray
    face_source: np.ndarray
    source_names: tuple[str, ...]
    omitted_proxies: tuple[str, ...]
    bone_remap: dict[str, str]
    rope_collisions: tuple[RopeCollision, ...]
    variant: str
    target_client: str

    def to_export_mesh(self):
        """``aacm.exportdata.ExportMesh`` for ``aacm.build.build_chr(mesh, donor, base=...)``."""
        from aacm.exportdata import ExportMesh

        face_count = int(len(self.faces))
        if face_count:
            order = np.argsort(self.face_material, kind="stable")
            faces = self.faces[order]
            face_material = self.face_material[order]
            loop_uv = self.loop_uv[order]
            loop_normal = self.loop_normal[order]
        else:
            faces = np.zeros((0, 3), dtype=np.int64)
            face_material = np.zeros(0, dtype=np.int64)
            loop_uv = np.zeros((0, 3, 2), dtype=np.float64)
            loop_normal = np.zeros((0, 3, 3), dtype=np.float64)
        if face_count and int(face_material.max()) >= len(self.material_names):
            raise AssembleError("face_material indexes a missing material name")
        render = int(face_count * 3)
        rv_vertex = faces.reshape(-1).astype(np.int64, copy=False)
        rv_uv = loop_uv.reshape(-1, 2)
        rv_normal = _unit_rows(loop_normal.reshape(-1, 3)) if render else np.zeros((0, 3), dtype=np.float64)
        rv_tangent = _corner_tangents(self.positions, faces, loop_uv).reshape(-1, 4)
        rv_material = np.repeat(face_material, 3) if render else np.zeros(0, dtype=np.int64)
        triangles = np.arange(render, dtype=np.int64).reshape(-1, 3) if render else np.zeros((0, 3), dtype=np.int64)
        mesh = ExportMesh(
            positions=np.array(self.positions, dtype=np.float64, copy=True),
            weight_bones=np.array(self.weight_bones, dtype=np.int64, copy=True),
            weights=np.array(self.weights, dtype=np.float64, copy=True),
            bone_names=list(self.bone_names),
            rv_vertex=rv_vertex,
            rv_uv=np.array(rv_uv, dtype=np.float64, copy=True),
            rv_normal=np.array(rv_normal, dtype=np.float64, copy=True),
            rv_tangent=np.array(rv_tangent, dtype=np.float64, copy=True),
            rv_material=np.array(rv_material, dtype=np.int64, copy=True),
            triangles=triangles,
            tri_material=np.array(face_material, dtype=np.int64, copy=True),
            material_names=list(self.material_names),
        )
        problems = mesh.check()
        if problems:
            raise AssembleError("assembled mesh is not a valid ExportMesh: " + "; ".join(problems))
        return mesh


def _concat_meshes(
    pieces: Sequence[tuple[str, _Mesh]],
    *,
    omitted_proxies: tuple[str, ...],
    bone_remap: dict[str, str],
    rope_collisions: tuple[RopeCollision, ...],
    variant: str,
    target_client: str,
) -> AssembledMesh:
    global_names: list[str] = []
    index_of: dict[str, int] = {}
    positions: list[np.ndarray] = []
    normals: list[np.ndarray] = []
    weights: list[np.ndarray] = []
    weight_bones: list[np.ndarray] = []
    neck: list[np.ndarray] = []
    faces: list[np.ndarray] = []
    face_material: list[np.ndarray] = []
    loop_uv: list[np.ndarray] = []
    loop_normal: list[np.ndarray] = []
    face_source: list[np.ndarray] = []
    material_names: list[str] = []
    source_names: list[str] = []
    vertex_base = 0
    for source_index, (source_name, mesh) in enumerate(pieces):
        source_names.append(source_name)
        names = list(mesh.material_names or [])
        slot_base = len(material_names)
        material_names.extend(names)
        positions.append(mesh.positions)
        normals.append(mesh.vertex_normals)
        neck.append(mesh.neck_ring)
        local_ids = _reindex_weights(mesh.weight_bones, mesh.bone_names, global_names, index_of)
        weight_bones.append(local_ids)
        weights.append(mesh.weights)
        if len(mesh.faces):
            faces.append(mesh.faces + vertex_base)
            face_material.append(mesh.face_material + slot_base)
            loop_uv.append(mesh.loop_uv)
            loop_normal.append(mesh.loop_normal)
            face_source.append(np.full(len(mesh.faces), source_index, dtype=np.int64))
        vertex_base += len(mesh.positions)
    def _stack(rows: list[np.ndarray], shape_tail: tuple[int, ...], dtype: np.dtype) -> np.ndarray:
        if not rows:
            return np.zeros((0, *shape_tail), dtype=dtype)
        return np.concatenate(rows, axis=0)

    pos = _stack(positions, (3,), np.float64)
    face_arr = _stack(faces, (3,), np.int64)
    uv = _stack(loop_uv, (3, 2), np.float64)
    loop_n = _stack(loop_normal, (3, 3), np.float64)
    face_mat = _stack(face_material, (), np.int64)
    w_bones = _stack(weight_bones, (MAX_INFLUENCES,), np.int64)
    w_values = _stack(weights, (MAX_INFLUENCES,), np.float64)
    if w_values.size and not np.allclose(w_values.sum(axis=1), 1.0, atol=1e-5):
        raise AssembleError("S5: merged weights do not sum to 1")
    return AssembledMesh(
        positions=pos,
        faces=face_arr,
        face_material=face_mat,
        loop_uv=uv,
        loop_normal=loop_n,
        vertex_normals=_stack(normals, (3,), np.float64),
        bone_names=global_names,
        weight_bones=w_bones,
        weights=w_values,
        weight_bytes=quantize_influence_weights(w_values),
        material_names=material_names,
        neck_ring=_stack(neck, (), np.bool_),
        face_source=_stack(face_source, (), np.int64),
        source_names=tuple(source_names),
        omitted_proxies=omitted_proxies,
        bone_remap=dict(bone_remap),
        rope_collisions=tuple(rope_collisions),
        variant=variant,
        target_client=target_client,
    )


def assemble(
    nude: NudeBaseMesh,
    parts: Sequence[PartMesh],
    *,
    target_client: str,
    variant: str,
    target_bone_names: Sequence[str],
    target_bone_parents: Mapping[str, str | None],
    target_bone_positions: Mapping[str, np.ndarray] | None = None,
    culling: SkinCullingConfig | None = None,
    layer_inset_mm: float = 3.0,
    proximity_m: float = 0.005,
    raise_on_rope_collision: bool = True,
) -> AssembledMesh:
    """Cull, merge, and sanitise one race/gender kitbash.

    ``nude`` is :func:`nude_base_from_arrays` or :func:`load_nude_base`.
    ``parts`` are clothing :class:`PartMesh` buffers (ingest is not imported).
    ``target_bone_names`` / ``target_bone_parents`` are the destination
    ``<r>_<g>_base.chr`` skeleton (``CompiledBones.names`` and parent names).
    ``target_bone_positions`` are optional bind-pose world positions keyed by
    bone name, used when a vertex's only weight is ``Bip01``.

    Fails on a blocked 1.2 Dwarf/Warborn variant (Rule R2), an unlocked neck
    (M8), an unnormalized part (S7), a rope-chain collision (S9, unless
    ``raise_on_rope_collision`` is false), or an unweighted vertex (S5).
    """
    if target_client not in ("1.2", "aaclassic"):
        raise AssembleError(f"target_client must be '1.2' or 'aaclassic', got {target_client!r}")
    if target_client == "1.2" and variant in VARIANTS_BLOCKED_ON_12:
        raise AssembleError(
            f"R2: variant {variant} is blocked on target_client 1.2; Dwarf and Warborn bases are AAClassic-only"
        )
    allowed = variants_for(target_client)
    if variant not in allowed:
        raise AssembleError(f"variant {variant!r} is not valid for target_client {target_client!r}; allowed: {list(allowed)}")
    if not np.asarray(nude.neck_ring).any():
        raise AssembleError("M8: nude base has no locked neck-ring vertices")
    for part in parts:
        if part.source is not None and not part.source.bind_normalized:
            raise AssembleError(
                f"S7: part {part.part_id!r} is not bind-pose normalized; refusing to assemble it"
            )
    settings = culling or SkinCullingConfig()
    kept, omitted = omit_physical_proxy_parts(parts)
    target_set = set(target_bone_names)
    restored_nude, nude_renames = restore_mesh_bone_names(nude, target_set)
    restored_parts: list[PartMesh] = []
    bone_remap: dict[str, str] = dict(nude_renames)
    for part in kept:
        restored, renames = restore_mesh_bone_names(part, target_set)
        if not isinstance(restored, PartMesh):
            restored = PartMesh(**{item.name: getattr(restored, item.name) for item in fields(restored)})
        restored_parts.append(restored)
        bone_remap.update(renames)
    collisions = audit_rope_chains(restored_parts)
    if collisions and raise_on_rope_collision:
        raise RopeChainCollisionError(collisions)
    layered = cull_layered_clothing(
        restored_parts,
        settings,
        layer_inset_mm=layer_inset_mm,
        proximity_m=proximity_m,
    )
    occluder = build_opaque_occluder(layered, exclude_alpha_test=settings.exclude_alpha_test)
    skin = cull_skin(restored_nude if isinstance(restored_nude, NudeBaseMesh) else nude, occluder, settings, proximity_m=proximity_m)
    # restore_mesh_bone_names returns _Mesh.copy() which keeps the subclass.
    skin_h, skin_map = _hygiene_mesh(
        skin,
        target_client=target_client,
        variant=variant,
        target_bone_names=target_bone_names,
        target_bone_parents=target_bone_parents,
        bone_positions=target_bone_positions,
    )
    bone_remap.update(skin_map)
    hygienic_parts: list[PartMesh] = []
    for part in layered:
        cleaned, report = _hygiene_mesh(
            part,
            target_client=target_client,
            variant=variant,
            target_bone_names=target_bone_names,
            target_bone_parents=target_bone_parents,
            bone_positions=target_bone_positions,
        )
        if not isinstance(cleaned, PartMesh):
            cleaned = PartMesh(**{item.name: getattr(cleaned, item.name) for item in fields(cleaned)})
        hygienic_parts.append(cleaned)
        bone_remap.update(report)
    pieces: list[tuple[str, _Mesh]] = [(skin_h.part_id, skin_h)]
    pieces.extend((part.part_id, part) for part in hygienic_parts)
    return _concat_meshes(
        pieces,
        omitted_proxies=omitted,
        bone_remap=bone_remap,
        rope_collisions=collisions,
        variant=variant,
        target_client=target_client,
    )


__all__ = [
    "MAX_INFLUENCES",
    "MIN_WEIGHT",
    "AssembledMesh",
    "AssembleError",
    "NudeBaseMesh",
    "PartMesh",
    "RopeChainCollisionError",
    "RopeCollision",
    "UnweightedVertexError",
    "apply_bone_remap",
    "apply_skinning_hygiene",
    "assemble",
    "audit_rope_chains",
    "boundary_loops",
    "build_client_bone_remap",
    "build_opaque_occluder",
    "classify_occlusion",
    "contract_deletion_mask",
    "cull_layered_clothing",
    "cull_skin",
    "detect_neck_ring",
    "explicit_12_destination",
    "face_adjacency",
    "hemisphere_occlusion",
    "hemisphere_occlusion_bvh",
    "is_extra_finger_bone",
    "load_nude_base",
    "nearest_points",
    "normalize_influences",
    "nude_base_from_arrays",
    "omit_physical_proxy_parts",
    "purge_root_weights",
    "quantize_influence_weights",
    "ray_triangle_hits",
    "restore_bone_name",
    "rope_chain_of",
]
