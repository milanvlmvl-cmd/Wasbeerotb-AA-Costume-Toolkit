"""costume.json schema: one project file describes a costume for both 1.2 and AAClassic 3.5."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from aacm import normalgen as ng, specgen as sg

SCHEMA_VERSION = 1
MIN_CUSTOM_ID = 9_000_000


@dataclass
class IdsConfig:
    item_id: int = 9_000_001
    armor_asset_id: int = 9_000_001
    icon_id_f: int = 9_000_001
    icon_id_m: int = 9_000_002
    item_asset_id_start: int = 9_000_001


@dataclass
class GenderConfig:
    diffuse: str | None = None
    icon: str | None = None
    template_mtl: str | None = None
    dye_mask: str | None = None
    material_id_map: str | None = None
    normal: ng.NormalSettings = field(default_factory=ng.NormalSettings)
    specular: sg.SpecularSettings = field(default_factory=sg.SpecularSettings)


@dataclass
class VariantConfig:
    mesh: str | None = None  # .npz export or .chr
    lod1: str | None = None  # optional custom LOD1 override
    lod2: str | None = None  # optional custom LOD2 override
    donor: str = "sk_library001"
    heel_offset_height: float = 0.0
    detail: int = 0xE000
    enabled: bool = True
    hidden_parts: list[int] = field(default_factory=list)


@dataclass
class LodConfig:
    enabled: bool = True
    lod1_ratio: float = 0.60
    lod2_ratio: float = 0.30


@dataclass
class ColourVariant:
    suffix: str  # e.g. "v100"
    diffuse_f: str | None = None
    diffuse_m: str | None = None
    name: str | None = None


@dataclass
class HoodVariant:
    enabled: bool = False
    meshes: dict[str, str] = field(default_factory=dict)  # variant prefix -> mesh path


@dataclass
class ExtrasConfig:
    dyeing: bool = False
    colour_variants: list[ColourVariant] = field(default_factory=list)
    hood: HoodVariant = field(default_factory=HoodVariant)


@dataclass
class CostumeProject:
    code: str
    name: str
    description: str = ""
    schema_version: int = SCHEMA_VERSION
    localized: dict[str, dict[str, str]] = field(default_factory=dict)
    ids: IdsConfig = field(default_factory=IdsConfig)
    targets: list[str] = field(default_factory=lambda: ["1.2", "aac35"])
    strict: bool = False
    non_temperable: bool = True
    type_id: int = 5  # item_armors.type_id: 5 = Etc
    skin_kind_id: int = 3
    genders: dict[str, GenderConfig] = field(default_factory=dict)
    variants: dict[str, VariantConfig] = field(default_factory=dict)
    lods: LodConfig = field(default_factory=LodConfig)
    extras: ExtrasConfig = field(default_factory=ExtrasConfig)

    def resolve_path(self, rel: str | None, base_dir: Path | None) -> Path | None:
        if not rel:
            return None
        p = Path(rel)
        return p if p.is_absolute() or base_dir is None else (base_dir / p)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), indent=2) + "\n", encoding="utf-8")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CostumeProject:
        ids = IdsConfig(**data.get("ids", {}))
        lods = LodConfig(**data.get("lods", {}))

        ex_raw = data.get("extras", {})
        extras = ExtrasConfig(
            dyeing=ex_raw.get("dyeing", False),
            colour_variants=[ColourVariant(**c) for c in ex_raw.get("colour_variants", [])],
            hood=HoodVariant(**ex_raw.get("hood", {})),
        )

        genders: dict[str, GenderConfig] = {}
        for g, gd in data.get("genders", {}).items():
            n_raw = gd.get("normal", {})
            n_cfg = ng.NormalSettings(
                bypass=ng.BypassLayer(**n_raw.get("bypass", {})),
                bake=ng.BakeLayer(**n_raw.get("bake", {})),
                height=ng.HeightLayer(**n_raw.get("height", {})),
                diffuse=ng.DiffuseDetailLayer(**n_raw.get("diffuse", {})),
                override=ng.OverrideLayer(**n_raw.get("override", {})),
                region_strength=dict(n_raw.get("region_strength", {})),
                padding=n_raw.get("padding", ng.regions.DEFAULT_PADDING),
                seam_fade=n_raw.get("seam_fade", 3),
            )
            s_raw = gd.get("specular", {})
            s_cfg = sg.SpecularSettings(
                bypass=sg.BypassLayer(**s_raw.get("bypass", {})),
                default=sg.RegionSpec(**s_raw["default"]) if "default" in s_raw else sg.preset("cloth"),
                regions={k: sg.RegionSpec(**v) for k, v in s_raw.get("regions", {}).items()},
                override=sg.OverrideLayer(**s_raw.get("override", {})),
                padding=s_raw.get("padding", sg.DEFAULT_PADDING),
                full_res=s_raw.get("full_res", False),
            )
            genders[g] = GenderConfig(
                diffuse=gd.get("diffuse"),
                icon=gd.get("icon"),
                template_mtl=gd.get("template_mtl"),
                dye_mask=gd.get("dye_mask"),
                material_id_map=gd.get("material_id_map"),
                normal=n_cfg,
                specular=s_cfg,
            )

        variant_fields = {f.name for f in fields(VariantConfig)}
        variants = {
            k: VariantConfig(**{fk: fv for fk, fv in v.items() if fk in variant_fields})
            for k, v in data.get("variants", {}).items()
        }

        return cls(
            code=data.get("code", ""),
            name=data.get("name", ""),
            description=data.get("description", ""),
            schema_version=data.get("schema_version", SCHEMA_VERSION),
            localized=dict(data.get("localized", {})),
            ids=ids,
            targets=list(data.get("targets", ["1.2", "aac35"])),
            strict=bool(data.get("strict", False)),
            non_temperable=bool(data.get("non_temperable", True)),
            type_id=int(data.get("type_id", 5)),
            skin_kind_id=int(data.get("skin_kind_id", 3)),
            genders=genders,
            variants=variants,
            lods=lods,
            extras=extras,
        )

    @classmethod
    def load(cls, path: str | Path) -> CostumeProject:
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
