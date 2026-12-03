"""Mode A/B/C donor ingest: CDF resolve, selectors, and LBS bind-pose normalization.

Numeric mesh buffers live on :class:`IngestMesh`. :class:`~kitbash.ir.NormalizedPartIR`
stays free of vertex data; :class:`IngestedPart` pairs the two.

CHR bytes are read through ``aacm`` (file version ``0x745``, CompiledBones and
CompiledIntSkinVertices ``0x801``). There is no CDF reader in ``aacm`` (only
``aacm.extras.render_cdf``), so CDF XML is parsed here. Model ``File`` and
``Material`` attributes win over the ``.chr`` MtlName chunk.

Linear blend skinning uses the donor and ``<r>_<g>_base.chr`` bind matrices.
``bone_to_world`` is ``(3, 4)``: columns 0–2 are the rotation, column 3 is the
translation (:func:`aacm.skeleton.bone_positions` reads ``[:, :, 3]``). With
``M`` that matrix promoted to a 4×4 affine transform,

    v_norm = sum_i w_i * (M_base_i @ inv(M_donor_i) @ v)

Bones match on the exact CryEngine name after importer underscores are restored
to spaces (``Bip01_L_Thigh`` -> ``Bip01 L Thigh``, Rules S2/S8). A weighted bone
that is still absent from the base skeleton raises :class:`IngestError`.

CostumeChr skin vertices and ``bone_to_world`` are already in the skin frame
(render positions rotated 180° about Z, ``aacm.chr.SKIN_FRAME``). Ingest does
not apply that rotation again. A donor whose bind translations and axes only
line up with the base after that 180° Z turn is converted once, and a uniform
Y translation shared by every common bone is removed with the vertices so a
cgf-converter armature offset does not stay in the bind compare.

Selectors (Mode B, and costume parts of Mode C) run after normalization:

1. Drop Humanskin, and on Ferre (``fe``) the fur slot as well.
2. ``by_islands`` — edge-connected shells. NumPy is the default; BMesh is only
   inside :func:`island_ids_bmesh`.
3. ``by_bones`` — triangles whose vertices are dominated by the named groups.
4. ``by_plane`` — half-space through ``anchor + offset * normal``, where
   ``anchor`` is a skeleton joint. NumPy clips triangles; ``bmesh.ops.bisect_plane``
   is only inside :func:`bisect_plane_bmesh`.

``ingest`` is the entry Wave 3 propagate should call.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from aacm.chr import CostumeChr
from aacm.chunkfile import FILE_VERSION
from aacm.chunks import CompiledBones
from aacm.meshdata import SkinnedMesh, from_chr
from aacm.mtl import parse as parse_mtl
from aacm.targets import GENDERS, RACES, Variant

from kitbash.ir import NormalizedPartIR, PartSelector, aacm_target_name
from kitbash.profiler import _characters_dir, _resolve_ref
from kitbash.recipe import KitbashSpec, PartEntry

_SKIN_DIAG = np.array([-1.0, -1.0, 1.0], dtype=np.float64)
_MAX_INFLUENCES = 4


class IngestError(RuntimeError):
    """A donor, base skeleton, or selector could not be applied.

    Missing stock files are reported and never replaced with invented geometry.
    """


@dataclass
class IngestMesh:
    """Skin-frame triangle mesh kept beside :class:`~kitbash.ir.NormalizedPartIR`.

    Positions and loop normals are metres in the skin frame (the same frame as
    ``bone_to_world``). ``weight_bones`` indexes :attr:`bone_names`.
    """

    positions: np.ndarray  # (V, 3) float64
    faces: np.ndarray  # (F, 3) int64
    face_material: np.ndarray  # (F,) int64, indexes material_names
    loop_uv: np.ndarray  # (F, 3, 2) float64
    loop_normal: np.ndarray  # (F, 3, 3) float64
    bone_names: list[str]
    weight_bones: np.ndarray  # (V, 4) int64
    weights: np.ndarray  # (V, 4) float64
    material_names: list[str] = field(default_factory=list)
    material_shaders: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.positions = np.array(self.positions, dtype=np.float64, copy=True)
        self.faces = np.array(self.faces, dtype=np.int64, copy=True).reshape(-1, 3)
        self.face_material = np.array(self.face_material, dtype=np.int64, copy=True).reshape(-1)
        self.loop_uv = np.array(self.loop_uv, dtype=np.float64, copy=True)
        self.loop_normal = np.array(self.loop_normal, dtype=np.float64, copy=True)
        self.weight_bones = np.array(self.weight_bones, dtype=np.int64, copy=True)
        self.weights = np.array(self.weights, dtype=np.float64, copy=True)
        self.bone_names = list(self.bone_names)
        self.material_names = list(self.material_names)
        self.material_shaders = list(self.material_shaders)
        if self.positions.ndim != 2 or self.positions.shape[1] != 3:
            raise IngestError("positions must have shape (V, 3)")
        vcount = len(self.positions)
        if self.faces.size and (self.faces.min() < 0 or self.faces.max() >= vcount):
            raise IngestError("face index out of range")
        if len(self.face_material) != len(self.faces):
            raise IngestError("face_material length must match the face count")
        if self.loop_uv.shape != (len(self.faces), 3, 2):
            raise IngestError("loop_uv must have shape (F, 3, 2)")
        if self.loop_normal.shape != (len(self.faces), 3, 3):
            raise IngestError("loop_normal must have shape (F, 3, 3)")
        if self.weight_bones.shape != (vcount, _MAX_INFLUENCES) or self.weights.shape != (vcount, _MAX_INFLUENCES):
            raise IngestError("weight_bones and weights must have shape (V, 4)")
        if self.weight_bones.size and (self.weight_bones.min() < 0 or self.weight_bones.max() >= len(self.bone_names)):
            raise IngestError("weight refers to a bone past bone_names")

    def to_skinned_mesh(self) -> SkinnedMesh:
        """View as :class:`aacm.meshdata.SkinnedMesh` (skin frame, welded vertices)."""
        return SkinnedMesh(
            positions=self.positions.copy(),
            faces=self.faces.copy(),
            face_material=self.face_material.copy(),
            loop_uv=self.loop_uv.copy(),
            loop_normal=self.loop_normal.copy(),
            bone_names=list(self.bone_names),
            weight_bones=self.weight_bones.copy(),
            weights=self.weights.copy(),
            material_names=list(self.material_names),
        )


@dataclass(frozen=True)
class ResolvedDonor:
    """Files chosen for one recipe asset. ``mtl_path`` prefers the CDF Material."""

    cdf_path: str | None
    chr_path: str
    mtl_path: str | None
    dds_paths: tuple[str, ...]
    mtl_from_cdf: bool
    chr_mtl_name: str | None


@dataclass(frozen=True)
class IngestedPart:
    """One part after resolve, LBS normalization, and slicing."""

    ir: NormalizedPartIR
    mesh: IngestMesh
    skin_frame_applied: bool = False
    y_offset_m: float = 0.0


@dataclass(frozen=True)
class _FrameAlign:
    positions: np.ndarray
    loop_normal: np.ndarray
    matrices: np.ndarray
    applied_skin_frame: bool
    y_offset_m: float


def ingest(
    spec: KitbashSpec,
    *,
    client_root: str | Path,
    variant: str,
    base_chr: str | Path | None = None,
) -> tuple[IngestedPart, ...]:
    """Ingest every part of ``spec`` for one race/gender prefix.

    ``client_root`` is an unpacked 1.2 or AAClassic tree (the directory that
    contains ``game/``, or ``game/`` itself). Paths in the recipe are resolved
    from that root and from ``objects/characters/<race>/<gender>/``.
    """
    try:
        aacm_target_name(spec.target_client)
    except ValueError as exc:
        raise IngestError(str(exc)) from exc
    if variant not in spec.variants:
        raise IngestError(
            f"variant {variant!r} is not in the recipe variants {list(spec.variants)}"
        )
    root = _require_dir(client_root)
    characters = _require_characters(root)
    base_path = _resolve_base(root, characters, variant, base_chr)
    base_names, base_matrices = load_bind_matrices(base_path)
    race = _race_of(variant)
    out: list[IngestedPart] = []
    for part in spec.parts:
        resolved = resolve_donor(part.asset, client_root=root, variant=variant)
        mesh, donor_names, donor_matrices = _mesh_from_files(resolved)
        heel = None
        detail = None
        if spec.metadata.heel_source == part.id:
            heel = spec.metadata.heel_offset_height
        if spec.metadata.detail_source == part.id:
            detail = spec.metadata.detail_fallback
        out.append(
            ingest_mesh(
                mesh,
                part,
                mode=spec.mode,
                target_client=spec.target_client,
                variant=variant,
                donor_matrices=donor_matrices,
                base_names=base_names,
                base_matrices=base_matrices,
                source_chr=resolved.chr_path,
                source_mtl=resolved.mtl_path,
                source_dds=resolved.dds_paths,
                race=race,
                heel_offset_height=heel,
                detail_mask=detail,
                donor_names=donor_names,
            )
        )
    return tuple(out)


def ingest_part(
    part: PartEntry,
    *,
    mode: str,
    target_client: str,
    variant: str,
    client_root: str | Path,
    base_chr: str | Path | None = None,
) -> IngestedPart:
    """Ingest a single :class:`~kitbash.recipe.PartEntry` from ``client_root``."""
    try:
        aacm_target_name(target_client)
    except ValueError as exc:
        raise IngestError(str(exc)) from exc
    root = _require_dir(client_root)
    characters = _require_characters(root)
    resolved = resolve_donor(part.asset, client_root=root, variant=variant)
    mesh, donor_names, donor_matrices = _mesh_from_files(resolved)
    base_path = _resolve_base(root, characters, variant, base_chr)
    base_names, base_matrices = load_bind_matrices(base_path)
    return ingest_mesh(
        mesh,
        part,
        mode=mode,
        target_client=target_client,
        variant=variant,
        donor_matrices=donor_matrices,
        base_names=base_names,
        base_matrices=base_matrices,
        source_chr=resolved.chr_path,
        source_mtl=resolved.mtl_path,
        source_dds=resolved.dds_paths,
        race=_race_of(variant),
        donor_names=donor_names,
    )


def ingest_mesh(
    mesh: IngestMesh,
    part: PartEntry,
    *,
    mode: str,
    target_client: str,
    variant: str,
    donor_matrices: np.ndarray,
    base_names: list[str],
    base_matrices: np.ndarray,
    source_chr: str,
    source_mtl: str | None = None,
    source_dds: tuple[str, ...] = (),
    race: str | None = None,
    heel_offset_height: float | None = None,
    detail_mask: int | None = None,
    donor_names: list[str] | None = None,
) -> IngestedPart:
    """Normalize ``mesh`` onto ``base_matrices`` and apply the part selector.

    ``donor_matrices`` is ``(B, 3, 4)`` in the same order as ``donor_names``
    (default: ``mesh.bone_names``). This entry does not touch the filesystem, so
    unit tests can pass NumPy fixtures.
    """
    names = list(mesh.bone_names if donor_names is None else donor_names)
    matrices = np.array(donor_matrices, dtype=np.float64, copy=True)
    if matrices.shape != (len(names), 3, 4):
        raise IngestError(
            f"donor bone_to_world must have shape ({len(names)}, 3, 4), got {matrices.shape}"
        )
    base_m = np.array(base_matrices, dtype=np.float64, copy=True)
    if base_m.ndim != 3 or base_m.shape[1:] != (3, 4) or len(base_m) != len(base_names):
        raise IngestError("base bone_to_world must have shape (bones, 3, 4) parallel to base_names")
    if not mesh.faces.size:
        raise IngestError(f"part {part.id!r} has no triangles")

    aligned = align_to_skin_frame(
        mesh.positions, mesh.loop_normal, names, matrices, list(base_names), base_m
    )
    working = IngestMesh(
        positions=aligned.positions,
        faces=mesh.faces,
        face_material=mesh.face_material,
        loop_uv=mesh.loop_uv,
        loop_normal=aligned.loop_normal,
        bone_names=list(mesh.bone_names),
        weight_bones=mesh.weight_bones,
        weights=mesh.weights,
        material_names=list(mesh.material_names),
        material_shaders=list(mesh.material_shaders),
    )
    delta_m = translation_delta(names, aligned.matrices, list(base_names), base_m)
    normalized = normalize_bind_pose(
        working.positions,
        working.loop_normal,
        working.faces,
        working.weight_bones,
        working.weights,
        names,
        aligned.matrices,
        list(base_names),
        base_m,
    )
    working = IngestMesh(
        positions=normalized.positions,
        faces=working.faces,
        face_material=working.face_material,
        loop_uv=working.loop_uv,
        loop_normal=normalized.normals,
        bone_names=list(working.bone_names),
        weight_bones=working.weight_bones,
        weights=normalized.weights,
        material_names=list(working.material_names),
        material_shaders=list(working.material_shaders),
    )
    warnings: list[str] = []
    if aligned.applied_skin_frame:
        warnings.append("applied 180 degree Z skin-frame alignment once")
    if abs(aligned.y_offset_m) > 0:
        warnings.append(f"removed uniform cgf-converter Y offset of {aligned.y_offset_m:.6f} m")
    if part.invert_normal_y:
        working.loop_normal[:, :, 1] *= -1.0
    race_key = race if race is not None else _race_of(variant)
    anchors = {restore_bone_name(n): aligned.matrices[i, :, 3].copy() for i, n in enumerate(names)}
    # Plane cuts are in the normalized base pose, so prefer the base joint when the
    # name exists there. The donor anchor is the fallback for that lookup.
    base_index = restored_index(list(base_names))
    for bone_name, idx in base_index.items():
        anchors[bone_name] = base_m[idx, :, 3].copy()
    working = apply_selector(working, part.selector, anchors=anchors, race=race_key, source_type=part.source_type)
    working = _compact_materials(working)
    uv_bounds = _uv_bounds(working.loop_uv)
    used_bones = _used_bone_names(working)
    ir = NormalizedPartIR(
        part_id=part.id,
        source_type=part.source_type,  # type: ignore[arg-type]
        mode=mode,  # type: ignore[arg-type]
        target_client=target_client,  # type: ignore[arg-type]
        variant=variant,
        source_chr=source_chr,
        selector=part.selector,
        source_mtl=source_mtl,
        source_dds=tuple(source_dds),
        layer_order=part.layer_order,
        shader_override=part.shader_override,
        invert_normal_y=part.invert_normal_y,
        slot=part.slot,
        bone_names=used_bones,
        bind_normalized=True,
        donor_bind_delta_m=delta_m,
        material_slots=tuple(working.material_names),
        uv_bounds=uv_bounds,
        triangle_count=int(len(working.faces)),
        heel_offset_height=heel_offset_height,
        detail_mask=detail_mask,
        warnings=tuple(warnings),
    )
    return IngestedPart(
        ir=ir,
        mesh=working,
        skin_frame_applied=aligned.applied_skin_frame,
        y_offset_m=aligned.y_offset_m,
    )


def resolve_donor(asset: str, *, client_root: str | Path, variant: str) -> ResolvedDonor:
    """Resolve a recipe asset to ``.chr`` / ``.mtl`` / ``.dds``.

    A ``.cdf`` is read first. Its Model ``File`` and ``Material`` attributes are
    preferred over the ``.chr`` MtlName chunk and over a sibling ``.mtl`` of the
    same stem. Search order matches the profiler: beside the CDF, under the
    client root, and with or without a ``game/`` prefix.
    """
    root = _require_dir(client_root)
    characters = _require_characters(root)
    variant_dir = _variant_dir(root, characters, variant)
    located = _locate_asset(asset, root, characters, variant_dir)
    if located is None:
        raise IngestError(
            f"donor asset {asset!r} was not found under {root} for variant {variant}. "
            "Refusing to fabricate stock game data."
        )
    cdf_path: Path | None = None
    chr_path: Path
    mtl_raw: str | None = None
    if located.suffix.lower() == ".cdf":
        cdf_path = located
        chr_raw, mtl_raw, note = _cdf_model_material(located)
        if note:
            raise IngestError(f"{located}: {note}")
        if not chr_raw:
            raise IngestError(f"{located}: CDF Model element has no File attribute")
        found_chr = _resolve_ref(located, chr_raw, characters)
        if found_chr is None:
            raise IngestError(
                f"{located}: CDF Model File {chr_raw!r} was not found beside the CDF or under {root}. "
                "Refusing to fabricate stock game data."
            )
        chr_path = found_chr
    elif located.suffix.lower() == ".chr":
        chr_path = located
    else:
        raise IngestError(f"donor asset must be a .cdf or .chr file, got {located}")

    costume = _read_chr(chr_path)
    chr_mtl = read_mtl_name(costume)
    mtl_path: Path | None = None
    from_cdf = False
    if mtl_raw:
        mtl_path = _resolve_ref(cdf_path if cdf_path is not None else chr_path, mtl_raw, characters)
        if mtl_path is None:
            raise IngestError(
                f"{cdf_path}: CDF Material {mtl_raw!r} was not found. "
                "The .chr MtlName chunk is not used when the CDF names a material. "
                "Refusing to fabricate stock game data."
            )
        from_cdf = True
    else:
        mtl_path = _mtl_from_chr_name(chr_path, chr_mtl, characters)
        if mtl_path is None:
            sibling = chr_path.with_suffix(".mtl")
            if sibling.is_file():
                mtl_path = sibling
    dds = _collect_dds(mtl_path, chr_path, characters)
    return ResolvedDonor(
        cdf_path=None if cdf_path is None else str(cdf_path.resolve()),
        chr_path=str(chr_path.resolve()),
        mtl_path=None if mtl_path is None else str(mtl_path.resolve()),
        dds_paths=dds,
        mtl_from_cdf=from_cdf,
        chr_mtl_name=chr_mtl,
    )


def read_mtl_name(chr_obj: CostumeChr) -> str | None:
    """Root MtlName string (v0x800, flag ``MTL_NAME_MULTI``), if the chunk is present."""
    for chunk in chr_obj.cf.by_type("MtlName"):
        body = chunk.body
        if chunk.version != 0x800 or len(body) < 136:
            continue
        flags = int.from_bytes(body[:4], "little")
        if flags & 0x01:
            raw = body[8:136].split(b"\x00", 1)[0]
            if raw:
                return raw.decode("utf-8", "replace")
    return None


def load_bind_matrices(path: str | Path) -> tuple[list[str], np.ndarray]:
    """``(names, bone_to_world)`` from a ``.chr``. Matrices are float64 ``(B, 3, 4)``."""
    costume = _read_chr(path)
    _assert_bone_and_skin_versions(costume, Path(path), require_skin=False)
    bones = costume.bones
    if not isinstance(bones, CompiledBones):
        raise IngestError(f"{path} has no parsable CompiledBones 0x801 chunk")
    names = list(bones.names)
    matrices = np.array(bones.bones["bone_to_world"], dtype=np.float64, copy=True)
    return names, matrices


def restore_bone_name(name: str) -> str:
    """Rule S2: importer underscores become CryEngine spaces. Spaced names stay exact."""
    if " " in name or "_" not in name:
        return name
    return name.replace("_", " ")


def restored_index(names: list[str]) -> dict[str, int]:
    """Map restored bone name -> index. Duplicate restored names raise."""
    out: dict[str, int] = {}
    for i, raw in enumerate(names):
        key = restore_bone_name(raw)
        if key in out:
            other = names[out[key]]
            raise IngestError(
                f"bone name {key!r} is duplicated after space restoration ({other!r} and {raw!r})"
            )
        out[key] = i
    return out


def affine_4x4(matrix_34: np.ndarray) -> np.ndarray:
    """Promote a ``(3, 4)`` ``bone_to_world`` to a 4×4 affine matrix.

    The upper 3×3 is the world rotation of the bone axes. Column 3 (``matrix_34[:, 3]``)
    is the world translation. Row 3 of the result is ``[0, 0, 0, 1]``.
    """
    out = np.eye(4, dtype=np.float64)
    block = np.asarray(matrix_34, dtype=np.float64)
    if block.shape != (3, 4):
        raise IngestError(f"bone_to_world matrix must be (3, 4), got {block.shape}")
    out[:3, :] = block
    return out


def compose_bind_delta(base_34: np.ndarray, donor_34: np.ndarray) -> np.ndarray:
    """``M_base @ inv(M_donor)`` as a ``(3, 4)`` matrix."""
    delta = affine_4x4(base_34) @ np.linalg.inv(affine_4x4(donor_34))
    return delta[:3, :]


def transform_points(matrix_34: np.ndarray, points: np.ndarray) -> np.ndarray:
    """Apply a ``(3, 4)`` affine matrix to row vectors ``(N, 3)``."""
    block = np.asarray(matrix_34, dtype=np.float64)
    pts = np.asarray(points, dtype=np.float64)
    return pts @ block[:, :3].T + block[:, 3]


def align_to_skin_frame(
    positions: np.ndarray,
    loop_normal: np.ndarray,
    donor_names: list[str],
    donor_matrices: np.ndarray,
    base_names: list[str],
    base_matrices: np.ndarray,
) -> _FrameAlign:
    """Match a donor bind to the base skin frame without applying 180° Z twice.

    CostumeChr data already uses that frame, so a donor whose translations and
    bone axes already agree with the base is returned unchanged. A donor that
    agrees only after ``diag(-1, -1, 1)`` is converted once (vertices, normals,
    and every ``bone_to_world``). Afterwards, a Y translation that is identical
    on every common bone (at least two) is subtracted from the bones and the
    vertices.
    """
    pos = np.array(positions, dtype=np.float64, copy=True)
    normals = np.array(loop_normal, dtype=np.float64, copy=True)
    mats = np.array(donor_matrices, dtype=np.float64, copy=True)
    pairs = _common_pairs(donor_names, base_names)
    applied = False
    if len(pairs) >= 1:
        raw = _frame_score(mats, base_matrices, pairs, flip=False)
        flipped = _frame_score(mats, base_matrices, pairs, flip=True)
        if flipped + 1e-5 < raw and flipped < raw * 0.5:
            pos *= _SKIN_DIAG
            normals *= _SKIN_DIAG
            mats = _flip_matrices(mats)
            applied = True
    y_offset = 0.0
    if len(pairs) >= 2:
        donor_t = np.stack([mats[i, :, 3] for i, _ in pairs])
        base_t = np.stack([base_matrices[j, :, 3] for _, j in pairs])
        residual = donor_t - base_t
        spread = residual.max(axis=0) - residual.min(axis=0)
        shift = np.median(residual, axis=0)
        if np.all(spread < 1e-4) and abs(shift[0]) < 1e-4 and abs(shift[2]) < 1e-4 and abs(shift[1]) >= 1e-4:
            y_offset = float(shift[1])
            pos[:, 1] -= y_offset
            mats[:, 1, 3] -= y_offset
    return _FrameAlign(pos, normals, mats, applied, y_offset)


@dataclass(frozen=True)
class BindNormalization:
    positions: np.ndarray
    normals: np.ndarray
    weights: np.ndarray
    deltas: np.ndarray  # (B, 3, 4) M_base @ inv(M_donor), rows for unmatched unused bones are zero


def normalize_bind_pose(
    positions: np.ndarray,
    loop_normal: np.ndarray,
    faces: np.ndarray,
    weight_bones: np.ndarray,
    weights: np.ndarray,
    donor_names: list[str],
    donor_matrices: np.ndarray,
    base_names: list[str],
    base_matrices: np.ndarray,
) -> BindNormalization:
    """LBS-normalize positions and loop normals onto the base bind pose.

    Weighted influences whose restored name is missing from ``base_names`` raise
    :class:`IngestError` (Rule S8). They are not dropped. ``loop_normal`` is
    ``(F, 3, 3)`` and is transformed by the inverse-transpose of each influence's
    linear block, using the face corner's welded vertex.
    """
    pos = np.asarray(positions, dtype=np.float64)
    normals = np.asarray(loop_normal, dtype=np.float64)
    faces_i = np.asarray(faces, dtype=np.int64)
    ids = np.asarray(weight_bones, dtype=np.int64)
    w = np.asarray(weights, dtype=np.float64).copy()
    if w.shape != ids.shape or w.ndim != 2 or w.shape[1] != _MAX_INFLUENCES:
        raise IngestError("weights and weight_bones must have shape (V, 4)")
    total = w.sum(axis=1)
    missing_weight = np.nonzero(total <= 1e-12)[0]
    if len(missing_weight):
        raise IngestError(f"{len(missing_weight)} vertices have no bone weight")
    w /= total[:, None]

    donor_idx = restored_index(list(donor_names))
    base_idx = restored_index(list(base_names))
    used = ids[w > 0]
    unmatched: list[str] = []
    for bone_i in np.unique(used):
        raw = donor_names[int(bone_i)]
        if restore_bone_name(raw) not in base_idx:
            unmatched.append(raw)
    if unmatched:
        shown = ", ".join(repr(n) for n in unmatched)
        raise IngestError(
            "S8: donor bones have no exact match in the base skeleton "
            f"(space-preserving names; unmatched influences are not skipped): {shown}"
        )

    deltas = np.zeros((len(donor_names), 3, 4), dtype=np.float64)
    normal_tf = np.zeros((len(donor_names), 3, 3), dtype=np.float64)
    for name, i in donor_idx.items():
        j = base_idx.get(name)
        if j is None:
            continue
        delta = compose_bind_delta(base_matrices[j], donor_matrices[i])
        deltas[i] = delta
        linear = delta[:, :3]
        normal_tf[i] = np.linalg.inv(linear).T

    out_pos = np.zeros_like(pos)
    for slot in range(_MAX_INFLUENCES):
        slot_w = w[:, slot]
        active = slot_w > 0
        if not np.any(active):
            continue
        bids = ids[:, slot]
        block = deltas[bids]
        transformed = np.einsum("vij,vj->vi", block[:, :, :3], pos) + block[:, :, 3]
        out_pos += slot_w[:, None] * transformed

    out_n = np.zeros_like(normals)
    if len(faces_i):
        for corner in range(3):
            vids = faces_i[:, corner]
            acc = np.zeros((len(faces_i), 3), dtype=np.float64)
            corner_n = normals[:, corner, :]
            for slot in range(_MAX_INFLUENCES):
                slot_w = w[vids, slot]
                if not np.any(slot_w > 0):
                    continue
                bids = ids[vids, slot]
                tf = normal_tf[bids]
                acc += slot_w[:, None] * np.einsum("vij,vj->vi", tf, corner_n)
            length = np.linalg.norm(acc, axis=1)
            ok = length > 1e-12
            out_n[ok, corner, :] = acc[ok] / length[ok, None]
            out_n[~ok, corner, :] = corner_n[~ok]
    return BindNormalization(out_pos, out_n, w, deltas)


def translation_delta(
    donor_names: list[str],
    donor_matrices: np.ndarray,
    base_names: list[str],
    base_matrices: np.ndarray,
) -> float | None:
    """Max ``bone_to_world`` translation difference in metres over shared names."""
    pairs = _common_pairs(donor_names, base_names)
    if not pairs:
        return None
    deltas = [
        float(np.linalg.norm(donor_matrices[i, :, 3] - base_matrices[j, :, 3]))
        for i, j in pairs
    ]
    return float(max(deltas))


def apply_selector(
    mesh: IngestMesh,
    selector: PartSelector,
    *,
    anchors: dict[str, np.ndarray],
    race: str,
    source_type: str,
) -> IngestMesh:
    """Run the composable selector. Costume parts always strip skin slots first."""
    working = mesh
    if source_type == "costume":
        working = strip_humanskin(working, race=race)
    if selector.kind == "all":
        return working
    if selector.kind == "by_islands":
        return select_islands(working, island_ids=selector.island_ids, exclude=selector.exclude_islands)
    if selector.kind == "by_bones":
        return select_bones(working, selector.bones)
    if selector.kind == "by_plane":
        if not selector.plane_anchor_bone:
            raise IngestError("by_plane requires plane_anchor_bone")
        if selector.plane_anchor_bone not in anchors:
            raise IngestError(
                f"by_plane anchor {selector.plane_anchor_bone!r} is not a bone on this part "
                "(names are matched exactly, including spaces)"
            )
        masked = working
        if selector.mask_file:
            masked = select_mask_file(working, selector.mask_file)
        return select_plane(
            masked,
            anchors[selector.plane_anchor_bone],
            selector.plane_normal,
            selector.plane_offset_m,
        )
    if selector.kind == "mask_file":
        if not selector.mask_file:
            raise IngestError("mask_file selector requires mask_file")
        return select_mask_file(working, selector.mask_file)
    raise IngestError(f"unknown selector kind {selector.kind!r}")


def strip_humanskin(mesh: IngestMesh, *, race: str) -> IngestMesh:
    """Drop Humanskin faces. Ferre (``race == 'fe'``) also drops the fur slot."""
    if not mesh.material_shaders and not mesh.material_names:
        return mesh
    drop_faces = []
    for mid in mesh.face_material:
        name = mesh.material_names[mid] if 0 <= int(mid) < len(mesh.material_names) else ""
        shader = mesh.material_shaders[mid] if 0 <= int(mid) < len(mesh.material_shaders) else ""
        drop_faces.append(_is_skin_slot(name, shader, race))
    if not any(drop_faces):
        return mesh
    keep = ~np.asarray(drop_faces, dtype=bool)
    return _compact_materials(_take_faces(mesh, keep))


def _is_skin_slot(name: str, shader: str, race: str) -> bool:
    shader_l = shader.strip().lower()
    name_l = name.strip().lower()
    if shader_l == "humanskin" or name_l == "humanskin":
        return True
    if shader_l == "" and name_l == "skin":
        return True
    if race == "fe":
        if shader_l == "fur" or "fur" in shader_l or "fur" in name_l or name_l == "skin":
            return True
    return False


def island_ids(faces: np.ndarray) -> np.ndarray:
    """Edge-connected component id per face, ordered by centroid-independent face topology.

    Ids are assigned after components are ordered by ``(min vertex index, min face index)``
    so the numbering does not depend on world Z. :func:`order_islands_by_centroid` renumbers
    them for the selector, which is what recipes store.
    """
    tris = np.asarray(faces, dtype=np.int64).reshape(-1, 3)
    count = len(tris)
    parent = np.arange(count, dtype=np.int64)

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = int(parent[i])
        return i

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    edge_owner: dict[tuple[int, int], int] = {}
    for fi, tri in enumerate(tris):
        for a, b in ((0, 1), (1, 2), (2, 0)):
            edge = (int(min(tri[a], tri[b])), int(max(tri[a], tri[b])))
            prev = edge_owner.get(edge)
            if prev is None:
                edge_owner[edge] = fi
            else:
                union(fi, prev)
    roots = np.array([find(i) for i in range(count)], dtype=np.int64)
    unique = sorted(set(int(r) for r in roots), key=lambda r: (int(tris[roots == r].min()) if count else 0, r))
    remap = {root: i for i, root in enumerate(unique)}
    return np.array([remap[int(r)] for r in roots], dtype=np.int64)


def order_islands_by_centroid(positions: np.ndarray, faces: np.ndarray, ids: np.ndarray) -> np.ndarray:
    """Renumber islands by ``(centroid z, centroid y, centroid x, min face index)``."""
    pos = np.asarray(positions, dtype=np.float64)
    tris = np.asarray(faces, dtype=np.int64)
    keys = []
    for island in np.unique(ids):
        member = np.nonzero(ids == island)[0]
        centroid = pos[tris[member].ravel()].mean(axis=0)
        keys.append((float(centroid[2]), float(centroid[1]), float(centroid[0]), int(member.min()), int(island)))
    keys.sort()
    remap = {old: new for new, (*_, old) in enumerate(keys)}
    return np.array([remap[int(i)] for i in ids], dtype=np.int64)


def select_islands(
    mesh: IngestMesh,
    *,
    island_ids: tuple[int, ...],
    exclude: bool = False,
    bbox_min: np.ndarray | None = None,
    bbox_max: np.ndarray | None = None,
    height_range: tuple[float, float] | None = None,
) -> IngestMesh:
    """Keep or drop connected shells by id, optional bbox, and optional centroid height.

    Height is the island centroid's Z in the mesh frame (skin frame after LBS), not a
    hardcoded world plane. Ids come from :func:`order_islands_by_centroid`.
    """
    if not island_ids and bbox_min is None and height_range is None:
        raise IngestError("by_islands requires island_ids or a bbox/height filter")
    raw = island_ids_of_faces(mesh.faces)
    ordered = order_islands_by_centroid(mesh.positions, mesh.faces, raw)
    present = set(int(i) for i in np.unique(ordered))
    unknown = [i for i in island_ids if i not in present]
    if unknown:
        raise IngestError(f"by_islands ids {unknown} are not on this mesh (islands present: {sorted(present)})")
    keep = np.ones(len(mesh.faces), dtype=bool)
    if island_ids:
        chosen = np.isin(ordered, np.asarray(island_ids, dtype=np.int64))
        keep &= ~chosen if exclude else chosen
    if bbox_min is not None or bbox_max is not None:
        lo = np.full(3, -np.inf) if bbox_min is None else np.asarray(bbox_min, dtype=np.float64)
        hi = np.full(3, np.inf) if bbox_max is None else np.asarray(bbox_max, dtype=np.float64)
        for island in present:
            member = ordered == island
            pts = mesh.positions[mesh.faces[member].ravel()]
            inside = np.all(pts.min(axis=0) >= lo - 1e-8) and np.all(pts.max(axis=0) <= hi + 1e-8)
            if not inside:
                keep[member] = False
    if height_range is not None:
        z0, z1 = height_range
        for island in present:
            member = ordered == island
            centroid_z = float(mesh.positions[mesh.faces[member].ravel()][:, 2].mean())
            if centroid_z < z0 or centroid_z > z1:
                keep[member] = False
    return _take_faces(mesh, keep)


def island_ids_of_faces(faces: np.ndarray) -> np.ndarray:
    """Public alias of the pure connected-component splitter used by tests."""
    return island_ids(faces)


def select_bones(mesh: IngestMesh, bones: tuple[str, ...]) -> IngestMesh:
    """Keep triangles whose vertices are dominated by ``bones`` (group weight > 0.5).

    Names are exact after space restoration on the mesh side. ``Bip01 L Calf`` does
    not match ``Bip01_L_Calf`` in the request, and it does not match a different
    spacing or case.
    """
    if not bones:
        raise IngestError("by_bones requires a non-empty bones list")
    index = restored_index(mesh.bone_names)
    missing = [name for name in bones if name not in index]
    if missing:
        raise IngestError(
            "by_bones has no exact match for "
            + ", ".join(repr(n) for n in missing)
            + f" (mesh bones: {list(index)})"
        )
    include = np.zeros(len(mesh.bone_names), dtype=bool)
    for name in bones:
        include[index[name]] = True
    group = np.zeros(len(mesh.positions), dtype=np.float64)
    for slot in range(_MAX_INFLUENCES):
        group += mesh.weights[:, slot] * include[mesh.weight_bones[:, slot]]
    dominant = group > 0.5 + 1e-8
    keep = dominant[mesh.faces].all(axis=1)
    return _take_faces(mesh, keep)


def plane_origin(anchor: np.ndarray, normal: np.ndarray, offset: float) -> tuple[np.ndarray, np.ndarray]:
    """Point and unit normal of a joint-relative plane. ``offset`` is metres along ``normal``."""
    direction = np.asarray(normal, dtype=np.float64)
    length = float(np.linalg.norm(direction))
    if length < 1e-12:
        raise IngestError("plane_normal has zero length")
    unit = direction / length
    point = np.asarray(anchor, dtype=np.float64) + float(offset) * unit
    return point, unit


def plane_keep_mask(points: np.ndarray, anchor: np.ndarray, normal: np.ndarray, offset: float) -> np.ndarray:
    """True where ``points`` lie on the positive side of the joint plane (the plane included).

    The anchor is a skeleton joint, so translating that joint moves the cut. A constant
    world-Z test does not.
    """
    origin, unit = plane_origin(anchor, normal, offset)
    signed = (np.asarray(points, dtype=np.float64) - origin) @ unit
    return signed >= -1e-8


def select_plane(
    mesh: IngestMesh,
    anchor: np.ndarray,
    normal: np.ndarray,
    offset: float,
) -> IngestMesh:
    """Clip triangles to the positive half-space of a joint-relative plane (pure NumPy)."""
    origin, unit = plane_origin(anchor, normal, offset)
    signed = (mesh.positions - origin) @ unit
    return _bisect_triangles(mesh, signed)


def select_mask_file(mesh: IngestMesh, mask_file: str) -> IngestMesh:
    """Keep faces whose three vertices are listed in ``mask_file``.

    The file is either a ``.npy`` boolean/0-1 array of length ``V``, or a text
    file of vertex indices (one per line, optional weight ignored).
    """
    path = Path(mask_file)
    if not path.is_file():
        raise IngestError(
            f"mask file does not exist: {path}. Refusing to fabricate a vertex mask."
        )
    keep = _read_vertex_mask(path, len(mesh.positions))
    return _take_faces(mesh, keep[mesh.faces].all(axis=1))


def animated_world(bind_34: np.ndarray, animation_44: np.ndarray, point: np.ndarray) -> np.ndarray:
    """``A @ inv(M_bind) @ v`` for one rigid bone. Used to check the LBS identity."""
    local = np.linalg.inv(affine_4x4(bind_34)) @ np.array([point[0], point[1], point[2], 1.0], dtype=np.float64)
    world = np.asarray(animation_44, dtype=np.float64) @ local
    return world[:3]


def island_ids_bmesh(positions: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """BMesh connected shells. Imports ``bpy`` and ``bmesh`` only when called.

    Tests and headless ingest use :func:`island_ids` instead.
    """
    _bpy, bmesh = _import_bpy_bmesh()
    bm = bmesh.new()
    try:
        bm_verts = [bm.verts.new(tuple(map(float, p))) for p in np.asarray(positions)]
        bm.verts.ensure_lookup_table()
        bm_faces = []
        for tri in np.asarray(faces, dtype=np.int64):
            try:
                bm_faces.append(bm.faces.new([bm_verts[int(i)] for i in tri]))
            except ValueError:
                bm_faces.append(None)
        bm.faces.ensure_lookup_table()
        seen: set[int] = set()
        raw = np.full(len(faces), -1, dtype=np.int64)
        next_id = 0
        for fi, face in enumerate(bm_faces):
            if face is None or face.index in seen:
                continue
            stack = [face]
            seen.add(face.index)
            member = [fi]
            while stack:
                current = stack.pop()
                for edge in current.edges:
                    for other in edge.link_faces:
                        if other.index in seen:
                            continue
                        seen.add(other.index)
                        stack.append(other)
                        # bmesh face index matches creation order when every triangle was new.
                        member.append(other.index)
            for index in member:
                raw[index] = next_id
            next_id += 1
        if (raw < 0).any():
            raise IngestError("bmesh island walk did not cover every face")
        return raw
    finally:
        bm.free()


def bisect_plane_bmesh(
    positions: np.ndarray,
    faces: np.ndarray,
    plane_co: np.ndarray,
    plane_no: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Blender-only ``bmesh.ops.bisect_plane``. Keeps the positive side of ``plane_no``.

    Tests must not call this. Headless clipping is :func:`select_plane`.
    """
    _bpy, bmesh = _import_bpy_bmesh()
    bm = bmesh.new()
    try:
        bm_verts = [bm.verts.new(tuple(map(float, p))) for p in np.asarray(positions)]
        bm.verts.ensure_lookup_table()
        for tri in np.asarray(faces, dtype=np.int64):
            try:
                bm.faces.new([bm_verts[int(i)] for i in tri])
            except ValueError:
                continue
        geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
        bmesh.ops.bisect_plane(
            bm,
            geom=geom,
            dist=1e-6,
            plane_co=tuple(float(x) for x in np.asarray(plane_co, dtype=np.float64)),
            plane_no=tuple(float(x) for x in np.asarray(plane_no, dtype=np.float64)),
            clear_inner=True,
            clear_outer=False,
        )
        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        index = {v.index: i for i, v in enumerate(bm.verts)}
        out_pos = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
        out_faces = []
        for face in bm.faces:
            if len(face.verts) < 3:
                continue
            ids = [index[v.index] for v in face.verts]
            for k in range(1, len(ids) - 1):
                out_faces.append((ids[0], ids[k], ids[k + 1]))
        if not out_faces:
            raise IngestError("bmesh bisect removed every triangle")
        return out_pos.reshape(-1, 3), np.array(out_faces, dtype=np.int64)
    finally:
        bm.free()


def _import_bpy_bmesh():
    try:
        import bmesh
        import bpy
    except ImportError as exc:
        raise IngestError(
            "Blender bpy/bmesh island and bisect helpers run only inside Blender. "
            "Use island_ids, plane_keep_mask, and select_plane outside Blender."
        ) from exc
    return bpy, bmesh


def _bisect_triangles(mesh: IngestMesh, signed: np.ndarray) -> IngestMesh:
    eps = 1e-8
    positions = [p.copy() for p in mesh.positions]
    weight_bones = [row.copy() for row in mesh.weight_bones]
    weights = [row.copy() for row in mesh.weights]
    new_faces: list[list[int]] = []
    new_mat: list[int] = []
    new_uv: list[np.ndarray] = []
    new_n: list[np.ndarray] = []
    n_bones = len(mesh.bone_names)

    def dense_of(vertex: int) -> np.ndarray:
        dense = np.zeros(n_bones, dtype=np.float64)
        for bone, weight in zip(weight_bones[vertex], weights[vertex]):
            if weight > 0:
                dense[int(bone)] += float(weight)
        return dense

    def add_vertex(point: np.ndarray, dense: np.ndarray, uv: np.ndarray, normal: np.ndarray) -> int:
        top = np.argsort(-dense)[:_MAX_INFLUENCES]
        chosen = top[dense[top] > 0]
        if not len(chosen):
            raise IngestError("bisect created a vertex with no bone weight")
        w = dense[chosen]
        w = w / w.sum()
        ids_row = np.zeros(_MAX_INFLUENCES, dtype=np.int64)
        w_row = np.zeros(_MAX_INFLUENCES, dtype=np.float64)
        ids_row[: len(chosen)] = chosen
        w_row[: len(chosen)] = w
        positions.append(np.asarray(point, dtype=np.float64))
        weight_bones.append(ids_row)
        weights.append(w_row)
        return len(positions) - 1

    for fi, tri in enumerate(mesh.faces):
        d = signed[tri]
        inside = d >= -eps
        if inside.all():
            new_faces.append([int(x) for x in tri])
            new_mat.append(int(mesh.face_material[fi]))
            new_uv.append(mesh.loop_uv[fi].copy())
            new_n.append(mesh.loop_normal[fi].copy())
            continue
        if (~inside).all():
            continue
        poly: list[tuple] = []
        for i in range(3):
            j = (i + 1) % 3
            if inside[i]:
                poly.append(("v", i))
            if bool(inside[i]) != bool(inside[j]):
                denom = float(d[i] - d[j])
                if abs(denom) < 1e-15:
                    continue
                t = float(d[i] / denom)
                if 1e-8 < t < 1.0 - 1e-8:
                    poly.append(("e", i, j, t))
        if len(poly) < 3:
            continue
        corner_index: list[int] = []
        corner_uv: list[np.ndarray] = []
        corner_n: list[np.ndarray] = []
        for spec in poly:
            if spec[0] == "v":
                i = int(spec[1])
                corner_index.append(int(tri[i]))
                corner_uv.append(mesh.loop_uv[fi, i].copy())
                corner_n.append(mesh.loop_normal[fi, i].copy())
            else:
                _, i, j, t = spec
                point = (1.0 - t) * mesh.positions[tri[i]] + t * mesh.positions[tri[j]]
                dense = (1.0 - t) * dense_of(int(tri[i])) + t * dense_of(int(tri[j]))
                uv = (1.0 - t) * mesh.loop_uv[fi, i] + t * mesh.loop_uv[fi, j]
                normal = (1.0 - t) * mesh.loop_normal[fi, i] + t * mesh.loop_normal[fi, j]
                length = float(np.linalg.norm(normal))
                if length > 1e-12:
                    normal = normal / length
                corner_index.append(add_vertex(point, dense, uv, normal))
                corner_uv.append(uv)
                corner_n.append(normal)
        for k in range(1, len(corner_index) - 1):
            new_faces.append([corner_index[0], corner_index[k], corner_index[k + 1]])
            new_mat.append(int(mesh.face_material[fi]))
            new_uv.append(np.stack([corner_uv[0], corner_uv[k], corner_uv[k + 1]]))
            new_n.append(np.stack([corner_n[0], corner_n[k], corner_n[k + 1]]))
    if not new_faces:
        raise IngestError("by_plane removed every triangle")
    built = IngestMesh(
        positions=np.stack(positions),
        faces=np.array(new_faces, dtype=np.int64),
        face_material=np.array(new_mat, dtype=np.int64),
        loop_uv=np.stack(new_uv),
        loop_normal=np.stack(new_n),
        bone_names=list(mesh.bone_names),
        weight_bones=np.stack(weight_bones),
        weights=np.stack(weights),
        material_names=list(mesh.material_names),
        material_shaders=list(mesh.material_shaders),
    )
    used = np.zeros(len(built.positions), dtype=bool)
    used[built.faces.ravel()] = True
    return _take_faces(built, np.ones(len(built.faces), dtype=bool)) if used.all() else _compact_vertices(built)


def _compact_vertices(mesh: IngestMesh) -> IngestMesh:
    used = np.unique(mesh.faces.ravel())
    remap = np.full(len(mesh.positions), -1, dtype=np.int64)
    remap[used] = np.arange(len(used))
    return IngestMesh(
        positions=mesh.positions[used],
        faces=remap[mesh.faces],
        face_material=mesh.face_material,
        loop_uv=mesh.loop_uv,
        loop_normal=mesh.loop_normal,
        bone_names=list(mesh.bone_names),
        weight_bones=mesh.weight_bones[used],
        weights=mesh.weights[used],
        material_names=list(mesh.material_names),
        material_shaders=list(mesh.material_shaders),
    )


def _take_faces(mesh: IngestMesh, face_mask: np.ndarray) -> IngestMesh:
    mask = np.asarray(face_mask, dtype=bool)
    if mask.shape != (len(mesh.faces),):
        raise IngestError("face mask length does not match the mesh")
    if not np.any(mask):
        raise IngestError("selector removed every triangle")
    kept = IngestMesh(
        positions=mesh.positions,
        faces=mesh.faces[mask],
        face_material=mesh.face_material[mask],
        loop_uv=mesh.loop_uv[mask],
        loop_normal=mesh.loop_normal[mask],
        bone_names=list(mesh.bone_names),
        weight_bones=mesh.weight_bones,
        weights=mesh.weights,
        material_names=list(mesh.material_names),
        material_shaders=list(mesh.material_shaders),
    )
    return _compact_vertices(kept)


def _compact_materials(mesh: IngestMesh) -> IngestMesh:
    order: list[int] = []
    seen: set[int] = set()
    for mid in mesh.face_material.tolist():
        if mid not in seen:
            seen.add(int(mid))
            order.append(int(mid))
    remap = {old: new for new, old in enumerate(order)}
    names = [
        mesh.material_names[m] if m < len(mesh.material_names) else f"mat{m}"
        for m in order
    ]
    shaders = [
        mesh.material_shaders[m] if m < len(mesh.material_shaders) else ""
        for m in order
    ]
    return IngestMesh(
        positions=mesh.positions,
        faces=mesh.faces,
        face_material=np.array([remap[int(m)] for m in mesh.face_material], dtype=np.int64),
        loop_uv=mesh.loop_uv,
        loop_normal=mesh.loop_normal,
        bone_names=list(mesh.bone_names),
        weight_bones=mesh.weight_bones,
        weights=mesh.weights,
        material_names=names,
        material_shaders=shaders,
    )


def _used_bone_names(mesh: IngestMesh) -> tuple[str, ...]:
    used: list[str] = []
    seen: set[str] = set()
    index = restored_index(mesh.bone_names)
    inverse = {i: name for name, i in index.items()}
    for slot in range(_MAX_INFLUENCES):
        active = mesh.weights[:, slot] > 0
        for bone_i in np.unique(mesh.weight_bones[active, slot]):
            name = inverse[int(bone_i)]
            if name not in seen:
                seen.add(name)
                used.append(name)
    return tuple(used)


def _uv_bounds(loop_uv: np.ndarray) -> tuple[float, float, float, float] | None:
    if loop_uv.size == 0:
        return None
    data = loop_uv.reshape(-1, 2)
    return (
        round(float(data[:, 0].min()), 6),
        round(float(data[:, 1].min()), 6),
        round(float(data[:, 0].max()), 6),
        round(float(data[:, 1].max()), 6),
    )


def _read_vertex_mask(path: Path, count: int) -> np.ndarray:
    if path.suffix.lower() == ".npy":
        data = np.load(path)
        flat = np.asarray(data).reshape(-1)
        if flat.shape != (count,):
            raise IngestError(f"mask {path} has length {flat.shape[0]}, expected {count} vertices")
        return flat.astype(np.float64) > 0.5
    text = path.read_text(encoding="utf-8")
    keep = np.zeros(count, dtype=bool)
    found = False
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        token = line.split()[0]
        index = int(token)
        if index < 0 or index >= count:
            raise IngestError(f"mask {path} vertex {index} is outside 0..{count - 1}")
        keep[index] = True
        found = True
    if not found:
        raise IngestError(f"mask {path} does not list any vertices")
    return keep


def _common_pairs(donor_names: list[str], base_names: list[str]) -> list[tuple[int, int]]:
    donor_idx = restored_index(list(donor_names))
    base_idx = restored_index(list(base_names))
    pairs = []
    for name, i in donor_idx.items():
        j = base_idx.get(name)
        if j is not None:
            pairs.append((i, j))
    return pairs


def _flip_matrices(matrices: np.ndarray) -> np.ndarray:
    """180° about Z on bone axes and translation: ``R' = S R``, ``t' = S t``."""
    out = np.array(matrices, dtype=np.float64, copy=True)
    out[:, 0, :] *= -1.0
    out[:, 1, :] *= -1.0
    return out


def _frame_score(donor: np.ndarray, base: np.ndarray, pairs: list[tuple[int, int]], *, flip: bool) -> float:
    total = 0.0
    for i, j in pairs:
        block = _flip_matrices(donor[i : i + 1])[0] if flip else donor[i]
        total += float(np.linalg.norm(block[:, 3] - base[j, :, 3]))
        total += 0.25 * float(np.linalg.norm(block[:, :3] - base[j, :, :3]))
    return total


def _mesh_from_files(resolved: ResolvedDonor) -> tuple[IngestMesh, list[str], np.ndarray]:
    costume = _read_chr(resolved.chr_path)
    _assert_bone_and_skin_versions(costume, Path(resolved.chr_path), require_skin=True)
    try:
        skinned = from_chr(costume)
    except (AttributeError, TypeError, ValueError) as exc:
        raise IngestError(
            f"{resolved.chr_path} is missing skin or render streams required to ingest: {exc}"
        ) from exc
    names, shaders = _materials_from_mtl(Path(resolved.mtl_path) if resolved.mtl_path else None)
    if not names:
        names = list(skinned.material_names)
    # from_chr already returns skin-frame positions. SKIN_FRAME was applied to the
    # render normal stream inside from_chr; do not apply it again.
    mesh = IngestMesh(
        positions=skinned.positions,
        faces=skinned.faces,
        face_material=skinned.face_material,
        loop_uv=skinned.loop_uv,
        loop_normal=skinned.loop_normal,
        bone_names=list(skinned.bone_names),
        weight_bones=skinned.weight_bones,
        weights=skinned.weights,
        material_names=names,
        material_shaders=shaders,
    )
    bone_names, matrices = load_bind_matrices(resolved.chr_path)
    if bone_names != list(skinned.bone_names):
        raise IngestError(f"{resolved.chr_path} bone names disagree between the mesh and CompiledBones")
    return mesh, bone_names, matrices


def _materials_from_mtl(path: Path | None) -> tuple[list[str], list[str]]:
    if path is None or not path.is_file():
        return [], []
    try:
        material = parse_mtl(path)
    except (ET.ParseError, OSError) as exc:
        raise IngestError(f"MTL unreadable {path}: {exc}") from exc
    return [sub.name for sub in material.submaterials], [sub.shader for sub in material.submaterials]


def _collect_dds(mtl_path: Path | None, chr_path: Path, characters: Path) -> tuple[str, ...]:
    found: list[Path] = []
    if mtl_path is not None and mtl_path.is_file():
        try:
            root = ET.parse(mtl_path).getroot()
        except ET.ParseError as exc:
            raise IngestError(f"MTL XML parse error in {mtl_path}: {exc}") from exc
        for el in root.iter():
            if el.tag.lower() != "texture":
                continue
            attrs = {k.lower(): v for k, v in el.attrib.items()}
            raw = attrs.get("file")
            if not raw:
                continue
            resolved = _resolve_ref(mtl_path, raw, characters)
            if resolved is None:
                sibling = mtl_path.parent / Path(raw.replace("\\", "/")).name
                if sibling.is_file():
                    resolved = sibling
            if resolved is not None:
                found.append(resolved)
    if chr_path.parent.is_dir():
        found.extend(p for p in chr_path.parent.iterdir() if p.is_file() and p.suffix.lower() == ".dds")
    unique = sorted({p.resolve() for p in found if p.is_file()})
    return tuple(str(p) for p in unique)


def _mtl_from_chr_name(chr_path: Path, mtl_name: str | None, characters: Path) -> Path | None:
    if not mtl_name:
        return None
    raw = mtl_name.replace("\\", "/")
    if not raw.lower().endswith(".mtl"):
        raw = raw + ".mtl"
    found = _resolve_ref(chr_path, raw, characters)
    if found is not None:
        return found
    sibling = chr_path.parent / Path(raw).name
    if sibling.is_file():
        return sibling
    return None


def _cdf_model_material(path: Path) -> tuple[str | None, str | None, str | None]:
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as exc:
        return None, None, f"CDF XML parse error: {exc}"
    model = None
    for el in root.iter():
        if el.tag.lower().endswith("model"):
            model = el
            break
    if model is None:
        return None, None, "CDF has no Model element"
    attrs = {k.lower(): v for k, v in model.attrib.items()}
    return attrs.get("file") or None, attrs.get("material") or None, None


def _read_chr(path: str | Path) -> CostumeChr:
    src = Path(path)
    if not src.is_file():
        raise IngestError(
            f"donor .chr does not exist: {src}. Refusing to fabricate stock game data."
        )
    try:
        return CostumeChr.read_file(src)
    except OSError as exc:
        raise IngestError(f"could not read {src}: {exc}") from exc


def _assert_bone_and_skin_versions(costume: CostumeChr, path: Path, *, require_skin: bool) -> None:
    if costume.cf.version != FILE_VERSION:
        raise IngestError(f"{path} chunk file version is 0x{costume.cf.version:x}, expected 0x745")
    bones = costume.cf.by_type("CompiledBones")
    if not bones:
        raise IngestError(f"{path} has no CompiledBones chunk")
    for chunk in bones:
        if chunk.version != 0x801:
            raise IngestError(f"{path} CompiledBones version is 0x{chunk.version:x}, expected 0x801")
    skin = costume.cf.by_type("CompiledIntSkinVertices")
    if require_skin and not skin:
        raise IngestError(f"{path} has no CompiledIntSkinVertices chunk")
    for chunk in skin:
        if chunk.version != 0x801:
            raise IngestError(
                f"{path} CompiledIntSkinVertices version is 0x{chunk.version:x}, expected 0x801"
            )


def _require_dir(path: str | Path) -> Path:
    root = Path(path)
    if not root.exists():
        raise IngestError(
            f"client root does not exist: {root}. "
            "Pass the unpacked 1.2 or aaclassic directory. Refusing to fabricate stock game data."
        )
    if not root.is_dir():
        raise IngestError(f"client root is not a directory: {root}")
    return root


def _require_characters(root: Path) -> Path:
    characters = _characters_dir(root)
    if characters is None:
        raise IngestError(
            f"no objects/characters tree under {root}. "
            "Expected game/objects/characters/<race>/<gender>/. "
            "Refusing to fabricate stock game data."
        )
    return characters


def _race_of(variant: str) -> str:
    race, sep, gender = variant.partition("_")
    if not sep or race not in RACES or gender not in GENDERS:
        raise IngestError(f"variant must look like nu_f or fe_m, got {variant!r}")
    return race


def _variant_dir(root: Path, characters: Path, variant: str) -> Path:
    race, _, gender = variant.partition("_")
    if race not in RACES or gender not in GENDERS:
        raise IngestError(f"variant must look like nu_f or fe_m, got {variant!r}")
    return characters / RACES[race] / GENDERS[gender]


def _resolve_base(root: Path, characters: Path, variant: str, override: str | Path | None) -> Path:
    if override is not None:
        path = Path(override)
        if not path.is_file():
            raise IngestError(
                f"base skeleton does not exist: {path}. Refusing to fabricate stock game data."
            )
        return path
    variant_dir = _variant_dir(root, characters, variant)
    candidate = variant_dir / "nude" / f"{variant}_base.chr"
    if not candidate.is_file():
        raise IngestError(
            f"missing {variant}_base.chr at {candidate}. "
            "Pass base_chr= or unpack the client nude skeleton. "
            "Refusing to fabricate stock game data."
        )
    return candidate


def _locate_asset(asset: str, root: Path, characters: Path, variant_dir: Path) -> Path | None:
    text = asset.replace("\\", "/").strip()
    if not text:
        return None
    given = Path(text)
    if given.is_absolute():
        return given if given.is_file() else None
    rel = text.lstrip("/")
    without_game = rel[5:] if rel.lower().startswith("game/") else rel
    candidates = [
        root / rel,
        root / without_game,
        root / "game" / without_game,
        characters / rel,
        characters / without_game,
        variant_dir / rel,
        variant_dir / without_game,
        variant_dir / Path(rel).name,
    ]
    seen: set[Path] = set()
    for cand in candidates:
        resolved = cand.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        if resolved.is_file():
            return resolved
    return None


__all__ = [
    "BindNormalization",
    "IngestError",
    "IngestMesh",
    "IngestedPart",
    "ResolvedDonor",
    "affine_4x4",
    "align_to_skin_frame",
    "animated_world",
    "apply_selector",
    "bisect_plane_bmesh",
    "compose_bind_delta",
    "ingest",
    "ingest_mesh",
    "ingest_part",
    "island_ids",
    "island_ids_bmesh",
    "island_ids_of_faces",
    "load_bind_matrices",
    "normalize_bind_pose",
    "plane_keep_mask",
    "plane_origin",
    "read_mtl_name",
    "resolve_donor",
    "restore_bone_name",
    "restored_index",
    "select_bones",
    "select_islands",
    "select_mask_file",
    "select_plane",
    "strip_humanskin",
    "transform_points",
    "translation_delta",
]
