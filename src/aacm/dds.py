"""DDS textures as the game stores them: DXT1 (BC1) or DXT5 (BC3) with a full or 8x4-terminated mip chain.

ArcheAge DDS files add CryEngine extras: a flag word in the header's reserved area and an 8-byte "CExtCEnd"
trailer. `write_like` reuses a game file's header and trailer around new image data, so those survive.

The BC1 encoder here is a simple, dependency-free one (bounding-box endpoints, 4-colour mode). P3.1 decides
on the release encoder; this one is good enough for tests and normal-map checks.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

import numpy as np

HEADER_SIZE = 128


@dataclass
class DdsInfo:
    width: int
    height: int
    mips: int
    fourcc: bytes
    data_offset: int = HEADER_SIZE

    @property
    def block_bytes(self) -> int:
        return 8 if self.fourcc == b"DXT1" else 16

    def level_sizes(self) -> list[tuple[int, int, int]]:
        out, w, h = [], self.width, self.height
        for _ in range(self.mips):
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
    fourcc = data[84:88]
    if fourcc not in (b"DXT1", b"DXT5"):
        raise ValueError(f"unsupported DDS format {fourcc!r}")
    return DdsInfo(width, height, mips, fourcc)


def _rgb565(c: np.ndarray) -> np.ndarray:
    c = np.clip(np.round(c), 0, 255).astype(np.uint32)
    return ((c[..., 0] >> 3) << 11) | ((c[..., 1] >> 2) << 5) | (c[..., 2] >> 3)


def _from565(v: np.ndarray) -> np.ndarray:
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


def encode_bc1(rgb: np.ndarray) -> bytes:
    """(H, W, 3) uint8 -> BC1 blocks (no alpha)."""
    px = _blocks(rgb.astype(np.float64))
    lo, hi = px.min(1), px.max(1)
    inset = (hi - lo) / 16.0
    c0, c1 = _rgb565(hi - inset), _rgb565(lo + inset)
    swap = c0 < c1
    c0, c1 = np.where(swap, c1, c0), np.where(swap, c0, c1)
    e0, e1 = _from565(c0), _from565(c1)
    palette = np.stack([e0, e1, (2 * e0 + e1) / 3, (e0 + 2 * e1) / 3], 1)  # (N, 4, 3)
    d = ((px[:, :, None, :] - palette[:, None, :, :]) ** 2).sum(-1)  # (N, 16, 4)
    idx = d.argmin(-1).astype(np.uint32)
    equal = c0 == c1
    idx[equal] = 0
    bits = (idx << (2 * np.arange(16, dtype=np.uint32))).sum(1, dtype=np.uint64).astype(np.uint32)
    out = np.zeros(len(px), dtype=[("c0", "<u2"), ("c1", "<u2"), ("bits", "<u4")])
    out["c0"], out["c1"], out["bits"] = c0, c1, bits
    return out.tobytes()


def decode_bc1(data: bytes, width: int, height: int) -> np.ndarray:
    """BC1 blocks -> (H, W, 4) uint8 (alpha 0 where the 3-colour mode marks transparency)."""
    bw, bh = max(1, (width + 3) // 4), max(1, (height + 3) // 4)
    blk = np.frombuffer(data, dtype=[("c0", "<u2"), ("c1", "<u2"), ("bits", "<u4")], count=bw * bh)
    c0, c1 = blk["c0"].astype(np.uint32), blk["c1"].astype(np.uint32)
    e0, e1 = _from565(c0), _from565(c1)
    four = (c0 > c1)[:, None]
    p2 = np.where(four, (2 * e0 + e1) / 3, (e0 + e1) / 2)
    p3 = np.where(four, (e0 + 2 * e1) / 3, 0)
    palette = np.stack([e0, e1, p2, p3], 1)
    alpha = np.stack([np.full(len(blk), 255), np.full(len(blk), 255), np.full(len(blk), 255),
                      np.where(four[:, 0], 255, 0)], 1)
    idx = (blk["bits"][:, None] >> (2 * np.arange(16, dtype=np.uint32))) & 3
    rgb = np.take_along_axis(palette, idx[:, :, None].astype(np.int64), 1)
    a = np.take_along_axis(alpha, idx.astype(np.int64), 1)
    px = np.concatenate([rgb, a[..., None]], -1).reshape(bh, bw, 4, 4, 4).transpose(0, 2, 1, 3, 4)
    return np.round(px.reshape(bh * 4, bw * 4, 4)[:height, :width]).astype(np.uint8)


def normal_mips(n: np.ndarray, count: int) -> list[np.ndarray]:
    """Unit normals (H, W, 3) -> a mip chain of unit normals, each level renormalised."""
    levels = [n]
    for _ in range(count - 1):
        a = levels[-1]
        h, w = a.shape[:2]
        if h >= 2 and w >= 2:
            a = a[: h // 2 * 2, : w // 2 * 2].reshape(h // 2, 2, w // 2, 2, 3).mean((1, 3))
        a = a / np.maximum(np.linalg.norm(a, axis=-1, keepdims=True), 1e-8)
        levels.append(a)
    return levels


def encode_normal_map(n: np.ndarray, mips: int) -> bytes:
    """Unit tangent-space normals (H, W, 3) -> DXT1 data for `mips` levels."""
    out = b""
    for level in normal_mips(n, mips):
        rgb = np.clip(np.round((level + 1) * 127.5), 0, 255).astype(np.uint8)
        out += encode_bc1(rgb)
    return out


def write_like(template: bytes, image_data: bytes) -> bytes:
    """A DDS with the template's header and trailer around new data of the same size and format."""
    info = read_info(template)
    if len(image_data) != info.data_size:
        raise ValueError(f"image data is {len(image_data)} bytes, the template expects {info.data_size}")
    return template[:HEADER_SIZE] + image_data + template[HEADER_SIZE + info.data_size :]


def read_level0(data: bytes) -> np.ndarray:
    info = read_info(data)
    if info.fourcc != b"DXT1":
        raise ValueError("only DXT1 decoding is implemented")
    return decode_bc1(data[HEADER_SIZE : HEADER_SIZE + info.level_sizes()[0][2]], info.width, info.height)
