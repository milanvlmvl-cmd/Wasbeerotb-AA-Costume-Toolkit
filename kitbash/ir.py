"""Shared kitbash contracts sitting in front of the existing exporter.

No Blender (``bpy``) imports. Mesh bytes stay in the existing ``aacm`` types; this
module only freezes the values later waves pass across ingest, assembly, atlas
baking, validation, and database packaging.

Client ids used by recipes are ``"1.2"`` and ``"aaclassic"``. The installed
toolkit spells the second client ``aac35`` (:func:`aacm_target_name`).

Concrete call targets (do not reimplement these):

CHR / chunks
    ``aacm.chunkfile.ChunkFile.read(data, parse=True) -> ChunkFile``
    ``aacm.chunkfile.ChunkFile.read_file(path, parse=True) -> ChunkFile``
    ``aacm.chunkfile.ChunkFile.to_bytes() -> bytes``
    ``aacm.chunkfile.ChunkFile.write_file(path) -> None``
    ``aacm.chunkfile.FILE_VERSION`` is ``0x745``.
    ``aacm.chunks.CompiledBones`` parses ``(0xACDC0000, 0x801)``.
    ``aacm.chunks.IntSkinVertices`` parses ``(0xACDC0005, 0x801)``.
    ``aacm.chr.CostumeChr.read_file(path) -> CostumeChr``
    ``aacm.chr.CostumeChr.write_file(path) -> None``
    ``aacm.chr.CostumeChr.to_bytes() -> bytes``
    ``aacm.chr.CostumeChr.check(atol=2e-5) -> list[str]``
    ``aacm.chr.CostumeChr.summary() -> dict``
    ``aacm.chr.CostumeChr.translate(offset) -> None``
    ``aacm.build.build_chr(mesh, donor, base=None, material_ids=None, mtl_name=None) -> tuple[CostumeChr, dict]``
    ``aacm.build.build_lod_chr(mesh, donor_lod, lod0_bone_names, material_ids=None, mtl_name=None) -> tuple[CostumeChr, dict]``
    ``aacm.build.set_mtl_name(chr_obj, mtl_name) -> int``
    ``aacm.meshdata.from_chr(chr_, bone_names=None, material_names=None) -> SkinnedMesh``
    ``aacm.meshdata.mtl_submaterial_names(mtl_path) -> list[str]``
    ``aacm.exportdata.ExportMesh.load(path) -> ExportMesh``
    ``aacm.exportdata.ExportMesh.save(path) -> None``
    ``aacm.exportdata.ExportMesh.check() -> list[str]``
    ``aacm.lod.export_mesh_from_chr(c, material_names=None) -> ExportMesh``
    ``aacm.lod.generate_lods(...)`` and ``aacm.skeleton.add_bones`` / ``sync_bone_mapping`` stay in ``aacm``.

MTL
    ``aacm.mtl.parse(source) -> MaterialFile``
    ``aacm.mtl.generate(template, target, variant, *, src_target=None, textures=None, strict=False, refs_root=None) -> GenerateResult``
    ``aacm.mtl.write(mat, path) -> None``
    ``aacm.mtl.dumps(mat) -> str``
    ``aacm.mtl.load_skin_block(target, variant, refs_root=None) -> list[SubMaterial]``
    ``aacm.mtl.translate_genmask(genmask, src_target, dst_target, shader, *, dst_shader=None, strict=False, refs_root=None) -> tuple[int, list[str]]``
    ``aacm.mtl.set_specular_mode(sub, split, *, glossz=True, target="1.2", refs_root=None) -> None``

DDS
    ``aacm.dds.read_info(data) -> DdsInfo``
    ``aacm.dds.read_level(data, level=0) -> ndarray``
    ``aacm.dds.encode_bc1(rgb, alpha=None) -> bytes``
    ``aacm.dds.encode_normal_map(n, mips) -> bytes``
    ``aacm.dds.encode_colour_map(rgb, mips, alpha=None) -> bytes``
    ``aacm.dds.write_dds(width, height, mips, fourcc, cry_flags, image_data, cry=True) -> bytes``
    ``aacm.dds.write_like(template, image_data) -> bytes``
    ``aacm.dds.write_diffuse(rgb, alpha=None, spec=DIFFUSE) -> bytes``
    ``aacm.dds.write_normal(n, spec=NORMAL) -> bytes``
    ``aacm.dds.write_specular(rgb, spec=SPECULAR) -> bytes``
    ``aacm.dds.write_icon(rgba, spec=ICON) -> bytes``
    Sheet sizes live on ``aacm.dds.DIFFUSE`` (2048×1024, 9 mips), ``NORMAL`` (same), ``SPECULAR`` (1024×512, 8 mips), ``ICON`` (48×48 DXT5).

Database / packaging
    ``aacm.db12.build_rows(project, target="1.2") -> dict[str, list[dict]]``
    ``aacm.db12.to_sql(rows) -> str``
    ``aacm.db12.to_delete_sql(rows) -> str``
    ``aacm.db12.apply_sqlite(db_path, rows, *, backup=True) -> Path | None``
    ``aacm.db12.export_neutral(rows, out_dir) -> list[Path]``
    ``aacm.db12.MODEL_IDS`` maps variant prefixes (``nu_f`` … ``wa_f``) to ``model_id``.
    ``aacm.project.MIN_CUSTOM_ID`` is ``9_000_000`` (same floor as :data:`MIN_ITEM_ID`).
    ``aacm.package.build_release(project, target, out_dir, *, base_dir=None, refs_root=None, generate_lods=None) -> ReleaseBuild``
    ``aacm.package.patch_12_pak(release, pak_path) -> str``
    ``aacm.package.package_aaclassic_folder(release, dest_dir) -> Path``
    ``aacm.pak.Pak(path, tool=None)`` then ``find`` / ``extract`` / ``read`` / ``apply`` / ``restore``.
    ``aacm.targets.get_target(name) -> Target`` with ``name in {"1.2", "aac35"}``.

Blender (import only inside Blender; not from this module)
    ``aacm.blender.exporter.export_object(obj, bone_names, uv_map=None) -> tuple[ExportMesh, dict]``
    ``aacm.blender.importer.import_chr(path, name=None, bone_names=None, with_armature=True, refs_root=None, collection="AA Reference") -> tuple[Object, Object | None]``
    ``aacm.blender.importer.build_mesh(name, sm, collection, armature=None, materials=None) -> Object``
    ``aacm.blender.importer.build_armature(name, bones, collection) -> Object``
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Literal

TargetClient = Literal["1.2", "aaclassic"]
KitbashMode = Literal["A", "B", "C"]
SourceType = Literal["armor_part", "costume"]
SelectorKind = Literal["all", "by_bones", "by_islands", "by_plane", "mask_file"]
AssetKind = Literal["part", "costume", "base", "nude", "other"]
NormalPolarity = Literal["y_plus", "y_minus", "unclear"]
PropagateStrategy = Literal["native_uv_replay", "master_refit"]
IssueLevel = Literal["error", "warning"]

TARGET_CLIENTS: tuple[TargetClient, ...] = ("1.2", "aaclassic")
MIN_ITEM_ID = 9_000_000

# 1.2 r208022 ships the 8 shared variants. AAClassic 3.5 v298 adds Dwarf and Warborn (12).
# Prefixes match addon/aa_costume_maker/props.py ALL_VARIANTS and aacm.targets.
VARIANTS_12: tuple[str, ...] = (
    "nu_f", "nu_m",
    "el_f", "el_m",
    "ha_f", "ha_m",
    "fe_f", "fe_m",
)
VARIANTS_AAC: tuple[str, ...] = VARIANTS_12 + ("dw_f", "dw_m", "wa_f", "wa_m")
# Rule R2: 1.2 Dwarf/Warborn prototypes are not costume bases.
VARIANTS_BLOCKED_ON_12: frozenset[str] = frozenset({"dw_f", "dw_m", "wa_f", "wa_m"})

CHAR_GENDER_BOTH = 0
CHAR_GENDER_MALE = 1
CHAR_GENDER_FEMALE = 2

# Layer priority used when a recipe omits layer_order (assemble shrink/cull).
DEFAULT_LAYER_ORDER: dict[str, int] = {
    "body": 0,
    "pt": 10,
    "ar": 20,
    "gv": 30,
    "bo": 30,
    "hm": 40,
    "cp": 40,
}

KNOWN_PART_SLOTS: tuple[str, ...] = ("ar", "pt", "gv", "bo", "hm", "cp")

ALLOWED_SHADERS: frozenset[str] = frozenset(
    {"Illum", "Cloth", "Humanskin", "Metal", "Glass", "Cut", "Layeredmaterial"}
)
# A9: Layeredmaterial is rewritten to Illum on 1.2; recipes must not request it there.
SHADERS_AAC_ONLY: frozenset[str] = frozenset({"Layeredmaterial"})


def aacm_target_name(client: str) -> str:
    """Map a recipe client id onto ``aacm.targets.TARGETS`` / ``get_target``."""
    if client == "1.2":
        return "1.2"
    if client == "aaclassic":
        return "aac35"
    raise ValueError(f"unknown kitbash client {client!r}; choose from {', '.join(TARGET_CLIENTS)}")


def variants_for(client: str) -> tuple[str, ...]:
    """Race/gender prefixes a kitbash for ``client`` is allowed to emit."""
    if client == "1.2":
        return VARIANTS_12
    if client == "aaclassic":
        return VARIANTS_AAC
    raise ValueError(f"unknown kitbash client {client!r}; choose from {', '.join(TARGET_CLIENTS)}")


def char_gender_id_for(genders: tuple[str, ...] | list[str]) -> int:
    """Rule D6: 0 both, 1 male only, 2 female only."""
    g = set(genders)
    if g == {"m"}:
        return CHAR_GENDER_MALE
    if g == {"f"}:
        return CHAR_GENDER_FEMALE
    if g == {"f", "m"}:
        return CHAR_GENDER_BOTH
    raise ValueError(f"genders must be f and/or m, got {sorted(g)}")


@dataclass(frozen=True)
class PartSelector:
    """How ingest keeps geometry from a donor (Mode B slicer, also used by A/C)."""

    kind: SelectorKind
    bones: tuple[str, ...] = ()
    island_ids: tuple[int, ...] = ()
    exclude_islands: bool = False
    plane_anchor_bone: str | None = None
    plane_offset_m: float = 0.0
    plane_normal: tuple[float, float, float] = (0.0, 0.0, 1.0)
    mask_file: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in ("all", "by_bones", "by_islands", "by_plane", "mask_file"):
            raise ValueError(f"unknown selector kind {self.kind!r}")
        if len(self.plane_normal) != 3:
            raise ValueError("plane_normal must be three floats")


@dataclass(frozen=True)
class NormalizedPartIR:
    """One donor piece after CDF resolve, slicing, and LBS bind-pose normalization.

    Numeric mesh buffers are filled by ingest (Wave 2) as NumPy arrays on a
    later, non-frozen working copy or via parallel ``aacm.exportdata.ExportMesh``
    / ``aacm.meshdata.SkinnedMesh`` objects. This record is the identity those
    buffers belong to, so it stays free of ``bpy`` and of ``numpy``.
    """

    part_id: str
    source_type: SourceType
    mode: KitbashMode
    target_client: TargetClient
    variant: str
    source_chr: str
    selector: PartSelector
    source_mtl: str | None = None
    source_dds: tuple[str, ...] = ()
    layer_order: int = 0
    shader_override: str | None = None
    invert_normal_y: bool = False
    slot: str | None = None
    bone_names: tuple[str, ...] = ()
    bind_normalized: bool = False
    donor_bind_delta_m: float | None = None
    material_slots: tuple[str, ...] = ()
    uv_bounds: tuple[float, float, float, float] | None = None
    triangle_count: int = 0
    heel_offset_height: float | None = None
    detail_mask: int | None = None
    warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.source_type not in ("armor_part", "costume"):
            raise ValueError(f"source_type must be armor_part or costume, got {self.source_type!r}")
        if self.mode not in ("A", "B", "C"):
            raise ValueError(f"mode must be A, B, or C, got {self.mode!r}")
        if self.target_client not in TARGET_CLIENTS:
            raise ValueError(f"target_client must be 1.2 or aaclassic, got {self.target_client!r}")
        if self.uv_bounds is not None and len(self.uv_bounds) != 4:
            raise ValueError("uv_bounds must be (min_u, min_v, max_u, max_v)")


@dataclass(frozen=True)
class IslandTransform:
    """2D affine placed on the master gender atlas and replayed per race."""

    island_id: int
    donor_part_id: str
    src_bounds: tuple[float, float, float, float]
    tx: float
    ty: float
    scale_u: float
    scale_v: float
    rot90: int
    tile: Literal["left", "right"] | None = None

    def __post_init__(self) -> None:
        if self.rot90 not in (0, 1, 2, 3):
            raise ValueError(f"rot90 must be 0..3 quarter-turns, got {self.rot90}")
        if len(self.src_bounds) != 4:
            raise ValueError("src_bounds must be (u0, v0, u1, v1)")
        if self.tile not in (None, "left", "right"):
            raise ValueError(f"tile must be left, right, or None, got {self.tile!r}")


@dataclass(frozen=True)
class AtlasTransformManifest:
    """Phase 3 output consumed by multi-race UV replay (propagate)."""

    master_variant: str
    target_client: TargetClient
    islands: tuple[IslandTransform, ...] = ()
    width: int = 2048
    height: int = 1024
    specular_width: int = 1024
    specular_height: int = 512

    def __post_init__(self) -> None:
        if self.target_client not in TARGET_CLIENTS:
            raise ValueError(f"target_client must be 1.2 or aaclassic, got {self.target_client!r}")


@dataclass(frozen=True)
class ValidationIssue:
    level: IssueLevel
    rule: str
    message: str
    scope: str = ""

    def __post_init__(self) -> None:
        if self.level not in ("error", "warning"):
            raise ValueError(f"level must be error or warning, got {self.level!r}")


@dataclass(frozen=True)
class ValidationReport:
    """Must-rule failures halt export; Should-rule hits stay warnings."""

    errors: tuple[ValidationIssue, ...] = ()
    warnings: tuple[ValidationIssue, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.errors


@dataclass(frozen=True)
class VariantBuildResult:
    """One race/gender file set handed to the existing 0x745 writer and DB packager."""

    variant: str
    target_client: TargetClient
    chr_path: str
    report: ValidationReport
    mtl_path: str | None = None
    dds_paths: tuple[str, ...] = ()
    lod_paths: tuple[str, ...] = ()
    triangle_count: int = 0
    strategy: PropagateStrategy = "native_uv_replay"

    def __post_init__(self) -> None:
        if self.target_client not in TARGET_CLIENTS:
            raise ValueError(f"target_client must be 1.2 or aaclassic, got {self.target_client!r}")
        if self.strategy not in ("native_uv_replay", "master_refit"):
            raise ValueError(f"unknown propagate strategy {self.strategy!r}")


@dataclass(frozen=True)
class CatalogAsset:
    """One row of the Phase 0 profiler catalog (parts/, costume/, nude base)."""

    client: TargetClient
    kind: AssetKind
    race: str
    gender: str
    variant: str
    asset_key: str
    slot: str | None = None
    subtype: str | None = None
    cdf_path: str | None = None
    chr_path: str | None = None
    mtl_path: str | None = None
    dds_paths: tuple[str, ...] = ()
    file_version: int | None = None
    chunk_versions: tuple[tuple[str, int], ...] = ()
    texture_width: int | None = None
    texture_height: int | None = None
    texture_fourcc: str | None = None
    normal_polarity: NormalPolarity | None = None
    uv_bounds: tuple[float, float, float, float] | None = None
    bind_pose_max_delta_m: float | None = None
    bind_pose_base: str | None = None
    cross_race_uv_match: bool | None = None
    notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.client not in TARGET_CLIENTS:
            raise ValueError(f"client must be 1.2 or aaclassic, got {self.client!r}")
        if self.kind not in ("part", "costume", "base", "nude", "other"):
            raise ValueError(f"unknown catalog kind {self.kind!r}")
        if self.normal_polarity not in (None, "y_plus", "y_minus", "unclear"):
            raise ValueError(f"unknown normal polarity {self.normal_polarity!r}")


class ToolkitAdapter(ABC):
    """Facade over the existing exporter and database writer.

    Subclasses wrap the functions named on each method. They must not reimplement
    CryEngine 0x745/0x801 IO, MTL XML, DDS blocks, or SQL generation. This class
    is abstract and cannot be constructed.

    ``read_file`` is ``aacm.chr.CostumeChr.read_file(path) -> CostumeChr``.
    Instance methods on that object (not re-declared here, because they need the
    chr as ``self``) are ``write_file(path) -> None``, ``to_bytes() -> bytes``,
    ``check(atol=2e-5) -> list[str]``, ``summary() -> dict``, and ``translate(offset) -> None``.

    Blender entry points below are invoked only inside Blender. Importing this
    module must not import ``bpy``.
    """

    @abstractmethod
    def read_file(self, path):
        """``aacm.chr.CostumeChr.read_file(path) -> CostumeChr``."""

    @abstractmethod
    def build_chr(self, mesh, donor, base=None, material_ids=None, mtl_name=None):
        """``aacm.build.build_chr(mesh, donor, base=None, material_ids=None, mtl_name=None) -> tuple[CostumeChr, dict]``."""

    @abstractmethod
    def build_lod_chr(self, mesh, donor_lod, lod0_bone_names, material_ids=None, mtl_name=None):
        """``aacm.build.build_lod_chr(mesh, donor_lod, lod0_bone_names, material_ids=None, mtl_name=None) -> tuple[CostumeChr, dict]``."""

    @abstractmethod
    def set_mtl_name(self, chr_obj, mtl_name: str) -> int:
        """``aacm.build.set_mtl_name(chr_obj, mtl_name) -> int``."""

    @abstractmethod
    def from_chr(self, chr_, bone_names=None, material_names=None):
        """``aacm.meshdata.from_chr(chr_, bone_names=None, material_names=None) -> SkinnedMesh``."""

    @abstractmethod
    def parse(self, source):
        """``aacm.mtl.parse(source) -> MaterialFile``."""

    @abstractmethod
    def generate(self, template, target, variant, *, src_target=None, textures=None, strict: bool = False, refs_root=None):
        """``aacm.mtl.generate(template, target, variant, *, src_target=None, textures=None, strict=False, refs_root=None) -> GenerateResult``."""

    @abstractmethod
    def write(self, mat, path) -> None:
        """``aacm.mtl.write(mat, path) -> None``."""

    @abstractmethod
    def dumps(self, mat) -> str:
        """``aacm.mtl.dumps(mat) -> str``."""

    @abstractmethod
    def load_skin_block(self, target: str, variant: str, refs_root=None):
        """``aacm.mtl.load_skin_block(target, variant, refs_root=None) -> list[SubMaterial]``."""

    @abstractmethod
    def translate_genmask(self, genmask, src_target, dst_target, shader, *, dst_shader=None, strict: bool = False, refs_root=None):
        """``aacm.mtl.translate_genmask(...) -> tuple[int, list[str]]``."""

    @abstractmethod
    def read_info(self, data: bytes):
        """``aacm.dds.read_info(data) -> DdsInfo``."""

    @abstractmethod
    def encode_bc1(self, rgb, alpha=None) -> bytes:
        """``aacm.dds.encode_bc1(rgb, alpha=None) -> bytes``."""

    @abstractmethod
    def encode_normal_map(self, n, mips: int) -> bytes:
        """``aacm.dds.encode_normal_map(n, mips) -> bytes``."""

    @abstractmethod
    def write_dds(self, width: int, height: int, mips: int, fourcc: bytes, cry_flags: int, image_data: bytes, cry: bool = True) -> bytes:
        """``aacm.dds.write_dds(width, height, mips, fourcc, cry_flags, image_data, cry=True) -> bytes``."""

    @abstractmethod
    def write_diffuse(self, rgb, alpha=None, spec=None) -> bytes:
        """``aacm.dds.write_diffuse(rgb, alpha=None, spec=aacm.dds.DIFFUSE) -> bytes``.

        A concrete wrapper passes ``aacm.dds.DIFFUSE`` when ``spec`` is None.
        """

    @abstractmethod
    def write_normal(self, n, spec=None) -> bytes:
        """``aacm.dds.write_normal(n, spec=aacm.dds.NORMAL) -> bytes``.

        A concrete wrapper passes ``aacm.dds.NORMAL`` when ``spec`` is None.
        """

    @abstractmethod
    def write_specular(self, rgb, spec=None) -> bytes:
        """``aacm.dds.write_specular(rgb, spec=aacm.dds.SPECULAR) -> bytes``.

        A concrete wrapper passes ``aacm.dds.SPECULAR`` when ``spec`` is None.
        """

    @abstractmethod
    def write_icon(self, rgba, spec=None) -> bytes:
        """``aacm.dds.write_icon(rgba, spec=aacm.dds.ICON) -> bytes``.

        A concrete wrapper passes ``aacm.dds.ICON`` when ``spec`` is None.
        """

    @abstractmethod
    def build_rows(self, project, target: str = "1.2"):
        """``aacm.db12.build_rows(project, target="1.2") -> dict``. ``target`` is an aacm id (``1.2`` or ``aac35``)."""

    @abstractmethod
    def to_sql(self, rows) -> str:
        """``aacm.db12.to_sql(rows) -> str``."""

    @abstractmethod
    def apply_sqlite(self, db_path, rows, *, backup: bool = True):
        """``aacm.db12.apply_sqlite(db_path, rows, *, backup=True) -> Path | None``."""

    @abstractmethod
    def export_neutral(self, rows, out_dir):
        """``aacm.db12.export_neutral(rows, out_dir) -> list[Path]``."""

    @abstractmethod
    def build_release(self, project, target, out_dir, *, base_dir=None, refs_root=None, generate_lods=None):
        """``aacm.package.build_release(project, target, out_dir, *, base_dir=None, refs_root=None, generate_lods=None) -> ReleaseBuild``."""

    @abstractmethod
    def patch_12_pak(self, release, pak_path) -> str:
        """``aacm.package.patch_12_pak(release, pak_path) -> str``."""

    @abstractmethod
    def package_aaclassic_folder(self, release, dest_dir):
        """``aacm.package.package_aaclassic_folder(release, dest_dir) -> Path``."""

    @abstractmethod
    def export_object(self, obj, bone_names, uv_map=None):
        """``aacm.blender.exporter.export_object(obj, bone_names, uv_map=None) -> tuple[ExportMesh, dict]``."""

    @abstractmethod
    def import_chr(self, path, name=None, bone_names=None, with_armature: bool = True, refs_root=None, collection: str = "AA Reference"):
        """``aacm.blender.importer.import_chr(path, name=None, bone_names=None, with_armature=True, refs_root=None, collection="AA Reference")``."""
