"""P5.3 done-check: verify variant matrix, status dots, Load Variant, Save Mesh, and D7 same-gender Transfer."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    script = REPO_ROOT / "tests" / "blender" / "addon_p5_3_checks.py"
    proc = subprocess.run(
        ["blender", "-b", "--factory-startup", "--python", str(script)],
        capture_output=True,
        text=True,
        timeout=180,
    )
    lines = [l for l in proc.stdout.splitlines() if l.startswith("AACM_RESULT ")]
    if not lines:
        print(proc.stdout[-2000:])
        print(proc.stderr[-2000:])
        return 1
    r = json.loads(lines[-1][len("AACM_RESULT "):])
    assert r["variant_count"] == 12, r
    assert r["nu_f_status_after"] == "ready" and r["el_status_after"] == "ready", r
    assert r["cross_gender"] == ["CANCELLED"], "D7 cross-gender transfer was not blocked"
    assert r["same_gender"] == ["FINISHED"] and r["el_vgroup_count"] > 10 and not r["has_root_in_el"], r
    print(f"P5.3 OK: 12 variants, nu_f->el_f D7 transfer ({r['el_vgroup_count']} bone groups), cross-gender blocked")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
