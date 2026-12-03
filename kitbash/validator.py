"""Pre-flight gate for a kitbash export.

:func:`preflight` returns a :class:`kitbash.ir.ValidationReport`. Must-rule
failures are errors. The Should thresholds from the roadmap stay warnings:

- LOD0 above 9,500 triangles, and LOD0 above the 12,000 soft cap (rule M5)
- neck-ring drift above 0.5 mm (rule M8)
- any bone influence still inside ``(0, 0.004)`` (rule S6)
- specular outside the stock norm (median above 0.35, 95th percentile at or
  above 0.35, R/G correlation below 0.96, tint above 0.2; rules T9–T11)

A Must check whose input was not supplied records an error. It does not pass
quietly. Bake and mesh numbers come from the dataclasses below; this module
does not open pak files or Blender.

:data:`RULE_COVERAGE` maps every gated rule id onto the function that evaluates
it. Wave 3 can paste the map into the review packet.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Callable

from aacm.chunkfile import FILE_VERSION
from aacm.db12 import MODEL_IDS
from aacm.dds import DIFFUSE, ICON, NORMAL, SPECULAR
from aacm.targets import GENDERS, RACES

from kitbash.ir import (
    MIN_ITEM_ID,
    VARIANTS_BLOCKED_ON_12,
    ValidationIssue,
    ValidationReport,
    variants_for,
)
from kitbash.materials import (
    AAC_ONLY_GENMASK_BITS,
    TESSELLATION_AAC,
    costume_texture_path,
    gender_folder,
)
from kitbash.recipe import KitbashSpec

BONE_CHUNK_VERSION = 0x801
SKIN_CHUNK_VERSION = 0x801
POST_SPLIT_VERTEX_LIMIT = 65_535
LOD0_TARGET_TRIS = 9_500
LOD0_SOFT_CAP_TRIS = 12_000
NECK_DRIFT_WARN_MM = 0.5
SUB_WEIGHT = 0.004
BIND_POSE_ATOL_M = 2e-5  # CostumeChr.check atol cited by kitbash.ir
HEEL_ATOL_M = 0.0005  # 0.5 mm, the roadmap's stated drift tolerance
SPECULAR_MEDIAN_WARN = 0.35
SPECULAR_P95_WARN = 0.35
SPECULAR_RG_MIN = 0.96
SPECULAR_TINT_WARN = 0.2
SPLIT_GLOSS_BIT = 0x8
DETAIL_NO_HEADWEAR = 0xE000
ROOT_BONE = "Bip01"
_FINGERLESS_FEMALES = frozenset({"nu_f", "el_f", "ha_f"})
_SLOT_ORDER = ("cos", "skin", "fur", "cos2", "metal", "glass", "cut", "layered")
_ALLOWED_SHADERS_12 = frozenset({"illum", "cloth", "humanskin", "metal", "glass", "cut"})
_ALLOWED_SHADERS_AAC = _ALLOWED_SHADERS_12 | {"layeredmaterial"}


class _MissingType:
    def __repr__(self) -> str:
        return "MISSING"


MISSING: Any = _MissingType()


@dataclass(frozen=True)
class MeshReport:
    """Per-variant mesh facts the baker and the rig pass already measured.

    Leave a field as :data:`MISSING` when that measurement was not run. Preflight
    then errors on every Must rule that needed it. ``lod1_mtl_name`` and
    ``lod2_mtl_name`` default to ``None``, which means those LODs were not built.
    ``neck_drift_mm`` defaults to ``None``: neck drift is a Should check.
    """

    triangle_count: Any = MISSING
    post_split_vertex_count: Any = MISSING
    material_slot_count: Any = MISSING
    bone_names: Any = MISSING
    used_bone_names: Any = MISSING
    max_influences: Any = MISSING
    unweighted_vertices: Any = MISSING
    nonunit_weight_vertices: Any = MISSING
    sub_004_influences: Any = MISSING
    root_weighted_vertices: Any = MISSING
    weights_by_index_only: Any = MISSING
    bind_pose_max_delta_m: Any = MISSING
    rope_conflicts: Any = MISSING
    base_bone_names: Any = MISSING
    inward_face_count: Any = MISSING
    flipped_uv_count: Any = MISSING
    file_version: Any = MISSING
    bone_chunk_version: Any = MISSING
    skin_chunk_version: Any = MISSING
    mtl_name: Any = MISSING
    chr_path: Any = MISSING
    mtl_path: Any = MISSING
    uv_signature: Any = MISSING
    includes_nude_base: Any = MISSING
    single_mesh: Any = MISSING
    skin_tri_count: Any = MISSING
    heel_offset_height: Any = MISSING
    sole_z: Any = MISSING
    alpha_cutout_excluded_from_bvh: Any = MISSING
    neck_drift_mm: Any = None
    lod1_mtl_name: str | None = None
    lod2_mtl_name: str | None = None


@dataclass(frozen=True)
class MaterialSlotInfo:
    name: str
    shader: str
    genmask: int
    textures: tuple[tuple[str, str], ...] = ()
    is_skin: bool = False


@dataclass(frozen=True)
class MaterialReport:
    """Submaterials in the order the mesh subsets will bind."""

    slots: Any = MISSING
    attrs_preserved: Any = MISSING


@dataclass(frozen=True)
class MapInfo:
    """One baked texture. Colour and specular stats are required on the maps that use them."""

    width: Any = MISSING
    height: Any = MISSING
    mips: Any = MISSING
    fourcc: Any = MISSING
    srgb: Any = MISSING
    path: Any = MISSING
    alpha_one_bit: Any = MISSING
    mips_renormalized: Any = MISSING
    median_luma: Any = MISSING
    p95_luma: Any = MISSING
    rg_correlation: Any = MISSING
    tint: Any = MISSING
    cry_flags: Any = MISSING


@dataclass(frozen=True)
class TextureSet:
    """Gender sheet: ``_df``, ``_ddn``, and ``_sp``."""

    diffuse: MapInfo = MapInfo()
    normal: MapInfo = MapInfo()
    specular: MapInfo = MapInfo()


@dataclass(frozen=True)
class BakeReport:
    """Bake-output facts that are not stored on the texture header."""

    two_pass_normals: Any = MISSING
    mikkt_tangents_in_chr: Any = MISSING
    normal_polarity: Any = MISSING
    y_minus_corrected: Any = MISSING
    aspect_distorted: Any = MISSING


@dataclass(frozen=True)
class DatabaseReport:
    """Rows the database packager is about to write. Ids match :class:`~kitbash.recipe.KitbashSpec`."""

    item_id: Any = MISSING
    armor_asset_id: Any = MISSING
    icon_id_f: Any = MISSING
    icon_id_m: Any = MISSING
    item_asset_id_start: Any = MISSING
    category_id: Any = MISSING
    slot_type_id: Any = MISSING
    type_id: Any = MISSING
    skin_kind_id: Any = MISSING
    char_gender_id: Any = MISSING
    model_ids: Any = MISSING
    detail_by_variant: Any = MISSING
    heel_by_variant: Any = MISSING
    deletes_before_insert: Any = MISSING
    writes_server_sqlite: Any = MISSING
    writes_client_sqlite: Any = MISSING
    neutral_json: Any = MISSING
    neutral_csv: Any = MISSING
    icon_width: Any = MISSING
    icon_height: Any = MISSING
    icon_fourcc: Any = MISSING
    icon_mips: Any = MISSING
    localized_name: Any = MISSING
    localized_description: Any = MISSING
    temper_forbidden: Any = MISSING


class _Ctx:
    def __init__(
        self,
        spec: KitbashSpec,
        meshes: Mapping[str, MeshReport],
        materials: Mapping[str, MaterialReport],
        textures: Mapping[str, TextureSet],
        bakes: Mapping[str, BakeReport],
        database: DatabaseReport | None,
    ) -> None:
        self.spec = spec
        self.meshes = meshes
        self.materials = materials
        self.textures = textures
        self.bakes = bakes
        self.database = database
        self.errors: list[ValidationIssue] = []
        self.warnings: list[ValidationIssue] = []

    def err(self, rule: str, message: str, scope: str = "") -> None:
        self.errors.append(ValidationIssue("error", rule, message, scope))

    def warn(self, rule: str, message: str, scope: str = "") -> None:
        self.warnings.append(ValidationIssue("warning", rule, message, scope))


def preflight(
    spec: KitbashSpec,
    meshes: Mapping[str, MeshReport] | None = None,
    materials: Mapping[str, MaterialReport] | None = None,
    textures: Mapping[str, TextureSet] | None = None,
    bakes: Mapping[str, BakeReport] | None = None,
    database: DatabaseReport | None = None,
) -> ValidationReport:
    """Run every gated Must rule and the Should warnings.

    ``meshes``, ``materials``, and ``textures`` are keyed by variant prefix
    (``nu_f``) except ``textures`` and ``bakes``, which are keyed by gender
    (``f`` or ``m``) because a gender shares one sheet.
    """
    if not isinstance(spec, KitbashSpec):
        raise TypeError(f"spec must be a KitbashSpec, got {type(spec).__name__}")
    ctx = _Ctx(
        spec,
        dict(meshes or {}),
        dict(materials or {}),
        dict(textures or {}),
        dict(bakes or {}),
        database,
    )
    for rule_id, fn in RULE_COVERAGE.items():
        fn(ctx)
    check_triangle_budget(ctx)
    check_neck_drift(ctx)
    return ValidationReport(tuple(ctx.errors), tuple(ctx.warnings))


def _active_variants(ctx: _Ctx) -> tuple[str, ...]:
    """Variants this client is allowed to build. 1.2 Dwarf/Warborn are reported by R2 only."""
    blocked = ctx.spec.target_client == "1.2"
    return tuple(
        variant
        for variant in ctx.spec.variants
        if not (blocked and variant in VARIANTS_BLOCKED_ON_12)
    )


def _genders(ctx: _Ctx) -> tuple[str, ...]:
    return ctx.spec.genders


def _mesh(ctx: _Ctx, variant: str, rule: str) -> MeshReport | None:
    mesh = ctx.meshes.get(variant)
    if mesh is None:
        ctx.err(rule, f"{rule}: missing MeshReport for variant {variant}", variant)
        return None
    return mesh


def _material(ctx: _Ctx, variant: str, rule: str) -> MaterialReport | None:
    report = ctx.materials.get(variant)
    if report is None:
        ctx.err(rule, f"{rule}: missing MaterialReport for variant {variant}", variant)
        return None
    return report


def _slots(ctx: _Ctx, variant: str, rule: str) -> tuple[MaterialSlotInfo, ...] | None:
    report = _material(ctx, variant, rule)
    if report is None:
        return None
    slots = report.slots
    if slots is MISSING:
        ctx.err(rule, f"{rule}: material slots were not provided for {variant}", variant)
        return None
    if not isinstance(slots, tuple) or any(not isinstance(slot, MaterialSlotInfo) for slot in slots):
        ctx.err(rule, f"{rule}: material slots for {variant} must be a tuple of MaterialSlotInfo", variant)
        return None
    return slots


def _texture_set(ctx: _Ctx, gender: str, rule: str) -> TextureSet | None:
    sheet = ctx.textures.get(gender)
    if sheet is None:
        ctx.err(rule, f"{rule}: missing TextureSet for gender {gender}", f"gender:{gender}")
        return None
    return sheet


def _bake(ctx: _Ctx, gender: str, rule: str) -> BakeReport | None:
    report = ctx.bakes.get(gender)
    if report is None:
        ctx.err(rule, f"{rule}: missing BakeReport for gender {gender}", f"gender:{gender}")
        return None
    return report


def _require(ctx: _Ctx, rule: str, scope: str, value: Any, label: str) -> tuple[bool, Any]:
    if value is MISSING:
        ctx.err(rule, f"{rule}: {label} was not provided", scope)
        return False, None
    return True, value


def _require_int(ctx: _Ctx, rule: str, scope: str, value: Any, label: str) -> tuple[bool, int | None]:
    ok, got = _require(ctx, rule, scope, value, label)
    if not ok:
        return False, None
    if isinstance(got, bool) or not isinstance(got, int):
        ctx.err(rule, f"{rule}: {label} must be an integer, got {got!r}", scope)
        return False, None
    return True, got


def _require_number(ctx: _Ctx, rule: str, scope: str, value: Any, label: str) -> tuple[bool, float | None]:
    ok, got = _require(ctx, rule, scope, value, label)
    if not ok:
        return False, None
    if isinstance(got, bool) or not isinstance(got, (int, float)):
        ctx.err(rule, f"{rule}: {label} must be a number, got {got!r}", scope)
        return False, None
    return True, float(got)


def _require_bool(ctx: _Ctx, rule: str, scope: str, value: Any, label: str) -> tuple[bool, bool | None]:
    ok, got = _require(ctx, rule, scope, value, label)
    if not ok:
        return False, None
    if not isinstance(got, bool):
        ctx.err(rule, f"{rule}: {label} must be a boolean, got {got!r}", scope)
        return False, None
    return True, got


def _strings(ctx: _Ctx, rule: str, scope: str, value: Any, label: str) -> tuple[str, ...] | None:
    ok, got = _require(ctx, rule, scope, value, label)
    if not ok:
        return None
    if not isinstance(got, tuple) or any(not isinstance(item, str) for item in got):
        ctx.err(rule, f"{rule}: {label} must be a tuple of strings", scope)
        return None
    return got


def _variant_gender(variant: str) -> str:
    return variant.rsplit("_", 1)[-1]


def _has_headwear(ctx: _Ctx) -> bool:
    return any(part.slot == "hm" for part in ctx.spec.parts)


def _chr_suffix(variant: str, code: str) -> str:
    race, gender = variant.split("_", 1)
    return (
        f"characters/{RACES[race]}/{GENDERS[gender]}/costume/"
        f"{variant}_{code}/{variant}_{code}.chr"
    )


def _mtl_suffix(variant: str, code: str) -> str:
    return _chr_suffix(variant, code)[:-4] + ".mtl"


def _expected_mtl_name(variant: str, code: str) -> str:
    return f"{variant}_{code}"


def _skin_slot(slot: MaterialSlotInfo) -> bool:
    return slot.is_skin or slot.shader.lower() == "humanskin"


def _texture_file(slot: MaterialSlotInfo, kinds: frozenset[str]) -> str | None:
    for map_name, path in slot.textures:
        if map_name.strip().lower() in kinds:
            return path
    return None


def _is_aac_extra_bone(name: str) -> bool:
    return (
        name.startswith("bone_cover_fl_")
        or name.startswith("ropeTail01_")
        or name.startswith("ropeAccArm01_")
        or name.startswith("ropeHair16_")
    )


def _is_extra_finger(name: str) -> bool:
    if "Finger4" in name or "Finger42" in name:
        return True
    # Finger02..Finger42, and the short Finger2 / Finger3 forms.
    digits = "".join(ch for ch in name if ch.isdigit())
    return "Finger" in name and digits not in ("", "0", "1", "01")


def _database(ctx: _Ctx, rule: str) -> DatabaseReport | None:
    if ctx.database is None:
        ctx.err(rule, f"{rule}: database report was not provided", "database")
        return None
    return ctx.database


def check_f1(ctx: _Ctx) -> None:
    """F1: costume code is lowercase ``sk_*``."""
    code = ctx.spec.costume_code
    if not isinstance(code, str) or not re.fullmatch(r"sk_[a-z0-9_]+", code):
        ctx.err("F1", f"F1: costume_code must be lowercase sk_*, got {code!r}", "project")


def check_f2(ctx: _Ctx) -> None:
    """F2: costume meshes are CryEngine 0x745 with 0x801 bone and skin chunks."""
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, "F2")
        if mesh is None:
            continue
        ok_file, file_version = _require_int(ctx, "F2", variant, mesh.file_version, "file_version")
        ok_bone, bone_version = _require_int(ctx, "F2", variant, mesh.bone_chunk_version, "bone_chunk_version")
        ok_skin, skin_version = _require_int(ctx, "F2", variant, mesh.skin_chunk_version, "skin_chunk_version")
        if ok_file and file_version != FILE_VERSION:
            ctx.err("F2", f"F2: {variant} file version is {file_version:#x}, required {FILE_VERSION:#x}", variant)
        if ok_bone and bone_version != BONE_CHUNK_VERSION:
            ctx.err(
                "F2",
                f"F2: {variant} CompiledBones version is {bone_version:#x}, required {BONE_CHUNK_VERSION:#x}",
                variant,
            )
        if ok_skin and skin_version != SKIN_CHUNK_VERSION:
            ctx.err(
                "F2",
                f"F2: {variant} IntSkinVertices version is {skin_version:#x}, required {SKIN_CHUNK_VERSION:#x}",
                variant,
            )


def check_f3(ctx: _Ctx) -> None:
    """F3: files live under ``characters/<race>/<gender>/costume/<variant>_<code>/``."""
    code = ctx.spec.costume_code
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, "F3")
        if mesh is None:
            continue
        ok_chr, chr_path = _require(ctx, "F3", variant, mesh.chr_path, "chr_path")
        ok_mtl, mtl_path = _require(ctx, "F3", variant, mesh.mtl_path, "mtl_path")
        if ok_chr and (not isinstance(chr_path, str) or not chr_path.replace("\\", "/").endswith(_chr_suffix(variant, code))):
            ctx.err(
                "F3",
                f"F3: {variant} chr path {chr_path!r} must end with {_chr_suffix(variant, code)!r}",
                variant,
            )
        if ok_mtl and (not isinstance(mtl_path, str) or not mtl_path.replace("\\", "/").endswith(_mtl_suffix(variant, code))):
            ctx.err(
                "F3",
                f"F3: {variant} mtl path {mtl_path!r} must end with {_mtl_suffix(variant, code)!r}",
                variant,
            )


def check_f4(ctx: _Ctx) -> None:
    """F4: each gender sheet has diffuse, normal, and specular files."""
    code = ctx.spec.costume_code
    for gender in _genders(ctx):
        sheet = _texture_set(ctx, gender, "F4")
        if sheet is None:
            continue
        for label, info, suffix in (
            ("diffuse", sheet.diffuse, "df"),
            ("normal", sheet.normal, "ddn"),
            ("specular", sheet.specular, "sp"),
        ):
            ok, path = _require(ctx, "F4", f"gender:{gender}", info.path, f"{label} path")
            expected = costume_texture_path(gender, code, suffix)
            if ok and path != expected:
                ctx.err(
                    "F4",
                    f"F4: {gender} {label} path {path!r} must be {expected!r}",
                    f"gender:{gender}",
                )


def check_f5(ctx: _Ctx) -> None:
    """F5: MtlName on LOD0 and on any built LOD is ``<variant>_<code>``."""
    code = ctx.spec.costume_code
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, "F5")
        if mesh is None:
            continue
        expected = _expected_mtl_name(variant, code)
        ok, name = _require(ctx, "F5", variant, mesh.mtl_name, "mtl_name")
        if ok and name != expected:
            ctx.err("F5", f"F5: {variant} MtlName is {name!r}, required {expected!r}", variant)
        for label, lod_name in (("LOD1", mesh.lod1_mtl_name), ("LOD2", mesh.lod2_mtl_name)):
            if lod_name is None:
                continue
            if lod_name != expected:
                ctx.err("F5", f"F5: {variant} {label} MtlName is {lod_name!r}, required {expected!r}", variant)


def check_f6(ctx: _Ctx) -> None:
    """F6: every race of a gender points at that gender's one ``nuian/<gender>/costume`` sheet."""
    code = ctx.spec.costume_code
    for variant in _active_variants(ctx):
        gender = _variant_gender(variant)
        slots = _slots(ctx, variant, "F6")
        if slots is None:
            continue
        for slot in slots:
            if _skin_slot(slot):
                continue
            for map_name, kind in (("diffuse", "df"), ("normalmap", "ddn"), ("bumpmap", "ddn"), ("specular", "sp")):
                path = _texture_file(slot, frozenset({map_name}))
                if path is None:
                    continue
                expected = costume_texture_path(gender, code, kind)
                if path != expected:
                    ctx.err(
                        "F6",
                        f"F6: {variant} slot {slot.name!r} {map_name} is {path!r}, required {expected!r}",
                        variant,
                    )


def check_s1(ctx: _Ctx) -> None:
    """S1: bone names use CryEngine spaces, not importer underscores (``Bip01 L Thigh``)."""
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, "S1")
        if mesh is None:
            continue
        names = _strings(ctx, "S1", variant, mesh.bone_names, "bone_names")
        if names is None:
            continue
        bad = [name for name in names if "Bip01_" in name]
        if bad:
            ctx.err("S1", f"S1: {variant} bone names still use importer underscores: {bad}", variant)


def check_s2(ctx: _Ctx) -> None:
    """S2: every weighted bone is a member of the target base skeleton, exact name and case."""
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, "S2")
        if mesh is None:
            continue
        used = _strings(ctx, "S2", variant, mesh.used_bone_names, "used_bone_names")
        base = _strings(ctx, "S2", variant, mesh.base_bone_names, "base_bone_names")
        if used is None or base is None:
            continue
        missing = [name for name in used if name not in set(base)]
        if missing:
            ctx.err(
                "S2",
                f"S2: {variant} bones are not in the {ctx.spec.target_client} base skeleton: {missing}",
                variant,
            )


def check_s3(ctx: _Ctx) -> None:
    """S3: the root bone ``Bip01`` carries no weight."""
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, "S3")
        if mesh is None:
            continue
        ok, count = _require_int(ctx, "S3", variant, mesh.root_weighted_vertices, "root_weighted_vertices")
        used = _strings(ctx, "S3", variant, mesh.used_bone_names, "used_bone_names")
        if ok and count > 0:
            ctx.err("S3", f"S3: {variant} has {count} vertices weighted to root bone {ROOT_BONE}", variant)
        if used is not None and ROOT_BONE in used:
            ctx.err("S3", f"S3: {variant} lists root bone {ROOT_BONE} among weighted bones", variant)


def check_s4(ctx: _Ctx) -> None:
    """S4: at most four influences per vertex."""
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, "S4")
        if mesh is None:
            continue
        ok, count = _require_int(ctx, "S4", variant, mesh.max_influences, "max_influences")
        if ok and count > 4:
            ctx.err("S4", f"S4: {variant} has a vertex with {count} influences; the cap is 4", variant)


def check_s5(ctx: _Ctx) -> None:
    """S5: every vertex has a non-zero weight sum of 1."""
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, "S5")
        if mesh is None:
            continue
        ok_zero, unweighted = _require_int(ctx, "S5", variant, mesh.unweighted_vertices, "unweighted_vertices")
        ok_unit, nonunit = _require_int(ctx, "S5", variant, mesh.nonunit_weight_vertices, "nonunit_weight_vertices")
        if ok_zero and unweighted > 0:
            ctx.err("S5", f"S5: {variant} has {unweighted} unweighted vertices", variant)
        if ok_unit and nonunit > 0:
            ctx.err("S5", f"S5: {variant} has {nonunit} vertices whose weights do not sum to 1", variant)


def check_s6(ctx: _Ctx) -> None:
    """S6: influences below 0.004 must not survive. Any that remain are a warning."""
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, "S6")
        if mesh is None:
            continue
        ok, count = _require_int(ctx, "S6", variant, mesh.sub_004_influences, "sub_004_influences")
        if ok and count > 0:
            ctx.warn(
                "S6",
                f"S6: {variant} still has {count} bone influences below {SUB_WEIGHT}",
                variant,
            )


def check_s7(ctx: _Ctx) -> None:
    """S7: the merged mesh shares the base bind pose (delta within CostumeChr.check atol)."""
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, "S7")
        if mesh is None:
            continue
        ok, delta = _require_number(ctx, "S7", variant, mesh.bind_pose_max_delta_m, "bind_pose_max_delta_m")
        if ok and abs(delta) > BIND_POSE_ATOL_M:
            ctx.err(
                "S7",
                f"S7: {variant} bind-pose delta {delta} m exceeds {BIND_POSE_ATOL_M} m",
                variant,
            )


def check_s8(ctx: _Ctx) -> None:
    """S8: weights address bones by exact name, and every used name is in the mesh bone list."""
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, "S8")
        if mesh is None:
            continue
        ok, by_index = _require_bool(ctx, "S8", variant, mesh.weights_by_index_only, "weights_by_index_only")
        if ok and by_index:
            ctx.err("S8", f"S8: {variant} weights are stored by bone index instead of bone name", variant)
        names = _strings(ctx, "S8", variant, mesh.bone_names, "bone_names")
        used = _strings(ctx, "S8", variant, mesh.used_bone_names, "used_bone_names")
        if names is None or used is None:
            continue
        unknown = [name for name in used if name not in set(names)]
        if unknown:
            ctx.err("S8", f"S8: {variant} weights name bones missing from the mesh bone list: {unknown}", variant)


def check_s9(ctx: _Ctx) -> None:
    """S9: two donors must not weight overlapping cloth to the same rope chain."""
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, "S9")
        if mesh is None:
            continue
        conflicts = _strings(ctx, "S9", variant, mesh.rope_conflicts, "rope_conflicts")
        if conflicts is None:
            continue
        if conflicts:
            ctx.err(
                "S9",
                f"S9: {variant} rope chains are weighted by more than one donor: {list(conflicts)}",
                variant,
            )


def check_s10(ctx: _Ctx) -> None:
    """S10: on 1.2, AAClassic-only bones and extra female finger bones are remapped away."""
    if ctx.spec.target_client != "1.2":
        return
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, "S10")
        if mesh is None:
            continue
        used = _strings(ctx, "S10", variant, mesh.used_bone_names, "used_bone_names")
        base = _strings(ctx, "S10", variant, mesh.base_bone_names, "base_bone_names")
        if used is None or base is None:
            continue
        base_set = set(base)
        extras = [name for name in used if _is_aac_extra_bone(name) and name not in base_set]
        if extras:
            ctx.err(
                "S10",
                f"S10: {variant} still weights AAClassic-only bones that 1.2 must remap: {extras}",
                variant,
            )
        if variant in _FINGERLESS_FEMALES:
            fingers = [name for name in used if _is_extra_finger(name) and name not in base_set]
            if fingers:
                ctx.err(
                    "S10",
                    f"S10: {variant} still weights finger bones this skeleton does not have: {fingers}",
                    variant,
                )


def check_m1(ctx: _Ctx) -> None:
    """M1: each race/gender has its own body-fitted mesh."""
    seen: dict[str, str] = {}
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, "M1")
        if mesh is None:
            continue
        ok, path = _require(ctx, "M1", variant, mesh.chr_path, "chr_path")
        if not ok or not isinstance(path, str):
            continue
        previous = seen.get(path)
        if previous is not None:
            ctx.err("M1", f"M1: {variant} reuses {previous}'s mesh {path!r}", variant)
        else:
            seen[path] = variant


def check_m2(ctx: _Ctx) -> None:
    """M2: the nude base body is the skin layer under the costume."""
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, "M2")
        if mesh is None:
            continue
        ok, flag = _require_bool(ctx, "M2", variant, mesh.includes_nude_base, "includes_nude_base")
        if ok and not flag:
            ctx.err("M2", f"M2: {variant} was built without <race>_<gender>_nude.chr as the skin layer", variant)


def check_m3(ctx: _Ctx) -> None:
    """M3: each variant exports one merged costume mesh with at least one triangle."""
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, "M3")
        if mesh is None:
            continue
        ok_single, single = _require_bool(ctx, "M3", variant, mesh.single_mesh, "single_mesh")
        ok_tris, tris = _require_int(ctx, "M3", variant, mesh.triangle_count, "triangle_count")
        if ok_single and not single:
            ctx.err("M3", f"M3: {variant} is still split into equipment pieces instead of one costume mesh", variant)
        if ok_tris and tris <= 0:
            ctx.err("M3", f"M3: {variant} has no triangles", variant)


def check_m4(ctx: _Ctx) -> None:
    """M4: post-UV and hard-edge split vertex count is at most 65,535."""
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, "M4")
        if mesh is None:
            continue
        ok, count = _require_int(ctx, "M4", variant, mesh.post_split_vertex_count, "post_split_vertex_count")
        if not ok or count is None:
            continue
        if count > POST_SPLIT_VERTEX_LIMIT:
            ctx.err(
                "M4",
                f"M4: {variant} has {count} post-split vertices; the 16-bit limit is {POST_SPLIT_VERTEX_LIMIT}",
                variant,
            )
        elif count < 0:
            ctx.err("M4", f"M4: {variant} post-split vertex count is {count}", variant)


def check_triangle_budget(ctx: _Ctx) -> None:
    """M5 Should: LOD0 above 9,500 triangles, and above the 12,000 soft cap, both warn."""
    for variant in _active_variants(ctx):
        mesh = ctx.meshes.get(variant)
        if mesh is None or mesh.triangle_count is MISSING:
            continue
        if isinstance(mesh.triangle_count, bool) or not isinstance(mesh.triangle_count, int):
            continue
        count = mesh.triangle_count
        if count > LOD0_TARGET_TRIS:
            ctx.warn(
                "M5",
                f"M5: {variant} LOD0 has {count} triangles, above the 9,500 target band",
                variant,
            )
        if count > LOD0_SOFT_CAP_TRIS:
            ctx.warn(
                "M5",
                f"M5: {variant} LOD0 has {count} triangles, above the 12,000 soft cap",
                variant,
            )


def check_m6(ctx: _Ctx) -> None:
    """M6: races of one gender share identical UV coordinates."""
    _check_shared_uvs(ctx, "M6")


def check_m7(ctx: _Ctx) -> None:
    """M7: the item is slot 31, a full costume that replaces the body from the neck down."""
    database = _database(ctx, "M7")
    if database is None:
        return
    ok, slot = _require_int(ctx, "M7", "database", database.slot_type_id, "slot_type_id")
    if ok and slot != 31:
        ctx.err("M7", f"M7: slot_type_id is {slot}, required 31 (full costume)", "database")


def check_neck_drift(ctx: _Ctx) -> None:
    """M8 Should: neck-ring drift above 0.5 mm warns. An unmeasured ring does not fail the build."""
    for variant in _active_variants(ctx):
        mesh = ctx.meshes.get(variant)
        if mesh is None or mesh.neck_drift_mm is None or mesh.neck_drift_mm is MISSING:
            continue
        if isinstance(mesh.neck_drift_mm, bool) or not isinstance(mesh.neck_drift_mm, (int, float)):
            ctx.warn("M8", f"M8: {variant} neck_drift_mm is not a number ({mesh.neck_drift_mm!r})", variant)
            continue
        if float(mesh.neck_drift_mm) > NECK_DRIFT_WARN_MM:
            ctx.warn(
                "M8",
                f"M8: {variant} neck-ring drift is {mesh.neck_drift_mm} mm, above {NECK_DRIFT_WARN_MM} mm",
                variant,
            )


def check_m10(ctx: _Ctx) -> None:
    """M10: the mesh material-slot count equals the .mtl submaterial count."""
    _check_slot_count(ctx, "M10")


def check_m11(ctx: _Ctx) -> None:
    """M11: face normals point outward and UV winding is not flipped."""
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, "M11")
        if mesh is None:
            continue
        ok_in, inward = _require_int(ctx, "M11", variant, mesh.inward_face_count, "inward_face_count")
        ok_flip, flipped = _require_int(ctx, "M11", variant, mesh.flipped_uv_count, "flipped_uv_count")
        if ok_in and inward > 0:
            ctx.err("M11", f"M11: {variant} has {inward} inward-facing triangles", variant)
        if ok_flip and flipped > 0:
            ctx.err("M11", f"M11: {variant} has {flipped} triangles with flipped UV winding", variant)


def check_m12(ctx: _Ctx) -> None:
    """M12: shoe soles rest at ``z = -heel_offset_height``."""
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, "M12")
        if mesh is None:
            continue
        ok_heel, heel = _require_number(ctx, "M12", variant, mesh.heel_offset_height, "heel_offset_height")
        ok_sole, sole = _require_number(ctx, "M12", variant, mesh.sole_z, "sole_z")
        if ok_heel and ok_sole and abs(sole - (-heel)) > HEEL_ATOL_M:
            ctx.err(
                "M12",
                f"M12: {variant} sole z {sole} m is not -heel_offset_height ({-heel} m)",
                variant,
            )


def check_a1(ctx: _Ctx) -> None:
    """A1: slot order is cos, skin/fur, cos2, then metal, glass, cut. Counts must match the mesh."""
    _check_slot_count(ctx, "A1")
    for variant in _active_variants(ctx):
        slots = _slots(ctx, variant, "A1")
        if slots is None:
            continue
        known = [slot.name.lower() for slot in slots if slot.name.lower() in _SLOT_ORDER]
        ranks = [_SLOT_ORDER.index(name) for name in known]
        if ranks != sorted(ranks):
            ctx.err("A1", f"A1: {variant} slot order { [slot.name for slot in slots] } is not canonical", variant)


def check_a2(ctx: _Ctx) -> None:
    """A2: shaders are Illum, Cloth, Humanskin, Metal, Glass, Cut. Layeredmaterial is AAClassic-only."""
    allowed = _ALLOWED_SHADERS_12 if ctx.spec.target_client == "1.2" else _ALLOWED_SHADERS_AAC
    for variant in _active_variants(ctx):
        slots = _slots(ctx, variant, "A2")
        if slots is None:
            continue
        for slot in slots:
            if slot.shader.lower() not in allowed:
                ctx.err(
                    "A2",
                    f"A2: {variant} slot {slot.name!r} shader {slot.shader!r} is not allowed on {ctx.spec.target_client}",
                    variant,
                )


def check_a3(ctx: _Ctx) -> None:
    """A3: surviving skin uses the stock Humanskin run. Ferre is skin plus fur. Zero skin tris omit it."""
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, "A3")
        slots = _slots(ctx, variant, "A3")
        if mesh is None or slots is None:
            continue
        ok, skin_tris = _require_int(ctx, "A3", variant, mesh.skin_tri_count, "skin_tri_count")
        if not ok or skin_tris is None:
            continue
        skin_slots = [slot for slot in slots if _skin_slot(slot)]
        if skin_tris == 0:
            if skin_slots:
                ctx.err(
                    "A4",
                    f"A3: {variant} has {len(skin_slots)} skin slots but skin_tri_count is 0; omit the skin run",
                    variant,
                )
            continue
        expected = 2 if variant in ("fe_f", "fe_m") else 1
        if len(skin_slots) != expected:
            ctx.err(
                "A3",
                f"A3: {variant} has {len(skin_slots)} Humanskin slots, required {expected} for this race",
                variant,
            )
        for slot in skin_slots:
            if slot.shader.lower() != "humanskin":
                ctx.err(
                    "A3",
                    f"A3: {variant} skin slot {slot.name!r} uses shader {slot.shader!r}, required Humanskin",
                    variant,
                )


def check_a5(ctx: _Ctx) -> None:
    """A5: cos and cos2 sample ``nuian/<gender>/costume/<code>_{df,ddn,sp}.dds``."""
    code = ctx.spec.costume_code
    for variant in _active_variants(ctx):
        slots = _slots(ctx, variant, "A5")
        if slots is None:
            continue
        gender = _variant_gender(variant)
        for slot in slots:
            if slot.name.lower() not in ("cos", "cos2"):
                continue
            for kind, maps in (("df", frozenset({"diffuse"})), ("ddn", frozenset({"normalmap", "bumpmap"})), ("sp", frozenset({"specular"}))):
                path = _texture_file(slot, maps)
                expected = costume_texture_path(gender, code, kind)
                if path is None:
                    ctx.err("A5", f"A5: {variant} slot {slot.name!r} is missing the {kind} texture", variant)
                elif path != expected:
                    ctx.err("A5", f"A5: {variant} slot {slot.name!r} {kind} is {path!r}, required {expected!r}", variant)


def check_a6(ctx: _Ctx) -> None:
    """A6: MtlFlags, sRGB, and RecursiveData from the donor survived the write."""
    for variant in _active_variants(ctx):
        report = _material(ctx, variant, "A6")
        if report is None:
            continue
        ok, preserved = _require_bool(ctx, "A6", variant, report.attrs_preserved, "attrs_preserved")
        if ok and not preserved:
            ctx.err(
                "A6",
                f"A6: {variant} material dropped stock XML attributes (MtlFlags, sRGB, or RecursiveData)",
                variant,
            )


def check_a7(ctx: _Ctx) -> None:
    """A7: 1.2 GenMasks do not keep AAClassic-only bits. AAClassic may keep them."""
    if ctx.spec.target_client != "1.2":
        return
    for variant in _active_variants(ctx):
        slots = _slots(ctx, variant, "A7")
        if slots is None:
            continue
        for slot in slots:
            if _skin_slot(slot):
                continue
            key = "illum" if slot.shader.lower() == "layeredmaterial" else slot.shader.lower()
            for bit in AAC_ONLY_GENMASK_BITS.get(key, ()):
                if slot.genmask & bit:
                    ctx.err(
                        "A7",
                        f"A7: {variant} slot {slot.name!r} ({slot.shader}) still has AAClassic GenMask bit {bit:#x}",
                        variant,
                    )


def check_a8(ctx: _Ctx) -> None:
    """A8: alpha-tested cutouts are excluded from the skin-culling volume."""
    if not ctx.spec.skin_culling.exclude_alpha_test:
        ctx.err("A8", "A8: skin_culling.exclude_alpha_test must stay enabled", "project")
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, "A8")
        if mesh is None:
            continue
        ok, flag = _require_bool(
            ctx, "A8", variant, mesh.alpha_cutout_excluded_from_bvh, "alpha_cutout_excluded_from_bvh"
        )
        if ok and not flag:
            ctx.err("A8", f"A8: {variant} skin cull treated alpha-cutout cloth as solid", variant)


def check_a9(ctx: _Ctx) -> None:
    """A9: 1.2 has no Layeredmaterial, no bit-63 tessellation, and dye masks only on Illum."""
    if ctx.spec.target_client != "1.2":
        return
    for variant in _active_variants(ctx):
        slots = _slots(ctx, variant, "A9")
        if slots is None:
            continue
        for slot in slots:
            if slot.shader.lower() == "layeredmaterial":
                ctx.err("A9", f"A9: {variant} slot {slot.name!r} is still Layeredmaterial", variant)
            if slot.genmask & TESSELLATION_AAC:
                ctx.err(
                    "A9",
                    f"A9: {variant} slot {slot.name!r} still uses AAClassic tessellation bit {TESSELLATION_AAC:#x}",
                    variant,
                )
            if slot.shader.lower() != "illum":
                dye = [map_name for map_name, _path in slot.textures if "dye" in map_name.lower() or map_name.lower() in {"custom", "[1] custom"}]
                if dye:
                    ctx.err(
                        "A9",
                        f"A9: {variant} slot {slot.name!r} ({slot.shader}) still has dye masks {dye}",
                        variant,
                    )


def check_t1(ctx: _Ctx) -> None:
    """T1: ``_df`` and ``_ddn`` are 2048×1024, ``_sp`` is 1024×512, and packing did not stretch 4:1."""
    expected = {
        "diffuse": (DIFFUSE.width, DIFFUSE.height),
        "normal": (NORMAL.width, NORMAL.height),
        "specular": (SPECULAR.width, SPECULAR.height),
    }
    for gender in _genders(ctx):
        sheet = _texture_set(ctx, gender, "T1")
        bake = _bake(ctx, gender, "T1")
        if sheet is not None:
            for label, info in (("diffuse", sheet.diffuse), ("normal", sheet.normal), ("specular", sheet.specular)):
                ok_w, width = _require_int(ctx, "T1", f"gender:{gender}", info.width, f"{label} width")
                ok_h, height = _require_int(ctx, "T1", f"gender:{gender}", info.height, f"{label} height")
                want_w, want_h = expected[label]
                if ok_w and ok_h and (width, height) != (want_w, want_h):
                    ctx.err(
                        "T1",
                        f"T1: {gender} {label} is {width}×{height}, required {want_w}×{want_h}",
                        f"gender:{gender}",
                    )
        if bake is not None:
            ok, distorted = _require_bool(ctx, "T1", f"gender:{gender}", bake.aspect_distorted, "aspect_distorted")
            if ok and distorted:
                ctx.err("T1", f"T1: {gender} atlas packing stretched an island off the 2:1 sheet", f"gender:{gender}")


def check_t2(ctx: _Ctx) -> None:
    """T2: diffuse alpha is a hard 1-bit cutout."""
    for gender in _genders(ctx):
        sheet = _texture_set(ctx, gender, "T2")
        if sheet is None:
            continue
        ok, flag = _require_bool(ctx, "T2", f"gender:{gender}", sheet.diffuse.alpha_one_bit, "diffuse alpha_one_bit")
        if ok and not flag:
            ctx.err("T2", f"T2: {gender} diffuse alpha is not a 1-bit cutout", f"gender:{gender}")


def check_t3(ctx: _Ctx) -> None:
    """T3: diffuse and specular are sRGB; the normal map is linear."""
    for gender in _genders(ctx):
        sheet = _texture_set(ctx, gender, "T3")
        if sheet is None:
            continue
        scope = f"gender:{gender}"
        for label, info, want_srgb, flag in (
            ("diffuse", sheet.diffuse, True, 0x800),
            ("specular", sheet.specular, True, 0x800),
            ("normal", sheet.normal, False, 0x40),
        ):
            ok, srgb = _require_bool(ctx, "T3", scope, info.srgb, f"{label} srgb")
            if ok and srgb != want_srgb:
                ctx.err("T3", f"T3: {gender} {label} sRGB is {srgb}, required {want_srgb}", scope)
            if info.cry_flags is not MISSING:
                if not isinstance(info.cry_flags, int) or isinstance(info.cry_flags, bool) or (info.cry_flags & flag) != flag:
                    ctx.err(
                        "T3",
                        f"T3: {gender} {label} CryEngine header flags {info.cry_flags!r} are missing {flag:#x}",
                        scope,
                    )


def check_t4(ctx: _Ctx) -> None:
    """T4: tangent normals are OpenGL Y+. A Y- donor must have been flipped before the bake."""
    for gender in _genders(ctx):
        bake = _bake(ctx, gender, "T4")
        if bake is None:
            continue
        scope = f"gender:{gender}"
        ok, polarity = _require(ctx, "T4", scope, bake.normal_polarity, "normal_polarity")
        if not ok:
            continue
        if polarity == "y_plus":
            continue
        if polarity == "y_minus":
            ok_fix, corrected = _require_bool(ctx, "T4", scope, bake.y_minus_corrected, "y_minus_corrected")
            if ok_fix and not corrected:
                ctx.err("T4", f"T4: {gender} normal map is Y- and was not flipped", scope)
            continue
        ctx.err("T4", f"T4: {gender} normal polarity {polarity!r} is not OpenGL Y+", scope)


def check_t5(ctx: _Ctx) -> None:
    """T5: the normal bake is the two-pass MikkTSpace result written into the chr tangent stream."""
    for gender in _genders(ctx):
        bake = _bake(ctx, gender, "T5")
        if bake is None:
            continue
        scope = f"gender:{gender}"
        ok_pass, two_pass = _require_bool(ctx, "T5", scope, bake.two_pass_normals, "two_pass_normals")
        ok_chr, mikkt = _require_bool(ctx, "T5", scope, bake.mikkt_tangents_in_chr, "mikkt_tangents_in_chr")
        if ok_pass and not two_pass:
            ctx.err("T5", f"T5: {gender} normal map was not baked with the two-pass object-space path", scope)
        if ok_chr and not mikkt:
            ctx.err("T5", f"T5: {gender} chr tangents are not the MikkTSpace basis used by the bake", scope)


def check_t6(ctx: _Ctx) -> None:
    """T6: mip counts are 9 / 9 / 8 and every normal mip was renormalized. Maps are DXT1."""
    expected_mips = {"diffuse": DIFFUSE.mips, "normal": NORMAL.mips, "specular": SPECULAR.mips}
    for gender in _genders(ctx):
        sheet = _texture_set(ctx, gender, "T6")
        if sheet is None:
            continue
        scope = f"gender:{gender}"
        for label, info in (("diffuse", sheet.diffuse), ("normal", sheet.normal), ("specular", sheet.specular)):
            ok_m, mips = _require_int(ctx, "T6", scope, info.mips, f"{label} mips")
            ok_cc, fourcc = _require(ctx, "T6", scope, info.fourcc, f"{label} fourcc")
            if ok_m and mips != expected_mips[label]:
                ctx.err("T6", f"T6: {gender} {label} has {mips} mips, required {expected_mips[label]}", scope)
            if ok_cc and str(fourcc).upper() != "DXT1":
                ctx.err("T6", f"T6: {gender} {label} fourcc is {fourcc!r}, required DXT1", scope)
        ok_norm, renormalized = _require_bool(
            ctx, "T6", scope, sheet.normal.mips_renormalized, "normal mips_renormalized"
        )
        if ok_norm and not renormalized:
            ctx.err("T6", f"T6: {gender} normal mips were not renormalized to unit length", scope)


def check_t9(ctx: _Ctx) -> None:
    """T9: specular brightness. Missing stats error. Median above 0.35 or p95 at or above 0.35 warns.

    Stock costumes sit near median luma 0.06 with a 95th percentile below 0.35. The
    warning threshold is that 0.35 ceiling (the same guard the specular generator uses),
    so a measured stock median of about 0.06–0.20 does not warn and a glowing sheet does.
    """
    for gender in _genders(ctx):
        sheet = _texture_set(ctx, gender, "T9")
        if sheet is None:
            continue
        scope = f"gender:{gender}"
        info = sheet.specular
        ok_med, median = _require_number(ctx, "T9", scope, info.median_luma, "specular median_luma")
        ok_p95, p95 = _require_number(ctx, "T9", scope, info.p95_luma, "specular p95_luma")
        if ok_med and median > SPECULAR_MEDIAN_WARN:
            ctx.warn(
                "T9",
                f"T9: {gender} specular median luma {median:.3f} is above {SPECULAR_MEDIAN_WARN:.2f} "
                "(stock median is about 0.06)",
                scope,
            )
        if ok_p95 and p95 >= SPECULAR_P95_WARN:
            ctx.warn(
                "T9",
                f"T9: {gender} specular 95th percentile {p95:.3f} is not below {SPECULAR_P95_WARN:.2f}",
                scope,
            )


def check_t10(ctx: _Ctx) -> None:
    """T10: specular stays near-grey. R/G correlation below 0.96, or tint above 0.2, warns."""
    for gender in _genders(ctx):
        sheet = _texture_set(ctx, gender, "T10")
        if sheet is None:
            continue
        scope = f"gender:{gender}"
        info = sheet.specular
        ok_corr, corr = _require_number(ctx, "T10", scope, info.rg_correlation, "specular rg_correlation")
        if ok_corr and corr < SPECULAR_RG_MIN:
            ctx.warn(
                "T10",
                f"T10: {gender} specular R/G correlation {corr:.3f} is below the stock near-grey {SPECULAR_RG_MIN:.2f}",
                scope,
            )
        if info.tint is not MISSING:
            ok_tint, tint = _require_number(ctx, "T10", scope, info.tint, "specular tint")
            if ok_tint and tint > SPECULAR_TINT_WARN:
                ctx.warn(
                    "T10",
                    f"T10: {gender} specular tint {tint:.3f} is above {SPECULAR_TINT_WARN:.2f}",
                    scope,
                )


def check_t11(ctx: _Ctx) -> None:
    """T11: Illum ``cos`` is split-spec, Cloth ``cos2`` is colour-spec, and both read the same ``_sp``."""
    for variant in _active_variants(ctx):
        slots = _slots(ctx, variant, "T11")
        if slots is None:
            continue
        by_name = {slot.name.lower(): slot for slot in slots}
        cos = by_name.get("cos")
        cos2 = by_name.get("cos2")
        if cos is None:
            ctx.err("T11", f"T11: {variant} is missing the Illum cos slot", variant)
        elif cos.shader.lower() != "illum" or (cos.genmask & SPLIT_GLOSS_BIT) == 0:
            ctx.err("T11", f"T11: {variant} cos must be Illum split-specular (%SPLIT_GLOSS_MAP)", variant)
        if cos2 is None:
            ctx.err("T11", f"T11: {variant} is missing the Cloth cos2 slot", variant)
        elif cos2.shader.lower() != "cloth" or (cos2.genmask & SPLIT_GLOSS_BIT) != 0:
            ctx.err("T11", f"T11: {variant} cos2 must be Cloth colour-specular, without %SPLIT_GLOSS_MAP", variant)
        if cos is not None and cos2 is not None:
            sp_cos = _texture_file(cos, frozenset({"specular"}))
            sp_cos2 = _texture_file(cos2, frozenset({"specular"}))
            if sp_cos is None or sp_cos2 is None or sp_cos != sp_cos2:
                ctx.err(
                    "T11",
                    f"T11: {variant} cos and cos2 must read the same specular sheet (got {sp_cos!r} and {sp_cos2!r})",
                    variant,
                )


def check_r1(ctx: _Ctx) -> None:
    """R1: every requested variant is a real race/gender for the target client."""
    legal = set(variants_for(ctx.spec.target_client))
    for variant in ctx.spec.variants:
        if ctx.spec.target_client == "1.2" and variant in VARIANTS_BLOCKED_ON_12:
            continue
        if variant not in legal:
            ctx.err("R1", f"R1: variant {variant} is not valid for {ctx.spec.target_client}", variant)


def check_r2(ctx: _Ctx) -> None:
    """R2: 1.2 must not build the Dwarf or Warborn prototype skeletons."""
    if ctx.spec.target_client != "1.2":
        return
    seen = list(ctx.spec.variants)
    for variant in ctx.meshes:
        if variant not in seen:
            seen.append(variant)
    for variant in seen:
        if variant in VARIANTS_BLOCKED_ON_12:
            ctx.err(
                "R2",
                f"R2: 1.2 must not build Dwarf/Warborn variant {variant}",
                variant,
            )


def check_r3(ctx: _Ctx) -> None:
    """R3: same-gender races share UVs and the single gender texture sheet."""
    _check_shared_uvs(ctx, "R3")
    # F6 checks the canonical nuian sheet path. R3 also rejects a texture that still
    # names a non-nuian race folder.
    code = ctx.spec.costume_code
    for variant in _active_variants(ctx):
        slots = _slots(ctx, variant, "R3")
        if slots is None:
            continue
        gender = _variant_gender(variant)
        race = variant.split("_", 1)[0]
        race_folder = RACES[race]
        for slot in slots:
            if _skin_slot(slot):
                continue
            for _map_name, path in slot.textures:
                if race_folder != "nuian" and f"/{race_folder}/" in path.replace("\\", "/"):
                    ctx.err(
                        "R3",
                        f"R3: {variant} texture {path!r} is race-specific; gender {gender} must share {costume_texture_path(gender, code, 'df')}",
                        variant,
                    )
                    break


def check_r5(ctx: _Ctx) -> None:
    """R5: 1.2 weights no longer name the documented AAClassic-only bones."""
    if ctx.spec.target_client != "1.2":
        return
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, "R5")
        if mesh is None:
            continue
        used = _strings(ctx, "R5", variant, mesh.used_bone_names, "used_bone_names")
        if used is None:
            continue
        extras = [name for name in used if _is_aac_extra_bone(name)]
        if extras:
            ctx.err(
                "R5",
                f"R5: {variant} still weights AAClassic-only bones {extras}; remap them onto the 1.2 ancestor",
                variant,
            )


def check_d1(ctx: _Ctx) -> None:
    """D1: items row uses category_id 10 and carries a localized name and description."""
    database = _database(ctx, "D1")
    if database is None:
        return
    ok, category = _require_int(ctx, "D1", "database", database.category_id, "category_id")
    if ok and category != 10:
        ctx.err("D1", f"D1: items.category_id is {category}, required 10", "database")
    ok_name, name = _require(ctx, "D1", "database", database.localized_name, "localized_name")
    ok_desc, desc = _require(ctx, "D1", "database", database.localized_description, "localized_description")
    if ok_name and (not isinstance(name, str) or not name.strip()):
        ctx.err("D1", "D1: localized item name is empty", "database")
    if ok_desc and (not isinstance(desc, str) or not desc.strip()):
        ctx.err("D1", "D1: localized item description is empty", "database")


def check_d2(ctx: _Ctx) -> None:
    """D2: item_armors type_id is 5 and skin_kind_id is 3."""
    database = _database(ctx, "D2")
    if database is None:
        return
    ok_type, type_id = _require_int(ctx, "D2", "database", database.type_id, "type_id")
    ok_skin, skin_kind = _require_int(ctx, "D2", "database", database.skin_kind_id, "skin_kind_id")
    if ok_type and type_id != 5:
        ctx.err("D2", f"D2: item_armors.type_id is {type_id}, required 5", "database")
    if ok_skin and skin_kind != 3:
        ctx.err("D2", f"D2: item_armors.skin_kind_id is {skin_kind}, required 3", "database")


def check_d3(ctx: _Ctx) -> None:
    """D3: stored heel_offset_height matches the mesh, and the sole sits at its negation."""
    database = _database(ctx, "D3")
    if database is None:
        return
    heels = database.heel_by_variant
    if heels is MISSING or not isinstance(heels, Mapping):
        ctx.err("D3", "D3: heel_by_variant was not provided", "database")
        heels = None
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, "D3")
        if mesh is None:
            continue
        ok_heel, heel = _require_number(ctx, "D3", variant, mesh.heel_offset_height, "heel_offset_height")
        ok_sole, sole = _require_number(ctx, "D3", variant, mesh.sole_z, "sole_z")
        if ok_heel and ok_sole and abs(sole - (-heel)) > HEEL_ATOL_M:
            ctx.err(
                "D3",
                f"D3: {variant} sole z {sole} m is not -heel_offset_height ({-heel} m)",
                variant,
            )
        if heels is not None:
            if variant not in heels:
                ctx.err("D3", f"D3: database is missing heel_offset_height for {variant}", variant)
            else:
                ok_db, db_heel = _require_number(ctx, "D3", variant, heels[variant], f"database heel for {variant}")
                if ok_heel and ok_db and abs(db_heel - heel) > HEEL_ATOL_M:
                    ctx.err(
                        "D3",
                        f"D3: {variant} database heel {db_heel} m does not match the mesh heel {heel} m",
                        variant,
                    )


def check_d4(ctx: _Ctx) -> None:
    """D4: with no headwear, detail is 0xE000. With headwear, each variant has its own detail mask."""
    database = _database(ctx, "D4")
    if database is None:
        return
    details = database.detail_by_variant
    if details is MISSING or not isinstance(details, Mapping):
        ctx.err("D4", "D4: detail_by_variant was not provided", "database")
        return
    headwear = _has_headwear(ctx)
    for variant in _active_variants(ctx):
        if variant not in details:
            ctx.err("D4", f"D4: database is missing item_assets.detail for {variant}", variant)
            continue
        ok, detail = _require_int(ctx, "D4", variant, details[variant], "detail")
        if not ok or detail is None:
            continue
        if not headwear and detail != DETAIL_NO_HEADWEAR:
            ctx.err(
                "D4",
                f"D4: {variant} detail is {detail:#x}; costumes without headwear use {DETAIL_NO_HEADWEAR:#x}",
                variant,
            )
        if headwear and detail == 0:
            ctx.err("D4", f"D4: {variant} headwear detail mask is 0", variant)


def check_d6(ctx: _Ctx) -> None:
    """D6: char_gender_id is 0 both, 1 male only, 2 female only, matching the recipe genders."""
    database = _database(ctx, "D6")
    if database is None:
        return
    ok, gender_id = _require_int(ctx, "D6", "database", database.char_gender_id, "char_gender_id")
    expected = ctx.spec.char_gender_id
    if ok and gender_id != expected:
        ctx.err(
            "D6",
            f"D6: char_gender_id is {gender_id}, required {expected} for genders {list(ctx.spec.genders)}",
            "database",
        )


def check_d7(ctx: _Ctx) -> None:
    """D7: 1.2 writes server and client SQLite. AAClassic writes neutral JSON and CSV."""
    database = _database(ctx, "D7")
    if database is None:
        return
    if ctx.spec.target_client == "1.2":
        ok_s, server = _require_bool(ctx, "D7", "database", database.writes_server_sqlite, "writes_server_sqlite")
        ok_c, client = _require_bool(ctx, "D7", "database", database.writes_client_sqlite, "writes_client_sqlite")
        if ok_s and not server:
            ctx.err("D7", "D7: 1.2 export must write the server compact.sqlite3", "database")
        if ok_c and not client:
            ctx.err("D7", "D7: 1.2 export must write the client compact.sqlite3", "database")
    else:
        ok_j, as_json = _require_bool(ctx, "D7", "database", database.neutral_json, "neutral_json")
        ok_csv, as_csv = _require_bool(ctx, "D7", "database", database.neutral_csv, "neutral_csv")
        if ok_j and not as_json:
            ctx.err("D7", "D7: AAClassic export must write neutral JSON rows", "database")
        if ok_csv and not as_csv:
            ctx.err("D7", "D7: AAClassic export must write neutral CSV rows", "database")


def check_d8(ctx: _Ctx) -> None:
    """D8: every custom id is at least 9,000,000. 1.2 deletes existing ids before insert."""
    meta = ctx.spec.metadata
    for label, value in (
        ("item_id", meta.item_id),
        ("armor_asset_id", meta.armor_asset_id),
        ("icon_id_f", meta.icon_id_f),
        ("icon_id_m", meta.icon_id_m),
        ("item_asset_id_start", meta.item_asset_id_start),
    ):
        if not isinstance(value, int) or isinstance(value, bool) or value < MIN_ITEM_ID:
            ctx.err("D8", f"D8: metadata.{label}={value!r} must be an integer >= {MIN_ITEM_ID}", "project")
    database = _database(ctx, "D8")
    if database is None:
        return
    for label, spec_value, db_value in (
        ("item_id", meta.item_id, database.item_id),
        ("armor_asset_id", meta.armor_asset_id, database.armor_asset_id),
        ("icon_id_f", meta.icon_id_f, database.icon_id_f),
        ("icon_id_m", meta.icon_id_m, database.icon_id_m),
        ("item_asset_id_start", meta.item_asset_id_start, database.item_asset_id_start),
    ):
        ok, got = _require_int(ctx, "D8", "database", db_value, label)
        if not ok or got is None:
            continue
        if got < MIN_ITEM_ID:
            ctx.err("D8", f"D8: database {label}={got} must be >= {MIN_ITEM_ID}", "database")
        if got != spec_value:
            ctx.err("D8", f"D8: database {label}={got} does not match the recipe value {spec_value}", "database")
    if ctx.spec.target_client == "1.2":
        ok_del, deletes = _require_bool(ctx, "D8", "database", database.deletes_before_insert, "deletes_before_insert")
        if ok_del and not deletes:
            ctx.err("D8", "D8: 1.2 inserts must delete existing ids first (tables have no primary key)", "database")


def check_d9(ctx: _Ctx) -> None:
    """D9: model_id matches the stock table, and the icon is 48×48 DXT5 with 6 mips."""
    database = _database(ctx, "D9")
    if database is None:
        return
    model_ids = database.model_ids
    if model_ids is MISSING or not isinstance(model_ids, Mapping):
        ctx.err("D9", "D9: model_ids was not provided", "database")
    else:
        for variant in _active_variants(ctx):
            expected = MODEL_IDS.get(variant)
            if expected is None:
                ctx.err("D9", f"D9: no stock model_id for variant {variant}", variant)
                continue
            if variant not in model_ids:
                ctx.err("D9", f"D9: database is missing model_id for {variant}", variant)
                continue
            ok, got = _require_int(ctx, "D9", variant, model_ids[variant], "model_id")
            if ok and got != expected:
                ctx.err("D9", f"D9: {variant} model_id is {got}, required {expected}", variant)
    scope = "database"
    ok_w, width = _require_int(ctx, "D9", scope, database.icon_width, "icon_width")
    ok_h, height = _require_int(ctx, "D9", scope, database.icon_height, "icon_height")
    ok_m, mips = _require_int(ctx, "D9", scope, database.icon_mips, "icon_mips")
    ok_cc, fourcc = _require(ctx, "D9", scope, database.icon_fourcc, "icon_fourcc")
    if ok_w and ok_h and (width, height) != (ICON.width, ICON.height):
        ctx.err("D9", f"D9: icon is {width}×{height}, required {ICON.width}×{ICON.height}", scope)
    if ok_m and mips != ICON.mips:
        ctx.err("D9", f"D9: icon has {mips} mips, required {ICON.mips}", scope)
    if ok_cc and str(fourcc).upper() != "DXT5":
        ctx.err("D9", f"D9: icon fourcc is {fourcc!r}, required DXT5", scope)
    ok_temper, temper = _require_bool(ctx, "D9", scope, database.temper_forbidden, "temper_forbidden")
    if ok_temper and not temper:
        ctx.err("D9", "D9: item_cap_scale_forbids must be written so the client hides Tempering Available", scope)


def _check_slot_count(ctx: _Ctx, rule: str) -> None:
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, rule)
        slots = _slots(ctx, variant, rule)
        if mesh is None or slots is None:
            continue
        ok, count = _require_int(ctx, rule, variant, mesh.material_slot_count, "material_slot_count")
        if ok and count != len(slots):
            ctx.err(
                rule,
                f"{rule}: {variant} mesh has {count} material slots but the .mtl has {len(slots)}",
                variant,
            )


def _check_shared_uvs(ctx: _Ctx, rule: str) -> None:
    grouped: dict[str, list[tuple[str, str]]] = {}
    for variant in _active_variants(ctx):
        mesh = _mesh(ctx, variant, rule)
        if mesh is None:
            continue
        ok, signature = _require(ctx, rule, variant, mesh.uv_signature, "uv_signature")
        if not ok or not isinstance(signature, str):
            if ok:
                ctx.err(rule, f"{rule}: {variant} uv_signature must be a string", variant)
            continue
        grouped.setdefault(_variant_gender(variant), []).append((variant, signature))
    for gender, rows in grouped.items():
        signatures = {signature for _variant, signature in rows}
        if len(signatures) > 1:
            detail = ", ".join(f"{variant}={signature}" for variant, signature in rows)
            ctx.err(
                rule,
                f"{rule}: gender {gender} variants do not share identical UVs ({detail})",
                f"gender:{gender}",
            )


RULE_COVERAGE: dict[str, Callable[[_Ctx], None]] = {
    "F1": check_f1,
    "F2": check_f2,
    "F3": check_f3,
    "F4": check_f4,
    "F5": check_f5,
    "F6": check_f6,
    "S1": check_s1,
    "S2": check_s2,
    "S3": check_s3,
    "S4": check_s4,
    "S5": check_s5,
    "S6": check_s6,
    "S7": check_s7,
    "S8": check_s8,
    "S9": check_s9,
    "S10": check_s10,
    "M1": check_m1,
    "M2": check_m2,
    "M3": check_m3,
    "M4": check_m4,
    "M6": check_m6,
    "M7": check_m7,
    "M10": check_m10,
    "M11": check_m11,
    "M12": check_m12,
    "A1": check_a1,
    "A2": check_a2,
    "A3": check_a3,
    "A5": check_a5,
    "A6": check_a6,
    "A7": check_a7,
    "A8": check_a8,
    "A9": check_a9,
    "T1": check_t1,
    "T2": check_t2,
    "T3": check_t3,
    "T4": check_t4,
    "T5": check_t5,
    "T6": check_t6,
    "T9": check_t9,
    "T10": check_t10,
    "T11": check_t11,
    "R1": check_r1,
    "R2": check_r2,
    "R3": check_r3,
    "R5": check_r5,
    "D1": check_d1,
    "D2": check_d2,
    "D3": check_d3,
    "D4": check_d4,
    "D6": check_d6,
    "D7": check_d7,
    "D8": check_d8,
    "D9": check_d9,
}
