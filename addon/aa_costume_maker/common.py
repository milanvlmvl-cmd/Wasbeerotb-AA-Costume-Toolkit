"""Shared zero-circular-dependency helpers for the AA Costume Maker Blender add-on."""

from __future__ import annotations

import tempfile
from pathlib import Path

import bpy
import numpy as np

from . import cli_bridge, sync

_DDS_CACHE_DIR = Path(tempfile.gettempdir()) / "aacm_ui_thumbs"


def get_prefs(context=None):
    """Return the add-on's preferences object or None if unavailable."""
    ctx = context or bpy.context
    if not ctx or not getattr(ctx, "preferences", None):
        return None
    addon = ctx.preferences.addons.get(__package__)
    return addon.preferences if addon else None


def get_cli_env(context=None) -> tuple[str, Path]:
    """Return `(aacm_executable, resolved_refs_dir)` using add-on preferences."""
    prefs = get_prefs(context)
    exe = prefs.aacm_executable if prefs else ""
    refs_cfg = prefs.refs_dir if prefs else ""
    return exe, cli_bridge.find_refs_dir(refs_cfg, exe)


def resolve_project_path(scene, rel_or_abs: str) -> Path | None:
    """Resolve a path relative to `scene.aacm.costume_json`'s directory (or absolute)."""
    if not rel_or_abs:
        return None
    p = Path(rel_or_abs)
    if p.is_absolute():
        return p
    cj = scene.aacm.costume_json
    if cj:
        return (Path(cj).resolve().parent / p).resolve()
    return p.resolve()


def make_relative_to_project(scene, path: Path) -> str:
    """Return a path string relative to the project folder if inside it, else absolute."""
    cj = scene.aacm.costume_json
    if cj:
        base = Path(cj).resolve().parent
        try:
            return str(path.resolve().relative_to(base))
        except ValueError:
            pass
    return str(path.resolve())


def active_gender(scene) -> str:
    """Return the active gender code ('f' or 'm')."""
    g = scene.aacm.active_gender
    return g if g in ("f", "m") else "f"


def active_gender_props(scene):
    """Return the active gender PropertyGroup (`gender_f` or `gender_m`)."""
    return scene.aacm.gender_f if active_gender(scene) == "f" else scene.aacm.gender_m


def active_variant_row(scene):
    """Return the AACMVariantItem matching `active_variant`, syncing `active_variant_index` if needed."""
    p = scene.aacm
    if not p.variants:
        return None
    target = p.active_variant
    if target:
        for idx, row in enumerate(p.variants):
            if row.prefix == target:
                if p.active_variant_index != idx and not sync.is_syncing():
                    with sync.suppress_sync():
                        p.active_variant_index = idx
                return row
    if 0 <= p.active_variant_index < len(p.variants):
        return p.variants[p.active_variant_index]
    return p.variants[0]


def is_cut_slot(mat: bpy.types.Material | None = None, slot=None) -> bool:
    """Return True if a Blender material or slot item represents a CryEngine `Shader='Cut'` volume."""
    if slot is not None and (slot.shader == "Cut" or slot.is_cut):
        return True
    if mat is not None:
        if mat.get("aacm_cut_volume"):
            return True
        if str(mat.get("aacm_shader", "")).lower() == "cut":
            return True
        low = mat.name.lower()
        if low == "cut" or low.startswith("cut"):
            return True
    return False


def is_skin_slot(mat: bpy.types.Material | None = None, slot=None) -> bool:
    """Return True if a Blender material or slot item represents a locked `Humanskin` slot."""
    if is_cut_slot(mat, slot):
        return False
    if slot is not None and (slot.is_skin or slot.shader == "Humanskin"):
        return True
    if mat is not None:
        if mat.get("aacm_locked_skin"):
            return True
        if str(mat.get("aacm_shader", "")).lower() == "humanskin":
            return True
        if mat.name.lower().startswith("skin"):
            return True
    return False


def redraw_viewports(context=None) -> None:
    """Tag all 3D Viewport and UV/Image Editor areas for redraw."""
    ctx = context or bpy.context
    wm = getattr(ctx, "window_manager", None) if ctx else None
    if not wm:
        return
    for win in wm.windows:
        if win.screen is None:
            continue
        for area in win.screen.areas:
            if area.type in ("VIEW_3D", "IMAGE_EDITOR"):
                area.tag_redraw()


def decode_dds_cached(path: Path | None, *, max_size: int | None = None) -> Path | None:
    """Decode `.dds` (or large raster images when `max_size` is set) into a cached RGBA PNG.

    Use `max_size=None` for full-resolution shader textures and UV Editor images, and
    `max_size=256` for lightweight UI preview thumbnails.
    """
    if path is None or not path.is_file():
        return None
    suffix = path.suffix.lower()
    if suffix != ".dds":
        if max_size is None:
            return path
        try:
            from PIL import Image

            with Image.open(path) as im:
                if max(im.size) <= max_size:
                    return path
                _DDS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
                stat = path.stat()
                cached = _DDS_CACHE_DIR / f"{path.stem}_{stat.st_mtime_ns}_{stat.st_size}_thumb{max_size}.png"
                if cached.is_file():
                    return cached
                copy = im.convert("RGBA")
                copy.thumbnail((max_size, max_size))
                copy.save(cached)
                return cached
        except Exception:
            return path

    try:
        _DDS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        stat = path.stat()
        tag = f"thumb{max_size}" if max_size is not None else "full"
        cached = _DDS_CACHE_DIR / f"{path.stem}_{stat.st_mtime_ns}_{stat.st_size}_{tag}.png"
        if cached.is_file():
            return cached

        prefs = get_prefs()
        cli_bridge.ensure_aacm_importable(prefs.aacm_executable if prefs else "")
        from PIL import Image
        from aacm import dds

        rgba = dds.read_level0(path.read_bytes())
        im = Image.fromarray(rgba, "RGBA")
        if max_size is not None:
            im.thumbnail((max_size, max_size))
        im.save(cached)
        return cached
    except Exception:
        return None


def detect_alpha_cutout(path_str: str, scene) -> bool | None:
    """Return True if PNG/DDS diffuse has transparent pixels (alpha < 250), False if opaque, None if unreadable."""
    p = resolve_project_path(scene, path_str) if scene else Path(path_str)
    if not p or not p.is_file():
        return None
    try:
        if p.suffix.lower() == ".dds":
            prefs = get_prefs()
            cli_bridge.ensure_aacm_importable(prefs.aacm_executable if prefs else "")
            from aacm import dds

            px = dds.read_level0(p.read_bytes())
            return bool((px[..., 3] < 250).any())
        img = bpy.data.images.load(str(p), check_existing=True)
        if img.channels < 4:
            return False
        arr = np.empty(len(img.pixels), dtype=np.float32)
        img.pixels.foreach_get(arr)
        alpha = arr[3::4]
        return bool((alpha < 0.98).any())
    except Exception:
        return None


def sync_alpha_cutout(scene, gp) -> bool:
    """Detect alpha cutout on `gp.diffuse` and update `alpha_test` on non-skin/non-cut slots.

    Returns True if any slot's `alpha_test` changed.
    """
    if not gp.diffuse:
        return False
    has_cutout = detect_alpha_cutout(gp.diffuse, scene)
    if has_cutout is None or len(gp.slots) == 0:
        return False
    changed = False
    with sync.suppress_sync():
        for slot in gp.slots:
            if not is_skin_slot(slot=slot) and not is_cut_slot(slot=slot):
                new_val = 0.5 if has_cutout else 0.0
                if abs(slot.alpha_test - new_val) > 1e-4:
                    slot.alpha_test = new_val
                    changed = True
    if changed:
        gp.mtl_dirty = True
    return changed
