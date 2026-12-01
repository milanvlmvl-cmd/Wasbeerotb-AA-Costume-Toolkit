"""P5.1 done-check: verify AA Costume N-panel registration, CLI subprocess bridge, New Costume, and two-way sync."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    script = REPO_ROOT / "tests" / "blender" / "addon_p5_1_checks.py"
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
    assert r["panel_ok"], "AA Costume panel missing"
    assert r["cli_res"] == ["FINISHED"] and r["cli_status"].startswith("aacm "), r
    assert r["new_res"] == ["FINISHED"], r
    assert r["disk_item_id"] == 9_000_042 and r["disk_non_temperable"] is True, r
    assert r["reloaded"]["name"] == "External JSON Edit" and r["reloaded"]["nu_f_heel"] == 0.045, r
    assert r["unregistered_clean"], "unregister left Scene.aacm behind"
    print(f"P5.1 OK: panel='AA Costume', cli='{r['cli_status']}', two-way costume.json sync verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
