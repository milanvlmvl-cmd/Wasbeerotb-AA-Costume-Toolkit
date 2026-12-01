"""Material-ID (region) maps: which submaterial's UV islands cover each pixel of a costume texture sheet.

A costume's submaterials share one texture sheet (`cos` Illum and `cos2` Cloth in sk_library001), except the
skin slot, which samples the race's nude textures. So on the costume sheet:
- label >= 0: the pixel lies in an island of that submaterial (slot index in the .mtl);
- SKIN (-2): only skin triangles land there; the costume sheet is not sampled, so it is flattened like unused;
- UNUSED (-1): no triangle at all.
Islands are then padded (dilated) 8-16 px into the free space so mips don't bleed across seams; `core` keeps
the unpadded islands. `pad_image` extends pixel values the same way for the generated maps.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from aacm.refs import normalize_game_path

UNUSED = -1
SKIN = -2
DEFAULT_PADDING = 12

_NEIGHBOURS = [(-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1)]


@dataclass
class Slot:
    index: int
    name: str
    shader: str  # lower case: illum, cloth, humanskin, cut, ...
    genmask: int
    textures: dict[str, str] = field(default_factory=dict)  # map name -> normalised game path

    @property
    def is_skin(self) -> bool:
        return self.shader == "humanskin"

    @property
    def diffuse(self) -> str | None:
        return self.textures.get("diffuse")


def slots_from_mtl(mtl: str | Path | ET.Element) -> list[Slot]:
    root = mtl if isinstance(mtl, ET.Element) else ET.parse(mtl).getroot()
    subs = root.find("SubMaterials")
    out = []
    for i, m in enumerate(subs if subs is not None else []):
        tex = {}
        for t in m.iterfind("Textures/Texture"):
            if t.get("File"):
                tex[t.get("Map", "").lower()] = normalize_game_path(t.get("File"))
        out.append(Slot(i, m.get("Name", f"mat{i}"), m.get("Shader", "").lower(), int(m.get("GenMask", "0"), 16), tex))
    return out


@dataclass
class RegionMap:
    labels: np.ndarray  # (H, W) int16 after padding
    core: np.ndarray  # (H, W) bool: inside an island of the sheet's own slots (before padding)
    slots: list[Slot]
    overlap: np.ndarray  # (H, W) bool: islands of two different sheet slots overlap here
    padding: int

    @property
    def shape(self) -> tuple[int, int]:
        return self.labels.shape

    def mask(self, slot: int) -> np.ndarray:
        return self.labels == slot

    def used(self) -> np.ndarray:
        return self.labels >= 0

    def coverage(self) -> dict[str, float]:
        """Share of the sheet per region name (after padding)."""
        out = {s.name: float((self.labels == s.index).mean()) for s in self.slots if (self.labels == s.index).any()}
        out["skin (nude texture)"] = float((self.labels == SKIN).mean())
        out["unused"] = float((self.labels == UNUSED).mean())
        return out


def rasterise(uv_tris: np.ndarray, width: int, height: int) -> np.ndarray:
    """(F, 3, 2) UVs (v = 0 at the top) -> (H, W) bool coverage, conservative (edge pixels included)."""
    img = Image.new("1", (width, height), 0)
    draw = ImageDraw.Draw(img)
    pts = uv_tris * (width, height) - 0.5
    for tri in pts:
        draw.polygon([tuple(p) for p in tri], fill=1, outline=1)
    return np.asarray(img, dtype=bool)


def _shift(a: np.ndarray, dy: int, dx: int, fill) -> np.ndarray:
    """a moved by (dy, dx): out[y, x] = a[y - dy, x - dx]."""
    out = np.full_like(a, fill)
    h, w = a.shape[:2]
    ys, yd = (slice(0, h - dy), slice(dy, h)) if dy >= 0 else (slice(-dy, h), slice(0, h + dy))
    xs, xd = (slice(0, w - dx), slice(dx, w)) if dx >= 0 else (slice(-dx, w), slice(0, w + dx))
    out[yd, xd] = a[ys, xs]
    return out


def dilate_labels(labels: np.ndarray, free: np.ndarray, steps: int) -> np.ndarray:
    """Grow labels >= 0 by `steps` pixels into the `free` pixels (8-neighbourhood, first neighbour wins)."""
    labels = labels.copy()
    for _ in range(steps):
        empty = free & (labels < 0)
        if not empty.any():
            break
        grown = labels.copy()
        for dy, dx in _NEIGHBOURS:
            n = _shift(labels, dy, dx, -1)
            take = empty & (n >= 0) & (grown < 0)
            grown[take] = n[take]
        labels = grown
    return labels


def pad_image(img: np.ndarray, valid: np.ndarray, steps: int, fill=None) -> np.ndarray:
    """Extend `img` (H, W[, C]) from the `valid` pixels outwards: each step fills pixels next to valid ones with
    the mean of their valid neighbours. Pixels still invalid afterwards get `fill` (if given)."""
    out = img.astype(np.float64).copy()
    if out.ndim == 2:
        out = out[..., None]
    valid = valid.copy()
    for _ in range(steps):
        if valid.all():
            break
        acc = np.zeros_like(out)
        cnt = np.zeros(valid.shape)
        for dy, dx in _NEIGHBOURS:
            v = _shift(valid, dy, dx, False)
            acc += _shift(out, dy, dx, 0) * v[..., None]
            cnt += v
        new = ~valid & (cnt > 0)
        out[new] = acc[new] / cnt[new][:, None]
        valid = valid | new
    if fill is not None:
        out[~valid] = fill
    return out[..., 0] if img.ndim == 2 else out


def edge_distance(core: np.ndarray, steps: int) -> np.ndarray:
    """Pixels from the island border (1 = border pixel), capped at steps + 1; 0 outside islands."""
    dist = np.zeros(core.shape, np.int16)
    inside = core.copy()
    for d in range(1, steps + 1):
        nb = np.ones_like(inside)
        for dy, dx in _NEIGHBOURS[:4]:
            nb &= _shift(inside, dy, dx, False)
        border = inside & ~nb
        dist[border] = d
        inside = inside & nb
    dist[inside] = steps + 1
    return dist


def fill_holes(img: np.ndarray, valid: np.ndarray) -> np.ndarray:
    """Every invalid pixel gets a smooth continuation of the valid ones (push-pull: masked mip pyramid down,
    then back up), so filters applied afterwards see no step at island borders. (H, W[, C]) float."""
    a = img.astype(np.float64)
    a = a[..., None] if a.ndim == 2 else a
    if valid.all() or not valid.any():
        return img.astype(np.float64)
    levels = [(a * valid[..., None], valid.astype(np.float64))]
    while min(levels[-1][1].shape) > 1:
        s, w = levels[-1]
        h2, w2 = (s.shape[0] + 1) // 2 * 2, (s.shape[1] + 1) // 2 * 2
        s = np.pad(s, ((0, h2 - s.shape[0]), (0, w2 - s.shape[1]), (0, 0)))
        w = np.pad(w, ((0, h2 - w.shape[0]), (0, w2 - w.shape[1])))
        levels.append((s.reshape(h2 // 2, 2, w2 // 2, 2, -1).sum((1, 3)), w.reshape(h2 // 2, 2, w2 // 2, 2).sum((1, 3))))
    s, w = levels[-1]
    cur = s / np.maximum(w, 1e-12)[..., None]
    for s, w in reversed(levels[:-1]):
        up = np.repeat(np.repeat(cur, 2, 0), 2, 1)[: s.shape[0], : s.shape[1]]
        own = s / np.maximum(w, 1e-12)[..., None]
        k = np.clip(w, 0, 1)[..., None]
        cur = own * k + up * (1 - k)
    out = np.where(valid[..., None], a, cur)
    return out[..., 0] if img.ndim == 2 else out


def build(mesh, slots: list[Slot], width: int, height: int, sheet: str | None = None,
          padding: int = DEFAULT_PADDING) -> RegionMap:
    """Region map of the texture sheet `sheet` (a normalised diffuse path; default: the first non-skin slot's).

    `mesh` is a meshdata.SkinnedMesh (loop_uv, face_material)."""
    if sheet is None:
        sheet = next((s.diffuse for s in slots if not s.is_skin and s.diffuse), None)
    labels = np.full((height, width), UNUSED, np.int16)
    count = np.zeros((height, width), np.int8)
    skin = np.zeros((height, width), bool)
    for s in slots:
        faces = mesh.face_material == s.index
        if not faces.any():
            continue
        cov = rasterise(mesh.loop_uv[faces], width, height)
        if s.is_skin:
            skin |= cov
            continue
        if sheet is not None and s.diffuse != sheet:
            continue  # samples another texture
        labels[cov & (labels == UNUSED)] = s.index
        count += cov
    core = labels >= 0
    labels[skin & ~core] = SKIN
    padded = dilate_labels(labels, ~core, padding)
    return RegionMap(padded, core, slots, count > 1, padding)


PALETTE = np.array([[230, 80, 60], [60, 160, 230], [90, 200, 90], [230, 200, 50], [190, 90, 220], [240, 140, 40]],
                   np.uint8)


def preview(rm: RegionMap, background: np.ndarray | None = None) -> np.ndarray:
    """RGB picture of the region map: one colour per slot (padding drawn lighter), skin grey, unused black;
    over `background` (e.g. the diffuse) at 50% if given."""
    h, w = rm.shape
    out = np.zeros((h, w, 3), np.float64)
    for s in rm.slots:
        m = rm.labels == s.index
        c = PALETTE[s.index % len(PALETTE)].astype(np.float64)
        out[m & rm.core] = c
        out[m & ~rm.core] = c * 0.5 + 127
    out[rm.labels == SKIN] = 110
    if background is not None:
        out = out * 0.55 + background[..., :3].astype(np.float64) * 0.45
    return np.clip(out, 0, 255).astype(np.uint8)
