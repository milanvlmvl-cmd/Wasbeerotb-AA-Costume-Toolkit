"""P5.4 done-check: verify material slots, restricted shaders, D6 split/colour switch, .mtl I/O, and sliders."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    script = REPO_ROOT / "tests" / "blender" / "addon_p5_4_checks.py"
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
    assert len(r["loaded_slots"]) == 3 and r["skin_delete_blocked"] and r["cloth_forces_colour"], r
    assert r["written_subs"][0]["has_split_bit"] and not r["written_subs"][1]["has_split_bit"], r
    assert r["cos_disk_spec"]["preset"] == "metal" and abs(r["disk_ddn_fine"] - 0.85) < 1e-3, r
    print("P5.4 OK: restricted shaders, D6 split/colour GenMask round-trip, locked skin, and normal/spec sliders verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
