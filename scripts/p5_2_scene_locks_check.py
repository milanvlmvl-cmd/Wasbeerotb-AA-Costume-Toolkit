"""P5.2 done-check: verify nude reference, locked armature, no root weighting, and locked skin slot."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    script = REPO_ROOT / "tests" / "blender" / "addon_p5_2_checks.py"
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
    assert r["arm_locked"] and r["root_deform_off"] and r["nude_locked"], r
    assert r["root_vg_removed"] and r["arm_relocked"], r
    assert r["locked_skin_mat_count"] >= 1 and r["locked_skin_slot_count"] >= 1, r
    print(f"P5.2 OK: nu_f scaffolded ({r['bone_count']} bones), armature/nude locked, root weights stripped, skin slot locked")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
