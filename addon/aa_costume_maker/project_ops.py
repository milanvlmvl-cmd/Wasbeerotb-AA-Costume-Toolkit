"""Project lifecycle, donor search, and quick finish-preset operators for AA Costume Maker."""

from __future__ import annotations

import re
from pathlib import Path

import bpy
from bpy.props import BoolProperty, StringProperty

from . import cli_bridge, common, sync


def _slug_from_name(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", (name or "").strip().lower()).strip("_")
    if not slug:
        return "sk_custom001"
    if not slug.startswith("sk_"):
        slug = "sk_" + slug
    if not slug[-1].isdigit():
        slug += "001"
    return slug


def _on_new_costume_name(self, context):
    if not self.code or self.code == "sk_custom001" or self.code == self.last_auto_code:
        auto = _slug_from_name(self.name)
        self.code = auto
        self.last_auto_code = auto


def active_editable_slot(gp):
    """Return the selected non-skin, non-Cut material slot, or the first editable slot."""
    if 0 <= gp.active_slot_index < len(gp.slots):
        s = gp.slots[gp.active_slot_index]
        if not common.is_skin_slot(slot=s) and not common.is_cut_slot(slot=s):
            return s
    return next(
        (s for s in gp.slots if not common.is_skin_slot(slot=s) and not common.is_cut_slot(slot=s)),
        None,
    )


class AACM_OT_new_costume(bpy.types.Operator):
    bl_idname = "aacm.new_costume"
    bl_label = "New Costume"
    bl_description = "Create a new ArcheAge costume project folder and costume.json via `aacm project init`"

    directory: StringProperty(name="Project Directory", subtype="DIR_PATH")
    name: StringProperty(name="Item Name", default="Custom Costume", update=_on_new_costume_name)
    code: StringProperty(name="Costume Code", default="sk_custom001")
    last_auto_code: StringProperty(default="sk_custom001", options={"HIDDEN"})
    description: StringProperty(name="Description", default="")
    auto_id: BoolProperty(name="Auto-Assign Free ID (>= 9,000,000)", default=True)
    autofill_donor: StringProperty(
        name="Start from Donor (optional)",
        description="Leave blank for empty project, or e.g. sk_library001 to auto-fill heels, .mtl, slots & meshes",
        default="",
    )
    scaffold_empty_rig: BoolProperty(name="Load Nude + Locked Rig Immediately", default=False)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=420)

    def execute(self, context):
        if not self.directory:
            self.report({"ERROR"}, "Choose a project directory")
            return {"CANCELLED"}
        prefs = common.get_prefs(context)
        exe = prefs.aacm_executable if prefs else ""
        p = context.scene.aacm
        targets = []
        if p.target_12:
            targets.append("1.2")
        if p.target_aac35:
            targets.append("aac35")
        res = cli_bridge.project_init(
            self.directory,
            code=self.code,
            name=self.name,
            description=self.description,
            targets=targets or ["1.2", "aac35"],
            executable=exe,
        )
        if not res.ok or not res.data:
            self.report({"ERROR"}, f"aacm project init failed: {res.stderr or res.stdout}")
            return {"CANCELLED"}
        sync.load_from_json(context.scene, res.data["costume_json"])

        if self.auto_id:
            nid = cli_bridge.next_id(executable=exe)
            if nid.ok and isinstance(nid.data, dict) and nid.data.get("ok"):
                with sync.suppress_sync():
                    p.item_id = int(nid.data["item_id"])
                    p.armor_asset_id = int(nid.data["armor_asset_id"])
                    p.icon_id_f = int(nid.data["icon_id_f"])
                    p.icon_id_m = int(nid.data["icon_id_m"])
                    p.item_asset_id_start = int(nid.data["item_asset_id_start"])
                sync.save_to_json(context.scene)

        if self.autofill_donor.strip():
            from . import wizard_ops

            refs_cfg = prefs.refs_dir if prefs else ""
            wizard_ops.autofill_from_donor(
                context.scene,
                self.autofill_donor.strip(),
                refs_dir=cli_bridge.find_refs_dir(refs_cfg),
            )
        elif self.scaffold_empty_rig:
            p.workflow_mode = "SCRATCH"
            p.show_modeling_tools = True
            p.show_paint_bake = True
            try:
                bpy.ops.aacm.scaffold_scene(variant="nu_f", import_donor=False)
            except Exception:
                pass

        context.scene.aacm.last_status = f"Created {self.code} (ID {p.item_id})"
        self.report({"INFO"}, f"Created costume project at {res.data['costume_json']}")
        return {"FINISHED"}


class AACM_OT_open_project(bpy.types.Operator):
    bl_idname = "aacm.open_project"
    bl_label = "Open costume.json"
    bl_description = "Load an existing costume.json into the AA Costume panel"

    filepath: StringProperty(name="costume.json", subtype="FILE_PATH")
    filter_glob: StringProperty(default="*.json", options={"HIDDEN"})

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        if not self.filepath or not Path(self.filepath).is_file():
            self.report({"ERROR"}, f"File not found: {self.filepath}")
            return {"CANCELLED"}
        sync.load_from_json(context.scene, self.filepath)
        p = context.scene.aacm
        if p.workflow_mode == "START":
            p.workflow_mode = "MODIFY"
        chosen = next(
            (v.prefix for v in p.variants if v.enabled and v.status == "ready"),
            next((v.prefix for v in p.variants if v.enabled), None),
        )
        if chosen and not getattr(bpy.app, "background", False):
            try:
                bpy.ops.aacm.load_variant(variant=chosen)
            except Exception:
                pass
        self.report({"INFO"}, f"Loaded {self.filepath}")
        return {"FINISHED"}


class AACM_OT_save_project(bpy.types.Operator):
    bl_idname = "aacm.save_project"
    bl_label = "Save costume.json"
    bl_description = "Write all AA Costume panel settings to costume.json"

    def execute(self, context):
        p = context.scene.aacm
        if not p.costume_json:
            self.report({"ERROR"}, "No costume.json path set — use New Costume or Open first")
            return {"CANCELLED"}
        out = sync.save_to_json(context.scene)
        p.last_status = f"Saved {out.name}"
        self.report({"INFO"}, f"Saved {out}")
        return {"FINISHED"}


class AACM_OT_reload_project(bpy.types.Operator):
    bl_idname = "aacm.reload_project"
    bl_label = "Reload"
    bl_description = "Reload settings from costume.json on disk"

    def execute(self, context):
        p = context.scene.aacm
        if not p.costume_json or not Path(p.costume_json).is_file():
            self.report({"ERROR"}, "No costume.json file to reload")
            return {"CANCELLED"}
        sync.load_from_json(context.scene, p.costume_json)
        self.report({"INFO"}, f"Reloaded {p.costume_json}")
        return {"FINISHED"}


class AACM_OT_check_cli(bpy.types.Operator):
    bl_idname = "aacm.check_cli"
    bl_label = "Check CLI"
    bl_description = "Verify the `aacm` CLI subprocess is reachable"

    def execute(self, context):
        prefs = common.get_prefs(context)
        exe = prefs.aacm_executable if prefs else ""
        ver = cli_bridge.get_version(exe)
        context.scene.aacm.last_status = ver
        if ver.startswith("error:"):
            self.report({"ERROR"}, ver)
            return {"CANCELLED"}
        self.report({"INFO"}, ver)
        return {"FINISHED"}


class AACM_OT_clear_donor_search(bpy.types.Operator):
    bl_idname = "aacm.clear_donor_search"
    bl_label = "Clear Search"
    bl_description = "Clear the costume search filter"

    def execute(self, context):
        context.scene.aacm.donor_search = ""
        return {"FINISHED"}


class AACM_OT_set_finish_preset(bpy.types.Operator):
    bl_idname = "aacm.set_finish_preset"
    bl_label = "Set Material Finish"
    bl_description = "Apply Cloth, Leather, or Metal finish preset to the active costume slot and update live preview"

    preset: StringProperty(default="cloth")

    def execute(self, context):
        p = context.scene.aacm
        gp = common.active_gender_props(context.scene)
        slot = active_editable_slot(gp)
        if slot is None:
            self.report({"WARNING"}, "No editable material slot found yet — load a costume first")
            return {"CANCELLED"}
        slot.preset = self.preset
        p.last_status = f"Finish set to {self.preset.title()} on '{slot.name}'"
        return {"FINISHED"}


CLASSES = (
    AACM_OT_new_costume,
    AACM_OT_open_project,
    AACM_OT_save_project,
    AACM_OT_reload_project,
    AACM_OT_check_cli,
    AACM_OT_clear_donor_search,
    AACM_OT_set_finish_preset,
)
