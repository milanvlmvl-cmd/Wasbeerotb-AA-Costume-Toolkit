"""Multi-race propagation, LOD decimation, and database handoff.

Strategy 1 replays :class:`~kitbash.ir.AtlasTransformManifest` affines onto each
race's own donor UVs. Strategy 2 copies the master Nuian part, rebinds weights
by exact bone name, and flags the variant for visual inspection when that race
has no donor or its source UVs diverge.

LOD collapse is pure NumPy/Python. It does not import ``bpy``. Heel height is
stored as the positive footwear value the 1.2 ``item_assets`` column expects,
and the mesh translation that accompanies it is ``z = -heel_offset_height``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Sequence

import numpy as np

from aacm.dds import write_icon
from aacm.db12 import apply_sqlite, build_rows, export_neutral, to_sql
from aacm.project import CostumeProject, IdsConfig, VariantConfig

from kitbash.atlas_bake import apply_island_uv
from kitbash.ingest import IngestedPart, IngestMesh
from kitbash.ir import (
    VARIANTS_BLOCKED_ON_12,
    AtlasTransformManifest,
    IslandTransform,
    VariantBuildResult,
    variants_for,
)
from kitbash.recipe import KitbashSpec

LOD1_RATIO = 0.60
LOD2_RATIO = 0.30
DEFAULT_UV_TOLERANCE = 1e-4
DEFAULT_DETAIL_MASK = 0xE000
_SEAM_UV = 1e-5


class PropagateError(RuntimeError):
    """A Must-rule failure while propagating a kitbash. Never a silent skip."""


@dataclass(frozen=True)
class VariantPlan:
    """Which strategy one race/gender prefix will use, and why."""

    variant: str
    strategy: str
    reason: str
    visual_inspection: bool
    uv_delta: float | None = None


@dataclass
class LodLevel:
    """One decimated mesh. Bone names are a subset of LOD0."""

    level: int
    ratio: float
    positions: np.ndarray
    faces: np.ndarray
    loop_uv: np.ndarray
    face_material: np.ndarray
    neck_ring: np.ndarray
    weight_bones: np.ndarray
    weights: np.ndarray
    bone_names: list[str]
    triangle_count: int
    mtl_name: str


@dataclass
class PropagationResult:
    """Per-variant plans plus the metadata bundle both clients consume."""

    plans: tuple[VariantPlan, ...]
    results: tuple[VariantBuildResult, ...]
    heel_offset_height: float
    mesh_offset_z: float
    detail_mask: int
    sql: str
    rows: dict
    neutral_paths: tuple[Path, ...] = ()
    sqlite_backup: Path | None = None
    lods: dict[str, tuple[LodLevel, LodLevel]] = field(default_factory=dict)


def mtl_name_for(variant: str, costume_code: str, level: int = 0) -> str:
    """F5: LOD0/1/2 share one MtlName. ``level`` is accepted so callers cannot drift."""

    if level not in (0, 1, 2):
        raise PropagateError(f"LOD level must be 0, 1, or 2, got {level}")
    if not variant or not costume_code:
        raise PropagateError("variant and costume_code are required to patch MtlName")
    # CryEngine appends ".mtl" itself. set_mtl_name stores this string verbatim.
    return f"{variant}_{costume_code}"


def patch_lod_mtl_names(chr_by_level: Mapping[int, object], mtl_name: str) -> dict[int, str]:
    """Write the same MtlName onto LOD0/1/2 via ``aacm.build.set_mtl_name``."""

    from aacm.build import set_mtl_name

    if set(chr_by_level) != {0, 1, 2}:
        raise PropagateError(f"F5: expected chr objects for LOD 0, 1, and 2, got {sorted(chr_by_level)}")
    written: dict[int, str] = {}
    for level in (0, 1, 2):
        set_mtl_name(chr_by_level[level], mtl_name)
        written[level] = mtl_name
    if len(set(written.values())) != 1:
        raise PropagateError("F5: LOD MtlName values diverged")
    return written


def uv_bounds(loop_uv: np.ndarray) -> tuple[float, float, float, float]:
    """Axis-aligned source UV bounds of a ``(F, 3, 2)`` loop array."""

    if loop_uv.size == 0:
        raise PropagateError("cannot measure UV parity of an empty mesh")
    return (
        float(loop_uv[..., 0].min()),
        float(loop_uv[..., 1].min()),
        float(loop_uv[..., 0].max()),
        float(loop_uv[..., 1].max()),
    )


def uv_parity_delta(
    loop_uv: np.ndarray,
    manifest: AtlasTransformManifest,
    donor_part_id: str,
) -> float:
    """Max absolute corner error between this race's UV bounds and the manifest island.

    A part with no recorded island cannot be replayed and is treated as divergent
    (infinite delta) so the caller falls back instead of inventing a transform.
    """

    islands = [island for island in manifest.islands if island.donor_part_id == donor_part_id]
    if not islands:
        return float("inf")
    bounds = uv_bounds(loop_uv)
    best = min(_bounds_delta(bounds, island.src_bounds) for island in islands)
    return best


def replay_loop_uv(
    loop_uv: np.ndarray,
    donor_part_id: str,
    manifest: AtlasTransformManifest,
) -> np.ndarray:
    """Apply the manifest affine to every corner that sits in a source island."""

    islands = [island for island in manifest.islands if island.donor_part_id == donor_part_id]
    if not islands:
        raise PropagateError(
            f"no atlas island for part {donor_part_id!r}; refusing to leave UVs unreplayed"
        )
    out = np.array(loop_uv, dtype=np.float64, copy=True)
    flat = out.reshape(-1, 2)
    for index, (u, v) in enumerate(flat):
        island = _island_containing(float(u), float(v), islands)
        if island is None:
            raise PropagateError(
                f"UV ({u}, {v}) on part {donor_part_id!r} is outside every source island"
            )
        flat[index, 0], flat[index, 1] = apply_island_uv(float(u), float(v), island)
    return out


def plan_variant(
    variant: str,
    *,
    target_client: str,
    parts: Sequence[IngestedPart] | None,
    manifest: AtlasTransformManifest,
    tolerance: float = DEFAULT_UV_TOLERANCE,
) -> VariantPlan:
    """Pick native UV replay or the master-Nuian refit."""

    if target_client == "1.2" and variant in VARIANTS_BLOCKED_ON_12:
        raise PropagateError(
            f"R2: {variant} is a 1.2 Dwarf/Warborn prototype and must not be propagated"
        )
    if variant not in variants_for(target_client):
        raise PropagateError(f"{variant} is not a {target_client} variant")
    if not parts:
        return VariantPlan(
            variant=variant,
            strategy="master_refit",
            reason="donor mesh missing on this race",
            visual_inspection=True,
            uv_delta=None,
        )
    deltas = [
        uv_parity_delta(part.mesh.loop_uv, manifest, part.ir.part_id)
        for part in parts
    ]
    worst = max(deltas) if deltas else float("inf")
    if not np.isfinite(worst) or worst > tolerance:
        return VariantPlan(
            variant=variant,
            strategy="master_refit",
            reason=f"source UV parity {worst} exceeds tolerance {tolerance}",
            visual_inspection=True,
            uv_delta=None if not np.isfinite(worst) else float(worst),
        )
    return VariantPlan(
        variant=variant,
        strategy="native_uv_replay",
        reason="donor present and source UVs match the atlas manifest",
        visual_inspection=False,
        uv_delta=float(worst),
    )


def refit_weights_by_bone_name(mesh: IngestMesh, target_bone_names: Sequence[str]) -> IngestMesh:
    """Rebind a master-Nuian mesh onto another race by exact bone name.

    The surface is the master surface. A missing weighted bone is an error, not
    a drop. The result is flagged by the caller for visual inspection.
    """

    target = list(target_bone_names)
    index = {name: i for i, name in enumerate(target)}
    if len(index) != len(target):
        raise PropagateError("target skeleton has duplicate bone names")
    remapped = np.zeros_like(mesh.weight_bones)
    for vertex in range(len(mesh.positions)):
        for slot in range(mesh.weight_bones.shape[1]):
            weight = float(mesh.weights[vertex, slot])
            if weight <= 0.0:
                remapped[vertex, slot] = 0
                continue
            source_index = int(mesh.weight_bones[vertex, slot])
            name = mesh.bone_names[source_index]
            if name not in index:
                raise PropagateError(
                    f"refit cannot place weight on {name!r}; that bone is absent from the target skeleton"
                )
            remapped[vertex, slot] = index[name]
    return IngestMesh(
        positions=mesh.positions,
        faces=mesh.faces,
        face_material=mesh.face_material,
        loop_uv=mesh.loop_uv,
        loop_normal=mesh.loop_normal,
        bone_names=target,
        weight_bones=remapped,
        weights=mesh.weights,
        material_names=list(mesh.material_names),
        material_shaders=list(mesh.material_shaders),
    )


def decimate_lod(
    positions: np.ndarray,
    faces: np.ndarray,
    loop_uv: np.ndarray,
    face_material: np.ndarray,
    neck_ring: np.ndarray,
    weight_bones: np.ndarray,
    weights: np.ndarray,
    bone_names: Sequence[str],
    *,
    ratio: float,
    level: int,
    mtl_name: str,
) -> LodLevel:
    """Edge-collapse toward ``ratio`` of the input triangle count.

    UV-seam edges, material-boundary edges, and neck-ring vertices stay.
    Remaining influences only name bones that LOD0 already used.
    """

    if ratio <= 0.0 or ratio > 1.0:
        raise PropagateError(f"LOD ratio must be in (0, 1], got {ratio}")
    pos = np.array(positions, dtype=np.float64, copy=True)
    face_list = np.array(faces, dtype=np.int64, copy=True).reshape(-1, 3).tolist()
    uv = np.array(loop_uv, dtype=np.float64, copy=True)
    mats = np.array(face_material, dtype=np.int64, copy=True).reshape(-1)
    neck = np.array(neck_ring, dtype=bool, copy=True).reshape(-1)
    bones = np.array(weight_bones, dtype=np.int64, copy=True)
    weight_values = np.array(weights, dtype=np.float64, copy=True)
    names = list(bone_names)
    if len(mats) != len(face_list) or uv.shape[:2] != (len(face_list), 3):
        raise PropagateError("LOD inputs must share one face count")
    if neck.shape != (len(pos),) or bones.shape[0] != len(pos):
        raise PropagateError("neck_ring and weights must have one row per vertex")
    alive = [True] * len(face_list)
    remaining = len(face_list)
    target = max(1, int(round(remaining * ratio))) if remaining else 0
    guard = remaining + 1
    while remaining > target and guard > 0:
        guard -= 1
        edge = _shortest_collapsible_edge(pos, face_list, uv, mats, neck, alive)
        if edge is None:
            break
        survivor, dead = edge
        _collapse(face_list, uv, alive, survivor, dead)
        remaining = sum(alive)
    kept = [index for index, flag in enumerate(alive) if flag]
    if not kept:
        raise PropagateError("LOD collapse removed every face")
    new_faces = np.array([face_list[index] for index in kept], dtype=np.int64)
    new_uv = uv[np.array(kept, dtype=np.int64)]
    new_mats = mats[np.array(kept, dtype=np.int64)]
    used = np.zeros(len(pos), dtype=bool)
    used[new_faces.reshape(-1)] = True
    if neck.any() and not used[neck].all():
        raise PropagateError("M8: LOD collapse dropped a neck-ring vertex")
    compact, new_faces = _compact(used, new_faces)
    lod_names, lod_bones, lod_weights = _subset_bones(bones[compact], weight_values[compact], names)
    original = set(names)
    if not set(lod_names).issubset(original):
        raise PropagateError("LOD introduced a bone that LOD0 did not use")
    return LodLevel(
        level=level,
        ratio=ratio,
        positions=pos[compact],
        faces=new_faces,
        loop_uv=new_uv,
        face_material=new_mats,
        neck_ring=neck[compact],
        weight_bones=lod_bones,
        weights=lod_weights,
        bone_names=lod_names,
        triangle_count=int(len(new_faces)),
        mtl_name=mtl_name,
    )


def build_lods(
    positions: np.ndarray,
    faces: np.ndarray,
    loop_uv: np.ndarray,
    face_material: np.ndarray,
    neck_ring: np.ndarray,
    weight_bones: np.ndarray,
    weights: np.ndarray,
    bone_names: Sequence[str],
    *,
    variant: str,
    costume_code: str,
) -> tuple[LodLevel, LodLevel]:
    """LOD1 at ~60% and LOD2 at ~30%, both patched to the LOD0 MtlName."""

    name = mtl_name_for(variant, costume_code, 0)
    shared = dict(
        positions=positions,
        faces=faces,
        loop_uv=loop_uv,
        face_material=face_material,
        neck_ring=neck_ring,
        weight_bones=weight_bones,
        weights=weights,
        bone_names=bone_names,
        mtl_name=name,
    )
    lod1 = decimate_lod(**shared, ratio=LOD1_RATIO, level=1)
    lod2 = decimate_lod(**shared, ratio=LOD2_RATIO, level=2)
    if lod1.mtl_name != lod2.mtl_name or lod1.mtl_name != name:
        raise PropagateError("F5: LOD MtlName drifted from LOD0")
    return lod1, lod2


def heel_and_detail(parts: Sequence[IngestedPart], spec: KitbashSpec) -> tuple[float, float, int]:
    """Footwear heel and headwear detail mask.

    Returns ``(heel_offset_height, mesh_z, detail_mask)`` with ``mesh_z`` equal
    to ``-heel_offset_height``. Detail falls back to ``0xE000`` when the
    headwear donor did not carry a mask.
    """

    heel = spec.metadata.heel_offset_height
    detail = spec.metadata.detail_fallback
    for part in parts:
        if spec.metadata.heel_source and part.ir.part_id == spec.metadata.heel_source:
            if part.ir.heel_offset_height is not None:
                heel = float(part.ir.heel_offset_height)
        if spec.metadata.detail_source and part.ir.part_id == spec.metadata.detail_source:
            if part.ir.detail_mask is not None:
                detail = int(part.ir.detail_mask)
    if heel is None:
        raise PropagateError(
            "D-rule: heel_offset_height is missing; set metadata.heel_offset_height "
            "or ingest the footwear donor named by heel_source"
        )
    if detail is None:
        detail = DEFAULT_DETAIL_MASK
    return float(heel), float(-heel), int(detail)


def database_handoff(
    spec: KitbashSpec,
    *,
    heel_offset_height: float,
    detail_mask: int,
    sqlite_path: str | Path | None = None,
    neutral_dir: str | Path | None = None,
) -> tuple[dict, str, tuple[Path, ...], Path | None]:
    """1.2 delete-before-insert rows, plus a neutral JSON/CSV bundle for AAClassic.

    ``item_cap_scale_forbids`` is included because kitbash costumes are
    non-temperable. SQLite is updated only when ``sqlite_path`` is passed and
    the file already exists; a missing database is an error, not a new empty file.
    """

    if spec.target_client == "1.2" and any(v in VARIANTS_BLOCKED_ON_12 for v in spec.variants):
        raise PropagateError("R2: refusing to write 1.2 rows for Dwarf or Warborn")
    project = CostumeProject(
        code=spec.costume_code,
        name=spec.name or spec.costume_code,
        description=spec.description,
        ids=IdsConfig(
            item_id=spec.metadata.item_id,
            armor_asset_id=spec.metadata.armor_asset_id,
            icon_id_f=spec.metadata.icon_id_f,
            icon_id_m=spec.metadata.icon_id_m,
            item_asset_id_start=spec.metadata.item_asset_id_start,
        ),
        targets=[spec.target_aacm],
        non_temperable=True,
        variants={
            prefix: VariantConfig(
                heel_offset_height=float(heel_offset_height),
                detail=int(detail_mask),
                enabled=True,
            )
            for prefix in spec.variants
        },
    )
    rows = build_rows(project, target=spec.target_aacm)
    if not rows.get("item_cap_scale_forbids"):
        raise PropagateError("D-rule: item_cap_scale_forbids was empty for a non-temperable costume")
    sql = to_sql(rows)
    if "DELETE FROM" not in sql or "INSERT INTO" not in sql:
        raise PropagateError("database handoff SQL is missing delete-before-insert")
    written: tuple[Path, ...] = ()
    if neutral_dir is not None:
        written = tuple(export_neutral(rows, neutral_dir))
    backup: Path | None = None
    if sqlite_path is not None:
        path = Path(sqlite_path)
        if not path.is_file():
            raise PropagateError(f"SQLite database does not exist: {path}")
        backup = apply_sqlite(path, rows, backup=True)
    return rows, sql, written, backup


def icon_rgba_from_diffuse(rgb: np.ndarray) -> np.ndarray:
    """Box-filter a diffuse bake down to the 48×48 icon the client expects.

    Production ``_df`` sheets are 2048×1024. Neither axis is a multiple of 48,
    so the windows are the integer bins of a linspace, not a fixed block size.
    """

    image = np.asarray(rgb)
    if image.ndim != 3 or image.shape[2] < 3:
        raise PropagateError(f"icon source must be HxWx3 or HxWx4, got {image.shape}")
    if image.shape[0] < 1 or image.shape[1] < 1:
        raise PropagateError("icon source is empty")
    if image.dtype != np.uint8:
        image = np.clip(np.rint(np.asarray(image, dtype=np.float64) * 255.0), 0, 255).astype(np.uint8)
    y_edges = _icon_edges(image.shape[0], 48)
    x_edges = _icon_edges(image.shape[1], 48)
    reduced = _box_mean(image[..., :3].astype(np.float64), y_edges, axis=0)
    reduced = _box_mean(reduced, x_edges, axis=1)
    rgba = np.zeros((48, 48, 4), dtype=np.uint8)
    rgba[..., :3] = np.clip(np.rint(reduced), 0, 255).astype(np.uint8)
    rgba[..., 3] = 255
    return rgba


def _icon_edges(src: int, dst: int) -> np.ndarray:
    edges = np.linspace(0, src, dst + 1)
    edges = np.rint(edges).astype(np.int64)
    edges[0] = 0
    edges[-1] = src
    for index in range(1, len(edges)):
        if edges[index] <= edges[index - 1]:
            edges[index] = min(src, edges[index - 1] + 1)
    if edges[-1] != src:
        raise PropagateError(f"cannot bin {src} pixels into {dst} icon pixels")
    return edges


def _box_mean(image: np.ndarray, edges: np.ndarray, axis: int) -> np.ndarray:
    sums = np.add.reduceat(image, edges[:-1], axis=axis)
    counts = np.diff(edges).astype(np.float64)
    shape = [1] * image.ndim
    shape[axis] = counts.shape[0]
    return sums / counts.reshape(shape)


def generate_icon(rgb: np.ndarray) -> bytes:
    """48×48 DXT5 icon bytes via ``aacm.dds.write_icon``."""

    return write_icon(icon_rgba_from_diffuse(rgb))


def propagate(
    spec: KitbashSpec,
    parts_by_variant: Mapping[str, Sequence[IngestedPart] | None],
    manifest: AtlasTransformManifest,
    *,
    master_variant: str | None = None,
    uv_tolerance: float = DEFAULT_UV_TOLERANCE,
    target_bones_by_variant: Mapping[str, Sequence[str]] | None = None,
    sqlite_path: str | Path | None = None,
    neutral_dir: str | Path | None = None,
) -> PropagationResult:
    """Plan every recipe variant, replay or refit, and build the metadata bundle."""

    if master_variant is None:
        master_variant = "nu_f" if "nu_f" in spec.variants else spec.variants[0]
    if master_variant not in spec.variants:
        raise PropagateError(f"master variant {master_variant} is not in the recipe")
    master_parts = parts_by_variant.get(master_variant)
    if not master_parts:
        raise PropagateError(
            f"master variant {master_variant} has no ingested parts; refusing to invent them"
        )
    plans: list[VariantPlan] = []
    results: list[VariantBuildResult] = []
    lods: dict[str, tuple[LodLevel, LodLevel]] = {}
    bones_by_variant = target_bones_by_variant or {}
    for variant in spec.variants:
        plan = plan_variant(
            variant,
            target_client=spec.target_client,
            parts=parts_by_variant.get(variant),
            manifest=manifest,
            tolerance=uv_tolerance,
        )
        plans.append(plan)
        if plan.strategy == "native_uv_replay":
            chosen = parts_by_variant[variant]
            assert chosen is not None
            replayed = _replay_parts(chosen, manifest)
        else:
            target_names = list(bones_by_variant.get(variant) or master_parts[0].mesh.bone_names)
            replayed = _refit_parts(master_parts, target_names, variant)
        welded = weld_parts(replayed)
        lods[variant] = build_lods(
            welded.positions,
            welded.faces,
            welded.loop_uv,
            welded.face_material,
            welded.neck_ring,
            welded.weight_bones,
            welded.weights,
            welded.bone_names,
            variant=variant,
            costume_code=spec.costume_code,
        )
        results.append(
            VariantBuildResult(
                variant=variant,
                target_client=spec.target_client,
                chr_path="",
                report=_empty_report(),
                triangle_count=int(len(welded.faces)),
                strategy=plan.strategy,
            )
        )
    heel, _mesh_z, detail = heel_and_detail(master_parts, spec)
    rows, sql, written, backup = database_handoff(
        spec,
        heel_offset_height=heel,
        detail_mask=detail,
        sqlite_path=sqlite_path,
        neutral_dir=neutral_dir,
    )
    return PropagationResult(
        plans=tuple(plans),
        results=tuple(results),
        heel_offset_height=heel,
        mesh_offset_z=-heel,
        detail_mask=detail,
        sql=sql,
        rows=rows,
        neutral_paths=written,
        sqlite_backup=backup,
        lods=lods,
    )


def _empty_report():
    from kitbash.ir import ValidationReport

    return ValidationReport()


@dataclass
class WeldedCostume:
    """Every donor of one variant, welded, with the neck boundary locked when one exists."""

    positions: np.ndarray
    faces: np.ndarray
    loop_uv: np.ndarray
    face_material: np.ndarray
    neck_ring: np.ndarray
    weight_bones: np.ndarray
    weights: np.ndarray
    bone_names: list[str]


def weld_parts(parts: Sequence[IngestedPart]) -> WeldedCostume:
    """Concatenate every part. LOD must see the whole costume, not the first donor."""

    if not parts:
        raise PropagateError("cannot weld an empty part list")
    positions: list[np.ndarray] = []
    faces: list[np.ndarray] = []
    uvs: list[np.ndarray] = []
    materials: list[np.ndarray] = []
    weight_bones: list[np.ndarray] = []
    weights: list[np.ndarray] = []
    bone_names: list[str] = []
    index: dict[str, int] = {}
    vertex_base = 0
    material_base = 0
    for part in parts:
        mesh = part.mesh
        positions.append(mesh.positions)
        local = np.zeros_like(mesh.weight_bones)
        for name in mesh.bone_names:
            if name not in index:
                index[name] = len(bone_names)
                bone_names.append(name)
        for vertex in range(len(mesh.positions)):
            for slot in range(mesh.weight_bones.shape[1]):
                if float(mesh.weights[vertex, slot]) <= 0.0:
                    continue
                local[vertex, slot] = index[mesh.bone_names[int(mesh.weight_bones[vertex, slot])]]
        weight_bones.append(local)
        weights.append(mesh.weights)
        if len(mesh.faces):
            faces.append(mesh.faces + vertex_base)
            uvs.append(mesh.loop_uv)
            materials.append(mesh.face_material + material_base)
        slot_count = len(mesh.material_names)
        if len(mesh.face_material):
            slot_count = max(slot_count, int(mesh.face_material.max()) + 1)
        material_base += max(slot_count, 1)
        vertex_base += len(mesh.positions)
    pos = np.concatenate(positions, axis=0)
    face_arr = np.concatenate(faces, axis=0) if faces else np.zeros((0, 3), dtype=np.int64)
    uv = np.concatenate(uvs, axis=0) if uvs else np.zeros((0, 3, 2), dtype=np.float64)
    mats = np.concatenate(materials, axis=0) if materials else np.zeros(0, dtype=np.int64)
    neck = _neck_ring_or_empty(pos, face_arr)
    return WeldedCostume(
        positions=pos,
        faces=face_arr,
        loop_uv=uv,
        face_material=mats,
        neck_ring=neck,
        weight_bones=np.concatenate(weight_bones, axis=0),
        weights=np.concatenate(weights, axis=0),
        bone_names=bone_names,
    )


def _neck_ring_or_empty(positions: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """Lock the highest open boundary. A closed shell has no ring to protect."""

    from kitbash.assemble import AssembleError, detect_neck_ring

    if len(faces) == 0:
        return np.zeros(len(positions), dtype=bool)
    try:
        return detect_neck_ring(positions, faces)
    except AssembleError:
        return np.zeros(len(positions), dtype=bool)


def _replay_parts(parts: Sequence[IngestedPart], manifest: AtlasTransformManifest) -> tuple[IngestedPart, ...]:
    out: list[IngestedPart] = []
    for part in parts:
        mesh = part.mesh
        replayed = replay_loop_uv(mesh.loop_uv, part.ir.part_id, manifest)
        cloned = IngestMesh(
            positions=mesh.positions,
            faces=mesh.faces,
            face_material=mesh.face_material,
            loop_uv=replayed,
            loop_normal=mesh.loop_normal,
            bone_names=list(mesh.bone_names),
            weight_bones=mesh.weight_bones,
            weights=mesh.weights,
            material_names=list(mesh.material_names),
            material_shaders=list(mesh.material_shaders),
        )
        out.append(IngestedPart(ir=part.ir, mesh=cloned, skin_frame_applied=part.skin_frame_applied, y_offset_m=part.y_offset_m))
    return tuple(out)


def _refit_parts(
    master_parts: Sequence[IngestedPart],
    target_bone_names: Sequence[str],
    variant: str,
) -> tuple[IngestedPart, ...]:
    out: list[IngestedPart] = []
    for part in master_parts:
        mesh = refit_weights_by_bone_name(part.mesh, target_bone_names)
        out.append(
            IngestedPart(
                ir=part.ir,
                mesh=mesh,
                skin_frame_applied=part.skin_frame_applied,
                y_offset_m=part.y_offset_m,
            )
        )
    if not out:
        raise PropagateError(f"refit produced no parts for {variant}")
    return tuple(out)


def _bounds_delta(
    got: tuple[float, float, float, float],
    ref: tuple[float, float, float, float],
) -> float:
    return max(abs(float(a) - float(b)) for a, b in zip(got, ref))


def _island_containing(u: float, v: float, islands: Sequence[IslandTransform]) -> IslandTransform | None:
    hits: list[IslandTransform] = []
    for island in islands:
        u0, v0, u1, v1 = island.src_bounds
        if (u0 - 1e-6) <= u <= (u1 + 1e-6) and (v0 - 1e-6) <= v <= (v1 + 1e-6):
            hits.append(island)
    if not hits:
        return None
    hits.sort(key=lambda island: (island.src_bounds[2] - island.src_bounds[0]) * (island.src_bounds[3] - island.src_bounds[1]))
    return hits[0]


def _shortest_collapsible_edge(pos, faces, uv, mats, neck, alive):
    best: tuple[float, int, int] | None = None
    seen: set[tuple[int, int]] = set()
    for index, tri in enumerate(faces):
        if not alive[index]:
            continue
        for corner in range(3):
            a = int(tri[corner])
            b = int(tri[(corner + 1) % 3])
            key = (a, b) if a < b else (b, a)
            if key in seen:
                continue
            seen.add(key)
            if _protected(a, faces, uv, mats, neck, alive) or _protected(b, faces, uv, mats, neck, alive):
                continue
            length = float(np.linalg.norm(pos[a] - pos[b]))
            survivor, dead = (a, b) if a < b else (b, a)
            if best is None or length < best[0]:
                best = (length, survivor, dead)
    if best is None:
        return None
    return best[1], best[2]


def _protected(vertex: int, faces, uv, mats, neck, alive) -> bool:
    """Neck, material-boundary, and UV-seam vertices are not collapse endpoints."""

    if neck[vertex]:
        return True
    materials: set[int] = set()
    samples: list[tuple[float, float]] = []
    for index, tri in enumerate(faces):
        if not alive[index]:
            continue
        for corner, vert in enumerate(tri):
            if int(vert) != vertex:
                continue
            materials.add(int(mats[index]))
            samples.append((float(uv[index, corner, 0]), float(uv[index, corner, 1])))
    if len(materials) > 1:
        return True
    return _spread(samples) > _SEAM_UV


def _spread(samples: list[tuple[float, float]]) -> float:
    if len(samples) < 2:
        return 0.0
    arr = np.array(samples, dtype=np.float64)
    return float(np.max(np.linalg.norm(arr - arr[0], axis=1)))


def _collapse(faces, uv, alive, survivor: int, dead: int) -> None:
    survivor_uv = _mean_uv(faces, uv, alive, survivor)
    for index, tri in enumerate(faces):
        if not alive[index]:
            continue
        original = [int(vert) for vert in tri]
        if dead not in original:
            continue
        if survivor_uv is not None:
            for corner, vert in enumerate(original):
                if vert == dead:
                    uv[index, corner] = survivor_uv
        rewritten = [survivor if vert == dead else vert for vert in original]
        if len(set(rewritten)) < 3:
            alive[index] = False
            continue
        faces[index] = rewritten


def _mean_uv(faces, uv, alive, vertex: int):
    samples = []
    for index, tri in enumerate(faces):
        if not alive[index]:
            continue
        for corner, vert in enumerate(tri):
            if int(vert) == vertex:
                samples.append(uv[index, corner])
    if not samples:
        return None
    return np.mean(np.array(samples, dtype=np.float64), axis=0)


def _compact(used: np.ndarray, faces: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    index = np.full(len(used), -1, dtype=np.int64)
    index[used] = np.arange(int(used.sum()), dtype=np.int64)
    return np.flatnonzero(used), index[faces]


def _subset_bones(weight_bones: np.ndarray, weights: np.ndarray, names: Sequence[str]):
    used: list[int] = []
    for slot in range(weight_bones.shape[1]):
        active = weights[:, slot] > 0
        for bone_index in np.unique(weight_bones[:, slot][active]):
            bone_index = int(bone_index)
            if bone_index not in used:
                used.append(bone_index)
    used.sort()
    remap = {old: new for new, old in enumerate(used)}
    remapped = np.zeros_like(weight_bones)
    for vertex in range(len(weight_bones)):
        for slot in range(weight_bones.shape[1]):
            if weights[vertex, slot] <= 0:
                continue
            remapped[vertex, slot] = remap[int(weight_bones[vertex, slot])]
    return [names[index] for index in used], remapped, weights
