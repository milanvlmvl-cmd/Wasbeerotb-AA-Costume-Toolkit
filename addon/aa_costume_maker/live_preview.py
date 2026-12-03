"""Phase U2: Live inline preview thumbnails, non-blocking background preview, debounced 3D preview & donor loader."""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

import bpy
import bpy.utils.previews

from . import (
    cli_bridge,
    common,
    diagnostics,
    material_ops,
    preview_shader,
    scene_ops,
    sync,
)
from .wizard_ops import AACM_OT_studio_load_donor  # re-exported for backward compatibility

_PREVIEW_COL: bpy.utils.previews.ImagePreviewCollection | None = None
_DEBOUNCE_DUE: float = 0.0
_DEBOUNCE_TIMER_RUNNING: bool = False
_BUILD_WAIT_START_T: float = 0.0
_BG_PROC = None
_BG_GENDER: str = "f"
_BG_VARIANT: str = ""
_BG_PENDING: bool = False
_BG_START_T: float = 0.0
_POLL_TIMER_RUNNING: bool = False


def _ensure_preview_col() -> bpy.utils.previews.ImagePreviewCollection:
    global _PREVIEW_COL
    if _PREVIEW_COL is None:
        _PREVIEW_COL = bpy.utils.previews.new()
    return _PREVIEW_COL


def _unregister_timer(fn) -> None:
    try:
        if bpy.app.timers.is_registered(fn):
            bpy.app.timers.unregister(fn)
    except Exception:
        pass


def clear_previews() -> None:
    """Release cached UI thumbnails, terminate any running preview process, and unregister timers."""
    global _PREVIEW_COL, _BG_PROC, _BG_PENDING, _DEBOUNCE_TIMER_RUNNING, _POLL_TIMER_RUNNING, _BUILD_WAIT_START_T
    _BG_PENDING = False
    _DEBOUNCE_TIMER_RUNNING = False
    _POLL_TIMER_RUNNING = False
    _BUILD_WAIT_START_T = 0.0
    _unregister_timer(_debounced_preview_tick)
    _unregister_timer(_poll_bg_preview_tick)

    if _BG_PROC is not None:
        try:
            if _BG_PROC.poll() is None:
                _BG_PROC.terminate()
                _BG_PROC.wait(timeout=1.0)
        except Exception:
            try:
                _BG_PROC.kill()
            except Exception:
                pass
        _BG_PROC = None

    if _PREVIEW_COL is not None:
        try:
            bpy.utils.previews.remove(_PREVIEW_COL)
        except Exception:
            pass
        _PREVIEW_COL = None


def get_image_icon_id(path: Path | None) -> int:
    """Return a Blender preview icon_id for an image path (or 0 if unavailable)."""
    if path is None or not path.is_file():
        return 0
    png_p = common.decode_dds_cached(path, max_size=256)
    if png_p is None or not png_p.is_file():
        return 0
    try:
        stat = png_p.stat()
        key = f"{png_p.resolve()}::{stat.st_mtime_ns}"
        pcol = _ensure_preview_col()
        if key not in pcol:
            pcol.load(key, str(png_p), "IMAGE")
        return int(pcol[key].icon_id)
    except Exception:
        return 0


def find_donor_icon_path(code: str, refs_dir: Path | None = None) -> Path | None:
    refs = refs_dir or common.get_cli_env()[1]
    icons_cfg = cli_bridge.find_icons_dir()
    candidates = [
        refs / "aac35" / "game/ui/icon/costume_set" / f"nu_f_{code}.dds",
        refs / "1.2" / "game/ui/icon/costume_set" / f"nu_f_{code}.dds",
        refs / "aac35" / "game/ui/icon/costume_set" / f"nu_m_{code}.dds",
        refs / "1.2" / "game/ui/icon/costume_set" / f"nu_m_{code}.dds",
    ]
    if icons_cfg is not None:
        candidates.extend([
            icons_cfg / f"nu_f_{code}.dds",
            icons_cfg / f"nu_m_{code}.dds",
        ])
    for c in candidates:
        if c.is_file():
            return c
    return None


def _preview_cache_dir(scene) -> Path:
    p = scene.aacm
    if p.costume_json:
        return Path(p.costume_json).resolve().parent / ".preview"
    return Path(tempfile.gettempdir()) / "aacm_preview"


def get_preview_map_paths(scene, gender: str) -> dict[str, Path | None]:
    """Return paths to current diffuse, generated normal, specular, regions, and 40x40 icon for `gender`."""
    p = scene.aacm
    gp = p.gender_f if gender == "f" else p.gender_m
    raw_df = common.resolve_project_path(scene, gp.diffuse) if gp.diffuse else None
    icon_p = common.resolve_project_path(scene, gp.icon) if gp.icon else None

    prev_dir = _preview_cache_dir(scene)
    prev_df = prev_dir / f"preview_{gender}_df.png"

    df_p: Path | None = None
    if prev_df.is_file():
        if raw_df is None or not raw_df.is_file() or raw_df.suffix.lower() == ".dds":
            df_p = prev_df
        elif prev_df.stat().st_mtime >= raw_df.stat().st_mtime:
            df_p = prev_df
    if df_p is None and raw_df is not None and raw_df.is_file():
        df_p = raw_df

    ddn_p = prev_dir / f"preview_{gender}_ddn.png"
    sp_p = prev_dir / f"preview_{gender}_sp.png"
    reg_p = prev_dir / f"preview_{gender}_regions.png"
    return {
        "diffuse": df_p,
        "normal": ddn_p if ddn_p.is_file() else None,
        "specular": sp_p if sp_p.is_file() else None,
        "regions": reg_p if reg_p.is_file() else None,
        "icon": icon_p if (icon_p and icon_p.is_file()) else None,
    }


def draw_busy_banner(layout: bpy.types.UILayout, p) -> bool:
    """Draw a prominent live progress banner if any background task is running. Returns True if busy."""
    if not (p.busy_active or p.build_in_progress):
        return False
    box = layout.box()
    box.alert = False
    row = box.row(align=True)
    msg = p.busy_label if p.busy_active else (p.build_progress_msg or "Working...")
    row.label(text=msg, icon="TIME")
    if hasattr(box, "progress") and p.busy_active:
        try:
            box.progress(
                factor=max(0.05, min(1.0, float(p.busy_progress))),
                type="BAR",
                text=f"{int(p.busy_progress * 100)}%",
            )
        except Exception:
            pass
    return True


def _redraw_view3d() -> None:
    common.redraw_viewports()


def sync_heel_plane(scene) -> None:
    """Move AACM_HeelFloorPlane (if present) to match the active variant's heel_offset_height."""
    plane = bpy.data.objects.get("AACM_HeelFloorPlane")
    if plane is None or not hasattr(scene, "aacm"):
        return
    p = scene.aacm
    row = next((r for r in p.variants if r.prefix == p.active_variant), None)
    if row is None and 0 <= p.active_variant_index < len(p.variants):
        row = p.variants[p.active_variant_index]
    if row is not None:
        plane.location.z = -float(row.heel_offset_height)


def sync_uv_editor_image(scene) -> None:
    """Update any open UV / Image Editor to show the active gender's diffuse texture (converting .dds if needed)."""
    if getattr(bpy.app, "background", False) or not hasattr(scene, "aacm"):
        return
    wm = getattr(bpy.context, "window_manager", None)
    if not wm:
        return
    uv_areas = [
        area
        for win in wm.windows
        for area in win.screen.areas
        if area.type == "IMAGE_EDITOR"
    ]
    if not uv_areas:
        return
    p = scene.aacm
    gender = p.active_gender or "f"
    gp = p.gender_f if gender == "f" else p.gender_m
    if not gp.diffuse:
        return
    dp = common.resolve_project_path(scene, gp.diffuse)
    if not dp or not dp.is_file():
        return
    img_path = common.decode_dds_cached(dp, max_size=None)
    if img_path is None or not img_path.is_file():
        return
    try:
        img = bpy.data.images.load(str(img_path), check_existing=True)
        img.reload()
    except Exception:
        return
    for area in uv_areas:
        for sp in area.spaces:
            if sp.type == "IMAGE_EDITOR":
                sp.image = img
        area.tag_redraw()


def apply_cached_or_direct_preview(scene) -> bool:
    """Immediately apply preview shader using cached `.preview` maps or direct diffuse so the viewport updates at once."""
    if not hasattr(scene, "aacm"):
        return False
    mesh_obj = scene_ops.find_scene_costume_mesh()
    if mesh_obj is None:
        return False
    p = scene.aacm
    gender = p.active_gender or "f"
    gp = p.gender_f if gender == "f" else p.gender_m
    maps = get_preview_map_paths(scene, gender)
    if maps["diffuse"] is None and not gp.diffuse:
        return False
    try:
        preview_shader.apply_preview_shader_to_mesh(
            mesh_obj,
            gp,
            diffuse_path=maps["diffuse"],
            normal_path=maps["normal"],
            specular_path=maps["specular"],
            regions_path=maps["regions"],
        )
        return True
    except Exception:
        return False


def _apply_preview_result(scene, gender: str, data: dict) -> None:
    """Apply generated preview-maps JSON output onto the active mesh and update metadata/UV editor."""
    p = scene.aacm
    if p.active_gender and p.active_gender != gender:
        # User switched gender while maps were generating; skip stale preview
        return
    mesh_obj = scene_ops.find_scene_costume_mesh()
    if mesh_obj is None:
        return
    gp = p.gender_f if gender == "f" else p.gender_m
    df_p = Path(data["diffuse_png"]) if data.get("diffuse_png") else None
    ddn_p = Path(data["normal_png"]) if data.get("normal_png") else None
    sp_p = Path(data["specular_png"]) if data.get("specular_png") else None
    reg_p = Path(data["regions_png"]) if data.get("regions_png") else None
    preview_shader.apply_preview_shader_to_mesh(
        mesh_obj,
        gp,
        diffuse_path=df_p,
        normal_path=ddn_p,
        specular_path=sp_p,
        regions_path=reg_p,
    )
    gp.last_tilt_median = float(data.get("tilt_median", 0.0))
    gp.last_preview_warnings = "\n".join(data.get("warnings", []))
    sync_uv_editor_image(scene)


def _build_preview_maps_args(scene, context, gender: str, variant: str, out_dir: Path) -> tuple[list[str], str]:
    p = scene.aacm
    exe, refs_dir = common.get_cli_env(context)
    scale = 0.5 if p.preview_half_res else 1.0
    args = [
        "preview-maps",
        str(p.costume_json),
        "--gender",
        gender,
        "--out",
        str(out_dir),
        "--scale",
        str(scale),
        "--json",
    ]
    if variant and variant.endswith(f"_{gender}"):
        args.extend(["--variant", variant])
    if refs_dir.is_dir():
        args.extend(["--refs", str(refs_dir)])
    return args, exe


def _poll_bg_preview_tick() -> float | None:
    """Timer callback polling the background `aacm preview-maps` subprocess."""
    global _BG_PROC, _POLL_TIMER_RUNNING
    if getattr(bpy.app, "background", False) or _BG_PROC is None:
        _POLL_TIMER_RUNNING = False
        return None

    ctx = bpy.context
    scene = getattr(ctx, "scene", None) if ctx else None
    p = scene.aacm if (scene and hasattr(scene, "aacm")) else None

    try:
        rc = _BG_PROC.poll()
        if rc is None:
            if p is not None:
                elapsed = time.monotonic() - _BG_START_T
                p.busy_progress = min(0.9, 0.35 + elapsed * 0.15)
                _redraw_view3d()
            return 0.12

        proc = _BG_PROC
        _BG_PROC = None
        _POLL_TIMER_RUNNING = False
        out, err = proc.communicate()

        if p is not None:
            p.busy_active = False
            p.busy_progress = 1.0

        if rc == 0 and out.strip() and scene is not None and p is not None:
            try:
                data = json.loads(out)
                if data.get("ok"):
                    _apply_preview_result(scene, _BG_GENDER, data)
                    size = data.get("size", [0, 0])
                    p.last_status = f"Live preview updated ({size[0]}x{size[1]})"
                else:
                    p.last_status = diagnostics.humanize_cli_error(data.get("error") or err or out)
            except Exception as exc:
                p.last_status = f"Preview error: {exc}"
        elif p is not None:
            p.last_status = diagnostics.humanize_cli_error(err or out)

        _redraw_view3d()
        if _BG_PENDING and scene is not None:
            schedule_live_preview(scene, delay=0.1)
    except Exception as exc:
        _BG_PROC = None
        _POLL_TIMER_RUNNING = False
        if p is not None:
            p.busy_active = False
            p.last_status = f"Preview error: {exc}"
            _redraw_view3d()
    return None


def _debounced_preview_tick() -> float | None:
    """Timer callback that launches background `preview-maps` once debounce settles and Blender is idle."""
    global _DEBOUNCE_TIMER_RUNNING, _BUILD_WAIT_START_T, _BG_PROC, _BG_GENDER, _BG_VARIANT, _BG_PENDING, _BG_START_T, _POLL_TIMER_RUNNING
    if getattr(bpy.app, "background", False):
        _DEBOUNCE_TIMER_RUNNING = False
        _BUILD_WAIT_START_T = 0.0
        _BG_PENDING = False
        return None
    now = time.monotonic()
    if now < _DEBOUNCE_DUE:
        return max(0.05, min(0.15, _DEBOUNCE_DUE - now))

    ctx = bpy.context
    if not ctx or not getattr(ctx, "scene", None) or not hasattr(ctx.scene, "aacm"):
        _DEBOUNCE_TIMER_RUNNING = False
        _BUILD_WAIT_START_T = 0.0
        _BG_PENDING = False
        return None

    scene = ctx.scene
    p = scene.aacm
    if p.build_in_progress:
        if _BUILD_WAIT_START_T <= 0.0:
            _BUILD_WAIT_START_T = now
        elif (now - _BUILD_WAIT_START_T) > 30.0:
            _BUILD_WAIT_START_T = 0.0
            _DEBOUNCE_TIMER_RUNNING = False
            _BG_PENDING = False
            return None
        return 0.2
    _BUILD_WAIT_START_T = 0.0
    if p.busy_active or _BG_PROC is not None:
        return 0.2

    _DEBOUNCE_TIMER_RUNNING = False
    if not p.costume_json or scene_ops.find_scene_costume_mesh() is None:
        _BG_PENDING = False
        return None

    gender = p.active_gender or "f"
    variant = p.active_variant or ""
    try:
        material_ops.ensure_project_template_mtl(scene, gender)
        sync.save_to_json(scene)

        out_dir = _preview_cache_dir(scene)
        out_dir.mkdir(parents=True, exist_ok=True)
        args, exe = _build_preview_maps_args(scene, ctx, gender, variant, out_dir)

        _BG_GENDER = gender
        _BG_VARIANT = variant
        _BG_PENDING = False
        _BG_START_T = time.monotonic()
        _BG_PROC = cli_bridge.spawn_aacm(args, executable=exe)

        p.busy_active = True
        p.busy_label = "Updating live 3D preview..."
        p.busy_progress = 0.35
        _redraw_view3d()

        if not bpy.app.timers.is_registered(_poll_bg_preview_tick):
            bpy.app.timers.register(_poll_bg_preview_tick, first_interval=0.12)
        _POLL_TIMER_RUNNING = True
    except Exception as exc:
        _BG_PROC = None
        _BG_PENDING = False
        p.busy_active = False
        p.last_status = f"Preview error: {exc}"
        _redraw_view3d()
    return None


def schedule_live_preview(scene, delay: float = 0.25, *, force: bool = False) -> None:
    """Schedule a debounced non-blocking viewport preview refresh (no-op in headless mode)."""
    global _DEBOUNCE_DUE, _DEBOUNCE_TIMER_RUNNING, _BG_PENDING, _BUILD_WAIT_START_T
    if getattr(bpy.app, "background", False) or sync.is_syncing():
        return
    p = getattr(scene, "aacm", None)
    if p is None or not p.costume_json:
        return
    if not force and not p.auto_preview_on_change:
        return
    _BUILD_WAIT_START_T = 0.0
    _DEBOUNCE_DUE = time.monotonic() + delay
    _BG_PENDING = True
    if not bpy.app.timers.is_registered(_debounced_preview_tick):
        _DEBOUNCE_TIMER_RUNNING = True
        bpy.app.timers.register(_debounced_preview_tick, first_interval=delay)
    else:
        _DEBOUNCE_TIMER_RUNNING = True


class AACM_OT_live_preview_modal(bpy.types.Operator):
    bl_idname = "aacm.live_preview_modal"
    bl_label = "Update Live Preview"
    bl_description = "Generate fast preview maps non-blockingly and update the 3D ArcheAge viewport shader"

    def execute(self, context):
        # Synchronous path for headless tests
        return bpy.ops.aacm.apply_preview_shader(generate_maps=True)

    def invoke(self, context, event):
        if getattr(bpy.app, "background", False):
            return self.execute(context)
        schedule_live_preview(context.scene, delay=0.0, force=True)
        return {"FINISHED"}


CLASSES = (
    AACM_OT_live_preview_modal,
)
