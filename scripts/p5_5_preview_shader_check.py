"""P5.5 done-check: verify ArcheAge viewport preview shader (Blinn-Phong, split/colour gloss, sRGB spec, Y+ normals)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    script = REPO_ROOT / "tests" / "blender" / "addon_p5_5_checks.py"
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
    cos, cos2 = r["mats"]["cos"], r["mats"]["cos2"]
    skin_mats = [v for v in r["mats"].values() if v["locked_skin"]]
    assert r["preview_pngs_exist"], r
    assert cos["mode"] == "split" and cos["has_split_node"] and cos["has_blinn_roughness"], cos
    assert cos["spec_colorspace"] == "sRGB" and cos["ddn_colorspace"] == "Non-Color" and cos["normal_space"] == "TANGENT", cos
    assert cos2["mode"] == "colour" and cos2["has_colour_luma"] and not cos2["has_split_node"], cos2
    assert len(skin_mats) >= 1 and all(not s["is_preview"] for s in skin_mats), skin_mats
    print("P5.5 OK: preview shader built (cos=split Blinn-Phong + sRGB _sp + Y+ _ddn, cos2=colour, skin=locked)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
