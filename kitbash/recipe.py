"""Declarative YAML/JSON kitbash recipes.

A recipe names the costume code (Rule F1, lowercase ``sk_*``), the target client
(``1.2`` or ``aaclassic``), genders with Rule D6 ``char_gender_id``, an ordered
parts list, skin-culling thresholds, and metadata authorities whose item ids sit
at or above ``9_000_000``. Must-rule violations raise :class:`RecipeError` with
every problem listed. Nothing is dropped quietly.

JSON uses the standard library. YAML uses PyYAML when it is installed; a missing
PyYAML install raises :class:`RecipeError` instead of skipping the file.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from kitbash.ir import (
    ALLOWED_SHADERS,
    DEFAULT_LAYER_ORDER,
    MIN_ITEM_ID,
    SHADERS_AAC_ONLY,
    PartSelector,
    TargetClient,
    aacm_target_name,
    char_gender_id_for,
    variants_for,
)

_CODE_RE = re.compile(r"^sk_[a-z0-9_]+$")
_ID_FIELDS = (
    "item_id",
    "armor_asset_id",
    "icon_id_f",
    "icon_id_m",
    "item_asset_id_start",
)
_SELECTOR_KINDS = ("all", "by_bones", "by_islands", "by_plane", "mask_file")
_TOP_KEYS = {
    "costume_code",
    "name",
    "description",
    "target_client",
    "genders",
    "char_gender_id",
    "mode",
    "variants",
    "parts",
    "skin_culling",
    "metadata",
}
_PART_KEYS = {
    "id",
    "source_type",
    "asset",
    "selector",
    "layer_order",
    "shader_override",
    "invert_normal_y",
    "slot",
    "texel_density_scale",
}
_SELECTOR_KEYS = {
    "kind",
    "bones",
    "island_ids",
    "exclude_islands",
    "plane_anchor_bone",
    "plane_offset_m",
    "plane_normal",
    "mask_file",
}
_CULL_KEYS = {
    "cutoff_m",
    "ray_count",
    "min_hits",
    "tilt_deg",
    "safety_rings",
    "inset_mm",
    "keep_skin_zones",
    "protect_neck",
    "exclude_alpha_test",
}
_META_KEYS = set(_ID_FIELDS) | {
    "heel_source",
    "detail_source",
    "detail_fallback",
    "heel_offset_height",
}


class RecipeError(ValueError):
    """One or more Must-rule violations in a kitbash recipe."""

    def __init__(self, errors: list[str], source: str = ""):
        self.errors = list(errors)
        self.source = source
        head = f"{source}: " if source else ""
        body = "\n- ".join(self.errors)
        super().__init__(f"{head}invalid kitbash recipe:\n- {body}")


@dataclass(frozen=True)
class SkinCullingConfig:
    """Occlusion thresholds assemble uses on ``<r>_<g>_nude.chr``."""

    cutoff_m: float = 0.06
    ray_count: int = 7
    min_hits: int = 5
    tilt_deg: float = 35.0
    safety_rings: int = 1
    inset_mm: float = 2.5
    keep_skin_zones: tuple[str, ...] = ()
    protect_neck: bool = True
    exclude_alpha_test: bool = True


@dataclass(frozen=True)
class MetadataAuthority:
    """Which donor supplies heel height and the headwear detail bitmask, plus new ids."""

    heel_source: str | None
    detail_source: str | None
    item_id: int
    armor_asset_id: int
    icon_id_f: int
    icon_id_m: int
    item_asset_id_start: int
    detail_fallback: int = 0xE000
    heel_offset_height: float | None = None


@dataclass(frozen=True)
class PartEntry:
    id: str
    source_type: str
    asset: str
    selector: PartSelector
    layer_order: int = 0
    shader_override: str | None = None
    invert_normal_y: bool = False
    slot: str | None = None
    texel_density_scale: float = 1.0


@dataclass(frozen=True)
class KitbashSpec:
    costume_code: str
    target_client: TargetClient
    genders: tuple[str, ...]
    char_gender_id: int
    parts: tuple[PartEntry, ...]
    skin_culling: SkinCullingConfig
    metadata: MetadataAuthority
    mode: str
    variants: tuple[str, ...]
    name: str = ""
    description: str = ""

    @property
    def target_aacm(self) -> str:
        """``aacm.targets.get_target`` name (``aaclassic`` -> ``aac35``)."""
        return aacm_target_name(self.target_client)


def load_recipe(path: str | Path) -> KitbashSpec:
    """Parse a ``.json``, ``.yaml``, or ``.yml`` recipe file."""
    p = Path(path)
    if not p.is_file():
        raise RecipeError([f"recipe file does not exist: {p}"], source=str(p))
    text = p.read_text(encoding="utf-8")
    suffix = p.suffix.lower()
    try:
        if suffix == ".json":
            data = json.loads(text)
        elif suffix in (".yaml", ".yml"):
            data = _load_yaml(text, source=str(p))
        else:
            data = _load_either(text, source=str(p))
    except RecipeError:
        raise
    except json.JSONDecodeError as exc:
        raise RecipeError([f"JSON syntax error: {exc}"], source=str(p)) from exc
    return parse_recipe(data, source=str(p))


def parse_recipe(data: Any, *, source: str = "<memory>") -> KitbashSpec:
    """Validate a decoded mapping and return a :class:`KitbashSpec`."""
    errors: list[str] = []
    if not isinstance(data, Mapping):
        raise RecipeError(["recipe root must be a mapping of fields"], source=source)

    unknown = sorted(set(data) - _TOP_KEYS)
    if unknown:
        errors.append(f"unknown recipe fields {unknown} (refusing to ignore them)")

    code = data.get("costume_code", None)
    if not isinstance(code, str) or not _CODE_RE.fullmatch(code):
        errors.append(
            "F1: costume_code must be lowercase sk_* (letters, digits, underscores), "
            f"got {code!r}"
        )

    client = data.get("target_client", None)
    if client not in ("1.2", "aaclassic"):
        errors.append(
            "target_client must be \"1.2\" or \"aaclassic\" "
            f"(aacm's internal id aac35 is not accepted here), got {client!r}"
        )

    genders = _parse_genders(data.get("genders", None), errors)
    gender_id = _parse_gender_id(data, genders, errors)

    parts = _parse_parts(data.get("parts", None), client if client in ("1.2", "aaclassic") else None, errors)
    mode = _parse_mode(data.get("mode", None), parts, errors)
    variant_list = _parse_variants(
        data.get("variants", None),
        client if client in ("1.2", "aaclassic") else None,
        genders,
        errors,
    )
    culling = _parse_culling(data.get("skin_culling", None), errors)
    metadata = _parse_metadata(data.get("metadata", None), errors)
    name = _optional_str(data.get("name"), "name", errors) or ""
    description = _optional_str(data.get("description"), "description", errors) or ""

    if errors:
        raise RecipeError(errors, source=source)

    assert isinstance(code, str)
    assert client in ("1.2", "aaclassic")
    assert genders is not None and gender_id is not None
    assert parts is not None and mode is not None and variant_list is not None
    assert culling is not None and metadata is not None
    return KitbashSpec(
        costume_code=code,
        name=name,
        description=description,
        target_client=client,
        genders=genders,
        char_gender_id=gender_id,
        mode=mode,
        variants=variant_list,
        parts=tuple(parts),
        skin_culling=culling,
        metadata=metadata,
    )


def _optional_str(value: Any, label: str, errors: list[str]) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        errors.append(f"{label} must be a string, got {type(value).__name__}")
        return None
    return value


def _parse_genders(value: Any, errors: list[str]) -> tuple[str, ...] | None:
    if not isinstance(value, list) or not value:
        errors.append("genders must be a non-empty list of \"f\" and/or \"m\" (Rule D6)")
        return None
    if any(not isinstance(g, str) for g in value):
        errors.append("genders entries must be strings \"f\" or \"m\"")
        return None
    if len(value) != len(set(value)):
        errors.append(f"genders contains duplicates: {value}")
        return None
    bad = [g for g in value if g not in ("f", "m")]
    if bad:
        errors.append(f"genders must be \"f\" and/or \"m\" (Rule D6), got {bad}")
        return None
    # Stable order: female then male, matching variant prefix lists.
    return tuple(g for g in ("f", "m") if g in value)


def _parse_gender_id(data: Mapping[str, Any], genders: tuple[str, ...] | None, errors: list[str]) -> int | None:
    if genders is None:
        if "char_gender_id" in data and not _is_int(data.get("char_gender_id")):
            errors.append("char_gender_id must be an integer 0 (both), 1 (male), or 2 (female)")
        return None
    expected = char_gender_id_for(genders)
    if "char_gender_id" not in data or data.get("char_gender_id") is None:
        return expected
    raw = data.get("char_gender_id")
    if not _is_int(raw) or int(raw) not in (0, 1, 2):
        errors.append(
            "char_gender_id must be 0 (both), 1 (male only), or 2 (female only) (Rule D6), "
            f"got {raw!r}"
        )
        return None
    got = int(raw)
    if got != expected:
        errors.append(
            f"char_gender_id {got} does not match genders {list(genders)} "
            f"(Rule D6 requires {expected}: 0 both, 1 male only, 2 female only)"
        )
        return None
    return got


def _parse_mode(raw: Any, parts: list[PartEntry] | None, errors: list[str]) -> str | None:
    inferred: str | None = None
    if parts:
        kinds = {p.source_type for p in parts}
        if kinds == {"armor_part"}:
            inferred = "A"
        elif kinds == {"costume"}:
            inferred = "B"
        else:
            inferred = "C"
    if raw is None:
        if inferred is None:
            return None
        return inferred
    if raw not in ("A", "B", "C"):
        errors.append(f"mode must be A (armor parts), B (sliced costumes), or C (hybrid), got {raw!r}")
        return None
    if inferred is not None and raw != inferred:
        errors.append(
            f"mode {raw} does not match part source types "
            f"(armor_part only is A, costume only is B, a mix is C; inferred {inferred})"
        )
        return None
    return raw


def _parse_variants(
    raw: Any,
    client: str | None,
    genders: tuple[str, ...] | None,
    errors: list[str],
) -> tuple[str, ...] | None:
    if client is None or genders is None:
        return None
    legal = [v for v in variants_for(client) if v.rsplit("_", 1)[-1] in genders]
    if raw is None:
        return tuple(legal)
    if not isinstance(raw, list) or not raw or any(not isinstance(v, str) for v in raw):
        errors.append("variants must be a non-empty list of race_gender prefixes (nu_f, el_m, ...)")
        return None
    bad = [v for v in raw if v not in legal]
    if bad:
        blocked = [v for v in bad if client == "1.2" and v in ("dw_f", "dw_m", "wa_f", "wa_m")]
        if blocked:
            errors.append(
                "R2: 1.2 must not build Dwarf or Warborn variants "
                f"{blocked}; those skeletons are AAClassic-only"
            )
        other = [v for v in bad if v not in blocked]
        if other:
            errors.append(
                f"variants {other} are not valid for target_client {client!r} and genders {list(genders)}; "
                f"allowed: {legal}"
            )
        return None
    # Keep canonical order, but require every requested one.
    requested = set(raw)
    return tuple(v for v in legal if v in requested)


def _parse_parts(raw: Any, client: str | None, errors: list[str]) -> list[PartEntry] | None:
    if not isinstance(raw, list) or not raw:
        errors.append("parts must be a non-empty list (Mode A armor_part, Mode B costume, or Mode C mixed)")
        return None
    parts: list[PartEntry] = []
    seen: set[str] = set()
    ok = True
    for i, item in enumerate(raw):
        label = f"parts[{i}]"
        if not isinstance(item, Mapping):
            errors.append(f"{label} must be a mapping")
            ok = False
            continue
        unknown = sorted(set(item) - _PART_KEYS)
        if unknown:
            errors.append(f"{label}: unknown fields {unknown}")
            ok = False
        pid = item.get("id")
        if not isinstance(pid, str) or not pid.strip():
            errors.append(f"{label}.id must be a non-empty string")
            ok = False
            pid = f"#{i}"
        elif pid in seen:
            errors.append(f"{label}.id {pid!r} is duplicated")
            ok = False
        else:
            seen.add(pid)
        source_type = item.get("source_type")
        if source_type not in ("armor_part", "costume"):
            errors.append(f"{label}.source_type must be \"armor_part\" or \"costume\", got {source_type!r}")
            ok = False
        asset = item.get("asset")
        if isinstance(asset, bool) or asset is None:
            errors.append(f"{label}.asset must be a path or donor id, got {asset!r}")
            ok = False
            asset_s = ""
        else:
            asset_s = str(asset).strip()
            if not asset_s:
                errors.append(f"{label}.asset must be a non-empty path or donor id")
                ok = False
        selector = _parse_selector(item.get("selector", None), f"{label}.selector", errors)
        if selector is None:
            ok = False
        slot = item.get("slot", None)
        if slot is not None and not isinstance(slot, str):
            errors.append(f"{label}.slot must be a string such as ar, pt, gv, bo, hm, or cp")
            ok = False
            slot = None
        layer = item.get("layer_order", None)
        if layer is None:
            layer_i = DEFAULT_LAYER_ORDER.get(slot or "", 0)
        elif _is_int(layer):
            layer_i = int(layer)
        else:
            errors.append(f"{label}.layer_order must be an integer, got {layer!r}")
            ok = False
            layer_i = 0
        shader = item.get("shader_override", None)
        if shader is not None:
            if not isinstance(shader, str) or shader not in ALLOWED_SHADERS:
                errors.append(
                    f"{label}.shader_override must be one of {sorted(ALLOWED_SHADERS)}, got {shader!r}"
                )
                ok = False
            elif client == "1.2" and shader in SHADERS_AAC_ONLY:
                errors.append(
                    f"{label}.shader_override {shader} is not allowed on target_client 1.2 (Rule A9)"
                )
                ok = False
        invert = item.get("invert_normal_y", False)
        if not isinstance(invert, bool):
            errors.append(f"{label}.invert_normal_y must be a boolean, got {invert!r}")
            ok = False
            invert = False
        scale = item.get("texel_density_scale", 1.0)
        if isinstance(scale, bool) or not isinstance(scale, (int, float)) or float(scale) <= 0:
            errors.append(f"{label}.texel_density_scale must be a positive number, got {scale!r}")
            ok = False
            scale_f = 1.0
        else:
            scale_f = float(scale)
        if not ok or selector is None or source_type not in ("armor_part", "costume"):
            continue
        parts.append(
            PartEntry(
                id=str(pid),
                source_type=source_type,
                asset=asset_s,
                selector=selector,
                layer_order=layer_i,
                shader_override=shader if isinstance(shader, str) else None,
                invert_normal_y=invert,
                slot=slot,
                texel_density_scale=scale_f,
            )
        )
    if not ok:
        return None
    return parts


def _parse_selector(raw: Any, label: str, errors: list[str]) -> PartSelector | None:
    if isinstance(raw, str):
        raw = {"kind": raw}
    if not isinstance(raw, Mapping):
        errors.append(f"{label} must be a kind string or a mapping (all, by_bones, by_islands, by_plane, mask_file)")
        return None
    unknown = sorted(set(raw) - _SELECTOR_KEYS)
    if unknown:
        errors.append(f"{label}: unknown fields {unknown}")
        return None
    kind = raw.get("kind")
    if kind not in _SELECTOR_KINDS:
        errors.append(f"{label}.kind must be one of {_SELECTOR_KINDS}, got {kind!r}")
        return None
    bones = _str_tuple(raw.get("bones", []), f"{label}.bones", errors)
    islands = _int_tuple(raw.get("island_ids", []), f"{label}.island_ids", errors)
    exclude = raw.get("exclude_islands", False)
    if not isinstance(exclude, bool):
        errors.append(f"{label}.exclude_islands must be a boolean")
        return None
    anchor = raw.get("plane_anchor_bone", None)
    if anchor is not None and not isinstance(anchor, str):
        errors.append(f"{label}.plane_anchor_bone must be a bone name string")
        return None
    offset = raw.get("plane_offset_m", 0.0)
    if isinstance(offset, bool) or not isinstance(offset, (int, float)):
        errors.append(f"{label}.plane_offset_m must be a number of metres")
        return None
    normal = raw.get("plane_normal", [0.0, 0.0, 1.0])
    if (
        not isinstance(normal, (list, tuple))
        or len(normal) != 3
        or any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in normal)
    ):
        errors.append(f"{label}.plane_normal must be three numbers")
        return None
    mask = raw.get("mask_file", None)
    if mask is not None and not isinstance(mask, str):
        errors.append(f"{label}.mask_file must be a path string")
        return None
    if bones is None or islands is None:
        return None
    if kind == "by_bones" and not bones:
        errors.append(f"{label}: by_bones requires a non-empty bones list")
        return None
    if kind == "by_islands" and not islands:
        errors.append(f"{label}: by_islands requires a non-empty island_ids list")
        return None
    if kind == "by_plane" and not anchor:
        errors.append(f"{label}: by_plane requires plane_anchor_bone (cut is relative to that joint)")
        return None
    if kind == "mask_file" and not mask:
        errors.append(f"{label}: mask_file requires mask_file path")
        return None
    return PartSelector(
        kind=kind,
        bones=bones,
        island_ids=islands,
        exclude_islands=exclude,
        plane_anchor_bone=anchor,
        plane_offset_m=float(offset),
        plane_normal=(float(normal[0]), float(normal[1]), float(normal[2])),
        mask_file=mask,
    )


def _parse_culling(raw: Any, errors: list[str]) -> SkinCullingConfig | None:
    if raw is None:
        return SkinCullingConfig()
    if not isinstance(raw, Mapping):
        errors.append("skin_culling must be a mapping")
        return None
    unknown = sorted(set(raw) - _CULL_KEYS)
    if unknown:
        errors.append(f"skin_culling: unknown fields {unknown}")
        return None
    base = SkinCullingConfig()
    values: dict[str, Any] = {}
    ok = True
    for name, default in (
        ("cutoff_m", base.cutoff_m),
        ("tilt_deg", base.tilt_deg),
        ("inset_mm", base.inset_mm),
    ):
        if name not in raw:
            values[name] = default
            continue
        got = raw[name]
        if isinstance(got, bool) or not isinstance(got, (int, float)) or float(got) < 0:
            errors.append(f"skin_culling.{name} must be a non-negative number, got {got!r}")
            ok = False
        else:
            values[name] = float(got)
    for name, default in (("ray_count", base.ray_count), ("min_hits", base.min_hits), ("safety_rings", base.safety_rings)):
        if name not in raw:
            values[name] = default
            continue
        got = raw[name]
        if not _is_int(got) or int(got) < 0:
            errors.append(f"skin_culling.{name} must be a non-negative integer, got {got!r}")
            ok = False
        else:
            values[name] = int(got)
    for name, default in (("protect_neck", base.protect_neck), ("exclude_alpha_test", base.exclude_alpha_test)):
        if name not in raw:
            values[name] = default
            continue
        got = raw[name]
        if not isinstance(got, bool):
            errors.append(f"skin_culling.{name} must be a boolean, got {got!r}")
            ok = False
        else:
            values[name] = got
    zones = _str_tuple(raw.get("keep_skin_zones", []), "skin_culling.keep_skin_zones", errors)
    if not ok or zones is None:
        return None
    if values["ray_count"] and values["min_hits"] > values["ray_count"]:
        errors.append("skin_culling.min_hits cannot exceed ray_count")
        return None
    return SkinCullingConfig(
        cutoff_m=values["cutoff_m"],
        ray_count=values["ray_count"],
        min_hits=values["min_hits"],
        tilt_deg=values["tilt_deg"],
        safety_rings=values["safety_rings"],
        inset_mm=values["inset_mm"],
        keep_skin_zones=zones,
        protect_neck=values["protect_neck"],
        exclude_alpha_test=values["exclude_alpha_test"],
    )


def _parse_metadata(raw: Any, errors: list[str]) -> MetadataAuthority | None:
    if not isinstance(raw, Mapping):
        errors.append("metadata is required (heel_source, detail_source, and ids >= 9000000)")
        return None
    unknown = sorted(set(raw) - _META_KEYS)
    if unknown:
        errors.append(f"metadata: unknown fields {unknown}")
        return None
    missing = [k for k in ("heel_source", "detail_source", *_ID_FIELDS) if k not in raw]
    if missing:
        errors.append(f"metadata is missing required fields {missing}")
    ok = not missing
    heel = _nullable_str(raw.get("heel_source"), "metadata.heel_source", errors)
    detail = _nullable_str(raw.get("detail_source"), "metadata.detail_source", errors)
    if heel is _BAD or detail is _BAD:
        ok = False
    ids: dict[str, int] = {}
    for name in _ID_FIELDS:
        if name not in raw:
            continue
        got = raw.get(name)
        if not _is_int(got):
            errors.append(f"metadata.{name} must be an integer >= {MIN_ITEM_ID}, got {got!r}")
            ok = False
            continue
        if int(got) < MIN_ITEM_ID:
            errors.append(f"metadata.{name}={int(got)} must be >= {MIN_ITEM_ID} (Rule D8 / D11)")
            ok = False
            continue
        ids[name] = int(got)
    fallback = raw.get("detail_fallback", 0xE000)
    if not _is_int(fallback) or int(fallback) < 0:
        errors.append(f"metadata.detail_fallback must be a non-negative integer bitmask, got {fallback!r}")
        ok = False
        fallback_i = 0xE000
    else:
        fallback_i = int(fallback)
    heel_h = raw.get("heel_offset_height", None)
    heel_f: float | None
    if heel_h is None:
        heel_f = None
    elif isinstance(heel_h, bool) or not isinstance(heel_h, (int, float)):
        errors.append(f"metadata.heel_offset_height must be a number of metres or null, got {heel_h!r}")
        ok = False
        heel_f = None
    else:
        heel_f = float(heel_h)
    if not ok or heel is _BAD or detail is _BAD:
        return None
    return MetadataAuthority(
        heel_source=heel,
        detail_source=detail,
        item_id=ids["item_id"],
        armor_asset_id=ids["armor_asset_id"],
        icon_id_f=ids["icon_id_f"],
        icon_id_m=ids["icon_id_m"],
        item_asset_id_start=ids["item_asset_id_start"],
        detail_fallback=fallback_i,
        heel_offset_height=heel_f,
    )


_BAD = object()


def _nullable_str(value: Any, label: str, errors: list[str]) -> str | None | object:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    errors.append(f"{label} must be a string or null, got {value!r}")
    return _BAD


def _str_tuple(value: Any, label: str, errors: list[str]) -> tuple[str, ...] | None:
    if value is None:
        return ()
    if not isinstance(value, list) or any(not isinstance(x, str) or not x for x in value):
        errors.append(f"{label} must be a list of non-empty strings")
        return None
    return tuple(value)


def _int_tuple(value: Any, label: str, errors: list[str]) -> tuple[int, ...] | None:
    if value is None:
        return ()
    if not isinstance(value, list) or any(not _is_int(x) for x in value):
        errors.append(f"{label} must be a list of integers")
        return None
    return tuple(int(x) for x in value)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _load_yaml(text: str, *, source: str) -> Any:
    try:
        import yaml
    except ImportError as exc:
        raise RecipeError(
            ["PyYAML is required to parse YAML recipes. Install PyYAML and retry."],
            source=source,
        ) from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise RecipeError([f"YAML syntax error: {exc}"], source=source) from exc
    return data


def _load_either(text: str, *, source: str) -> Any:
    stripped = text.lstrip()
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise RecipeError([f"JSON syntax error: {exc}"], source=source) from exc
    return _load_yaml(text, source=source)
