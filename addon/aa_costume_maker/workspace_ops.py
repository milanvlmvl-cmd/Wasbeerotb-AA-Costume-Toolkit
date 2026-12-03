"""Phase U1 (Simplified): Dedicated full-screen AA Costume Studio workspace — strips Timeline, Outliner,
Properties, 3D Viewport header/toolbars/overlays, and default startup Cube/Camera/Light for a clean workflow UI.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import bpy
from bpy.app.handlers import persistent
from bpy.props import EnumProperty, StringProperty

from . import cli_bridge, common, scene_ops, sync

get_prefs = common.get_prefs


def detect_setup_status(context=None) -> dict:
    """Auto-detect whether `aacm` CLI, extracted refs, 1.2 DB, and `paktool` exist."""
    prefs = get_prefs(context)
    exe_cfg = prefs.aacm_executable if prefs else ""
    refs_cfg = prefs.refs_dir if prefs else ""

    exe = cli_bridge.find_aacm_executable(exe_cfg)
    refs = cli_bridge.find_refs_dir(refs_cfg)
    has_12 = (refs / "1.2" / "manifest.json").is_file()
    has_aac = (refs / "aac35" / "manifest.json").is_file()

    cli_ok = Path(exe).is_file()
    if not cli_ok:
        ver = cli_bridge.get_version(exe_cfg)
        cli_ok = not ver.startswith("error:")

    has_12_db = False
    has_paktool = False
    try:
        cli_bridge.ensure_aacm_importable()
        from aacm import config, pak

        has_12_db = any(p.is_file() for p in config.db_paths())
        has_paktool = pak.paktool_path().is_file()
    except Exception:
        pass

    missing_items: list[str] = []
    if not cli_ok:
        missing_items.append("aacm CLI")
    if not has_12:
        missing_items.append("1.2 refs (refs/1.2/manifest.json)")
    if not has_aac:
        missing_items.append("AAClassic 3.5 refs (refs/aac35/manifest.json)")
    if not has_12_db:
        missing_items.append("1.2 client DB (compact.sqlite3)")
    if not has_paktool:
        missing_items.append("paktool binary")

    configured = cli_ok and (has_12 or has_aac)
    return {
        "configured": configured,
        "cli_ok": cli_ok,
        "exe": exe,
        "refs_dir": str(refs),
        "has_12": has_12,
        "has_aac": has_aac,
        "has_12_db": has_12_db,
        "has_paktool": has_paktool,
        "missing_items": missing_items,
    }


def _clean_default_startup_objects(scene) -> None:
    """Remove Blender's default startup Cube, Camera, and Light if untouched so the viewport starts clean."""
    if bpy.data.filepath:
        return  # Never touch objects in an existing saved .blend file
    names = {o.name for o in scene.objects}
    if names.issubset({"Cube", "Camera", "Light"}):
        for obj in list(scene.objects):
            bpy.data.objects.remove(obj, do_unlink=True)


def _maximize_viewport_area(win: bpy.types.Window) -> bool:
    """Safely maximize the 3D Viewport (hides Timeline, Outliner, Properties) using Blender's atomic screen_full_area."""
    screen = win.screen
    if screen is None or len(screen.areas) <= 1:
        return False
    v3d = next((a for a in screen.areas if a.type == "VIEW_3D"), None)
    if v3d is None:
        return False
    try:
        with bpy.context.temp_override(window=win, area=v3d):
            bpy.ops.screen.screen_full_area(use_hide_panels=False)
        return True
    except Exception:
        return False


def _apply_viewport_chrome_deferred() -> None:
    """Apply 3D Viewport chrome settings on a fresh main-loop tick after layout changes settle."""
    if getattr(bpy.app, "background", False):
        return None
    ctx = bpy.context
    win = getattr(ctx, "window", None) if ctx else None
    if win is None or win.screen is None:
        return None
    p = ctx.scene.aacm if getattr(ctx, "scene", None) and hasattr(ctx.scene, "aacm") else None
    mode = p.workflow_mode if p else "START"
    minimal = bool((p.simplify_blender_ui if p else True) and mode in ("START", "MODIFY"))
    for area in win.screen.areas:
        if area.type == "VIEW_3D":
            _configure_viewport_for_studio(area, minimal_mode=minimal)
            area.tag_redraw()
    return None


def activate_studio_workspace(context=None, *, simplify_layout: bool = True) -> bool:
    """Switch to the clean full-viewport AA Costume Studio layout without mutating uninitialized C regions."""
    ctx = context or bpy.context
    if not ctx or getattr(bpy.app, "background", False):
        return False
    win = getattr(ctx, "window", None)
    if win is None or win.screen is None:
        return False

    if simplify_layout:
        if getattr(ctx, "scene", None):
            _clean_default_startup_objects(ctx.scene)
        changed_screen = _maximize_viewport_area(win)
        if changed_screen:
            # Let Blender's C window manager finish initializing the maximized screen before touching space regions
            if not bpy.app.timers.is_registered(_apply_viewport_chrome_deferred):
                bpy.app.timers.register(_apply_viewport_chrome_deferred, first_interval=0.1)
            return True

    _apply_viewport_chrome_deferred()
    return True


def _configure_viewport_for_studio(
    area: bpy.types.Area,
    *,
    minimal_mode: bool = True,
) -> None:
    """Strip 3D Viewport chrome so only the costume model and the AA Costume sidebar remain."""
    if area.type != "VIEW_3D":
        return
    for space in area.spaces:
        if space.type != "VIEW_3D":
            continue
        # Always keep our AA Costume right panel open
        space.show_region_ui = True
        in_edit_or_paint = getattr(bpy.context, "mode", "OBJECT") != "OBJECT"
        space.show_region_toolbar = (not minimal_mode) or in_edit_or_paint
        if hasattr(space, "show_region_tool_header"):
            space.show_region_tool_header = (not minimal_mode) or in_edit_or_paint
        # Always keep the top header visible so the Object/Edit/Sculpt/Paint mode selector is never hidden
        if hasattr(space, "show_region_header"):
            space.show_region_header = True
        if hasattr(space, "show_region_hud"):
            space.show_region_hud = False

        # Clean Material Preview lighting
        if hasattr(space, "shading"):
            try:
                space.shading.type = "MATERIAL"
            except Exception:
                pass

        # Strip confusing gizmos (keep only the orbit navigator)
        if hasattr(space, "show_gizmo"):
            space.show_gizmo = True
            for attr, val in (
                ("show_gizmo_navigate", True),
                ("show_gizmo_tool", False),
                ("show_gizmo_context", False),
                ("show_gizmo_object_translate", False),
                ("show_gizmo_object_rotate", False),
                ("show_gizmo_object_scale", False),
            ):
                if hasattr(space, attr):
                    try:
                        setattr(space, attr, val)
                    except Exception:
                        pass

        # Strip confusing viewport overlays (3D cursor, relationship lines, bone sticks, extras)
        if hasattr(space, "overlay"):
            ov = space.overlay
            for attr, val in (
                ("show_cursor", False),
                ("show_relationship_lines", False),
                ("show_extras", not minimal_mode),
                ("show_bones", not minimal_mode),
                ("show_object_origins", False),
                ("show_text", False),
            ):
                if hasattr(ov, attr):
                    try:
                        setattr(ov, attr, val)
                    except Exception:
                        pass

        # Focus the AA Costume N-panel tab
        for reg in area.regions:
            if reg.type == "UI" and hasattr(reg, "active_panel_category"):
                try:
                    reg.active_panel_category = "AA Costume"
                except Exception:
                    pass


def _deferred_launch_setup() -> None:
    """Runs once shortly after Blender finishes loading a .blend / startup file."""
    if getattr(bpy.app, "background", False):
        return None
    ctx = bpy.context
    if not ctx or not getattr(ctx, "scene", None) or not hasattr(ctx.scene, "aacm"):
        return None

    prefs = get_prefs(ctx)
    if prefs and not getattr(prefs, "open_studio_on_launch", True):
        return None

    st = detect_setup_status(ctx)
    p = ctx.scene.aacm
    with sync.suppress_sync():
        p.is_configured = bool(st["configured"])
        if st["configured"] and not p.costume_json and p.workflow_mode not in ("MODIFY", "SCRATCH", "CLASSIC"):
            p.workflow_mode = "START"

    activate_studio_workspace(ctx, simplify_layout=bool(p.simplify_blender_ui))
    return None


@persistent
def _on_load_post(_dummy):
    from . import live_preview

    live_preview.clear_previews()
    if getattr(bpy.app, "background", False):
        return
    if not bpy.app.timers.is_registered(_deferred_launch_setup):
        bpy.app.timers.register(_deferred_launch_setup, first_interval=0.4)


class AACM_OT_set_workflow_mode(bpy.types.Operator):
    bl_idname = "aacm.set_workflow_mode"
    bl_label = "Switch Workflow Mode"
    bl_description = "Switch between Start Screen / Modify & Retexture / From Scratch / Classic UI"

    mode: EnumProperty(
        name="Mode",
        items=[
            ("START", "Start Screen", "Show the ArcheAge Costume mode picker"),
            ("MODIFY", "Modify / Retexture", "Simplified SH Studio-style UI for retexturing & removing parts"),
            ("SCRATCH", "From Scratch", "Structured 6-step artist UI for modeling new costumes"),
            ("CLASSIC", "Classic (All Panels)", "Show all original sub-panels"),
        ],
        default="MODIFY",
    )

    def execute(self, context):
        p = context.scene.aacm
        p.workflow_mode = self.mode
        if self.mode == "MODIFY":
            p.show_modeling_tools = False
            p.show_paint_bake = False
            p.show_variant_matrix = False
            if not p.costume_json:
                p.show_donor_browser = True
        elif self.mode == "SCRATCH":
            p.show_modeling_tools = True
            p.show_paint_bake = True
            p.show_variant_matrix = True
        elif self.mode == "CLASSIC":
            p.show_modeling_tools = True
            p.show_paint_bake = True
            p.show_variant_matrix = True
            p.show_advanced_ids = True
            p.show_advanced_lods = True

        activate_studio_workspace(context, simplify_layout=bool(p.simplify_blender_ui))

        # Auto-load the 212-costume Donor Browser when entering Modify mode
        if self.mode == "MODIFY" and len(p.donors) == 0 and not getattr(bpy.app, "background", False):
            try:
                bpy.ops.aacm.refresh_donors()
            except Exception:
                pass
        return {"FINISHED"}


class AACM_OT_enter_studio_workspace(bpy.types.Operator):
    bl_idname = "aacm.enter_studio_workspace"
    bl_label = "Apply Clean Studio View"
    bl_description = "Close Timeline/Outliner/Properties, hide 3D Viewport clutter, and focus AA Costume Studio"

    def execute(self, context):
        p = context.scene.aacm
        p.simplify_blender_ui = True
        activate_studio_workspace(context, simplify_layout=True)
        self.report({"INFO"}, "AA Costume Studio clean layout active")
        return {"FINISHED"}


class AACM_OT_restore_blender_ui(bpy.types.Operator):
    bl_idname = "aacm.restore_blender_ui"
    bl_label = "Switch to Full Blender UI"
    bl_description = "Return to Blender's standard Layout workspace with all toolbars and panels restored"

    def execute(self, context):
        p = context.scene.aacm
        p.simplify_blender_ui = False
        win = getattr(context, "window", None)
        if win and win.screen:
            # Un-maximize if currently in screen_full_area
            if len(win.screen.areas) == 1 and getattr(win.screen, "show_fullscreen", False):
                v3d = win.screen.areas[0]
                try:
                    with context.temp_override(window=win, area=v3d):
                        bpy.ops.screen.screen_full_area(use_hide_panels=False)
                except Exception:
                    pass
            # Restore standard 3D Viewport chrome on next tick
            def _restore_chrome():
                w = getattr(bpy.context, "window", None)
                if w and w.screen:
                    for area in w.screen.areas:
                        if area.type == "VIEW_3D":
                            for space in area.spaces:
                                if space.type == "VIEW_3D":
                                    space.show_region_toolbar = True
                                    if hasattr(space, "show_region_header"):
                                        space.show_region_header = True
                                    if hasattr(space, "overlay"):
                                        space.overlay.show_cursor = True
                                        space.overlay.show_extras = True
                                        space.overlay.show_bones = True
                            area.tag_redraw()
                return None

            if not getattr(bpy.app, "background", False):
                bpy.app.timers.register(_restore_chrome, first_interval=0.1)
        self.report({"INFO"}, "Restored full Blender UI")
        return {"FINISHED"}


class AACM_OT_toggle_uv_view(bpy.types.Operator):
    bl_idname = "aacm.toggle_uv_view"
    bl_label = "Toggle UV Map View"
    bl_description = "Show or hide a side-by-side UV Map viewer with the active diffuse texture"

    def execute(self, context):
        win = getattr(context, "window", None)
        if not win or not win.screen:
            self.report({"WARNING"}, "No interactive window available")
            return {"CANCELLED"}

        screen = win.screen
        uv_areas = [a for a in screen.areas if a.type == "IMAGE_EDITOR"]
        if uv_areas:
            try:
                with context.temp_override(window=win, area=uv_areas[0]):
                    bpy.ops.screen.area_close()
                context.scene.aacm.uv_view_open = False
                return {"FINISHED"}
            except Exception:
                pass

        v3d = next((a for a in screen.areas if a.type == "VIEW_3D"), None)
        if v3d is None:
            return {"CANCELLED"}

        before = set(screen.areas)
        try:
            with context.temp_override(window=win, area=v3d):
                bpy.ops.screen.area_split(direction="VERTICAL", factor=0.38)
        except Exception as exc:
            self.report({"WARNING"}, f"Could not split UV pane: {exc}")
            return {"CANCELLED"}

        new_areas = [a for a in screen.areas if a not in before]
        if new_areas:
            uv_area = new_areas[0]
            uv_area.type = "IMAGE_EDITOR"
            uv_area.ui_type = "UV"
            from . import live_preview
            live_preview.sync_uv_editor_image(context.scene)
            context.scene.aacm.uv_view_open = True
        return {"FINISHED"}


class AACM_OT_toggle_face_orientation(bpy.types.Operator):
    bl_idname = "aacm.toggle_face_orientation"
    bl_label = "Check Face Normals"
    bl_description = "Toggle blue/red Face Orientation overlay to spot inside-out polygons"

    def execute(self, context):
        win = getattr(context, "window", None)
        if not win or not win.screen:
            return {"CANCELLED"}
        toggled = False
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                for sp in area.spaces:
                    if sp.type == "VIEW_3D" and hasattr(sp, "overlay"):
                        sp.overlay.show_face_orientation = not sp.overlay.show_face_orientation
                        toggled = sp.overlay.show_face_orientation
                area.tag_redraw()
        self.report({"INFO"}, f"Face Orientation overlay {'ON (blue=out, red=flipped)' if toggled else 'OFF'}")
        return {"FINISHED"}


class AACM_OT_auto_transfer_nude_weights(bpy.types.Operator):
    bl_idname = "aacm.auto_transfer_nude_weights"
    bl_label = "Auto-Copy Body Weights from Nude"
    bl_description = "Copy starting bone weights from the locked nude reference onto your costume mesh in one click"

    def execute(self, context):
        scene = context.scene
        costume = scene_ops.find_scene_costume_mesh()
        if costume is None:
            self.report({"ERROR"}, "No costume mesh found in the AA Costume collection")
            return {"CANCELLED"}

        ref_col = bpy.data.collections.get("AA Reference")
        nude = next((o for o in (ref_col.objects if ref_col else []) if o.type == "MESH" and o.get("aacm_nude_ref")), None)
        arm = scene_ops.find_scene_armature()
        if nude is None:
            self.report({"ERROR"}, "Load Nude + Rig first so there is a reference body to copy weights from")
            return {"CANCELLED"}

        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")

        for vg in nude.vertex_groups:
            if vg.name != scene_ops.ROOT_BONE_DEFAULT and vg.name not in costume.vertex_groups:
                costume.vertex_groups.new(name=vg.name)

        mod = costume.modifiers.new(name="AACM_WeightTransfer", type="DATA_TRANSFER")
        mod.object = nude
        mod.use_vert_data = True
        mod.data_types_verts = {"VGROUP_WEIGHTS"}
        mod.vert_mapping = "POLYINTERP_NEAREST"

        context.view_layer.objects.active = costume
        try:
            bpy.ops.object.modifier_apply(modifier=mod.name)
        except Exception as exc:
            costume.modifiers.remove(mod)
            self.report({"ERROR"}, f"Weight transfer failed: {exc}")
            return {"CANCELLED"}

        scene_ops.strip_root_weights(costume)
        if arm is not None:
            costume.parent = arm
            if not any(m.type == "ARMATURE" for m in costume.modifiers):
                amod = costume.modifiers.new("Armature", "ARMATURE")
                amod.object = arm

        scene.aacm.last_status = f"Copied body weights from {nude.name} -> {costume.name}"
        common.redraw_viewports(context)
        self.report({"INFO"}, scene.aacm.last_status)
        return {"FINISHED"}


class AACM_OT_quick_setup(bpy.types.Operator):
    bl_idname = "aacm.quick_setup"
    bl_label = "Auto-Configure & Build Reference Library"
    bl_description = "Save game_pak path(s) to aacm.local.json and extract the reference library with live progress"

    pak_12: StringProperty(name="1.2 game_pak (optional)", subtype="FILE_PATH", default="")
    pak_aac35: StringProperty(name="AAClassic 3.5 game_pak copy (optional)", subtype="FILE_PATH", default="")

    _timer = None
    _proc = None
    _targets: list[str] = []
    _current_target: str = ""
    _start_t: float = 0.0

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=480)

    def _save_local_config(self, context=None) -> list[str]:
        prefs = common.get_prefs(context)
        exe = prefs.aacm_executable if prefs else ""
        refs_cfg = prefs.refs_dir if prefs else ""
        cfg_path = cli_bridge.find_local_config_path(exe, refs_cfg)
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        data = {}
        if cfg_path.is_file():
            try:
                data = json.loads(cfg_path.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        paks = data.setdefault("paks", {})
        targets: list[str] = []
        if self.pak_12.strip():
            paks["1.2"] = str(Path(self.pak_12.strip()).expanduser())
            targets.append("1.2")
        if self.pak_aac35.strip():
            paks["aac35"] = str(Path(self.pak_aac35.strip()).expanduser())
            targets.append("aac35")
        cfg_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return targets

    def _start_next(self, context) -> bool:
        p = context.scene.aacm
        if not self._targets:
            return False
        self._current_target = self._targets.pop(0)
        prefs = common.get_prefs(context)
        exe = prefs.aacm_executable if prefs else ""
        p.busy_active = True
        p.busy_label = f"Extracting {self._current_target} reference library from game_pak..."
        p.busy_progress = 0.25
        self._proc = cli_bridge.spawn_aacm(["refs", "build", "--target", self._current_target], executable=exe)
        return True

    def execute(self, context):
        targets = self._save_local_config(context)
        if not targets:
            self.report({"ERROR"}, "Select at least one game_pak file (1.2 or read-only AAClassic 3.5 copy)")
            return {"CANCELLED"}

        if getattr(bpy.app, "background", False):
            prefs = common.get_prefs(context)
            exe = prefs.aacm_executable if prefs else ""
            for t in targets:
                res = cli_bridge.run_aacm(["refs", "build", "--target", t], executable=exe, timeout=300)
                if not res.ok:
                    self.report({"ERROR"}, f"refs build ({t}) failed: {res.stderr or res.stdout}")
                    return {"CANCELLED"}
            context.scene.aacm.is_configured = True
            context.scene.aacm.workflow_mode = "START"
            return {"FINISHED"}

        self._targets = list(targets)
        self._start_t = time.monotonic()
        self._start_next(context)
        wm = context.window_manager
        wm.progress_begin(0, 100)
        self._timer = wm.event_timer_add(0.2, window=context.window)
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type != "TIMER":
            return {"PASS_THROUGH"}
        p = context.scene.aacm
        wm = context.window_manager
        if self._proc is None:
            if self._timer is not None:
                wm.event_timer_remove(self._timer)
                self._timer = None
            wm.progress_end()
            p.busy_active = False
            return {"CANCELLED"}
        rc = self._proc.poll()
        if rc is None:
            elapsed = int(time.monotonic() - self._start_t)
            p.busy_label = f"Extracting {self._current_target} refs... ({elapsed}s)"
            p.busy_progress = min(0.9, 0.2 + (elapsed % 30) * 0.02)
            wm.progress_update(int(p.busy_progress * 100))
            return {"PASS_THROUGH"}

        out, err = self._proc.communicate()
        if rc != 0:
            wm.event_timer_remove(self._timer)
            wm.progress_end()
            p.busy_active = False
            p.busy_label = f"Setup failed: {(err or out).strip()[:120]}"
            self.report({"ERROR"}, p.busy_label)
            return {"CANCELLED"}

        if self._start_next(context):
            return {"PASS_THROUGH"}

        wm.event_timer_remove(self._timer)
        wm.progress_end()
        p.busy_active = False
        p.busy_progress = 1.0
        p.is_configured = True
        p.workflow_mode = "START"
        p.last_status = "Reference library ready!"
        self.report({"INFO"}, "AA Costume Maker is configured and ready!")
        return {"FINISHED"}


def register_handlers():
    if _on_load_post not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_load_post)
    if not getattr(bpy.app, "background", False) and not bpy.app.timers.is_registered(_deferred_launch_setup):
        bpy.app.timers.register(_deferred_launch_setup, first_interval=0.5)


def unregister_handlers():
    if _on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load_post)
    if bpy.app.timers.is_registered(_deferred_launch_setup):
        bpy.app.timers.unregister(_deferred_launch_setup)


CLASSES = (
    AACM_OT_set_workflow_mode,
    AACM_OT_enter_studio_workspace,
    AACM_OT_restore_blender_ui,
    AACM_OT_toggle_uv_view,
    AACM_OT_toggle_face_orientation,
    AACM_OT_auto_transfer_nude_weights,
    AACM_OT_quick_setup,
)
