"""P5.12 done-check: verify Pose Test Library presets on locked armature and bind-pose export safety."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    script = REPO_ROOT / "tests" / "blender" / "addon_p5_12_checks.py"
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

    assert r["scaffold_res"] == ["FINISHED"], r
    assert r["arm_locked_before"] and r["arm_locked_after"], r
    for preset in ("RUN", "SIT", "ARMS_UP", "ROPE_SWING"):
        p = r["presets"][preset]
        assert p["op_res"] == ["FINISHED"] and p["status"] == f"Pose: {preset}", (preset, p)
        assert p["arm_still_locked"] and p["max_bone_rot_deg"] > 10.0, (preset, p)
    assert r["run_eval_max_delta"] > 0.05, r
    assert r["run_export_max_diff"] < 1e-5, r
    assert r["bind_res"] == ["FINISHED"] and r["bind_status"] == "Pose: BIND", r
    assert r["bind_max_rot"] < 1e-6 and r["bind_eval_restore_diff"] < 1e-5, r

    rope = r["presets"]["ROPE_SWING"]
    print(
        f"P5.12 OK: 5 pose presets verified on locked nu_f armature "
        f"(RUN eval_delta={r['run_eval_max_delta']:.4f}m, export_diff={r['run_export_max_diff']:.2e}, "
        f"ROPE_SWING={rope['rope_bones_at_25deg']}/{rope['rope_bone_count']} rope bones @25deg, "
        f"BIND max_rot={r['bind_max_rot']:.2e})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
