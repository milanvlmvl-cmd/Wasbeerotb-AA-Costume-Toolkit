"""P5.7 + P5.8 Test on 1.2, Export Release, Restore 1.2, Pak Status, and Copy Spawn Command.

In interactive Blender sessions, Test on 1.2 and Export Release run non-blockingly via `subprocess.Popen`
and a window-manager timer so the UI stays responsive and shows live step progress. In headless mode
(`bpy.app.background`), they execute synchronously so automated tests and scripts get deterministic results.
"""

from __future__ import annotations

import json
from pathlib import Path

import bpy
from bpy.props import BoolProperty, StringProperty

from . import cli_bridge, scene_ops, sync


def _prepare_before_build(context, *, render_missing_icon: bool = False) -> None:
    """Auto-save active viewport costume mesh (if enabled) and auto-render missing 40x40 icon."""
    p = context.scene.aacm
    if p.auto_save_mesh_on_build and p.active_variant:
        mesh_obj = scene_ops.find_scene_costume_mesh(p.active_variant)
        if mesh_obj is not None and scene_ops.find_scene_armature() is not None:
            try:
                bpy.ops.aacm.export_active_variant(variant=p.active_variant)
            except Exception:
                pass
    if render_missing_icon and p.auto_render_missing_icon:
        gp = p.gender_f if p.active_gender == "f" else p.gender_m
        if not gp.icon and scene_ops.find_scene_costume_mesh() is not None:
            try:
                bpy.ops.aacm.render_icon()
            except Exception:
                pass


def _resolve_out_dir(scene, override: str = "") -> Path:
    p = scene.aacm
    if override:
        return Path(override).expanduser().resolve()
    if p.release_out_dir:
        return Path(p.release_out_dir).expanduser().resolve()
    if p.costume_json:
        return Path(p.costume_json).resolve().parent / "release"
    return Path.cwd() / "release"


def _redraw_ui(context) -> None:
    wm = getattr(context, "window_manager", None)
    if not wm:
        return
    for win in wm.windows:
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def _refresh_pak_badge(scene, exe: str = "", pak_path: str = "") -> None:
    p = scene.aacm
    res = cli_bridge.pak_status(pak_path=pak_path, executable=exe)
    if res.ok and isinstance(res.data, dict):
        p.pak_is_patched = bool(res.data.get("patched", False))
        p.pak_status_text = "Patched (journal active)" if p.pak_is_patched else "Stock (clean)"
    else:
        p.pak_is_patched = False
        p.pak_status_text = "Unknown"


class _ModalCliQueueMixin:
    """Runs a sequence of `(label, args)` `aacm` subprocesses non-blockingly in GUI mode."""

    _timer = None
    _proc = None
    _queue: list[tuple[str, list[str]]] = []
    _results: list[tuple[str, int, str, str, object]] = []
    _exe: str = ""

    def _start_next(self, context) -> bool:
        p = context.scene.aacm
        if not self._queue:
            return False
        label, args = self._queue.pop(0)
        p.build_in_progress = True
        p.build_progress_msg = label
        self._current_label = label
        self._proc = cli_bridge.spawn_aacm(args, executable=self._exe)
        _redraw_ui(context)
        return True

    def _finish_modal(self, context, ok: bool, summary: str):
        p = context.scene.aacm
        wm = context.window_manager
        if self._timer is not None:
            wm.event_timer_remove(self._timer)
            self._timer = None
        self._proc = None
        p.build_in_progress = False
        p.build_progress_msg = summary
        p.last_status = summary
        _redraw_ui(context)
        self.report({"INFO"} if ok else {"ERROR"}, summary)
        return {"FINISHED"} if ok else {"CANCELLED"}

    def modal(self, context, event):
        if event.type != "TIMER":
            return {"PASS_THROUGH"}
        if self._proc is None:
            return self._finish_modal(context, False, "Build aborted")
        rc = self._proc.poll()
        if rc is None:
            return {"PASS_THROUGH"}
        out, err = self._proc.communicate()
        data = None
        if out.strip():
            try:
                data = json.loads(out)
            except json.JSONDecodeError:
                data = None
        self._results.append((self._current_label, rc, out, err, data))
        if rc != 0 or (isinstance(data, dict) and data.get("ok") is False):
            detail = (data or {}).get("error") if isinstance(data, dict) else (err or out).strip()
            return self._finish_modal(context, False, f"{self._current_label} failed: {detail[:180]}")
        if self._start_next(context):
            return {"PASS_THROUGH"}
        return self._on_queue_complete(context)


class AACM_OT_test_on_12(_ModalCliQueueMixin, bpy.types.Operator):
    bl_idname = "aacm.test_on_12"
    bl_label = "Test on 1.2"
    bl_description = "Build 1.2 release, journal-patch game_pak, and optionally apply DB rows to 1.2 compact.sqlite3"

    out_dir: StringProperty(name="Output Dir", default="")
    patch_pak: BoolProperty(name="Patch 1.2 game_pak", default=True)
    apply_db: BoolProperty(name="Apply 1.2 DB Rows", default=True)
    pak_path: StringProperty(name="Override 1.2 Pak", default="")
    no_lods: BoolProperty(name="Skip LODs", default=False)

    def _build_steps(self, context) -> list[tuple[str, list[str]]]:
        p = context.scene.aacm
        addon = context.preferences.addons.get(__package__)
        refs_cfg = addon.preferences.refs_dir if addon else ""
        rel_dir = _resolve_out_dir(context.scene, self.out_dir) / "1.2"
        skip_lods = bool(self.no_lods or p.fast_test_skip_lods)
        do_db = bool(self.apply_db and not p.textures_meshes_only)

        rel_args = ["release", p.costume_json, "--target", "1.2", "--out", str(rel_dir), "--json"]
        if skip_lods:
            rel_args.append("--no-lods")
        if refs_cfg:
            rel_args.extend(["--refs", refs_cfg])

        steps: list[tuple[str, list[str]]] = [("Step 1/2: Building 1.2 meshes & DDS...", rel_args)]
        if self.patch_pak:
            patch_args = ["patch-12", str(rel_dir), "--json"]
            if do_db:
                patch_args.append("--apply-db")
            if self.pak_path:
                patch_args.extend(["--pak", self.pak_path])
            lbl = "Step 2/2: Patching 1.2 pak & DB..." if do_db else "Step 2/2: Patching 1.2 pak (textures/meshes only)..."
            steps.append((lbl, patch_args))
        return steps

    def _on_queue_complete(self, context):
        p = context.scene.aacm
        rel_data = self._results[0][4] if self._results else {}
        n_files = rel_data.get("pak_file_count", 0) if isinstance(rel_data, dict) else 0
        if self.patch_pak:
            _refresh_pak_badge(context.scene, self._exe, self.pak_path)
            if p.textures_meshes_only or not self.apply_db:
                msg = f"1.2 pak updated ({n_files} files, DB unchanged) — /item add self {p.item_id}"
            else:
                msg = f"1.2 patched ({n_files} files) — /item add self {p.item_id}"
        else:
            msg = f"1.2 built ({n_files} files, dry-run)"
        return self._finish_modal(context, True, msg)

    def execute(self, context):
        p = context.scene.aacm
        if not p.costume_json:
            self.report({"ERROR"}, "Create or open a costume.json project first")
            return {"CANCELLED"}
        if p.build_in_progress:
            self.report({"WARNING"}, "A build is already in progress")
            return {"CANCELLED"}

        _prepare_before_build(context, render_missing_icon=True)
        sync.save_to_json(context.scene)
        addon = context.preferences.addons.get(__package__)
        self._exe = addon.preferences.aacm_executable if addon else ""
        steps = self._build_steps(context)

        # Synchronous execution in headless mode (pytest / done-check scripts)
        if bpy.app.background:
            self._results = []
            for label, args in steps:
                p.build_progress_msg = label
                res = cli_bridge.run_aacm(args, executable=self._exe, parse_json=True, timeout=600)
                self._results.append((label, res.returncode, res.stdout, res.stderr, res.data))
                if not res.ok or (isinstance(res.data, dict) and res.data.get("ok") is False):
                    err = (res.data or {}).get("error") if isinstance(res.data, dict) else (res.stderr or res.stdout)
                    p.build_progress_msg = f"Failed: {err}"
                    p.last_status = "1.2 build failed"
                    self.report({"ERROR"}, f"{label} failed: {err}")
                    return {"CANCELLED"}
            return self._on_queue_complete(context)

        # Non-blocking modal execution in interactive Blender GUI
        self._queue = list(steps)
        self._results = []
        wm = context.window_manager
        self._timer = wm.event_timer_add(0.25, window=context.window)
        self._start_next(context)
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}


class AACM_OT_export_release(_ModalCliQueueMixin, bpy.types.Operator):
    bl_idname = "aacm.export_release"
    bl_label = "Export Release"
    bl_description = "Build release packages for all enabled targets (1.2 + AAClassic handoff folder)"

    out_dir: StringProperty(name="Output Dir", default="")
    no_lods: BoolProperty(name="Skip LODs", default=False)

    def _build_steps(self, context) -> list[tuple[str, list[str]]]:
        p = context.scene.aacm
        addon = context.preferences.addons.get(__package__)
        refs_cfg = addon.preferences.refs_dir if addon else ""
        base_out = _resolve_out_dir(context.scene, self.out_dir)

        targets = []
        if p.target_12:
            targets.append("1.2")
        if p.target_aac35:
            targets.append("aac35")

        steps: list[tuple[str, list[str]]] = []
        for t in targets:
            t_out = base_out / t
            args = ["release", p.costume_json, "--target", t, "--out", str(t_out), "--json"]
            if self.no_lods:
                args.append("--no-lods")
            if refs_cfg:
                args.extend(["--refs", refs_cfg])
            steps.append((f"Building {t} release...", args))
            if t == "aac35":
                steps.append((
                    "Staging AAClassic handoff...",
                    ["export-aac", str(t_out), "--dest", str(base_out / "aaclassic_handoff"), "--json"],
                ))
        return steps

    def _on_queue_complete(self, context):
        parts = []
        for _, _, _, _, data in self._results:
            if isinstance(data, dict) and "target" in data and "pak_file_count" in data:
                parts.append(f"{data['target']}:{data['pak_file_count']}")
        summary = f"Exported ({', '.join(parts)})" if parts else "Exported release"
        return self._finish_modal(context, True, summary)

    def execute(self, context):
        p = context.scene.aacm
        if not p.costume_json:
            self.report({"ERROR"}, "Create or open a costume.json project first")
            return {"CANCELLED"}
        if p.build_in_progress:
            self.report({"WARNING"}, "A build is already in progress")
            return {"CANCELLED"}
        if not (p.target_12 or p.target_aac35):
            self.report({"ERROR"}, "Enable at least one target (1.2 or AAClassic 3.5)")
            return {"CANCELLED"}

        _prepare_before_build(context, render_missing_icon=False)
        sync.save_to_json(context.scene)
        addon = context.preferences.addons.get(__package__)
        self._exe = addon.preferences.aacm_executable if addon else ""
        steps = self._build_steps(context)

        if bpy.app.background:
            self._results = []
            for label, args in steps:
                p.build_progress_msg = label
                res = cli_bridge.run_aacm(args, executable=self._exe, parse_json=True, timeout=600)
                self._results.append((label, res.returncode, res.stdout, res.stderr, res.data))
                if not res.ok or (isinstance(res.data, dict) and res.data.get("ok") is False):
                    err = (res.data or {}).get("error") if isinstance(res.data, dict) else (res.stderr or res.stdout)
                    p.build_progress_msg = f"Failed: {err}"
                    p.last_status = "Export failed"
                    self.report({"ERROR"}, f"{label} failed: {err}")
                    return {"CANCELLED"}
            return self._on_queue_complete(context)

        self._queue = list(steps)
        self._results = []
        wm = context.window_manager
        self._timer = wm.event_timer_add(0.25, window=context.window)
        self._start_next(context)
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}


class AACM_OT_restore_12(bpy.types.Operator):
    bl_idname = "aacm.restore_12"
    bl_label = "Restore 1.2 Pak & DB"
    bl_description = "Restore 1.2 game_pak from journal and restore .aacm-bak compact.sqlite3 backups"

    restore_db: BoolProperty(name="Restore DB Backups", default=True)
    pak_path: StringProperty(name="Override 1.2 Pak", default="")

    def execute(self, context):
        p = context.scene.aacm
        addon = context.preferences.addons.get(__package__)
        exe = addon.preferences.aacm_executable if addon else ""
        res = cli_bridge.restore_12(restore_db=self.restore_db, pak_path=self.pak_path, executable=exe)
        if not res.ok or not res.data or not res.data.get("ok"):
            err = (res.data or {}).get("error") if isinstance(res.data, dict) else (res.stderr or res.stdout)
            self.report({"ERROR"}, f"Restore 1.2 failed: {err}")
            return {"CANCELLED"}
        _refresh_pak_badge(context.scene, exe, self.pak_path)
        p.build_progress_msg = "1.2 pak & DB restored"
        p.last_status = "1.2 pak & DB restored"
        self.report({"INFO"}, f"Restored 1.2 pak ({res.data.get('pak_status', '')})")
        return {"FINISHED"}


class AACM_OT_refresh_pak_status(bpy.types.Operator):
    bl_idname = "aacm.refresh_pak_status"
    bl_label = "Check 1.2 Pak Status"
    bl_description = "Check whether 1.2 game_pak is stock or journal-patched"

    def execute(self, context):
        addon = context.preferences.addons.get(__package__)
        exe = addon.preferences.aacm_executable if addon else ""
        _refresh_pak_badge(context.scene, exe)
        self.report({"INFO"}, f"1.2 game_pak: {context.scene.aacm.pak_status_text}")
        return {"FINISHED"}


class AACM_OT_copy_spawn_cmd(bpy.types.Operator):
    bl_idname = "aacm.copy_spawn_cmd"
    bl_label = "Copy Spawn Command"
    bl_description = "Copy `/item add self <item_id>` to clipboard"

    def execute(self, context):
        cmd = f"/item add self {context.scene.aacm.item_id}"
        context.window_manager.clipboard = cmd
        context.scene.aacm.build_progress_msg = f"Copied: {cmd}"
        self.report({"INFO"}, f"Copied '{cmd}' to clipboard")
        return {"FINISHED"}


CLASSES = (
    AACM_OT_test_on_12,
    AACM_OT_export_release,
    AACM_OT_restore_12,
    AACM_OT_refresh_pak_status,
    AACM_OT_copy_spawn_cmd,
)
