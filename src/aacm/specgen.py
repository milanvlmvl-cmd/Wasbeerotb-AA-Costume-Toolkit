"""Specular map (_sp) generator: per-region presets & sliders -> split/colour packing -> cavity -> padding -> DXT1.

ArcheAge's _sp maps are sampled as sRGB (GLOSSMAP sRGBLookup = true), typically 1024x512 DXT1 with 8 mips.
Channel meaning depends on the submaterial's shader and GenMask (decision D6):
  - Colour mode (Cloth; Illum without %SPLIT_GLOSS_MAP): RGB multiplies specular and reflection (usually grey,
    since X2CustomSpecularForActor adds diffuse tint in the shader).
  - Split mode (Illum with %SPLIT_GLOSS_MAP 0x8):
      R = specular intensity
      G = reflection / env-map strength
      B = per-pixel shininess multiplier (when %GLOSSNESS_GLOSSZ 0x800000000 is set; 0 otherwise).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

from aacm import dds, normalgen as ng, regions

SPLIT_GLOSS_MAP = 0x8
GLOSSNESS_GLOSSZ = 0x800000000

DEFAULT_PADDING = 8  # at 1024x512 (half the diffuse resolution)
MAX_MEDIAN = 0.35  # sRGB guard-rail warning threshold (measured game 95th percentile)
MAX_TINT = 0.2  # colour tint guard-rail warning threshold


# --- Presets & settings (saved in costume.json) -----------------------------------------------------------

@dataclass
class RegionSpec:
    preset: str = "cloth"
    base: float = 0.04
    diffuse_amount: float = 0.3
    gamma: float = 1.0
    cavity: float = 0.5
    tint: float = 0.0
    reflection: float = 0.0  # G channel, split mode only
    shininess: float = 0.2  # B channel, split mode only (when %GLOSSNESS_GLOSSZ is set)
    split: bool | None = None  # None = auto from slot shader & GenMask; Cloth is always colour
    use_glossz: bool | None = None  # None = auto from slot GenMask


PRESETS: dict[str, RegionSpec] = {
    "cloth": RegionSpec("cloth", base=0.04, diffuse_amount=0.3, gamma=1.0, cavity=0.5, tint=0.0,
                        reflection=0.0, shininess=0.2),
    "leather": RegionSpec("leather", base=0.08, diffuse_amount=0.5, gamma=1.0, cavity=0.5, tint=0.0,
                          reflection=0.1, shininess=0.4),
    "metal": RegionSpec("metal", base=0.30, diffuse_amount=0.6, gamma=1.0, cavity=0.5, tint=0.0,
                        reflection=0.6, shininess=0.9),
    "skin": RegionSpec("skin", base=0.0, diffuse_amount=0.0, gamma=1.0, cavity=0.0, tint=0.0,
                       reflection=0.0, shininess=0.0),
}


def preset(name: str, **overrides) -> RegionSpec:
    """Return a copy of a named preset (cloth, leather, metal, skin) with optional slider overrides."""
    key = name.lower()
    if key not in PRESETS:
        raise ValueError(f"unknown specular preset {name!r} (expected one of {sorted(PRESETS)})")
    return replace(PRESETS[key], **overrides)


@dataclass
class OverrideLayer:
    enabled: bool = True
    path: str | None = None
    mode: str = "normal"  # "normal", "add", or "multiply"
    opacity: float = 1.0


@dataclass
class BypassLayer:
    path: str | None = None  # full RGB _sp map (PNG/DDS)
    spec_path: str | None = None  # split-mode bypass: R (specular)
    reflection_path: str | None = None  # split-mode bypass: G (reflection)
    shininess_path: str | None = None  # split-mode bypass: B (shininess)

    @property
    def is_split_bypass(self) -> bool:
        return any(p is not None for p in (self.spec_path, self.reflection_path, self.shininess_path))


@dataclass
class SpecularSettings:
    bypass: BypassLayer = field(default_factory=BypassLayer)
    default: RegionSpec = field(default_factory=lambda: preset("cloth"))
    regions: dict[str, RegionSpec] = field(default_factory=dict)  # slot name -> RegionSpec
    override: OverrideLayer = field(default_factory=OverrideLayer)
    padding: int = DEFAULT_PADDING
    full_res: bool = False  # True -> 2048x1024 (9 mips) instead of 1024x512 (8 mips)


@dataclass
class SpecularResult:
    rgb: np.ndarray  # (H, W, 3) float64 in [0, 1] sRGB, level 0
    dds: bytes
    medians: dict[str, float]  # region name -> median specular intensity (sRGB)
    warnings: list[str]
    report: list[str]


# --- Building blocks --------------------------------------------------------------------------------------

def slot_mode(slot: regions.Slot, rs: RegionSpec) -> tuple[bool, bool]:
    """Return (is_split, use_glossz) for a submaterial slot (decision D6: Cloth is always colour)."""
    if slot.shader == "cloth":
        return False, False
    is_split = rs.split if rs.split is not None else bool(slot.genmask & SPLIT_GLOSS_MAP)
    if not is_split:
        return False, False
    use_glossz = rs.use_glossz if rs.use_glossz is not None else bool(slot.genmask & GLOSSNESS_GLOSSZ)
    return True, use_glossz


def cavity_from_normals(normals: np.ndarray, blur_radius: float = 1.0) -> np.ndarray:
    """Cavity mask in [0, 1] from tangent-space Y+ normals: 0 on flat/convex, >0 in concave creases.

    In Y+ space (+x right, +y up = -row), divergence div = d(nx)/dx - d(ny)/drow is negative in cavities.
    """
    nx = normals[..., 0].astype(np.float64)
    ny = normals[..., 1].astype(np.float64)
    dnx_dx = np.gradient(nx, axis=1)
    dny_drow = np.gradient(ny, axis=0)
    div = dnx_dx - dny_drow
    cav = np.clip(-div * 2.0, 0.0, 1.0)
    return ng.blur(cav, blur_radius) if blur_radius > 0 else cav


def apply_override(rgb: np.ndarray, ov: OverrideLayer, size: tuple[int, int],
                   base_dir: Path | None = None) -> np.ndarray:
    """Blend a designer's painted override PNG/DDS over rgb (float64 in [0, 1])."""
    ov_path = ng._resolve_opt_path(ov.path, base_dir)
    if ov_path is None:
        return rgb
    over = np.clip(ng.load_image(ov_path, size, "RGB") / 255.0, 0.0, 1.0)
    op = float(np.clip(ov.opacity, 0.0, 1.0))
    if ov.mode == "normal":
        return np.clip(rgb * (1.0 - op) + over * op, 0.0, 1.0)
    if ov.mode == "add":
        return np.clip(rgb + over * op, 0.0, 1.0)
    if ov.mode == "multiply":
        return np.clip(rgb * (1.0 - op + op * over), 0.0, 1.0)
    raise ValueError(f"unknown override mode {ov.mode!r} (expected 'normal', 'add', or 'multiply')")


def _compute_region(diff_01: np.ndarray, y: np.ndarray, cav: np.ndarray, rs: RegionSpec,
                    is_split: bool, use_glossz: bool) -> np.ndarray:
    """Compute (H, W, 3) float64 sRGB specular for one region's parameters."""
    occ = np.clip(1.0 - rs.cavity * cav, 0.0, 1.0)
    spec = np.clip((rs.base + rs.diffuse_amount * np.power(np.clip(y, 0.0, 1.0), max(rs.gamma, 1e-3))) * occ,
                   0.0, 1.0)
    if is_split:
        r = spec
        g = np.clip(rs.reflection * occ, 0.0, 1.0)
        b = np.full_like(spec, np.clip(rs.shininess, 0.0, 1.0)) if use_glossz else np.zeros_like(spec)
        return np.stack([r, g, b], -1)
    if rs.tint > 0:
        hue = diff_01 / np.maximum(y[..., None], 1e-4)
        return np.clip(spec[..., None] * ((1.0 - rs.tint) + rs.tint * hue), 0.0, 1.0)
    return np.repeat(spec[..., None], 3, axis=-1)


def _region_spec_for_slot(slot: regions.Slot, settings: SpecularSettings) -> RegionSpec:
    """Resolve the specular RegionSpec for `slot`, supporting painted ``id:<kind>`` sub-regions."""
    if slot.name in settings.regions:
        return settings.regions[slot.name]
    if slot.name.startswith("id:"):
        kind = slot.name[3:]
        if kind in settings.regions:
            return settings.regions[kind]
        if kind == "gold_trim":
            return preset("metal", base=0.34, reflection=0.72, shininess=0.92)
        if kind in PRESETS:
            return preset(kind)
    return settings.default


def _check_warnings(rgb: np.ndarray, rm: regions.RegionMap | None, settings: SpecularSettings,
                    warnings: list[str]) -> dict[str, float]:
    """Compute per-region median specular intensity (sRGB) and flag values outside measured game ranges."""
    medians: dict[str, float] = {}
    if rm is not None:
        for slot in rm.slots:
            m = rm.core & (rm.labels == slot.index)
            if not m.any():
                continue
            rs = _region_spec_for_slot(slot, settings)
            is_split, _ = slot_mode(slot, rs)
            vals = rgb[m, 0] if is_split else ng.luma(rgb[m])
            med = float(np.median(vals))
            medians[slot.name] = med
            if med > MAX_MEDIAN:
                warnings.append(
                    f"region {slot.name!r} median specular {med:.3f} exceeds {MAX_MEDIAN:.2f} sRGB "
                    "(measured game median 0.06, p95 0.35)"
                )
            if rs.tint > MAX_TINT:
                warnings.append(
                    f"region {slot.name!r} colour tint {rs.tint:.2f} exceeds {MAX_TINT:.2f} "
                    "(the engine already adds diffuse tint)"
                )
    else:
        rs = settings.default
        is_split = bool(rs.split)
        vals = rgb[..., 0] if is_split else ng.luma(rgb)
        med = float(np.median(vals))
        medians["default"] = med
        if med > MAX_MEDIAN:
            warnings.append(
                f"median specular {med:.3f} exceeds {MAX_MEDIAN:.2f} sRGB (measured game median 0.06, p95 0.35)"
            )
        if rs.tint > MAX_TINT:
            warnings.append(
                f"colour tint {rs.tint:.2f} exceeds {MAX_TINT:.2f} (the engine already adds diffuse tint)"
            )
    return medians


# --- Generator --------------------------------------------------------------------------------------------

def generate(diffuse: np.ndarray | None, normals: np.ndarray | None, rm: regions.RegionMap | None,
             settings: SpecularSettings, spec: dds.MapSpec | None = None,
             base_dir: Path | None = None) -> SpecularResult:
    """Generate a specular map (_sp).

    diffuse: (H, W, 3) 0-255 sRGB (resized to map size if needed); may be None for bypass.
    normals: (H, W, 3) tangent-space Y+ unit normals for cavity darkening (resized if needed); may be None.
    rm:      RegionMap at the map size (None = whole sheet uses `settings.default`).
    """
    if spec is None:
        spec = dds.MapSpec(2048, 1024, 9, b"DXT1", dds.CRY_SRGB) if settings.full_res else dds.SPECULAR
    size = (spec.width, spec.height)
    h, w = spec.height, spec.width
    report: list[str] = []
    warnings: list[str] = []

    bypass_p = ng._resolve_opt_path(settings.bypass.path, base_dir)
    if bypass_p is not None:
        rgb = np.clip(ng.load_image(bypass_p, size, "RGB") / 255.0, 0.0, 1.0)
        report.append(f"bypass: {settings.bypass.path}")
        medians = _check_warnings(rgb, rm, settings, warnings)
        u8 = np.clip(np.round(rgb * 255.0), 0, 255).astype(np.uint8)
        return SpecularResult(rgb, dds.write_specular(u8, spec), medians, warnings, report)

    if settings.bypass.is_split_bypass:
        b = settings.bypass
        chans = []
        for p in (b.spec_path, b.reflection_path, b.shininess_path):
            rp = ng._resolve_opt_path(p, base_dir)
            chans.append(np.clip(ng.load_image(rp, size, "L") / 255.0, 0.0, 1.0) if rp is not None else np.zeros((h, w)))
        rgb = np.stack(chans, -1)
        report.append(f"split bypass: R={b.spec_path} G={b.reflection_path} B={b.shininess_path}")
        medians = _check_warnings(rgb, rm, settings, warnings)
        u8 = np.clip(np.round(rgb * 255.0), 0, 255).astype(np.uint8)
        return SpecularResult(rgb, dds.write_specular(u8, spec), medians, warnings, report)

    if diffuse is None:
        diff_01 = np.zeros((h, w, 3), np.float64)
    else:
        src = diffuse[..., :3].astype(np.float64)
        if src.shape[:2] != (h, w):
            src = ng.resize(src, size)
        diff_01 = np.clip(src / 255.0, 0.0, 1.0)
    y = ng.luma(diff_01)

    if normals is not None:
        n_arr = normals
        if n_arr.shape[:2] != (h, w):
            n_arr = ng.normalize(ng.resize(n_arr, size))
        cav = cavity_from_normals(n_arr)
        report.append("cavity darkening: from normal map")
    else:
        cav = np.zeros((h, w), np.float64)

    rgb = np.zeros((h, w, 3), np.float64)
    if rm is not None:
        if rm.shape != (h, w):
            raise ValueError(f"region map is {rm.shape[1]}x{rm.shape[0]}, expected {w}x{h}")
        for slot in rm.slots:
            mask = rm.labels == slot.index
            if not mask.any():
                continue
            rs = _region_spec_for_slot(slot, settings)
            is_split, use_glossz = slot_mode(slot, rs)
            reg_rgb = _compute_region(diff_01, y, cav, rs, is_split, use_glossz)
            rgb[mask] = reg_rgb[mask]
            mode_str = f"split (glossz={use_glossz})" if is_split else "colour"
            report.append(f"region {slot.name!r} ({slot.shader}): {mode_str}, preset={rs.preset}")
        report.append("zeroed: skin (nude texture) and unused areas")
    else:
        rs = settings.default
        is_split = bool(rs.split)
        use_glossz = bool(rs.use_glossz) if rs.use_glossz is not None else is_split
        rgb = _compute_region(diff_01, y, cav, rs, is_split, use_glossz)
        report.append(f"default region: {'split' if is_split else 'colour'}, preset={rs.preset}")

    if settings.override.enabled and settings.override.path:
        rgb = apply_override(rgb, settings.override, size, base_dir=base_dir)
        report.append(f"override: {settings.override.path} ({settings.override.mode}, opacity {settings.override.opacity})")

    if rm is not None:
        rgb = regions.pad_image(rgb, rm.core, settings.padding, fill=0.0)
        rgb = np.clip(rgb, 0.0, 1.0)

    medians = _check_warnings(rgb, rm, settings, warnings)
    u8 = np.clip(np.round(rgb * 255.0), 0, 255).astype(np.uint8)
    return SpecularResult(rgb, dds.write_specular(u8, spec), medians, warnings, report)
