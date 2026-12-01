"""Phase U2: Live inline preview thumbnails, non-blocking modal progress, debounced 3D preview & 1-click studio donor loader."""

from __future__ import annotations

import json
import re
import tempfile
import time
from pathlib import Path

import bpy
import bpy.utils.previews
from bpy.props import StringProperty

from . import cli_bridge, preview_shader, scene_ops, sync, variant_ops, wizard_ops, workspace_ops

_PREVIEW_COL: bpy.utils.previews.ImagePreviewCollection | None = None
_THUMB_CACHE_DIR = Path(tempfile.gettempdir()) / "aacm_ui_thumbs"
_DEBOUNCE_DUE: float = 0.0
_DEBOUNCE_TIMER_RUNNING: bool = False


def _ensure_preview_col() -> bpy.utils.previews.ImagePreviewCollection:
    global _PREVIEW_COL
    if _PREVIEW_COL is None:
        _PREVIEW_COL = bpy.utils.previews.new()
    return _PREVIEW_COL


def clear_previews() -> None:
    global _PREVIEW_COL
    if _PREVIEW_COL is not None:
        try:
            bpy.utils.previews.remove(_PREVIEW_COL)
        except Exception:
            pass
        _PREVIEW_COL = None


def _ensure_png_for_preview(src: Path) -> Path | None:
    """Convert .dds to a small cached PNG so bpy.utils.previews can always display it."""
    if not src or not src.is_file():
        return None
    if src.suffix.lower() != ".dds":
        return src
    try:
        _THUMB_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        stat = src.stat()
        key = f"{src.stem}_{stat.st_mtime_ns}_{stat.st_size}.png"
        cached = _THUMB_CACHE_DIR / key
        if cached.is_file():
            return cached
        cli_bridge.ensure_aacm_importable()
        from PIL import Image
        from aacm import dds

        rgba = dds.read_level0(src.read_bytes())
        im = Image.fromarray(rgba, "RGBA")
        im.thumbnail((256, 256))
        im.save(cached)
        return cached
    except Exception:
        return None


def get_image_icon_id(path: Path | None) -> int:
    """Return a Blender preview icon_id for an image path (or 0 if unavailable)."""
    if path is None or not path.is_file():
        return 0
    png_p = _ensure_png_for_preview(path)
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
    refs = refs_dir or cli_bridge.find_refs_dir()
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


def get_preview_map_paths(scene, gender: str) -> dict[str, Path | None]:
    """Return paths to current diffuse, generated normal, generated specular, and 40x40 icon for `gender`."""
    p = scene.aacm
    gp = p.gender_f if gender == "f" else p.gender_m
    df_p = variant_ops.resolve_project_path(scene, gp.diffuse) if gp.diffuse else None
    icon_p = variant_ops.resolve_project_path(scene, gp.icon) if gp.icon else None

    if p.costume_json:
        prev_dir = Path(p.costume_json).resolve().parent / ".aacm_preview"
    else:
        prev_dir = Path(tempfile.gettempdir()) / "aacm_preview"

    ddn_p = prev_dir / f"preview_{gender}_ddn.png"
    sp_p = prev_dir / f"preview_{gender}_sp.png"
    return {
        "diffuse": df_p if (df_p and df_p.is_file()) else None,
        "normal": ddn_p if ddn_p.is_file() else None,
        "specular": sp_p if sp_p.is_file() else None,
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
            box.progress(factor=max(0.05, min(1.0, float(p.busy_progress))), type="BAR", text=f"{int(p.busy_progress * 100)}%")
        except Exception:
            pass
    return True


def _redraw_view3d() -> None:
    wm = getattr(bpy.context, "window_manager", None)
    if not wm:
        return
    for win in wm.windows:
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def _debounced_preview_tick() -> float | None:
    global _DEBOUNCE_TIMER_RUNNING
    if getattr(bpy.app, "background", False):
        _DEBOUNCE_TIMER_RUNNING = False
        return None
    if time.monotonic() < _DEBOUNCE_DUE:
        return 0.15
    _DEBOUNCE_TIMER_RUNNING = False
    ctx = bpy.context
    if not ctx or not getattr(ctx, "scene", None) or not hasattr(ctx.scene, "aacm"):
        return None
    p = ctx.scene.aacm
    if p.busy_active or p.build_in_progress or not p.costume_json:
        return None
    if scene_ops.find_scene_costume_mesh() is None:
        return None
    try:
        bpy.ops.aacm.live_preview_modal("INVOKE_DEFAULT")
    except Exception:
        pass
    return None


def schedule_live_preview(scene, delay: float = 0.35) -> None:
    """Schedule a debounced non-blocking viewport preview refresh (no-op in headless mode)."""
    global _DEBOUNCE_DUE, _DEBOUNCE_TIMER_RUNNING
    if getattr(bpy.app, "background", False) or sync.is_syncing():
        return
    p = getattr(scene, "aacm", None)
    if p is None or not p.auto_preview_on_change or not p.costume_json:
        return
    _DEBOUNCE_DUE = time.monotonic() + delay
    if not _DEBOUNCE_TIMER_RUNNING:
        _DEBOUNCE_TIMER_RUNNING = True
        bpy.app.timers.register(_debounced_preview_tick, first_interval=delay)


class AACM_OT_live_preview_modal(bpy.types.Operator):
    bl_idname = "aacm.live_preview_modal"
    bl_label = "Update Live Preview"
    bl_description = "Generate fast preview maps non-blockingly and update the 3D ArcheAge viewport shader"

    _timer = None
    _proc = None
    _out_dir: Path | None = None
    _gender: str = "f"
    _start_t: float = 0.0

    def _apply_from_out(self, context, data: dict) -> None:
        scene = context.scene
        p = scene.aacm
        mesh_obj = scene_ops.find_scene_costume_mesh()
        if mesh_obj is None:
            return
        gp = p.gender_f if self._gender == "f" else p.gender_m
        df_p = Path(data["diffuse_png"]) if data.get("diffuse_png") else None
        ddn_p = Path(data["normal_png"]) if data.get("normal_png") else None
        sp_p = Path(data["specular_png"]) if data.get("specular_png") else None
        preview_shader.apply_preview_shader_to_mesh(
            mesh_obj, gp, diffuse_path=df_p, normal_path=ddn_p, specular_path=sp_p
        )
        workspace_ops.activate_studio_workspace(context, simplify_layout=bool(p.simplify_blender_ui))

    def execute(self, context):
        # Synchronous path for headless tests
        return bpy.ops.aacm.apply_preview_shader(generate_maps=True)

    def invoke(self, context, event):
        scene = context.scene
        p = scene.aacm
        if getattr(bpy.app, "background", False):
            return self.execute(context)
        if not p.costume_json or p.busy_active or p.build_in_progress:
            return {"CANCELLED"}
        sync.save_to_json(scene)

        self._gender = p.active_gender or "f"
        self._out_dir = Path(p.costume_json).resolve().parent / ".aacm_preview"
        self._out_dir.mkdir(parents=True, exist_ok=True)
        prefs = workspace_ops.get_prefs(context)
        exe = prefs.aacm_executable if prefs else ""
        refs = prefs.refs_dir if prefs else ""
        scale = 0.5 if p.preview_half_res else 1.0
        args = [
            "preview-maps", str(p.costume_json),
            "--gender", self._gender,
            "--out", str(self._out_dir),
            "--scale", str(scale),
            "--json",
        ]
        if p.active_variant and p.active_variant.endswith(f"_{self._gender}"):
            args.extend(["--variant", p.active_variant])
        if refs:
            args.extend(["--refs", refs])

        p.busy_active = True
        p.busy_label = "Updating live 3D preview..."
        p.busy_progress = 0.35
        self._start_t = time.monotonic()
        self._proc = cli_bridge.spawn_aacm(args, executable=exe)
        _redraw_view3d()

        wm = context.window_manager
        self._timer = wm.event_timer_add(0.15, window=context.window)
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type != "TIMER":
            return {"PASS_THROUGH"}
        p = context.scene.aacm
        wm = context.window_manager
        if self._proc is None:
            return {"CANCELLED"}
        rc = self._proc.poll()
        if rc is None:
            elapsed = time.monotonic() - self._start_t
            p.busy_progress = min(0.9, 0.35 + elapsed * 0.15)
            _redraw_view3d()
            return {"PASS_THROUGH"}

        out, err = self._proc.communicate()
        wm.event_timer_remove(self._timer)
        self._timer = None
        self._proc = None
        p.busy_active = False
        p.busy_progress = 1.0

        if rc == 0 and out.strip():
            try:
                data = json.loads(out)
                if data.get("ok"):
                    self._apply_from_out(context, data)
                    p.last_status = f"Live preview updated ({data.get('size', [0, 0])[0]}x{data.get('size', [0, 0])[1]})"
            except Exception as exc:
                p.last_status = f"Preview error: {exc}"
        else:
            p.last_status = f"Preview failed: {(err or out).strip()[:100]}"
        _redraw_view3d()
        return {"FINISHED"}


class AACM_OT_studio_load_donor(bpy.types.Operator):
    bl_idname = "aacm.studio_load_donor"
    bl_label = "Load Selected Costume"
    bl_description = (
        "Auto-create project if needed, extract donor non-blockingly with progress, "
        "load 3D model, scan Mesh Parts, and apply live ArcheAge preview"
    )

    code: StringProperty(name="Donor Code", default="")

    _timer = None
    _proc = None
    _step: int = 0
    _donor_code: str = ""
    _target_src: str = "aac35"
    _meta: dict | None = None
    _start_t: float = 0.0

    def _ensure_project_exists(self, context, code: str, display_name: str = "") -> None:
        p = context.scene.aacm
        if p.costume_json and Path(p.costume_json).is_file():
            return
        slug = re.sub(r"[^a-z0-9]+", "_", (display_name or code).lower()).strip("_") or code
        base_root = Path.home() / "AA_Costumes"
        proj_dir = base_root / f"{slug}_custom"
        idx = 1
        while (proj_dir / "costume.json").is_file():
            idx += 1
            proj_dir = base_root / f"{slug}_custom_{idx}"
        prefs = workspace_ops.get_prefs(context)
        exe = prefs.aacm_executable if prefs else ""
        custom_code = f"sk_{slug[:18]}001" if not slug.startswith("sk_") else f"{slug}_mod"
        res = cli_bridge.project_init(
            proj_dir,
            code=custom_code,
            name=f"{display_name or code} (Custom)",
            description="Modified in AA Costume Studio",
            targets=["1.2", "aac35"],
            donor=code,
            executable=exe,
        )
        if res.ok and res.data:
            sync.load_from_json(context.scene, res.data["costume_json"])
            nid = cli_bridge.next_id(executable=exe)
            if nid.ok and isinstance(nid.data, dict) and nid.data.get("ok"):
                with sync.suppress_sync():
                    p.item_id = int(nid.data["item_id"])
                    p.armor_asset_id = int(nid.data["armor_asset_id"])
                    p.icon_id_f = int(nid.data["icon_id_f"])
                    p.icon_id_m = int(nid.data["icon_id_m"])
                    p.item_asset_id_start = int(nid.data["item_asset_id_start"])
                sync.save_to_json(context.scene)

    def _finish_load(self, context) -> None:
        scene = context.scene
        p = scene.aacm
        prefs = workspace_ops.get_prefs(context)
        exe = prefs.aacm_executable if prefs else ""
        refs = cli_bridge.find_refs_dir(prefs.refs_dir if prefs else "")
        meta = self._meta or {}
        self._ensure_project_exists(context, self._donor_code, meta.get("display_name", ""))
        wizard_ops.autofill_from_donor(
            scene,
            self._donor_code,
            refs_dir=refs,
            donor_target=self._target_src,
            metadata_override=meta if meta.get("ok") else None,
            executable=exe,
            populate_meshes=True,
            overwrite_diffuse=True,
            overwrite_meshes=True,
        )
        # Pick best starting variant (nu_f if enabled, else nu_m, else first enabled)
        chosen = next((v.prefix for v in p.variants if v.prefix == "nu_f" and v.enabled), None)
        if chosen is None:
            chosen = next((v.prefix for v in p.variants if v.prefix == "nu_m" and v.enabled), None)
        if chosen is None:
            chosen = next((v.prefix for v in p.variants if v.enabled), "nu_f")
        for idx, v in enumerate(p.variants):
            if v.prefix == chosen:
                p.active_variant_index = idx
                p.active_gender = v.gender
                break
        bpy.ops.aacm.load_variant(variant=chosen)
        # Scan SH Studio Mesh Parts automatically
        try:
            bpy.ops.aacm.scan_mesh_parts()
        except Exception:
            pass
        workspace_ops.activate_studio_workspace(context, simplify_layout=bool(p.simplify_blender_ui))
        if not getattr(bpy.app, "background", False):
            schedule_live_preview(scene, delay=0.1)

    def execute(self, context):
        p = context.scene.aacm
        code = self.code.strip()
        if not code:
            if 0 <= p.active_donor_index < len(p.donors):
                code = p.donors[p.active_donor_index].code
                self._target_src = p.donors[p.active_donor_index].target_src or "aac35"
            else:
                self.report({"ERROR"}, "Select a costume from the Donor Browser first")
                return {"CANCELLED"}
        self._donor_code = code

        prefs = workspace_ops.get_prefs(context)
        exe = prefs.aacm_executable if prefs else ""
        refs = prefs.refs_dir if prefs else ""

        if getattr(bpy.app, "background", False):
            ext = cli_bridge.donors_extract(code, self._target_src, refs_dir=refs, executable=exe)
            if not ext.ok:
                self.report({"ERROR"}, ext.stderr or ext.stdout)
                return {"CANCELLED"}
            mres = cli_bridge.donors_metadata(code, self._target_src, refs_dir=refs, executable=exe)
            self._meta = mres.data if (mres.ok and isinstance(mres.data, dict)) else {}
            self._finish_load(context)
            return {"FINISHED"}

        # Interactive non-blocking modal flow
        p.busy_active = True
        p.busy_label = f"Step 1/3: Extracting {code} from game_pak..."
        p.busy_progress = 0.2
        self._step = 1
        self._start_t = time.monotonic()
        args = ["donors", "extract", code, "--target", self._target_src, "--json"]
        if refs:
            args.extend(["--refs", refs])
        self._proc = cli_bridge.spawn_aacm(args, executable=exe)
        _redraw_view3d()

        wm = context.window_manager
        wm.progress_begin(0, 100)
        self._timer = wm.event_timer_add(0.15, window=context.window)
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type != "TIMER":
            return {"PASS_THROUGH"}
        p = context.scene.aacm
        wm = context.window_manager
        if self._proc is None:
            return {"CANCELLED"}
        rc = self._proc.poll()
        if rc is None:
            elapsed = int(time.monotonic() - self._start_t)
            base_prog = 0.25 if self._step == 1 else 0.65
            p.busy_progress = min(base_prog + 0.25, base_prog + elapsed * 0.02)
            wm.progress_update(int(p.busy_progress * 100))
            _redraw_view3d()
            return {"PASS_THROUGH"}

        out, err = self._proc.communicate()
        if rc != 0:
            wm.event_timer_remove(self._timer)
            wm.progress_end()
            p.busy_active = False
            p.last_status = f"Donor load failed: {(err or out).strip()[:120]}"
            self.report({"ERROR"}, p.last_status)
            _redraw_view3d()
            return {"CANCELLED"}

        if self._step == 1:
            # Move to Step 2: metadata & material analysis
            self._step = 2
            prefs = workspace_ops.get_prefs(context)
            exe = prefs.aacm_executable if prefs else ""
            refs = prefs.refs_dir if prefs else ""
            p.busy_label = f"Step 2/3: Analyzing heels & materials for {self._donor_code}..."
            p.busy_progress = 0.6
            args = ["donors", "metadata", self._donor_code, "--target", self._target_src, "--json"]
            if refs:
                args.extend(["--refs", refs])
            self._proc = cli_bridge.spawn_aacm(args, executable=exe)
            _redraw_view3d()
            return {"PASS_THROUGH"}

        # Step 2 done -> load into Blender
        try:
            self._meta = json.loads(out) if out.strip() else {}
        except Exception:
            self._meta = {}

        p.busy_label = f"Step 3/3: Loading 3D costume & scanning parts..."
        p.busy_progress = 0.9
        _redraw_view3d()
        self._finish_load(context)

        wm.event_timer_remove(self._timer)
        wm.progress_end()
        p.busy_active = False
        p.busy_progress = 1.0
        _redraw_view3d()
        self.report({"INFO"}, f"Loaded {self._donor_code} — ready to edit!")
        return {"FINISHED"}


CLASSES = (
    AACM_OT_live_preview_modal,
    AACM_OT_studio_load_donor,
)
