"""CryEngine .mtl generator: template + race skin blocks, .ext GenMask tables, and 1.2 translation.

Each costume variant's .mtl is built from:
  - a template MaterialFile (the costume's own submaterials, with one placeholder skin slot or none per D10);
  - the target + variant's skin submaterial(s) from refs/<target>/skin/<variant>.xml (2 for fe_f: skin + fur);
  - GenMask bits decoded and re-encoded through refs/<target>/game/shaders/<shader>.ext.

Target translation (aac35 -> 1.2):
  - %TESSELLATION bit remaps automatically via .ext tables (0x8000000000000000 <-> 0x8000).
  - Layeredmaterial -> Illum (warning by default; blocking error in strict mode, D9).
  - Cloth dye masks (%X2_DYEING_MASK / Custom texture) and other AAC-only shader flags are cleared with a
    warning by default, or raise MtlTranslationError in strict mode (D9).
"""

from __future__ import annotations

import copy
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Iterable

from aacm import config, targets

SPLIT_GLOSS_MAP = "%SPLIT_GLOSS_MAP"
GLOSSNESS_GLOSSZ = "%GLOSSNESS_GLOSSZ"
CLOTH_DYE_MASK = "%X2_DYEING_MASK"


class MtlTranslationError(ValueError):
    """Raised in strict mode when a material uses a shader or flag unavailable on the target client."""


# --- Shader .ext flag tables ------------------------------------------------------------------------------

@dataclass(frozen=True)
class ShaderFlags:
    shader: str
    target: str
    name_to_mask: dict[str, int]
    mask_to_name: dict[int, str]

    def decode(self, genmask: int) -> tuple[list[str], int]:
        """Return (flag_names, unknown_bits) for a GenMask integer."""
        names: list[str] = []
        covered = 0
        for name, bit in self.name_to_mask.items():
            if bit and (genmask & bit) == bit:
                names.append(name)
                covered |= bit
        return names, genmask & ~covered

    def encode(self, names: Iterable[str], extra_bits: int = 0) -> tuple[int, list[str]]:
        """Return (genmask, dropped_names) for an iterable of flag names."""
        mask = extra_bits
        dropped: list[str] = []
        for name in names:
            bit = self.name_to_mask.get(name)
            if bit is None:
                dropped.append(name)
            else:
                mask |= bit
        return mask, dropped


_PROP_RE = re.compile(r"Property\s*\{([^}]*)\}", re.S)
_NAME_RE = re.compile(r"Name\s*=\s*(\S+)")
_MASK_RE = re.compile(r"Mask\s*=\s*(0x[0-9a-fA-F]+|\d+)")


def parse_ext(path: Path, shader: str = "", target: str = "") -> ShaderFlags:
    """Parse a CryEngine shader .ext file into a ShaderFlags table."""
    text = re.sub(r"//.*", "", path.read_text(encoding="utf-8", errors="replace"))
    name_to_mask: dict[str, int] = {}
    mask_to_name: dict[int, str] = {}
    for m in _PROP_RE.finditer(text):
        body = m.group(1)
        nm = _NAME_RE.search(body)
        mk = _MASK_RE.search(body)
        if nm and mk:
            name = nm.group(1)
            bit = int(mk.group(1), 0)
            name_to_mask[name] = bit
            mask_to_name[bit] = name
    return ShaderFlags(shader or path.stem.lower(), target, name_to_mask, mask_to_name)


@lru_cache(maxsize=32)
def load_shader_flags(target: str, shader: str, refs_root: Path | None = None) -> ShaderFlags | None:
    """Load refs/<target>/game/shaders/<shader>.ext (returns None for shaders without an .ext, e.g. Cut)."""
    root = refs_root or config.refs_dir()
    p = root / target / "game/shaders" / f"{shader.lower()}.ext"
    if not p.is_file():
        return None
    return parse_ext(p, shader.lower(), target)


def translate_genmask(
    genmask: int,
    src_target: str,
    dst_target: str,
    shader: str,
    *,
    dst_shader: str | None = None,
    strict: bool = False,
    refs_root: Path | None = None,
) -> tuple[int, list[str]]:
    """Translate a GenMask from src_target to dst_target through the .ext flag tables."""
    warnings: list[str] = []
    dst_sh = (dst_shader or shader).lower()
    src_table = load_shader_flags(src_target, shader, refs_root)
    dst_table = load_shader_flags(dst_target, dst_sh, refs_root)
    if src_table is None or dst_table is None:
        return genmask, warnings

    names, unknown = src_table.decode(genmask)
    if src_target == dst_target and shader.lower() == dst_sh:
        mask, _ = dst_table.encode(names, extra_bits=unknown)
        return mask, warnings

    mask, dropped = dst_table.encode(names, extra_bits=unknown)
    for flag in dropped:
        msg = f"{shader} flag {flag} is not available on {dst_target}"
        if strict:
            raise MtlTranslationError(msg)
        warnings.append(f"{msg} (cleared)")
    return mask, warnings


# --- Material data model ----------------------------------------------------------------------------------

@dataclass
class TextureSlot:
    map: str
    file: str
    attrs: dict[str, str] = field(default_factory=dict)  # e.g. TexType="0"
    texmod_attrs: dict[str, str] | None = field(default_factory=dict)  # None = no <TexMod/> child


@dataclass
class SubMaterial:
    name: str
    shader: str
    genmask: int
    attrs: dict[str, str] = field(default_factory=dict)  # MtlFlags, SpecularLevel, Diffuse, Specular, ...
    textures: list[TextureSlot] = field(default_factory=list)
    public_params: dict[str, str] | None = None
    has_textures_elem: bool = True
    leading_children: list[ET.Element] = field(default_factory=list)  # children before Textures (e.g. RecursiveData)
    extra_children: list[ET.Element] = field(default_factory=list)  # children after Textures/PublicParams

    @property
    def is_skin(self) -> bool:
        return self.shader.lower() == "humanskin"

    def set_texture(self, map_name: str, file_path: str, attrs: dict[str, str] | None = None) -> None:
        for t in self.textures:
            if t.map.lower() == map_name.lower():
                t.file = file_path
                if attrs is not None:
                    t.attrs.update(attrs)
                return
        self.textures.append(TextureSlot(map_name, file_path, dict(attrs or {}), {}))
        self.has_textures_elem = True


@dataclass
class MaterialFile:
    attrs: dict[str, str] = field(default_factory=lambda: {"MtlFlags": "524544", "SpecularLevel": "1"})
    submaterials: list[SubMaterial] = field(default_factory=list)
    public_params: dict[str, str] | None = None
    extra_children: list[ET.Element] = field(default_factory=list)


def _parse_submaterial(el: ET.Element) -> SubMaterial:
    attrs = dict(el.attrib)
    name = attrs.pop("Name", "")
    shader = attrs.pop("Shader", "")
    gm_str = attrs.pop("GenMask", "0")
    genmask = int(gm_str, 16) if gm_str else 0

    textures: list[TextureSlot] = []
    has_textures_elem = False
    public_params: dict[str, str] | None = None
    leading: list[ET.Element] = []
    extra: list[ET.Element] = []
    seen_body = False

    for child in el:
        if child.tag == "Textures":
            has_textures_elem = True
            seen_body = True
            for t in child:
                if t.tag != "Texture":
                    continue
                t_attrs = dict(t.attrib)
                t_map = t_attrs.pop("Map", "")
                t_file = t_attrs.pop("File", "")
                tm = t.find("TexMod")
                tm_attrs = dict(tm.attrib) if tm is not None else None
                textures.append(TextureSlot(t_map, t_file, t_attrs, tm_attrs))
        elif child.tag == "PublicParams":
            public_params = dict(child.attrib)
            seen_body = True
        else:
            (extra if seen_body else leading).append(copy.deepcopy(child))

    return SubMaterial(name, shader, genmask, attrs, textures, public_params, has_textures_elem, leading, extra)


def parse(source: str | Path | ET.Element) -> MaterialFile:
    """Parse a .mtl file path, XML string, or ElementTree root into a MaterialFile."""
    if isinstance(source, ET.Element):
        root = source
    elif isinstance(source, Path) or (isinstance(source, str) and not source.lstrip().startswith("<")):
        root = ET.parse(source).getroot()
    else:
        root = ET.fromstring(source)

    submaterials: list[SubMaterial] = []
    public_params: dict[str, str] | None = None
    extra: list[ET.Element] = []

    for child in root:
        if child.tag == "SubMaterials":
            for m in child:
                if m.tag == "Material":
                    submaterials.append(_parse_submaterial(m))
        elif child.tag == "PublicParams":
            public_params = dict(child.attrib)
        else:
            extra.append(copy.deepcopy(child))

    return MaterialFile(dict(root.attrib), submaterials, public_params, extra)


def _submaterial_to_xml(sub: SubMaterial) -> ET.Element:
    attrib: dict[str, str] = {}
    if sub.name or "Name" in sub.attrs:
        attrib["Name"] = sub.name
    # Preserve standard CryEngine order: Name, MtlFlags, SpecularLevel, Shader, GenMask, then rest
    for k in ("MtlFlags", "SpecularLevel"):
        if k in sub.attrs:
            attrib[k] = sub.attrs[k]
    attrib["Shader"] = sub.shader
    attrib["GenMask"] = f"{sub.genmask:x}"
    for k, v in sub.attrs.items():
        if k not in ("MtlFlags", "SpecularLevel"):
            attrib[k] = v

    el = ET.Element("Material", attrib)
    for child in sub.leading_children:
        el.append(copy.deepcopy(child))
    if sub.has_textures_elem or sub.textures:
        tex_el = ET.SubElement(el, "Textures")
        for t in sub.textures:
            t_attrib = {"Map": t.map, "File": t.file, **t.attrs}
            t_el = ET.SubElement(tex_el, "Texture", t_attrib)
            if t.texmod_attrs is not None:
                ET.SubElement(t_el, "TexMod", t.texmod_attrs)
    if sub.public_params is not None:
        ET.SubElement(el, "PublicParams", sub.public_params)
    for child in sub.extra_children:
        el.append(copy.deepcopy(child))
    return el


def to_xml(mat: MaterialFile) -> ET.Element:
    """Convert a MaterialFile to an ElementTree Element."""
    root = ET.Element("Material", mat.attrs)
    subs_el = ET.SubElement(root, "SubMaterials")
    for sub in mat.submaterials:
        subs_el.append(_submaterial_to_xml(sub))
    if mat.public_params is not None:
        ET.SubElement(root, "PublicParams", mat.public_params)
    for child in mat.extra_children:
        root.append(copy.deepcopy(child))
    return root


def dumps(mat: MaterialFile) -> str:
    """Serialize a MaterialFile to CryEngine-formatted XML text."""
    root = to_xml(mat)
    ET.indent(root, space=" ")
    return ET.tostring(root, encoding="unicode") + "\n"


def write(mat: MaterialFile, path: str | Path) -> None:
    Path(path).write_text(dumps(mat), encoding="utf-8")


# --- Skin blocks & specular mode helper -------------------------------------------------------------------

def load_skin_block(target: str, variant: str, refs_root: Path | None = None) -> list[SubMaterial]:
    """Load the race/gender Humanskin submaterial(s) from refs/<target>/skin/<variant>.xml."""
    root_dir = refs_root or config.refs_dir()
    p = root_dir / target / "skin" / f"{variant}.xml"
    if not p.is_file():
        raise FileNotFoundError(f"missing skin block {p}")
    skin_root = ET.parse(p).getroot()
    out: list[SubMaterial] = []
    for m in skin_root:
        if m.tag != "Material":
            continue
        sub = _parse_submaterial(m)
        sub.attrs.pop("aacmSlotIndex", None)
        out.append(sub)
    return out


def set_specular_mode(
    sub: SubMaterial,
    split: bool,
    *,
    glossz: bool = True,
    target: str = "1.2",
    refs_root: Path | None = None,
) -> None:
    """Set split vs colour specular flags on a SubMaterial using the target's .ext table (decision D6)."""
    if sub.shader.lower() == "cloth":
        if split:
            raise ValueError("Cloth submaterials are always colour mode (decision D6)")
        return
    table = load_shader_flags(target, sub.shader, refs_root)
    if table is None:
        return
    names, unknown = table.decode(sub.genmask)
    name_set = set(names)
    if split:
        name_set.add(SPLIT_GLOSS_MAP)
        if glossz and GLOSSNESS_GLOSSZ in table.name_to_mask:
            name_set.add(GLOSSNESS_GLOSSZ)
        elif not glossz:
            name_set.discard(GLOSSNESS_GLOSSZ)
    else:
        name_set.discard(SPLIT_GLOSS_MAP)
        name_set.discard(GLOSSNESS_GLOSSZ)
    sub.genmask, _ = table.encode(name_set, extra_bits=unknown)


# --- Generator --------------------------------------------------------------------------------------------

@dataclass
class GenerateResult:
    material: MaterialFile
    xml: str
    warnings: list[str]


def generate(
    template: MaterialFile,
    target: str,
    variant: str,
    *,
    src_target: str | None = None,
    textures: dict[str, str] | None = None,
    strict: bool = False,
    refs_root: Path | None = None,
) -> GenerateResult:
    """Build a variant .mtl from a template, injecting the race's skin block and translating for `target`.

    - Any contiguous skin slot(s) in `template` are replaced by refs/<target>/skin/<variant>.xml.
      If `template` has no skin slots (decision D10), none are inserted.
    - Every non-skin submaterial's GenMask is decoded via `src_target` (default: `target`) and re-encoded via
      `target`'s .ext flag tables, applying 1.2 translations (D9).
    - `textures`, if given, maps texture slot names (e.g. "Diffuse", "Specular", "Normalmap") to new file
      paths on non-skin submaterials that already carry that map.
    """
    targets.get_target(target)  # validate target name
    src_t = src_target or target
    warnings: list[str] = []

    out_subs: list[SubMaterial] = []
    skin_inserted = False
    for sub in template.submaterials:
        if sub.is_skin:
            if not skin_inserted:
                out_subs.extend(load_skin_block(target, variant, refs_root))
                skin_inserted = True
            continue

        s = copy.deepcopy(sub)
        src_shader = s.shader

        # D9: Layeredmaterial -> Illum on 1.2
        if target == "1.2" and s.shader.lower() == "layeredmaterial":
            msg = f"slot {s.name!r}: Layeredmaterial is not supported on 1.2"
            if strict:
                raise MtlTranslationError(msg)
            warnings.append(f"{msg} (converted to Illum)")
            s.shader = "Illum"

        # Translate GenMask through .ext flag tables
        s.genmask, gm_warnings = translate_genmask(
            s.genmask, src_t, target, src_shader, dst_shader=s.shader, strict=strict, refs_root=refs_root
        )
        for w in gm_warnings:
            warnings.append(f"slot {s.name!r}: {w}")

        # D9: Cloth dye masks (Custom / [1] Custom texture slot) on 1.2
        if target == "1.2" and s.shader.lower() == "cloth":
            custom_maps = ("custom", "[1] custom")
            custom_tex = [t for t in s.textures if t.map.lower() in custom_maps]
            if custom_tex:
                msg = f"slot {s.name!r}: Cloth dye mask (Custom texture) is not supported on 1.2"
                if strict:
                    raise MtlTranslationError(msg)
                warnings.append(f"{msg} (removed)")
                s.textures = [t for t in s.textures if t.map.lower() not in custom_maps]

        # Cut submaterials carry no textures (preserve GenMask="0" and empty <Textures />)
        if s.shader.lower() == "cut":
            out_subs.append(s)
            continue

        # Optional texture path rewrite for non-skin slots
        if textures:
            tex_ci = {k.lower(): v for k, v in textures.items()}
            if "normalmap" in tex_ci and "bumpmap" not in tex_ci:
                tex_ci["bumpmap"] = tex_ci["normalmap"]
            for t in s.textures:
                if t.map.lower() in tex_ci:
                    t.file = tex_ci[t.map.lower()]

        out_subs.append(s)

    mat = MaterialFile(
        attrs=dict(template.attrs),
        submaterials=out_subs,
        public_params=dict(template.public_params) if template.public_params is not None else None,
        extra_children=[copy.deepcopy(c) for c in template.extra_children],
    )
    return GenerateResult(mat, dumps(mat), warnings)


# --- Semantic XML comparison ------------------------------------------------------------------------------

def _parse_elem(x: str | Path | ET.Element) -> ET.Element:
    if isinstance(x, ET.Element):
        return x
    if isinstance(x, Path) or (isinstance(x, str) and not x.lstrip().startswith("<")):
        return ET.parse(x).getroot()
    return ET.fromstring(x)


def xml_diff(a: str | Path | ET.Element, b: str | Path | ET.Element, path: str = "") -> list[str]:
    """Compare two XML documents semantically (tags, attributes ignoring order, child order, stripped text)."""
    ea, eb = _parse_elem(a), _parse_elem(b)
    here = f"{path}/{ea.tag}" if path else ea.tag
    diffs: list[str] = []
    if ea.tag != eb.tag:
        return [f"{path or '/'}: tag {ea.tag!r} != {eb.tag!r}"]
    if ea.attrib != eb.attrib:
        for k in sorted(set(ea.attrib) | set(eb.attrib)):
            va, vb = ea.attrib.get(k), eb.attrib.get(k)
            if va != vb:
                diffs.append(f"{here}@{k}: {va!r} != {vb!r}")
    ta, tb = (ea.text or "").strip(), (eb.text or "").strip()
    if ta != tb:
        diffs.append(f"{here}.text: {ta!r} != {tb!r}")
    ca, cb = list(ea), list(eb)
    if len(ca) != len(cb):
        diffs.append(f"{here}: {len(ca)} children != {len(cb)} children")
    for i, (xa, xb) in enumerate(zip(ca, cb)):
        diffs.extend(xml_diff(xa, xb, f"{here}[{i}]"))
    return diffs


def xml_equal(a: str | Path | ET.Element, b: str | Path | ET.Element) -> bool:
    return not xml_diff(a, b)
