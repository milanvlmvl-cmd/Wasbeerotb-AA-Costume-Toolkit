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

from . import cli_bridge, common, diagnostics, material_ops, preflight_ops, scene_ops, sync


def _find_costume_mesh_for_gender(gender: str, *, allow_untagged: bool = False) -> bpy.types.Object | None:
    col = bpy.data.collections.get("AA Costume")
    if col:
        for obj in col.objects:
            if obj.type == "MESH" and str(obj.get("aacm_variant", "")).endswith(f"_{gender}"):
                return obj
        if allow_untagged:
            for obj in col.objects:
                if obj.type == "MESH" and not obj.get("aacm_variant"):
                    return obj
    return None


def _pick_representative_variant(scene, gender: str):
    """Pick an enabled variant for `gender` (preferring `nu_<g>`) that has a saved mesh or donor."""
    p = scene.aacm
    candidates = [r for r in p.variants if r.enabled and r.gender == gender]
    candidates.sort(key=lambda r: (0 if r.prefix == f"nu_{gender}" else 1))
    for r in candidates:
        mp = common.resolve_project_path(scene, r.mesh) if r.mesh else None
        if mp is not None and mp.is_file():
            return r
    _, refs = common.get_cli_env()
    for r in candidates:
        donor = r.donor or "sk_library001"
        vfolder = scene_ops.variant_folder(r.prefix)
        pref_t = scene_ops.pick_target_for_variant(scene, r.prefix)
        for cand_t in (pref_t, "aac35", "1.2"):
            if (refs / cand_t / vfolder / "costume" / f"{r.prefix}_{donor}" / f"{r.prefix}_{donor}.chr").is_file():
                return r
    return None


def _prepare_before_build(context, *, render_missing_icon: bool = True) -> None:
    """Sync template .mtl files, auto-save active viewport mesh, and auto-render missing 40x40 icons."""
    scene = context.scene
    p = scene.aacm

    enabled_genders = {
        row.gender
        for row in p.variants
        if row.enabled and row.gender in ("f", "m")
    }
    if not enabled_genders:
        enabled_genders = {p.active_gender if p.active_gender in ("f", "m") else "f"}

    for g in sorted(enabled_genders):
        try:
            material_ops.ensure_project_template_mtl(scene, g)
        except Exception:
            pass

    # exporter.export_object disables ARMATURE modifiers (exports bind pose even when active_pose != "BIND")
    # and evaluates AACM_PartsMask cleanly via depsgraph.
    if p.auto_save_mesh_on_build and p.active_variant:
        mesh_obj = scene_ops.find_scene_costume_mesh(p.active_variant)
        if mesh_obj is not None and scene_ops.find_scene_armature() is not None:
            try:
                bpy.ops.aacm.export_active_variant(variant=p.active_variant)
            except Exception:
                pass

    if render_missing_icon and p.auto_render_missing_icon:
        orig_variant = p.active_variant
        orig_gender = p.active_gender
        switched_variant = False
        try:
            for g in sorted(enabled_genders):
                gp = p.gender_f if g == "f" else p.gender_m
                if gp.icon:
                    continue
                allow_untagged = (orig_gender == g) and not switched_variant
                has_gender_mesh = _find_costume_mesh_for_gender(g, allow_untagged=allow_untagged) is not None
                if not has_gender_mesh and allow_untagged:
                    cand = scene_ops.find_scene_costume_mesh()
                    if cand is not None:
                        cv = str(cand.get("aacm_variant") or "")
                        has_gender_mesh = (not cv) or cv.endswith(f"_{g}")
                if has_gender_mesh:
                    try:
                        bpy.ops.aacm.render_icon(gender=g)
                    except Exception:
                        pass
                else:
                    rep_row = _pick_representative_variant(scene, g)
                    if rep_row is not None:
                        try:
                            if bpy.ops.aacm.load_variant(variant=rep_row.prefix) == {"FINISHED"}:
                                switched_variant = True
                                bpy.ops.aacm.render_icon(gender=g, variant=rep_row.prefix)
                        except Exception:
                            pass
        finally:
            if switched_variant and orig_variant:
                try:
                    bpy.ops.aacm.load_variant(variant=orig_variant)
                except Exception:
                    pass
                with sync.suppress_sync():
                    if orig_gender in ("f", "m"):
                        p.active_gender = orig_gender
                    p.active_variant = orig_variant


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
    common.redraw_viewports(context)


def _refresh_pak_badge(scene, exe: str = "", pak_path: str = "") -> None:
    p = scene.aacm
    res = cli_bridge.pak_status(pak_path=pak_path, executable=exe)
    if res.ok and isinstance(res.data, dict):
        p.pak_is_patched = bool(res.data.get("patched", False))
        p.pak_status_text = "Patched (journal active)" if p.pak_is_patched else "Stock (clean)"
    else:
        p.pak_is_patched = False
        p.pak_status_text = "Unknown"


def _handle_cli_failure(scene, label: str, data: object, out: str, err: str) -> str:
    """Populate pre-flight issues on validation failure and return a humanized error message."""
    if isinstance(data, dict):
        val = data.get("validation")
        if isinstance(val, dict) and isinstance(val.get("issues"), list):
            preflight_ops.populate_issues_from_report(scene, val["issues"])
        raw_err = str(data.get("error") or err or out or "")
    else:
        raw_err = str(err or out or "")
    human = diagnostics.humanize_cli_error(raw_err)
    return f"{label} failed: {human}"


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

    def _run_sync_steps(self, context, steps: list[tuple[str, list[str]]], fail_status: str):
        p = context.scene.aacm
        self._results = []
        for label, args in steps:
            p.build_progress_msg = label
            res = cli_bridge.run_aacm(args, executable=self._exe, parse_json=True, timeout=600)
            self._results.append((label, res.returncode, res.stdout, res.stderr, res.data))
            if not res.ok or (isinstance(res.data, dict) and res.data.get("ok") is False):
                msg = _handle_cli_failure(context.scene, label, res.data, res.stdout, res.stderr)
                p.build_progress_msg = msg
                p.last_status = fail_status
                self.report({"ERROR"}, msg)
                return {"CANCELLED"}
        return self._on_queue_complete(context)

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
            msg = _handle_cli_failure(context.scene, self._current_label, data, out, err)
            return self._finish_modal(context, False, msg)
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
        _, refs_dir = common.get_cli_env(context)
        rel_dir = _resolve_out_dir(context.scene, self.out_dir) / "1.2"
        skip_lods = bool(self.no_lods or p.fast_test_skip_lods)
        do_db = bool(self.apply_db and not p.textures_meshes_only)

        rel_args = ["release", p.costume_json, "--target", "1.2", "--out", str(rel_dir), "--json"]
        if skip_lods:
            rel_args.append("--no-lods")
        if refs_dir.is_dir():
            rel_args.extend(["--refs", str(refs_dir)])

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
        rel_dir = (
            Path(rel_data["out_dir"])
            if isinstance(rel_data, dict) and rel_data.get("out_dir")
            else _resolve_out_dir(context.scene, self.out_dir) / "1.2"
        )
        skip_lods = bool(self.no_lods or p.fast_test_skip_lods)
        lod_label = "LOD0 only" if skip_lods else "LOD0-LOD2"

        p.last_release_dir = str(rel_dir)
        p.last_build_summary = f"1.2 · {n_files} files packed · {lod_label}"

        if self.patch_pak:
            _refresh_pak_badge(context.scene, self._exe, self.pak_path)
            if p.textures_meshes_only or not self.apply_db:
                p.last_build_restart_hint = (
                    "Pak updated (DB unchanged) — restart 1.2 client only (server can stay running)"
                )
                msg = f"1.2 pak updated ({n_files} files, DB unchanged) — /item add self {p.item_id}"
            else:
                p.last_build_restart_hint = (
                    f"DB rows updated — restart your 1.2 server and client, then paste /item add self {p.item_id}"
                )
                msg = f"1.2 patched ({n_files} files) — /item add self {p.item_id}"
        else:
            p.last_build_restart_hint = "1.2 dry-run built (game_pak & DB untouched)"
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
        self._exe, _ = common.get_cli_env(context)
        steps = self._build_steps(context)

        # Synchronous execution in headless mode (pytest / done-check scripts)
        if bpy.app.background:
            return self._run_sync_steps(context, steps, "1.2 build failed")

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
        _, refs_dir = common.get_cli_env(context)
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
            if refs_dir.is_dir():
                args.extend(["--refs", str(refs_dir)])
            steps.append((f"Building {t} release...", args))
            if t == "aac35":
                steps.append((
                    "Staging AAClassic handoff...",
                    ["export-aac", str(t_out), "--dest", str(base_out / "aaclassic_handoff"), "--json"],
                ))
        return steps

    def _on_queue_complete(self, context):
        p = context.scene.aacm
        base_out = _resolve_out_dir(context.scene, self.out_dir)
        parts = []
        for _, _, _, _, data in self._results:
            if isinstance(data, dict) and "target" in data and "pak_file_count" in data:
                parts.append(f"{data['target']}:{data['pak_file_count']}")
        lod_label = "LOD0 only" if self.no_lods else "LOD0-LOD2"

        p.last_release_dir = str(base_out)
        p.last_build_summary = (
            f"{', '.join(parts)} files · {lod_label}" if parts else f"Release exported · {lod_label}"
        )
        p.last_build_restart_hint = "Release exported — check report.md in output folder"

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

        _prepare_before_build(context, render_missing_icon=True)
        sync.save_to_json(context.scene)
        self._exe, _ = common.get_cli_env(context)
        steps = self._build_steps(context)

        if bpy.app.background:
            return self._run_sync_steps(context, steps, "Export failed")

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
        exe, _ = common.get_cli_env(context)
        res = cli_bridge.restore_12(restore_db=self.restore_db, pak_path=self.pak_path, executable=exe)
        if not res.ok or not res.data or not res.data.get("ok"):
            raw = (res.data or {}).get("error") if isinstance(res.data, dict) else (res.stderr or res.stdout)
            self.report({"ERROR"}, f"Restore 1.2 failed: {diagnostics.humanize_cli_error(str(raw or ''))}")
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
        exe, _ = common.get_cli_env(context)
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


class AACM_OT_open_release_folder(bpy.types.Operator):
    bl_idname = "aacm.open_release_folder"
    bl_label = "Open Release Folder"
    bl_description = "Open the last build or release output folder in the file browser"

    def execute(self, context):
        p = context.scene.aacm
        target_dir = Path(p.last_release_dir) if p.last_release_dir else _resolve_out_dir(context.scene)
        if not target_dir.exists() and target_dir.parent.exists():
            target_dir = target_dir.parent
        if not target_dir.exists():
            self.report({"WARNING"}, f"Release folder does not exist yet: {target_dir}")
            return {"CANCELLED"}
        bpy.ops.wm.path_open(filepath=str(target_dir))
        return {"FINISHED"}


CLASSES = (
    AACM_OT_test_on_12,
    AACM_OT_export_release,
    AACM_OT_restore_12,
    AACM_OT_refresh_pak_status,
    AACM_OT_copy_spawn_cmd,
    AACM_OT_open_release_folder,
)
