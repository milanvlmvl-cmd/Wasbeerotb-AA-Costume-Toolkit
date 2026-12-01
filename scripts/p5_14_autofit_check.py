"""P5.14 done-check: verify Same-Gender Auto-Fit Across Races (D7), Batch Export, and `aacm validate`."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    script = REPO_ROOT / "tests" / "blender" / "addon_p5_14_checks.py"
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

    assert r["load_res"] == ["FINISHED"] and r["export_res"] == ["FINISHED"], r
    assert r["d7_api_blocked"] and r["d7_op_blocked"], r
    assert r["autofit_res"] == ["FINISHED"], r
    assert r["batch_res"] == ["FINISHED"], r

    st = r["variant_stats"]
    for v in ("nu_f", "el_f", "ha_f", "fe_f"):
        assert st[v]["exists"] and st[v]["check_errors"] == [], (v, st[v])
        assert st[v]["bip01_weight_max"] == 0.0, (v, st[v])
    assert st["el_f"]["z_max"] > st["nu_f"]["z_max"] > st["ha_f"]["z_max"], st
    for v in ("el_f", "ha_f", "fe_f"):
        assert r["uv_preserved"][v] is True, (v, r["uv_preserved"])
    assert r["mesh_skel_errors"] == [] and r["validate_ok"], r["validate_issues"]

    print(
        f"P5.14 OK: Same-Gender Auto-Fit (D7) + Batch Export verified "
        f"(z_max: el_f={st['el_f']['z_max']:.4f}m > nu_f={st['nu_f']['z_max']:.4f}m > ha_f={st['ha_f']['z_max']:.4f}m, "
        f"fe_f={st['fe_f']['z_max']:.4f}m; D7 cross-gender blocked; aacm validate: 0 errors)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
