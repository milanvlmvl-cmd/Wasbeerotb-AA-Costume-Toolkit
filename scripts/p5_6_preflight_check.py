"""P5.6 done-check: verify live pre-flight drawer, Select/Fix buttons, heel floor-plane, and rope bone picker."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    script = REPO_ROOT / "tests" / "blender" / "addon_p5_6_checks.py"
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
    assert "scene_root_weighted" in r["checks_before"] and "scene_root_weighted" not in r["checks_after"], r
    assert r["selected_verts"] == [0, 1, 2] and r["item_id_after"] >= 9_000_000, r
    assert r["plane_z_1"] == -0.09 and r["plane_z_2"] == -0.05 and r["plane_removed"], r
    assert r["rope_count"] > 0 and r["rope_vg_active"] == r["picked_rope"], r
    print(f"P5.6 OK: pre-flight Select/Fix verified, heel plane (-0.09->-0.05m), {r['rope_count']} rope bones ({r['picked_rope']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
