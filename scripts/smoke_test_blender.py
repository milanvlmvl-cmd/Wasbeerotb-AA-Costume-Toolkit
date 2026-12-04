"""Headless Blender smoke test for the kitbash UV replay path.

Run with:
    blender -b --factory-startup --python scripts/smoke_test_blender.py
The process prints KITBASH_SMOKE_OK when bpy is up and the pure replay math
runs. It does not read game files.
"""

from __future__ import annotations

import sys
from pathlib import Path

import bpy  # noqa: F401  (present only inside Blender)
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from kitbash.ir import AtlasTransformManifest, IslandTransform  # noqa: E402
from kitbash.propagate import replay_loop_uv  # noqa: E402


def main() -> None:
    manifest = AtlasTransformManifest(
        master_variant="nu_f",
        target_client="1.2",
        islands=(
            IslandTransform(
                island_id=0,
                donor_part_id="smoke",
                src_bounds=(0.0, 0.0, 1.0, 1.0),
                tx=0.0,
                ty=0.0,
                scale_u=0.5,
                scale_v=0.5,
                rot90=0,
                tile="left",
            ),
        ),
    )
    loop_uv = np.array([[[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]]], dtype=np.float64)
    replayed = replay_loop_uv(loop_uv, "smoke", manifest)
    if replayed.shape != loop_uv.shape:
        raise SystemExit("replay changed the UV shape")
    mesh = bpy.data.meshes.new("kitbash_smoke")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    mesh.uv_layers.new(name="UV_Atlas")
    print("KITBASH_SMOKE_OK")


if __name__ == "__main__":
    main()
