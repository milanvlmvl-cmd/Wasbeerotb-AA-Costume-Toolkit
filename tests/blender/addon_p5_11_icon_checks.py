"""Headless Blender checks for P5.11: Icon Snapshot (40x40 RGBA PNG render + cleanup)."""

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
from aa_costume_maker import icon_ops  # noqa: E402


def _read_png_dimensions(png_path: Path) -> tuple[bool, int, int]:
    """Verify PNG signature and parse IHDR width/height."""
    data = png_path.read_bytes()
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return False, 0, 0
    width, height = struct.unpack(">II", data[16:24])
    return True, width, height


def main() -> None:
    aa_costume_maker.register()
    registered_extra: list[type] = []
    for cls in icon_ops.CLASSES:
        if not hasattr(bpy.types, cls.__name__):
            bpy.utils.register_class(cls)
            registered_extra.append(cls)

    try:
        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "icon_demo"
            bpy.ops.aacm.new_costume(directory=str(proj_dir), code="sk_icon_demo001", name="Icon Demo")
            scene = bpy.context.scene
            p = scene.aacm
            p.active_gender = "f"

            # Load nu_f donor costume into scene
            bpy.ops.aacm.load_variant(variant="nu_f")

            # Record pre-render scene state
            orig_engine = scene.render.engine
            orig_res_x = scene.render.resolution_x
            orig_res_y = scene.render.resolution_y
            orig_cam = scene.camera
            orig_transparent = scene.render.film_transparent
            orig_obj_names = set(bpy.data.objects.keys())

            # Run icon snapshot operator
            res = bpy.ops.aacm.render_icon()

            icon_path = proj_dir / "textures" / "icon_f.png"
            exists = icon_path.is_file()
            png_valid, png_w, png_h = _read_png_dimensions(icon_path) if exists else (False, 0, 0)

            gp = p.gender_f
            gp_icon = gp.icon

            # Check costume.json persistence
            cj_data = json.loads((proj_dir / "costume.json").read_text(encoding="utf-8"))
            json_icon = cj_data.get("genders", {}).get("f", {}).get("icon")

            # Check no temporary camera/light objects or datablocks leaked
            post_obj_names = set(bpy.data.objects.keys())
            leftover_objs = sorted(
                name
                for name in (post_obj_names - orig_obj_names)
                if "AACM_Icon" in name or bpy.data.objects[name].type in ("CAMERA", "LIGHT")
            )
            leftover_cams = [c.name for c in bpy.data.cameras if "AACM_Icon" in c.name]
            leftover_lights = [l.name for l in bpy.data.lights if "AACM_Icon" in l.name]

            settings_restored = (
                scene.render.engine == orig_engine
                and scene.render.resolution_x == orig_res_x
                and scene.render.resolution_y == orig_res_y
                and scene.camera == orig_cam
                and scene.render.film_transparent == orig_transparent
            )

            all_passed = (
                list(res) == ["FINISHED"]
                and exists
                and png_valid
                and png_w == 40
                and png_h == 40
                and gp_icon == "textures/icon_f.png"
                and json_icon == "textures/icon_f.png"
                and len(leftover_objs) == 0
                and len(leftover_cams) == 0
                and len(leftover_lights) == 0
                and settings_restored
            )

            result = {
                "render_res": list(res),
                "icon_exists": exists,
                "png_valid": png_valid,
                "png_width": png_w,
                "png_height": png_h,
                "gp_icon": gp_icon,
                "json_icon": json_icon,
                "leftover_objs": leftover_objs,
                "leftover_cams": leftover_cams,
                "leftover_lights": leftover_lights,
                "settings_restored": settings_restored,
                "all_passed": all_passed,
            }
    finally:
        for cls in reversed(registered_extra):
            bpy.utils.unregister_class(cls)
        aa_costume_maker.unregister()

    print("AACM_RESULT " + json.dumps(result))
    if not result["all_passed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
