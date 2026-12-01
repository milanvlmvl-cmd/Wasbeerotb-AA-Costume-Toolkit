"""Builds the P2.4 tangent test for nu_m_sk_library001:
- out/p2.4/nu_m_sk_library001.chr: the donor rebuilt from its Blender export (tangents from Blender's MikkTSpace)
- out/p2.4/nu_m_sk_library001_ddn.dds: a normal map of raised, bevelled squares in Blender's (Y+) convention
- out/p2.4/normal_map.png: the same map as PNG, for the Blender reference render

If the game's tangent space matches Blender's, the squares look raised, lit on the side facing the light, in game
exactly as in Blender's render.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
from PIL import Image

from aacm import config, dds

DONOR_DIR = "game/objects/characters/nuian/male/costume/nu_m_sk_library001"
CELL, SQUARE, BEVEL, STRENGTH = 64, 46, 9, 9.0


def bevelled_squares(width: int, height: int) -> np.ndarray:
    """Tangent-space unit normals (H, W, 3), Y+ (green = up the image)."""
    y, x = np.mgrid[0:height, 0:width].astype(np.float64) + 0.5
    # Distance inside the square, in pixels, along each axis; the height ramps over the bevel.
    def ramp(c):
        local = np.mod(c, CELL) - (CELL - SQUARE) / 2
        inside = np.minimum(local, SQUARE - local)
        return np.clip(inside / BEVEL, 0, 1)
    h = np.minimum(ramp(x), ramp(y))
    dh_dx = np.gradient(h, axis=1)
    dh_drow = np.gradient(h, axis=0)
    # Tangent = +u (right), bitangent = up the image = -row.  n = (-dH/dT, -dH/dB, 1) = (-dH/dx, +dH/drow, 1)
    n = np.stack([-STRENGTH * dh_dx, STRENGTH * dh_drow, np.ones_like(h)], -1)
    return n / np.linalg.norm(n, axis=-1, keepdims=True)


def main() -> int:
    refs = config.refs_dir() / "1.2"
    out = Path("out/p2.4")
    out.mkdir(parents=True, exist_ok=True)
    template = (refs / DONOR_DIR / "nu_m_sk_library001_ddn.dds").read_bytes()
    info = dds.read_info(template)
    n = bevelled_squares(info.width, info.height)
    Image.fromarray(np.clip(np.round((n + 1) * 127.5), 0, 255).astype(np.uint8)).save(out / "normal_map.png")
    ddn = dds.write_like(template, dds.encode_normal_map(n, info.mips))
    (out / "nu_m_sk_library001_ddn.dds").write_bytes(ddn)

    back = dds.read_level0(ddn)[..., :3].astype(np.float64) / 127.5 - 1
    err = np.degrees(np.arccos(np.clip((back / np.linalg.norm(back, axis=-1, keepdims=True) * n).sum(-1), -1, 1)))
    print(f"normal map: {info.width}x{info.height}, {info.mips} mips, DXT1; encoding error median {np.median(err):.2f} deg, "
          f"p99 {np.percentile(err, 99):.2f} deg")

    built = Path("out/p2.3/nu_m_sk_library001.chr")
    if not built.exists():
        raise SystemExit("run the P2.3 build first (out/p2.3/nu_m_sk_library001.chr)")
    shutil.copy(built, out / "nu_m_sk_library001.chr")
    print(f"wrote {out}/nu_m_sk_library001.chr (built from the Blender export) and nu_m_sk_library001_ddn.dds")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
