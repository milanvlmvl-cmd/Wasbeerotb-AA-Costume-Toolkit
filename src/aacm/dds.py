"""DDS textures as the game stores them: DXT1 (BC1) or DXT5 (BC3) with a full or 8x4-terminated mip chain.

ArcheAge DDS files add CryEngine extras: a flag word in the header's reserved area (offset 36: 0x40 on normal
maps, 0x800 on sRGB colour maps), the "FYRC" tag at offset 124 and an 8-byte "CExtCEnd" trailer. `write_dds`
writes all of that from scratch; `write_like` reuses a game file's header and trailer around new image data.

Encoder (P3.1, decision D8): our own numpy BC1/BC3 encoder. Per 4x4 block it tries bounding-box and
principal-axis endpoints, refines each with a few rounds of least squares on the chosen indices, and keeps the
candidate with the lowest error. It beats Pillow 13's writer and etcpak on every content type we measured.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

import numpy as np

HEADER_SIZE = 128
TRAILER = b"CExtCEnd"

# CryEngine image flags at header offset 36, as found in the game's costume maps.
CRY_NORMALMAP = 0x40
CRY_SRGB = 0x800

_DDSD = 0x1 | 0x2 | 0x4 | 0x1000  # CAPS | HEIGHT | WIDTH | PIXELFORMAT
_DDSD_MIPMAPCOUNT = 0x20000
_DDSD_LINEARSIZE = 0x80000
_CAPS_TEXTURE, _CAPS_COMPLEX, _CAPS_MIPMAP = 0x1000, 0x8, 0x400000


@dataclass
class DdsInfo:
    width: int
    height: int
    mips: int
    fourcc: bytes
    data_offset: int = HEADER_SIZE
    cry_flags: int = 0
    rgb_bpp: int = 0
    rgb_masks: tuple[int, int, int, int] = (0, 0, 0, 0)

    @property
    def block_bytes(self) -> int:
        return 8 if self.fourcc == b"DXT1" else 16

    def level_sizes(self) -> list[tuple[int, int, int]]:
        out, w, h = [], self.width, self.height
        for _ in range(self.mips):
            if self.rgb_bpp:
                out.append((w, h, w * h * (self.rgb_bpp // 8)))
            else:
                out.append((w, h, max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * self.block_bytes))
            w, h = max(1, w // 2), max(1, h // 2)
        return out

    @property
    def data_size(self) -> int:
        return sum(s for _, _, s in self.level_sizes())


def read_info(data: bytes) -> DdsInfo:
    if data[:4] != b"DDS " or struct.unpack_from("<I", data, 4)[0] != 124:
        raise ValueError("not a DDS file")
    height, width = struct.unpack_from("<II", data, 12)
    mips = max(1, struct.unpack_from("<I", data, 28)[0])
    pf_flags, fourcc, bpp, rmask, gmask, bmask, amask = struct.unpack_from("<I4sIIIII", data, 80)
    cry_flags = struct.unpack_from("<I", data, 36)[0]
    if fourcc in (b"DXT1", b"DXT5"):
        return DdsInfo(width, height, mips, fourcc, cry_flags=cry_flags)
    if fourcc == b"\x00\x00\x00\x00" and (pf_flags & 0x40) and bpp in (24, 32):
        return DdsInfo(
            width,
            height,
            mips,
            fourcc,
            cry_flags=cry_flags,
            rgb_bpp=bpp,
            rgb_masks=(rmask, gmask, bmask, amask),
        )
    raise ValueError(f"unsupported DDS format {fourcc!r}")


def mip_count_to(width: int, height: int, min_w: int = 1, min_h: int = 1) -> int:
    """Levels from (width, height) down to (min_w, min_h): 2048x1024 -> 8x4 is 9, 48x48 -> 1x1 is 6."""
    n, w, h = 1, width, height
    while w > min_w or h > min_h:
        w, h, n = max(1, w // 2), max(1, h // 2), n + 1
    return n


# --- BC1 colour -------------------------------------------------------------------------------------------

def _rgb565(c: np.ndarray) -> np.ndarray:
    c = np.clip(np.round(c), 0, 255).astype(np.uint32)
    return ((c[..., 0] * 31 + 127) // 255 << 11) | ((c[..., 1] * 63 + 127) // 255 << 5) | ((c[..., 2] * 31 + 127) // 255)


def _from565(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.uint32)
    r = (v >> 11) & 31
    g = (v >> 5) & 63
    b = v & 31
    return np.stack([(r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2)], -1).astype(np.float64)


def _blocks(img: np.ndarray) -> np.ndarray:
    h, w = img.shape[:2]
    ph, pw = (-h) % 4, (-w) % 4
    if ph or pw:
        img = np.pad(img, ((0, ph), (0, pw), (0, 0)), mode="edge")
    h, w = img.shape[:2]
    return img.reshape(h // 4, 4, w // 4, 4, img.shape[2]).transpose(0, 2, 1, 3, 4).reshape(-1, 16, img.shape[2])


# Interpolation weight of endpoint 0 for each index: 4-colour mode and 3-colour (1-bit alpha) mode.
_W4 = np.array([1.0, 0.0, 2 / 3, 1 / 3])
_W3 = np.array([1.0, 0.0, 0.5, 0.0])


def _palette(e0: np.ndarray, e1: np.ndarray, three: bool) -> np.ndarray:
    w = _W3[:3] if three else _W4
    return w[None, :, None] * e0[:, None, :] + (1 - w)[None, :, None] * e1[:, None, :]


def _assign(px, mask, e0, e1, three):
    """Nearest palette index per pixel (masked-out pixels cost nothing) and the block's squared error."""
    pal = _palette(e0, e1, three)
    d = ((px[:, :, None, :] - pal[:, None, :, :]) ** 2).sum(-1)
    idx = d.argmin(-1)
    err = (np.take_along_axis(d, idx[..., None], -1)[..., 0] * mask).sum(1)
    return idx, err


def _least_squares(px, mask, idx, three, fallback0, fallback1):
    """Endpoints minimising the error for fixed indices (per block, per channel)."""
    w = (_W3 if three else _W4)[idx] * mask
    v = (1 - (_W3 if three else _W4)[idx]) * mask
    aa, ab, bb = (w * w).sum(1), (w * v).sum(1), (v * v).sum(1)
    ap = (w[..., None] * px).sum(1)
    bp = (v[..., None] * px).sum(1)
    det = aa * bb - ab * ab
    ok = np.abs(det) > 1e-9
    safe = np.where(ok, det, 1.0)[:, None]
    e0 = (bb[:, None] * ap - ab[:, None] * bp) / safe
    e1 = (aa[:, None] * bp - ab[:, None] * ap) / safe
    e0 = np.where(ok[:, None], e0, fallback0)
    e1 = np.where(ok[:, None], e1, fallback1)
    return np.clip(e0, 0, 255), np.clip(e1, 0, 255)


def _principal_endpoints(px, mask):
    n = np.maximum(mask.sum(1), 1)[:, None]
    mean = (px * mask[..., None]).sum(1) / n
    d = (px - mean[:, None, :]) * mask[..., None]
    cov = np.einsum("nki,nkj->nij", d, d)
    axis = np.ones((len(px), 3)) / np.sqrt(3)
    for _ in range(8):
        axis = np.einsum("nij,nj->ni", cov, axis)
        axis /= np.maximum(np.linalg.norm(axis, axis=1, keepdims=True), 1e-12)
    t = np.einsum("nki,ni->nk", d, axis)
    big = 1e9
    tmax = np.where(mask, t, -big).max(1)
    tmin = np.where(mask, t, big).min(1)
    tmax = np.where(tmax < -big / 2, 0, tmax)
    tmin = np.where(tmin > big / 2, 0, tmin)
    return np.clip(mean + tmax[:, None] * axis, 0, 255), np.clip(mean + tmin[:, None] * axis, 0, 255)


def _bbox_endpoints(px, mask):
    big = 1e9
    hi = np.where(mask[..., None], px, -big).max(1)
    lo = np.where(mask[..., None], px, big).min(1)
    hi = np.where(hi < -big / 2, 0, hi)
    lo = np.where(lo > big / 2, 0, lo)
    inset = (hi - lo) / 16.0
    return hi - inset, lo + inset


def _encode_colour_blocks(px: np.ndarray, mask: np.ndarray, three: bool, iterations: int = 3):
    """Best (c0, c1, idx) for blocks `px` (N, 16, 3) in 4-colour or 3-colour mode; `mask` marks pixels to fit."""
    m = mask.astype(np.float64)
    best = None
    for e0, e1 in (_principal_endpoints(px, m), _bbox_endpoints(px, m)):
        for it in range(iterations + 1):
            c0, c1 = _rgb565(e0), _rgb565(e1)
            q0, q1 = _from565(c0), _from565(c1)
            idx, err = _assign(px, m, q0, q1, three)
            if best is None:
                best = [c0, c1, idx, err]
            else:
                better = err < best[3]
                for k, val in enumerate((c0, c1, idx, err)):
                    best[k] = np.where(better[:, None] if val.ndim == 2 else better, val, best[k])
            if it < iterations:
                e0, e1 = _least_squares(px, m, idx, three, e0, e1)
    c0, c1, idx, _ = best
    return c0.astype(np.uint32), c1.astype(np.uint32), idx.astype(np.uint32)


def _pack_bc1(c0, c1, idx) -> np.ndarray:
    bits = (idx << (2 * np.arange(16, dtype=np.uint32))).sum(1, dtype=np.uint64).astype(np.uint32)
    out = np.zeros(len(c0), dtype=[("c0", "<u2"), ("c1", "<u2"), ("bits", "<u4")])
    out["c0"], out["c1"], out["bits"] = c0, c1, bits
    return out


def _bc1_blocks(rgb: np.ndarray, alpha: np.ndarray | None = None, force_four: bool = False) -> np.ndarray:
    """(H, W, 3) [+ (H, W) bool opaque] -> structured BC1 blocks."""
    px = _blocks(rgb.astype(np.float64))
    n = len(px)
    opaque = np.ones((n, 16), bool) if alpha is None else _blocks(alpha[..., None].astype(np.uint8))[..., 0] > 0
    cut = ~opaque.all(1) if not force_four else np.zeros(n, bool)

    c0 = np.zeros(n, np.uint32)
    c1 = np.zeros(n, np.uint32)
    idx = np.zeros((n, 16), np.uint32)

    four = ~cut
    if four.any():
        a, b, i = _encode_colour_blocks(px[four], np.ones((four.sum(), 16), bool), three=False)
        # 4-colour mode needs c0 > c1: swap endpoints and indices (0<->1, 2<->3) where needed.
        swap = a < b
        a, b = np.where(swap, b, a), np.where(swap, a, b)
        i = np.where(swap[:, None], i ^ 1, i)
        i[a == b] = 0  # equal endpoints decode as 3-colour mode; index 0 is safe there
        c0[four], c1[four], idx[four] = a, b, i
    if cut.any():
        op = opaque[cut]
        a, b, i = _encode_colour_blocks(px[cut], op, three=True)
        # 3-colour mode needs c0 <= c1: swap endpoints and indices 0<->1 (index 2, the midpoint, stays).
        swap = a > b
        a, b = np.where(swap, b, a), np.where(swap, a, b)
        i = np.where(swap[:, None] & (i < 2), i ^ 1, i)
        i = np.where(op, i, 3)
        c0[cut], c1[cut], idx[cut] = a, b, i
    return _pack_bc1(c0, c1, idx)


def encode_bc1(rgb: np.ndarray, alpha: np.ndarray | None = None) -> bytes:
    """(H, W, 3) uint8 -> BC1 blocks. With `alpha` ((H, W), opaque where >= 128) blocks holding transparent
    pixels use the 3-colour mode, whose index 3 decodes as transparent black (1-bit alpha cut-out)."""
    return _bc1_blocks(rgb, None if alpha is None else np.asarray(alpha) >= 128).tobytes()


# --- BC3 (DXT5) alpha -------------------------------------------------------------------------------------

def _bc3_alpha_blocks(alpha: np.ndarray) -> np.ndarray:
    a = _blocks(alpha[..., None].astype(np.float64))[..., 0]  # (N, 16)
    a0, a1 = a.max(1), a.min(1)
    a0r, a1r = np.round(a0).astype(np.int64), np.round(a1).astype(np.int64)
    # 8-alpha mode (a0 > a1): a0, a1, then 6/7 a0 + 1/7 a1 ... 1/7 a0 + 6/7 a1.
    k = np.arange(1, 7)
    interp = ((7 - k)[None, :] * a0r[:, None] + k[None, :] * a1r[:, None]) / 7.0
    pal = np.concatenate([a0r[:, None], a1r[:, None], interp], 1).astype(np.float64)
    idx = np.abs(a[:, :, None] - pal[:, None, :]).argmin(-1).astype(np.uint64)
    idx[a0r == a1r] = 0
    bits = (idx << (3 * np.arange(16, dtype=np.uint64))).sum(1, dtype=np.uint64)
    out = np.zeros(len(a), dtype=[("a0", "u1"), ("a1", "u1"), ("bits", "u1", 6)])
    out["a0"], out["a1"] = a0r, a1r
    out["bits"] = np.stack([(bits >> np.uint64(8 * i)) & np.uint64(255) for i in range(6)], 1).astype(np.uint8)
    return out


def encode_bc3(rgba: np.ndarray) -> bytes:
    """(H, W, 4) uint8 -> BC3 blocks (interpolated alpha, 4-colour BC1 colour)."""
    alpha = _bc3_alpha_blocks(rgba[..., 3])
    colour = _bc1_blocks(rgba[..., :3], force_four=True)
    out = np.zeros(len(alpha), dtype=[("alpha", alpha.dtype), ("colour", colour.dtype)])
    out["alpha"], out["colour"] = alpha, colour
    return out.tobytes()


# --- Decoding ---------------------------------------------------------------------------------------------

def decode_bc1(data: bytes, width: int, height: int, four_only: bool = False) -> np.ndarray:
    """BC1 blocks -> (H, W, 4) uint8 (alpha 0 where the 3-colour mode marks transparency)."""
    bw, bh = max(1, (width + 3) // 4), max(1, (height + 3) // 4)
    blk = np.frombuffer(data, dtype=[("c0", "<u2"), ("c1", "<u2"), ("bits", "<u4")], count=bw * bh)
    return _decode_colour(blk, bw, bh, width, height, four_only)


def _decode_colour(blk, bw, bh, width, height, four_only):
    c0, c1 = blk["c0"].astype(np.uint32), blk["c1"].astype(np.uint32)
    e0, e1 = _from565(c0), _from565(c1)
    four = (c0 > c1)[:, None] | four_only
    p2 = np.where(four, (2 * e0 + e1) / 3, (e0 + e1) / 2)
    p3 = np.where(four, (e0 + 2 * e1) / 3, 0)
    palette = np.stack([e0, e1, p2, p3], 1)
    n = len(blk)
    alpha = np.stack([np.full(n, 255), np.full(n, 255), np.full(n, 255), np.where(four[:, 0], 255, 0)], 1)
    idx = (blk["bits"][:, None] >> (2 * np.arange(16, dtype=np.uint32))) & 3
    rgb = np.take_along_axis(palette, idx[:, :, None].astype(np.int64), 1)
    a = np.take_along_axis(alpha, idx.astype(np.int64), 1)
    px = np.concatenate([rgb, a[..., None]], -1).reshape(bh, bw, 4, 4, 4).transpose(0, 2, 1, 3, 4)
    return np.round(px.reshape(bh * 4, bw * 4, 4)[:height, :width]).astype(np.uint8)


def decode_bc3(data: bytes, width: int, height: int) -> np.ndarray:
    bw, bh = max(1, (width + 3) // 4), max(1, (height + 3) // 4)
    blk = np.frombuffer(data, dtype=[("a0", "u1"), ("a1", "u1"), ("bits", "u1", 6), ("c0", "<u2"), ("c1", "<u2"),
                                     ("bits_c", "<u4")], count=bw * bh)
    colour = np.zeros(len(blk), dtype=[("c0", "<u2"), ("c1", "<u2"), ("bits", "<u4")])
    colour["c0"], colour["c1"], colour["bits"] = blk["c0"], blk["c1"], blk["bits_c"]
    rgba = _decode_colour(colour, bw, bh, width, height, True)
    a0, a1 = blk["a0"].astype(np.float64), blk["a1"].astype(np.float64)
    k = np.arange(1, 7)
    eight = (a0 > a1)[:, None]
    i8 = ((7 - k) * a0[:, None] + k * a1[:, None]) / 7
    k6 = np.arange(1, 5)
    i6 = np.concatenate([((5 - k6) * a0[:, None] + k6 * a1[:, None]) / 5, np.zeros((len(blk), 1)),
                         np.full((len(blk), 1), 255.0)], 1)
    pal = np.concatenate([a0[:, None], a1[:, None], np.where(eight, i8, i6)], 1)
    bits = np.zeros(len(blk), np.uint64)
    for i in range(6):
        bits |= blk["bits"][:, i].astype(np.uint64) << np.uint64(8 * i)
    idx = ((bits[:, None] >> (np.uint64(3) * np.arange(16, dtype=np.uint64))) & np.uint64(7)).astype(np.int64)
    a = np.take_along_axis(pal, idx, 1).reshape(bh, bw, 4, 4).transpose(0, 2, 1, 3).reshape(bh * 4, bw * 4)
    rgba[..., 3] = np.round(a[:height, :width]).astype(np.uint8)
    return rgba


# --- Mips -------------------------------------------------------------------------------------------------

def downsample(img: np.ndarray) -> np.ndarray:
    """Half size (floor, min 1) by area averaging; works on (H, W, C) float arrays of any size."""
    h, w = img.shape[:2]
    nh, nw = max(1, h // 2), max(1, w // 2)
    if h == 2 * nh and w == 2 * nw:
        return img.reshape(nh, 2, nw, 2, -1).mean((1, 3))
    # General box filter: each output pixel averages the input rows/columns it covers.
    def axis_matrix(n_in, n_out):
        m = np.zeros((n_out, n_in))
        scale = n_in / n_out
        for o in range(n_out):
            lo, hi = o * scale, (o + 1) * scale
            for i in range(int(np.floor(lo)), int(np.ceil(hi))):
                m[o, i] = min(hi, i + 1) - max(lo, i)
        return m / m.sum(1, keepdims=True)
    return np.einsum("ab,bcz,dc->adz", axis_matrix(h, nh), img, axis_matrix(w, nw))


def colour_mips(img: np.ndarray, count: int) -> list[np.ndarray]:
    """(H, W, C) uint8 -> `count` levels, box filtered, rounded to uint8."""
    levels = [np.asarray(img, dtype=np.uint8)]
    cur = levels[0].astype(np.float64)
    for _ in range(count - 1):
        cur = downsample(cur)
        levels.append(np.clip(np.round(cur), 0, 255).astype(np.uint8))
    return levels


def normal_mips(n: np.ndarray, count: int) -> list[np.ndarray]:
    """Unit normals (H, W, 3) -> a mip chain of unit normals, each level renormalised."""
    levels = [n]
    for _ in range(count - 1):
        a = downsample(levels[-1])
        a = a / np.maximum(np.linalg.norm(a, axis=-1, keepdims=True), 1e-8)
        levels.append(a)
    return levels


def normals_to_rgb(n: np.ndarray) -> np.ndarray:
    return np.clip(np.round((n + 1) * 127.5), 0, 255).astype(np.uint8)


def encode_normal_map(n: np.ndarray, mips: int) -> bytes:
    """Unit tangent-space normals (H, W, 3) -> DXT1 data for `mips` levels (renormalised per level)."""
    return b"".join(encode_bc1(normals_to_rgb(level)) for level in normal_mips(n, mips))


def encode_colour_map(rgb: np.ndarray, mips: int, alpha: np.ndarray | None = None) -> bytes:
    """(H, W, 3) uint8 [+ (H, W) uint8 alpha] -> DXT1 data for `mips` levels. With alpha the map is a 1-bit
    cut-out: each level's alpha is box filtered and thresholded at 128."""
    rgb_levels = colour_mips(rgb, mips)
    if alpha is None:
        return b"".join(encode_bc1(level) for level in rgb_levels)
    a_levels = colour_mips(np.asarray(alpha, np.uint8)[..., None], mips)
    return b"".join(encode_bc1(c, a[..., 0]) for c, a in zip(rgb_levels, a_levels))


def encode_rgba_bc3(rgba: np.ndarray, mips: int) -> bytes:
    return b"".join(encode_bc3(level) for level in colour_mips(rgba, mips))


# --- Files ------------------------------------------------------------------------------------------------

def header(width: int, height: int, mips: int, fourcc: bytes, cry_flags: int, cry: bool = True) -> bytes:
    """A 128-byte DDS header laid out like the game's. CryEngine layout (costume textures): no pitch, flags at
    36, "FYRC" at 124. Plain layout (UI icons): linear size set, no CryEngine fields."""
    h = bytearray(HEADER_SIZE)
    flags = _DDSD | (_DDSD_MIPMAPCOUNT if mips > 1 else 0) | (0 if cry else _DDSD_LINEARSIZE)
    linear = 0 if cry else DdsInfo(width, height, 1, fourcc).data_size
    struct.pack_into("<4sIIIIIII", h, 0, b"DDS ", 124, flags, height, width, linear, 0, mips)
    struct.pack_into("<I", h, 36, cry_flags)
    struct.pack_into("<II4s", h, 76, 32, 0x4, fourcc)
    caps = _CAPS_TEXTURE | ((_CAPS_COMPLEX | _CAPS_MIPMAP) if mips > 1 else 0)
    struct.pack_into("<I", h, 108, caps)
    if cry:
        h[124:128] = b"FYRC"
    return bytes(h)


def write_dds(width: int, height: int, mips: int, fourcc: bytes, cry_flags: int, image_data: bytes,
              cry: bool = True) -> bytes:
    info = DdsInfo(width, height, mips, fourcc)
    if len(image_data) != info.data_size:
        raise ValueError(f"image data is {len(image_data)} bytes, expected {info.data_size}")
    return header(width, height, mips, fourcc, cry_flags, cry) + image_data + (TRAILER if cry else b"")


def write_like(template: bytes, image_data: bytes) -> bytes:
    """A DDS with the template's header and trailer around new data of the same size and format."""
    info = read_info(template)
    if len(image_data) != info.data_size:
        raise ValueError(f"image data is {len(image_data)} bytes, the template expects {info.data_size}")
    return template[:HEADER_SIZE] + image_data + template[HEADER_SIZE + info.data_size :]


# Costume map kinds: (size relative to the diffuse, mips down to, format, CryEngine flags).
@dataclass(frozen=True)
class MapSpec:
    width: int
    height: int
    mips: int
    fourcc: bytes
    cry_flags: int


DIFFUSE = MapSpec(2048, 1024, 9, b"DXT1", CRY_SRGB)
NORMAL = MapSpec(2048, 1024, 9, b"DXT1", CRY_NORMALMAP)
SPECULAR = MapSpec(1024, 512, 8, b"DXT1", CRY_SRGB)
ICON = MapSpec(48, 48, 6, b"DXT5", 0)


def write_diffuse(rgb: np.ndarray, alpha: np.ndarray | None = None, spec: MapSpec = DIFFUSE) -> bytes:
    _check_size(rgb, spec)
    return write_dds(spec.width, spec.height, spec.mips, spec.fourcc, spec.cry_flags,
                     encode_colour_map(rgb, spec.mips, alpha))


def write_normal(n: np.ndarray, spec: MapSpec = NORMAL) -> bytes:
    _check_size(n, spec)
    return write_dds(spec.width, spec.height, spec.mips, spec.fourcc, spec.cry_flags, encode_normal_map(n, spec.mips))


def write_specular(rgb: np.ndarray, spec: MapSpec = SPECULAR) -> bytes:
    _check_size(rgb, spec)
    return write_dds(spec.width, spec.height, spec.mips, spec.fourcc, spec.cry_flags,
                     encode_colour_map(rgb, spec.mips))


def write_icon(rgba: np.ndarray, spec: MapSpec = ICON) -> bytes:
    """UI icon: plain DDS layout like game/ui/icon/*.dds (both clients use DXT5 48x48 for icons with alpha)."""
    _check_size(rgba, spec)
    return write_dds(spec.width, spec.height, spec.mips, spec.fourcc, 0, encode_rgba_bc3(rgba, spec.mips), cry=False)


def _check_size(img: np.ndarray, spec: MapSpec) -> None:
    if img.shape[:2] != (spec.height, spec.width):
        raise ValueError(f"image is {img.shape[1]}x{img.shape[0]}, the game expects {spec.width}x{spec.height}")


def read_level(data: bytes, level: int = 0) -> np.ndarray:
    """One mip level as (H, W, 4) uint8."""
    info = read_info(data)
    off = info.data_offset
    sizes = info.level_sizes()
    for w, h, s in sizes[:level]:
        off += s
    w, h, s = sizes[level]
    if info.rgb_bpp:
        stride = info.rgb_bpp // 8
        raw = np.frombuffer(data[off : off + s], dtype=np.uint8).reshape(h, w, stride)
        rmask, gmask, bmask, amask = info.rgb_masks
        out = np.empty((h, w, 4), dtype=np.uint8)
        if rmask == 0x00FF0000 and gmask == 0x0000FF00 and bmask == 0x000000FF:
            out[..., :3] = raw[..., [2, 1, 0]]
        else:
            out[..., :3] = raw[..., :3]
        out[..., 3] = raw[..., 3] if (stride == 4 and amask != 0) else 255
        return out
    decode = decode_bc1 if info.fourcc == b"DXT1" else decode_bc3
    return decode(data[off : off + s], w, h)


def read_level0(data: bytes) -> np.ndarray:
    return read_level(data, 0)
