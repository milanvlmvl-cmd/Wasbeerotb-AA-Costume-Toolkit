"""P5.13 done-check: verify Material-ID Paint Helper and High-Poly -> _ddn normal bake."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    script = REPO_ROOT / "tests" / "blender" / "addon_p5_13_checks.py"
    proc = subprocess.run(
        ["blender", "-b", "--factory-startup", "--python", str(script)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    lines = [l for l in proc.stdout.splitlines() if l.startswith("AACM_RESULT ")]
    if not lines:
        print(proc.stdout[-2000:])
        print(proc.stderr[-2000:])
        return 1
    r = json.loads(lines[-1][len("AACM_RESULT "):])

    assert r["id_res"] == ["FINISHED"] and r["id_exists"] and r["id_size"] == [256, 128], r
    assert r["pal_count"] == 5, r
    assert r["bake_res"] == ["FINISHED"] and r["bake_exists"] and r["bake_size"] == [128, 64], r
    assert r["bake_mean_rgb"][2] > 0.5, r
    assert r["cj_bake_path"] == "textures/baked_f_ddn.png" and r["cj_bake_enabled"] is True, r
    assert r["nodes_after"] == r["nodes_before"] and not r["temp_nodes_remaining"], r
    assert r["engine_after"] == r["engine_before"] and r["samples_after"] == r["samples_before"], r

    print(
        f"P5.13 OK: material_id_f.png ({r['id_size'][0]}x{r['id_size'][1]}, palette={r['pal_count']} swatches), "
        f"baked_f_ddn.png ({r['bake_size'][0]}x{r['bake_size'][1]}, mean_B={r['bake_mean_rgb'][2]:.3f}, "
        f"cj_path={r['cj_bake_path']}, cleanup verified)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
