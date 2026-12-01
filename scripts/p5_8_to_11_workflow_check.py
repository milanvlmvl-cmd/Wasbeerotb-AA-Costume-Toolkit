"""P5.8–P5.11 done-check runner."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def run_check() -> dict:
    script = REPO_ROOT / "tests" / "blender" / "addon_p5_8_to_11_checks.py"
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
        raise SystemExit(1)
    return json.loads(lines[-1][len("AACM_RESULT "):])


if __name__ == "__main__":
    r = run_check()
    assert r["fast_res"] == ["FINISHED"] and not r["fast_has_any_lod"], r
    assert r["collapsed_defaults"] and r["auto_assigned_id"] >= 9_000_001, r
    assert r["donor_heels_ok"] and r["pf_errors"] == 0, r
    assert r["prev_size"] == [1024, 512] and r["icon_size"] == [40, 40], r
    print(
        f"P5.8–P5.11 OK: fast_test(skip_lods)={r['fast_apply_count']} files, "
        f"auto_id={r['auto_assigned_id']}, donor_slots={r['donor_slots_f']}/{r['donor_slots_m']}, "
        f"preview={r['prev_size']}, icon={r['icon_size']}, pak='{r['pak_status_text']}'"
    )
