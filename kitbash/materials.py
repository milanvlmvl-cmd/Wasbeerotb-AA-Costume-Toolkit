"""Consolidate donor costume materials into the canonical slot table.

Slot order is what the client binds. Names are not. The table is:

0. ``cos`` — Illum, split specular
1. ``skin`` — Humanskin copied verbatim from the same race, gender, and client.
   Ferre (``fe_f`` / ``fe_m``) expands to skin then fur. The whole skin run is
   omitted when ``skin_tri_count`` is 0.
2. ``cos2`` — Cloth, colour specular
3+. ``metal``, ``glass``, ``cut`` when a donor actually uses that shader.
   ``Layeredmaterial`` is kept only on AAClassic; on 1.2 it is downgraded to Illum.

Costume maps are repointed at ``nuian/<gender>/costume/<code>_{df,ddn,sp}.dds``
(Rules F6 and A5). ``gender`` is the stock folder ``female`` or ``male``.

Rule A9, applied only when ``target_client == "1.2"``:

- ``Layeredmaterial`` becomes ``Illum``
- ``%TESSELLATION`` ``0x8000000000000000`` becomes ``0x8000``
- dye-mask textures stay on Illum and are removed from every other shader
- AAClassic-only GenMask bits are cleared (see :data:`AAC_ONLY_GENMASK_BITS`)

AAClassic keeps those bits and the bit-63 tessellation flag. Stock XML carried on
the donor — ``MtlFlags``, texture ``sRGB``, ``RecursiveData`` — is copied, not
rebuilt. Skin blocks come from :func:`aacm.mtl.load_skin_block` or from the
in-memory block the caller already parsed. A missing stock block is an error.
This module does not invent a Humanskin shader.

GenMask translation goes through :func:`aacm.mtl.translate_genmask`. The explicit
bit masks below still run, because a checkout without ``refs/`` has no ``.ext``
tables and the translation would otherwise leave AAClassic bits in place.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Sequence

from aacm.mtl import (
    GLOSSNESS_GLOSSZ,
    SPLIT_GLOSS_MAP,
    MaterialFile,
    SubMaterial,
    TextureSlot,
    load_shader_flags,
    load_skin_block,
    parse,
    set_specular_mode,
    translate_genmask,
)
from kitbash.ir import VARIANTS_AAC, aacm_target_name

_CODE_RE = re.compile(r"^sk_[a-z0-9_]+$")

# Rule A9. Bits are cleared on 1.2 and left untouched on aaclassic.
AAC_ONLY_GENMASK_BITS: Mapping[str, frozenset[int]] = {
    "cloth": frozenset({0x400000000, 0x200000000}),
    "metal": frozenset({0x400000000}),
    "illum": frozenset({0x200000000000, 0x100000000000, 0x1000000000, 0x20}),
}
TESSELLATION_AAC = 0x8000000000000000
TESSELLATION_12 = 0x8000

# Documented Illum split flags used when the shader .ext table is not on disk.
_FALLBACK_SPLIT_BIT = 0x8
_FALLBACK_GLOSSZ_BIT = 0x800000000

_DIFFUSE_MAPS = frozenset({"diffuse"})
_NORMAL_MAPS = frozenset({"normalmap", "bumpmap", "normals"})
_SPECULAR_MAPS = frozenset({"specular"})
_DYE_MAPS = frozenset({"custom", "[1] custom", "dye", "dyemask"})

_CANONICAL_SHADER = {
    "illum": "Illum",
    "cloth": "Cloth",
    "humanskin": "Humanskin",
    "metal": "Metal",
    "glass": "Glass",
    "cut": "Cut",
    "layeredmaterial": "Layeredmaterial",
}
_FORBIDDEN_SHADERS = frozenset({"strengthen", "liquid_pul"})
_OPTIONAL_ORDER = ("metal", "glass", "cut", "layeredmaterial")

# Stock baselines used only to fill PublicParams keys the donor left unset.
_ILLUM_BASELINE = {
    "AlphaTest": "0.63",
    "Shininess": "255",
    "FresnelScale": "6",
    "ReflectAmount": "2",
}
_CLOTH_BASELINE = {
    "AlphaTest": "0.5",
    "Shininess": "3.5",
}

FERRE_VARIANTS = frozenset({"fe_f", "fe_m"})


class MaterialsError(ValueError):
    """Donor materials could not be consolidated without breaking a Must rule."""


@dataclass(frozen=True)
class ConsolidatedMaterial:
    """One variant ``.mtl`` plus the slot names in mesh-subset order."""

    material: MaterialFile
    slot_names: tuple[str, ...]
    warnings: tuple[str, ...] = ()

    @property
    def submaterials(self) -> list[SubMaterial]:
        return self.material.submaterials


def gender_folder(variant_or_gender: str) -> str:
    """Stock character folder: ``female`` or ``male``.

    Accepts ``f`` / ``m``, ``female`` / ``male``, or a variant prefix such as ``fe_f``.
    """
    token = variant_or_gender.strip().lower()
    if token in ("f", "female"):
        return "female"
    if token in ("m", "male"):
        return "male"
    if "_" in token:
        return gender_folder(token.rsplit("_", 1)[-1])
    raise MaterialsError(f"cannot resolve a female/male folder from {variant_or_gender!r}")


def costume_texture_path(gender: str, costume_code: str, kind: str) -> str:
    """``nuian/<gender>/costume/<code>_{df,ddn,sp}.dds`` (Rules F6, A5)."""
    suffixes = {
        "df": "df",
        "diffuse": "df",
        "ddn": "ddn",
        "normal": "ddn",
        "normalmap": "ddn",
        "bumpmap": "ddn",
        "sp": "sp",
        "specular": "sp",
    }
    try:
        suffix = suffixes[kind.strip().lower()]
    except KeyError as exc:
        raise MaterialsError(f"texture kind must be df, ddn, or sp, got {kind!r}") from exc
    if not isinstance(costume_code, str) or not _CODE_RE.fullmatch(costume_code):
        raise MaterialsError(
            f"F1: costume_code must be lowercase sk_*, got {costume_code!r}"
        )
    return f"nuian/{gender_folder(gender)}/costume/{costume_code}_{suffix}.dds"


def sanitize_genmask(genmask: int, shader: str, target_client: str) -> int:
    """Apply Rule A9 bit edits. AAClassic is returned unchanged.

    On 1.2, bit 63 (``%TESSELLATION``) is replaced with ``0x8000`` and the
    shader's AAClassic-only bits are cleared. Unrelated bits stay.
    """
    _check_client(target_client)
    if isinstance(genmask, bool) or not isinstance(genmask, int):
        raise MaterialsError(f"GenMask must be an int, got {genmask!r}")
    if target_client != "1.2":
        return genmask
    mask = genmask
    if mask & TESSELLATION_AAC:
        mask = (mask & ~TESSELLATION_AAC) | TESSELLATION_12
    shader_key = shader.lower()
    if shader_key == "layeredmaterial":
        shader_key = "illum"
    for bit in AAC_ONLY_GENMASK_BITS.get(shader_key, ()):
        mask &= ~bit
    return mask


def sanitize_submaterial(
    sub: SubMaterial,
    target_client: str,
    *,
    src_target: str | None = None,
    refs_root: str | Path | None = None,
) -> tuple[SubMaterial, tuple[str, ...]]:
    """Return a copy of ``sub`` with Rule A9 shader, GenMask, and dye edits applied.

    Does not retarget texture paths and does not replace Humanskin. Callers that
    want the full slot table use :func:`consolidate_materials`.
    """
    _check_client(target_client)
    out = copy.deepcopy(sub)
    warnings: list[str] = []
    src_shader = out.shader
    if target_client == "1.2" and out.shader.lower() == "layeredmaterial":
        out.shader = "Illum"
        warnings.append(f"slot {out.name!r}: Layeredmaterial downgraded to Illum (A9)")
    dst_target = aacm_target_name(target_client)
    src_name = _shader_target(src_target, default="aac35" if target_client == "1.2" else dst_target)
    root = Path(refs_root) if refs_root is not None else None
    translated, gm_warnings = translate_genmask(
        out.genmask,
        src_name,
        dst_target,
        src_shader,
        dst_shader=out.shader,
        strict=False,
        refs_root=root,
    )
    warnings.extend(f"slot {out.name!r}: {item}" for item in gm_warnings)
    out.genmask = sanitize_genmask(translated, out.shader, target_client)
    if target_client == "1.2" and out.shader.lower() != "illum":
        before = len(out.textures)
        out.textures = [tex for tex in out.textures if not _is_dye_map(tex.map)]
        if len(out.textures) != before:
            warnings.append(f"slot {out.name!r}: dye mask removed; dye masks are Illum-only on 1.2 (A9)")
    out.genmask = sanitize_genmask(out.genmask, out.shader, target_client)
    return out, tuple(warnings)


def consolidate_materials(
    donors: MaterialFile | str | Sequence[SubMaterial],
    *,
    target_client: str,
    variant: str,
    costume_code: str,
    skin_tri_count: int,
    skin_block: MaterialFile | str | Sequence[SubMaterial] | None = None,
    refs_root: str | Path | None = None,
    src_target: str | None = None,
) -> ConsolidatedMaterial:
    """Build one variant material in canonical slot order.

    ``donors`` is a parsed :class:`~aacm.mtl.MaterialFile`, a ``.mtl`` XML string,
    or the donor :class:`~aacm.mtl.SubMaterial` list. Donor Humanskin slots are
    discarded. ``skin_block``, when given, is the already-parsed stock skin run
    (a submaterial list, a material file, or XML). When it is omitted and
    ``skin_tri_count`` is positive, the stock block is loaded with
    :func:`aacm.mtl.load_skin_block`.
    """
    _check_client(target_client)
    if variant not in VARIANTS_AAC:
        raise MaterialsError(f"unknown variant {variant!r}; expected one of {', '.join(VARIANTS_AAC)}")
    if not isinstance(costume_code, str) or not _CODE_RE.fullmatch(costume_code):
        raise MaterialsError(f"F1: costume_code must be lowercase sk_*, got {costume_code!r}")
    if isinstance(skin_tri_count, bool) or not isinstance(skin_tri_count, int) or skin_tri_count < 0:
        raise MaterialsError(f"skin_tri_count must be a non-negative int, got {skin_tri_count!r}")

    donor_subs, root_attrs, root_params, root_extra = _coerce_material(donors, label="donors")
    if not donor_subs:
        raise MaterialsError("donors must contain at least one submaterial")

    buckets: dict[str, list[SubMaterial]] = {key: [] for key in ("illum", "cloth", "metal", "glass", "cut", "layeredmaterial")}
    for sub in donor_subs:
        shader = sub.shader.lower()
        if shader == "humanskin":
            continue
        if shader in _FORBIDDEN_SHADERS:
            raise MaterialsError(
                f"shader {sub.shader!r} is not allowed on a costume (forbidden on 1.2 and not a canonical slot)"
            )
        if shader == "layeredmaterial":
            buckets["illum" if target_client == "1.2" else "layeredmaterial"].append(sub)
            continue
        if shader not in buckets:
            allowed = ", ".join(sorted(_CANONICAL_SHADER))
            raise MaterialsError(f"shader {sub.shader!r} is not one of {allowed}")
        buckets[shader].append(sub)

    warnings: list[str] = []
    root = Path(refs_root) if refs_root is not None else None
    cos = _build_costume_slot(
        buckets["illum"][0] if buckets["illum"] else None,
        name="cos",
        shader="Illum",
        split=True,
        target_client=target_client,
        variant=variant,
        costume_code=costume_code,
        src_target=src_target,
        refs_root=root,
        warnings=warnings,
    )
    cos2 = _build_costume_slot(
        buckets["cloth"][0] if buckets["cloth"] else None,
        name="cos2",
        shader="Cloth",
        split=False,
        target_client=target_client,
        variant=variant,
        costume_code=costume_code,
        src_target=src_target,
        refs_root=root,
        warnings=warnings,
    )
    skin_slots = _resolve_skin_slots(
        target_client=target_client,
        variant=variant,
        skin_tri_count=skin_tri_count,
        skin_block=skin_block,
        refs_root=root,
    )
    optional: list[SubMaterial] = []
    optional_names = {"metal": "metal", "glass": "glass", "cut": "cut", "layeredmaterial": "layered"}
    for key in _OPTIONAL_ORDER:
        donors_for = buckets[key]
        if not donors_for:
            continue
        optional.append(
            _build_costume_slot(
                donors_for[0],
                name=optional_names[key],
                shader=_CANONICAL_SHADER[key],
                split=False,
                target_client=target_client,
                variant=variant,
                costume_code=costume_code,
                src_target=src_target,
                refs_root=root,
                warnings=warnings,
            )
        )

    ordered = [cos, *skin_slots, cos2, *optional]
    material = MaterialFile(
        attrs=root_attrs,
        submaterials=ordered,
        public_params=root_params,
        extra_children=root_extra,
    )
    return ConsolidatedMaterial(
        material=material,
        slot_names=tuple(sub.name for sub in ordered),
        warnings=tuple(warnings),
    )


def _check_client(target_client: str) -> None:
    if target_client not in ("1.2", "aaclassic"):
        raise MaterialsError(
            f"target_client must be \"1.2\" or \"aaclassic\", got {target_client!r}"
        )


def _shader_target(name: str | None, *, default: str) -> str:
    if name is None:
        return default
    if name in ("1.2", "aac35"):
        return name
    return aacm_target_name(name)


def _coerce_material(
    source: MaterialFile | str | Sequence[SubMaterial],
    *,
    label: str,
) -> tuple[list[SubMaterial], dict[str, str], dict[str, str] | None, list]:
    if isinstance(source, MaterialFile):
        params = dict(source.public_params) if source.public_params is not None else None
        extra = [copy.deepcopy(child) for child in source.extra_children]
        return list(source.submaterials), dict(source.attrs), params, extra
    if isinstance(source, str):
        parsed = parse(source)
        params = dict(parsed.public_params) if parsed.public_params is not None else None
        extra = [copy.deepcopy(child) for child in parsed.extra_children]
        return list(parsed.submaterials), dict(parsed.attrs), params, extra
    if isinstance(source, Sequence):
        subs: list[SubMaterial] = []
        for item in source:
            if not isinstance(item, SubMaterial):
                raise MaterialsError(f"{label} sequence must contain SubMaterial objects, got {type(item).__name__}")
            subs.append(item)
        return subs, {"MtlFlags": "524544", "SpecularLevel": "1"}, None, []
    raise MaterialsError(
        f"{label} must be a MaterialFile, an XML string, or a sequence of SubMaterial, got {type(source).__name__}"
    )


def _resolve_skin_slots(
    *,
    target_client: str,
    variant: str,
    skin_tri_count: int,
    skin_block: MaterialFile | str | Sequence[SubMaterial] | None,
    refs_root: Path | None,
) -> list[SubMaterial]:
    if skin_tri_count == 0:
        return []
    if skin_block is None:
        try:
            loaded = load_skin_block(aacm_target_name(target_client), variant, refs_root)
        except FileNotFoundError as exc:
            raise MaterialsError(
                f"A3: stock Humanskin block for {variant} on {target_client} could not be loaded ({exc}). "
                "Refusing to invent a Humanskin shader."
            ) from exc
        block = [copy.deepcopy(sub) for sub in loaded]
    else:
        block, _attrs, _params, _extra = _coerce_material(skin_block, label="skin_block")
        block = [copy.deepcopy(sub) for sub in block]
    if not block:
        raise MaterialsError(
            f"A3: stock skin block for {variant} is empty while {skin_tri_count} skin triangles survive. "
            "Refusing to invent a Humanskin shader."
        )
    if variant in FERRE_VARIANTS and len(block) < 2:
        raise MaterialsError(
            f"A3: Ferre variant {variant} must expand to skin and fur (got {len(block)} stock submaterial(s)). "
            "Refusing to invent the missing fur slot."
        )
    return block


def _build_costume_slot(
    donor: SubMaterial | None,
    *,
    name: str,
    shader: str,
    split: bool,
    target_client: str,
    variant: str,
    costume_code: str,
    src_target: str | None,
    refs_root: Path | None,
    warnings: list[str],
) -> SubMaterial:
    if donor is None:
        sub = SubMaterial(
            name=name,
            shader=shader,
            genmask=0,
            attrs={"MtlFlags": "524544", "SpecularLevel": "1"},
            textures=[
                TextureSlot("Diffuse", "donor_df.dds", {"sRGB": "2"}, {}),
                TextureSlot("Normalmap", "donor_ddn.dds", {}, {}),
                TextureSlot("Specular", "donor_sp.dds", {"sRGB": "2"}, {}),
            ],
            public_params={},
            has_textures_elem=True,
        )
        if shader == "Cut":
            sub.textures = []
    else:
        sub = copy.deepcopy(donor)
        sub.name = name
        if target_client == "1.2" and sub.shader.lower() == "layeredmaterial":
            sub.shader = "Illum"
            warnings.append(f"slot {name!r}: Layeredmaterial downgraded to Illum (A9)")
        else:
            sub.shader = shader
    sanitized, san_warnings = sanitize_submaterial(
        sub,
        target_client,
        src_target=src_target,
        refs_root=refs_root,
    )
    # sanitize_submaterial deep-copies again and may rename the shader. Keep the slot name.
    sanitized.name = name
    if sanitized.shader.lower() == "layeredmaterial" and target_client == "1.2":
        sanitized.shader = "Illum"
    warnings.extend(san_warnings)
    _apply_specular_mode(sanitized, split=split, target_client=target_client, refs_root=refs_root)
    sanitized.genmask = sanitize_genmask(sanitized.genmask, sanitized.shader, target_client)
    _fill_baseline(sanitized)
    if sanitized.shader.lower() != "cut":
        _retarget_textures(sanitized, variant, costume_code)
    elif target_client == "1.2":
        sanitized.textures = [tex for tex in sanitized.textures if not _is_dye_map(tex.map)]
    return sanitized


def _apply_specular_mode(
    sub: SubMaterial,
    *,
    split: bool,
    target_client: str,
    refs_root: Path | None,
) -> None:
    """Illum ``cos`` is split-spec. Cloth ``cos2`` stays colour-spec and never takes split bits."""
    target = aacm_target_name(target_client)
    shader = sub.shader.lower()
    if shader == "cloth":
        sub.genmask &= ~_split_bits(target, refs_root)
        return
    if shader != "illum":
        return
    set_specular_mode(sub, split, glossz=True, target=target, refs_root=refs_root)
    bits = _split_bits(target, refs_root)
    if split:
        sub.genmask |= bits
    else:
        sub.genmask &= ~bits


def _split_bits(target: str, refs_root: Path | None) -> int:
    table = load_shader_flags(target, "illum", refs_root)
    if table is None:
        return _FALLBACK_SPLIT_BIT | _FALLBACK_GLOSSZ_BIT
    mask = 0
    for flag in (SPLIT_GLOSS_MAP, GLOSSNESS_GLOSSZ):
        bit = table.name_to_mask.get(flag)
        if bit:
            mask |= bit
    return mask or (_FALLBACK_SPLIT_BIT | _FALLBACK_GLOSSZ_BIT)


def _fill_baseline(sub: SubMaterial) -> None:
    baseline = _ILLUM_BASELINE if sub.shader.lower() == "illum" else _CLOTH_BASELINE if sub.shader.lower() == "cloth" else None
    if baseline is None:
        return
    params = dict(sub.public_params or {})
    for key, value in baseline.items():
        params.setdefault(key, value)
    sub.public_params = params


def _retarget_textures(sub: SubMaterial, variant: str, costume_code: str) -> None:
    gender = gender_folder(variant)
    for tex in sub.textures:
        kind = _texture_kind(tex.map)
        if kind is None:
            continue
        tex.file = costume_texture_path(gender, costume_code, kind)


def _texture_kind(map_name: str) -> str | None:
    key = map_name.strip().lower()
    if key in _DIFFUSE_MAPS:
        return "df"
    if key in _NORMAL_MAPS:
        return "ddn"
    if key in _SPECULAR_MAPS:
        return "sp"
    return None


def _is_dye_map(map_name: str) -> bool:
    key = map_name.strip().lower()
    return key in _DYE_MAPS or "dye" in key
