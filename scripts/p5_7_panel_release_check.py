"""P5.7 done-check: redo the full P4.7 costume (all 8 1.2 variants + LOD0/1/2 + _df/_ddn/_sp + icons + .mtl + DB)
entirely through the Blender AA Costume N-panel operators.

Pass `--apply-12` to also patch the 1.2 game_pak (journaled) and apply DB rows to 1.2 compact.sqlite3 for in-game testing.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

BLENDER_SCRIPT = r"""
import json, sys
from pathlib import Path
import bpy

repo = Path(sys.argv[sys.argv.index("--") + 1])
out_proj = Path(sys.argv[sys.argv.index("--") + 2])
apply_12 = sys.argv[sys.argv.index("--") + 3] == "1"

sys.path.insert(0, str(repo / "addon"))
import aa_costume_maker

HEELS = {
    "nu_f": 0.09, "el_f": 0.08, "ha_f": 0.05, "fe_f": 0.045,
    "nu_m": 0.03, "el_m": 0.03, "ha_m": 0.03, "fe_m": 0.0,
}
ICONS_DIR = Path("/home/milanvl/Documents/AAEmu/work/extracted/witchcraft_disciple/game/ui/icon/costume_set")

aa_costume_maker.register()
try:
    bpy.ops.aacm.new_costume(
        directory=str(out_proj),
        code="sk_aacm_panel001",
        name="AACM Panel Witchcraft",
        description="Built end-to-end from the Blender AA Costume N-panel (P5.7).",
    )
    p = bpy.context.scene.aacm
    p.target_12 = True
    p.target_aac35 = False
    p.non_temperable = True
    p.lods_enabled = True
    p.item_id = 9_000_001
    p.armor_asset_id = 9_000_001
    p.icon_id_f = 9_000_001
    p.icon_id_m = 9_000_002
    p.item_asset_id_start = 9_000_001

    refs12 = repo / "refs" / "1.2"
    nu_f_dir = refs12 / "game/objects/characters/nuian/female/costume/nu_f_sk_library001"
    nu_m_dir = refs12 / "game/objects/characters/nuian/male/costume/nu_m_sk_library001"

    p.gender_f.diffuse = str(nu_f_dir / "nu_f_sk_library001_df.dds")
    p.gender_f.template_mtl = str(nu_f_dir / "nu_f_sk_library001.mtl")
    p.gender_f.icon = str(ICONS_DIR / "nu_f_sk_library001.dds")
    p.active_gender = "f"
    bpy.ops.aacm.load_slots_from_mtl()

    p.gender_m.diffuse = str(nu_m_dir / "nu_m_sk_library001_df.dds")
    p.gender_m.template_mtl = str(nu_m_dir / "nu_m_sk_library001.mtl")
    p.gender_m.icon = str(ICONS_DIR / "nu_m_sk_library001.dds")
    p.active_gender = "m"
    bpy.ops.aacm.load_slots_from_mtl()

    # Load and export all 8 1.2 variants through the panel
    for row in p.variants:
        row.enabled = row.prefix in HEELS
        if row.prefix in HEELS:
            row.heel_offset_height = HEELS[row.prefix]

    for v in HEELS:
        bpy.ops.aacm.load_variant(variant=v)
        bpy.ops.aacm.export_active_variant(variant=v)

    bpy.ops.aacm.run_preflight()
    pf_errors = p.preflight_errors

    rel_out = out_proj / "release"
    res = bpy.ops.aacm.test_on_12(out_dir=str(rel_out), patch_pak=apply_12, apply_db=apply_12, no_lods=False)
    apply_lines = (rel_out / "1.2" / "apply.txt").read_text(encoding="utf-8").splitlines()
    rows = json.loads((rel_out / "1.2" / "db" / "rows.json").read_text(encoding="utf-8"))

    print("AACM_RESULT " + json.dumps({
        "pf_errors": pf_errors,
        "res": list(res),
        "pak_files": len(apply_lines),
        "item_id": rows["items"][0]["id"],
        "item_name": rows["items"][0]["name"],
        "non_temperable": len(rows["item_cap_scale_forbids"]) == 1,
        "apply_12": apply_12,
        "out_dir": str(rel_out / "1.2"),
    }))
finally:
    aa_costume_maker.unregister()
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply-12", action="store_true", help="also patch real 1.2 game_pak and compact.sqlite3")
    ap.add_argument("--out", type=Path, default=REPO_ROOT / "out" / "p5.7", help="output project directory")
    args = ap.parse_args()

    out_proj = args.out.resolve()
    out_proj.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as tf:
        tf.write(BLENDER_SCRIPT)
        script_path = Path(tf.name)
    try:
        proc = subprocess.run(
            [
                "blender", "-b", "--factory-startup", "--python", str(script_path),
                "--", str(REPO_ROOT), str(out_proj), "1" if args.apply_12 else "0",
            ],
            capture_output=True,
            text=True,
            timeout=600,
        )
    finally:
        script_path.unlink(missing_ok=True)

    lines = [l for l in proc.stdout.splitlines() if l.startswith("AACM_RESULT ")]
    if not lines:
        print(proc.stdout[-3000:])
        print(proc.stderr[-3000:])
        return 1
    r = json.loads(lines[-1][len("AACM_RESULT "):])
    assert r["pf_errors"] == 0, r
    assert r["res"] == ["FINISHED"], r
    assert r["pak_files"] == 40, f"expected 40 pak files (matching P4.7), got {r['pak_files']}"
    assert r["non_temperable"] is True, r
    print(f"P5.7 OK: built {r['pak_files']} pak files via panel alone (item {r['item_id']} '{r['item_name']}', apply_12={r['apply_12']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
