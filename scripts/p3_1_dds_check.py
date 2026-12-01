"""P3.1 done check: re-encode the game's own sk_library001 maps (and two UI icons) with our DDS writer and compare
size, mips, format, header bytes and quality against the originals.

Quality: RMSE (0-255) of our level 0 against the original's decoded level 0, and the share of pixels whose 1-bit
alpha differs. Usage: python scripts/p3_1_dds_check.py [icon.dds ...]
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

from aacm import config, dds

MAPS = [
    "nuian/male/costume/nu_m_sk_library001/nu_m_sk_library001",
    "nuian/female/costume/nu_f_sk_library001/nu_f_sk_library001",
    "ferre/male/costume/fe_m_sk_library001/fe_m_sk_library001",
]
SPECS = {"df": dds.DIFFUSE, "ddn": dds.NORMAL, "sp": dds.SPECULAR}
RMSE_LIMIT = 3.0  # accepted: well under the 5-9 that other encoders reach on fresh content


def reencode(orig: bytes, kind: str) -> bytes:
    px = dds.read_level0(orig)
    if kind == "df":
        alpha = px[..., 3] if (px[..., 3] < 128).any() else None
        return dds.write_diffuse(px[..., :3], alpha)
    if kind == "ddn":
        # Level 0 as stored (measures the encoder, not renormalisation); mips are rebuilt renormalised.
        return dds.write_normal(px[..., :3].astype(np.float64) / 127.5 - 1)
    if kind == "sp":
        return dds.write_specular(px[..., :3])
    return dds.write_icon(px)


def compare(name: str, orig: bytes, new: bytes) -> bool:
    a, b = dds.read_info(orig), dds.read_info(new)
    same_shape = (a.width, a.height, a.mips, a.fourcc) == (b.width, b.height, b.mips, b.fourcc)
    same_header = orig[:dds.HEADER_SIZE] == new[:dds.HEADER_SIZE]
    pa, pb = dds.read_level0(orig).astype(float), dds.read_level0(new).astype(float)
    rmse = np.sqrt(((pa[..., :3] - pb[..., :3]) ** 2).mean())
    alpha_diff = ((pa[..., 3] < 128) != (pb[..., 3] < 128)).mean()
    ok = same_shape and len(orig) == len(new) and same_header and rmse <= RMSE_LIMIT and alpha_diff == 0
    print(f"{'ok ' if ok else 'BAD'} {name:28s} {b.width}x{b.height} {b.mips} mips {b.fourcc.decode()} "
          f"size {len(new)}/{len(orig)} header {'same' if same_header else 'DIFFERS'} "
          f"rmse {rmse:.2f} alpha-diff {alpha_diff:.4%} cut-out px {(pa[..., 3] < 128).mean():.2%}")
    return ok


def main(argv: list[str]) -> int:
    root = config.refs_dir() / "1.2" / "game/objects/characters"
    good = True
    for m in MAPS:
        for kind in SPECS:
            f = root / f"{m}_{kind}.dds"
            orig = f.read_bytes()
            good &= compare(f.name, orig, reencode(orig, kind))
    for icon in argv:
        orig = Path(icon).read_bytes()
        good &= compare(Path(icon).name, orig, reencode(orig, "icon"))
    print("P3.1 check:", "PASS" if good else "FAIL")
    return 0 if good else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
