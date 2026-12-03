"""P4.4 optional costume extras from templates: _dyeing, _vNNN (colour variants), and _h (hood/alt mesh).

All three reuse CryEngine's 3-line CharacterDefinition (.cdf) XML binding a .chr to a .mtl, plus variant
.mtl files generated through aacm.mtl (respecting target shader rules and D9 on 1.2).
"""

from __future__ import annotations

import copy
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from aacm import mtl, targets


@dataclass
class ExtraBundle:
    files: dict[str, bytes] = field(default_factory=dict)  # pak path (with game/ prefix) -> bytes
    warnings: list[str] = field(default_factory=list)


def _strip_game_prefix(path: str) -> str:
    p = path.replace("\\", "/").lstrip("/")
    if p.lower().startswith("game/"):
        return p[5:]
    return p


def render_cdf(chr_path: str, mtl_path: str) -> str:
    """Render a CryEngine costume .cdf binding `chr_path` and `mtl_path`."""
    root = ET.Element("CharacterDefinition")
    ET.SubElement(root, "Model", {"File": _strip_game_prefix(chr_path), "Material": _strip_game_prefix(mtl_path)})
    ET.indent(root, space=" ")
    return ET.tostring(root, encoding="unicode") + "\n"


def variant_dir(variant: str, code: str) -> str:
    """Pak directory for a variant's costume files: game/objects/characters/<race>/<gender>/costume/<v>_<code>."""
    race, gender = variant.split("_", 1)
    v = targets.Variant(race, gender)
    return f"{v.folder}/costume/{variant}_{code}"


def shared_texture_dir(gender: str, code: str) -> str:
    """Shared gender texture folder under nuian/<gender>/costume/nu_<g>_<code>."""
    v = targets.Variant("nu", gender)
    return f"{v.folder}/costume/nu_{gender}_{code}"


def default_dye_mask_path(gender: str, code: str) -> str:
    v = targets.Variant("nu", gender)
    return f"{v.folder}/costume/mask/nu_{gender}_{code}_mask.dds"


def _set_dye_mask(sub: mtl.SubMaterial, mask_p: str) -> None:
    """Update an existing Custom / [1] Custom dye-mask slot in place, or add a Custom slot."""
    for t in sub.textures:
        if t.map.lower() in ("custom", "[1] custom"):
            t.file = mask_p
            return
    sub.set_texture("Custom", mask_p)


def build_dyeing(
    template: mtl.MaterialFile,
    target: str,
    variant: str,
    code: str,
    *,
    src_target: str | None = None,
    dye_mask_path: str | None = None,
    dyeing_diffuse_path: str | None = None,
    channel_mask: str = "1,0,0",
    strict: bool = False,
    refs_root: Path | None = None,
) -> ExtraBundle:
    """Generate <v>_<code>_dyeing.cdf and <v>_<code>_dyeing.mtl for one variant."""
    _, gender = variant.split("_", 1)
    vdir = variant_dir(variant, code)
    mask_p = dye_mask_path or default_dye_mask_path(gender, code)
    diff_p = dyeing_diffuse_path or f"{shared_texture_dir(gender, code)}/nu_{gender}_{code}_dyeing_df.dds"

    tpl = copy.deepcopy(template)
    for sub in tpl.submaterials:
        sh = sub.shader.lower()
        if sub.is_skin or sh == "cut":
            continue
        if sh == "illum":
            _set_dye_mask(sub, mask_p)
            sub.set_texture("Diffuse", diff_p)
            sub.public_params = dict(sub.public_params or {})
            sub.public_params.setdefault("DyeingChannelMask", channel_mask)
            # Enable %X2_DYEING_MASK if present in the shader .ext table
            tbl = mtl.load_shader_flags(src_target or target, "illum", refs_root)
            if tbl and mtl.CLOTH_DYE_MASK in tbl.name_to_mask:
                sub.genmask |= tbl.name_to_mask[mtl.CLOTH_DYE_MASK]
        elif sh == "cloth":
            sub.set_texture("Diffuse", diff_p)
            if target == "aac35" or (src_target == "aac35"):
                _set_dye_mask(sub, mask_p)
                sub.public_params = dict(sub.public_params or {})
                sub.public_params.setdefault("DyeingChannelMask", channel_mask)
                tbl = mtl.load_shader_flags(src_target or target, "cloth", refs_root)
                if tbl and mtl.CLOTH_DYE_MASK in tbl.name_to_mask:
                    sub.genmask |= tbl.name_to_mask[mtl.CLOTH_DYE_MASK]

    res = mtl.generate(tpl, target, variant, src_target=src_target, strict=strict, refs_root=refs_root)
    chr_p = f"{vdir}/{variant}_{code}.chr"
    mtl_p = f"{vdir}/{variant}_{code}_dyeing.mtl"
    cdf_p = f"{vdir}/{variant}_{code}_dyeing.cdf"

    bundle = ExtraBundle(warnings=list(res.warnings))
    bundle.files[mtl_p] = res.xml.encode("utf-8")
    bundle.files[cdf_p] = render_cdf(chr_p, mtl_p).encode("utf-8")
    return bundle


def build_colour_variant(
    template: mtl.MaterialFile,
    target: str,
    variant: str,
    code: str,
    suffix: str,
    *,
    src_target: str | None = None,
    diffuse_path: str | None = None,
    strict: bool = False,
    refs_root: Path | None = None,
) -> ExtraBundle:
    """Generate <v>_<code>_<suffix>.cdf and <v>_<code>_<suffix>.mtl (e.g. suffix='v100')."""
    suf = suffix.lstrip("_")
    _, gender = variant.split("_", 1)
    vdir = variant_dir(variant, code)
    diff_p = diffuse_path or f"{shared_texture_dir(gender, code)}/nu_{gender}_{code}_{suf}_df.dds"

    res = mtl.generate(
        template,
        target,
        variant,
        src_target=src_target,
        textures={"Diffuse": diff_p},
        strict=strict,
        refs_root=refs_root,
    )
    chr_p = f"{vdir}/{variant}_{code}.chr"
    mtl_p = f"{vdir}/{variant}_{code}_{suf}.mtl"
    cdf_p = f"{vdir}/{variant}_{code}_{suf}.cdf"

    bundle = ExtraBundle(warnings=list(res.warnings))
    bundle.files[mtl_p] = res.xml.encode("utf-8")
    bundle.files[cdf_p] = render_cdf(chr_p, mtl_p).encode("utf-8")
    return bundle


def build_hood_variant(
    variant: str,
    code: str,
    hood_chr_bytes: bytes | None = None,
    *,
    mtl_suffix: str = "",
    hood_lod1_bytes: bytes | None = None,
    hood_lod2_bytes: bytes | None = None,
) -> ExtraBundle:
    """Generate <v>_<code>_h.cdf (and optionally package <v>_<code>_h.chr and _h_lod1/_h_lod2.chr) for a hood/alt mesh."""
    vdir = variant_dir(variant, code)
    chr_p = f"{vdir}/{variant}_{code}_h.chr"
    suf = f"_{mtl_suffix.lstrip('_')}" if mtl_suffix else ""
    mtl_p = f"{vdir}/{variant}_{code}{suf}.mtl"
    cdf_p = f"{vdir}/{variant}_{code}_h.cdf"

    bundle = ExtraBundle()
    bundle.files[cdf_p] = render_cdf(chr_p, mtl_p).encode("utf-8")
    if hood_chr_bytes is not None:
        bundle.files[chr_p] = hood_chr_bytes
    if hood_lod1_bytes is not None:
        bundle.files[f"{vdir}/{variant}_{code}_h_lod1.chr"] = hood_lod1_bytes
    if hood_lod2_bytes is not None:
        bundle.files[f"{vdir}/{variant}_{code}_h_lod2.chr"] = hood_lod2_bytes
    return bundle
