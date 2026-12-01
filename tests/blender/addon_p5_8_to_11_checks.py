"""Headless Blender checks for P5.8, P5.9, P5.10, and P5.11."""

from __future__ import annotations

import json
import struct
import sys
import tempfile
from pathlib import Path

import bpy

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "addon"))

import aa_costume_maker  # noqa: E402


def _png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    w, h = struct.unpack(">II", data[16:24])
    return w, h


def main() -> None:
    aa_costume_maker.register()
    try:
        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "wf_demo"
            # P5.9: auto-ID + collapsible defaults
            p = bpy.context.scene.aacm
            collapsed_defaults = (
                not p.show_advanced_ids
                and not p.show_advanced_lods
                and not p.show_advanced_ddn
                and not p.show_advanced_sp
            )
            bpy.ops.aacm.new_costume(
                directory=str(proj_dir),
                code="sk_wf_demo001",
                name="Workflow Demo",
                auto_id=True,
                autofill_donor="sk_library001",
            )
            auto_assigned_id = p.item_id

            # P5.10: verify Start from Existing Costume populated heels, slots, meshes, diffuse, mtl
            nu_f = next(v for v in p.variants if v.prefix == "nu_f")
            el_f = next(v for v in p.variants if v.prefix == "el_f")
            nu_m = next(v for v in p.variants if v.prefix == "nu_m")
            donor_heels_ok = (
                abs(nu_f.heel_offset_height - 0.09) < 1e-4
                and abs(el_f.heel_offset_height - 0.08) < 1e-4
                and abs(nu_m.heel_offset_height - 0.03) < 1e-4
            )
            donor_slots_f = len(p.gender_f.slots)
            donor_slots_m = len(p.gender_m.slots)

            # Restrict to nu_f for fast build test
            for row in p.variants:
                row.enabled = row.prefix == "nu_f"
            p.target_12 = True
            p.target_aac35 = False

            bpy.ops.aacm.run_preflight()
            pf_errors = p.preflight_errors

            # P5.11: half-res preview (1024x512) + 40x40 icon snapshot
            bpy.ops.aacm.load_variant(variant="nu_f")
            p.preview_half_res = True
            prev_res = bpy.ops.aacm.apply_preview_shader(generate_maps=True)
            ddn_prev = proj_dir / ".preview" / "preview_f_ddn.png"
            prev_size = list(_png_size(ddn_prev)) if ddn_prev.is_file() else [0, 0]

            icon_res = bpy.ops.aacm.render_icon()
            icon_png = proj_dir / "textures" / "icon_f.png"
            icon_size = list(_png_size(icon_png)) if icon_png.is_file() else [0, 0]

            # P5.8: pak status, copy spawn command, Fast Test (Skip LODs)
            bpy.ops.aacm.refresh_pak_status()
            pak_status_text = p.pak_status_text
            bpy.ops.aacm.copy_spawn_cmd()
            clipboard_cmd = bpy.context.window_manager.clipboard or p.build_progress_msg

            p.fast_test_skip_lods = True
            p.textures_meshes_only = True
            out_dir = proj_dir / "release"
            fast_res = bpy.ops.aacm.test_on_12(out_dir=str(out_dir), patch_pak=False)
            apply_lines = (out_dir / "1.2" / "apply.txt").read_text(encoding="utf-8").splitlines()
            has_any_lod = any("_lod1.chr" in ln or "_lod2.chr" in ln for ln in apply_lines)

            result = {
                "collapsed_defaults": collapsed_defaults,
                "auto_assigned_id": auto_assigned_id,
                "donor_heels_ok": donor_heels_ok,
                "donor_slots_f": donor_slots_f,
                "donor_slots_m": donor_slots_m,
                "pf_errors": pf_errors,
                "prev_res": list(prev_res),
                "prev_size": prev_size,
                "icon_res": list(icon_res),
                "icon_size": icon_size,
                "gp_icon": p.gender_f.icon,
                "pak_status_text": pak_status_text,
                "clipboard_cmd": clipboard_cmd,
                "fast_res": list(fast_res),
                "fast_apply_count": len(apply_lines),
                "fast_has_any_lod": has_any_lod,
                "build_progress_msg": p.build_progress_msg,
            }
    finally:
        aa_costume_maker.unregister()

    print("AACM_RESULT " + json.dumps(result))


if __name__ == "__main__":
    main()
