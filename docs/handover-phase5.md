# Hand-over: ArcheAge costume maker, Phase 5 (Blender add-on) (2026-12-01)

Phases 0–4 are **100% complete**, including all in-game gates (P1.4, P1.6, P2.4, P3.6, and **P4.7 Tier B**). Next up is **Phase 5: Blender add-on (`P5.1`–`P5.7`)**.

## Where things are
- **Repo:** `~/Documents/AAEmu/costume-maker` (git; **NOTHING committed** — commit only if the user asks).
- **Venv / tests:** `.venv/bin/pytest -q` (**98 passing**; includes headless Blender subprocess tests). Blender 5.3 uses system Python 3.14 + numpy.
- **Source of truth:** `docs/project-plan.md`. Tick completed steps (`- [ ]` → `- [x]`) and add a row directly under the header of the "Progress log" table (newest first): `| date | step | result |`.
- **Other key docs:** `docs/spec-normal-specular.md`, `~/Documents/AAEmu/work/ArcheAge Classic costume requirements (from scratch).md`, `~/Documents/AAEmu/work/AAClassic vs 1.2 gamepak differences.md`.
- **Clean 1.2 state:** 1.2 `game_pak` restored via `paktool restore` to original SHA-256 `3b604a82b341cc983d5d17ec9186483de76a685a0f95b156cc117d676c8ea881` (no journal). All three 1.2 `compact.sqlite3` files restored from `.aacm-bak`.
- **Rule:** Never touch the installed AAClassic game files; only the read-only copy at `~/Documents/AAEmu/work/aaclassicgamepak-copy/game_pak` (and `refs/aac35/`) is allowed.

## Complete Python core map (`src/aacm/`)
- **Pak & refs:** `pak.py` + `tools/paktool` (C#, journaled writes), `config.py` (`aacm.local.json`), `refs.py` (`refs/1.2`, `refs/aac35`), `targets.py` (8 `1.2` / 12 `aac35` variants).
- **Mesh & `.chr`:** `chunkfile.py`, `chunks.py`, `chr.py`, `skeleton.py`, `meshdata.py`, `exportdata.py`, `build.py` (`build_chr`, `build_lod_chr`, `set_mtl_name`), `lod.py` (`export_mesh_from_chr`, `decimate_via_blender`, `find_lod_donor`, `generate_lods`).
- **Blender helpers (already working inside `blender -b`):** `blender/importer.py` (loads nude body, donor costume, and skeleton in skin frame with exact bone names keeping spaces), `blender/exporter.py` (`export_object` → `ExportMesh .npz`), `blender/decimate.py` (60%/30% Collapse Decimate + weight transfer).
- **Textures & materials:** `dds.py` (numpy BC1/BC3 encoder, CryEngine headers/trailers, `write_diffuse`/`write_normal`/`write_specular`/`write_icon`), `regions.py`, `normalgen.py`, `specgen.py` (presets cloth/leather/metal/skin, D6 split/colour packing, cavity darkening, warnings), `mtl.py` (template + race skin blocks from `refs/<t>/skin/`, `.ext` GenMask tables, D9 1.2 translation).
- **Phase 4 project / validation / DB / packaging:**
  - `project.py`: `CostumeProject` schema + JSON load/save (`costume.json`). Holds `code`, `name`, `description`, `localized`, `ids` (floor 9,000,000), `targets`, `strict`, `type_id`, `skin_kind_id`, per-gender `diffuse`/`icon`/`template_mtl`/`dye_mask`/`normal`/`specular`, per-variant `mesh`/`lod1`/`lod2`/`donor`/`heel_offset_height`/`detail`/`enabled`, `lods`, `extras`.
  - `validate.py`: 3-level pre-flight validator (`ERROR`, `AUTOFIX`, `WARNING`) + Markdown/JSON `RunReport`.
  - `profiles.py`: `TargetProfile` for `1.2` and `aac35`, base skeletons, data-driven AAC-only bone remap with `BoneRemapEntry` report.
  - `extras.py`: `_dyeing`, `_vNNN`, `_h` `.cdf` + `.mtl` builders.
  - `db12.py`: 8 tables (`icons`, `armor_assets`, `item_assets`, `item_armor_assets`, `items`, `item_armors`, `item_cap_scale_forbids`, `localized_texts`), idempotent `DELETE`+`INSERT` SQL, rollback SQL, `.aacm-bak` SQLite apply/remove, neutral JSON/CSV export.
  - `package.py`: `build_release(project, target, out_dir)` (end-to-end build of `.chr` + LODs + `_df`/`_ddn`/`_sp` + icons + `.mtl` + extras + DB + report), `patch_12_pak`, `package_aaclassic_folder`.
  - `cli.py`: `aacm` CLI (currently has `refs`, `chr`, `build`; extend with `validate`, `release`, `patch-12`, `export-aac`, etc. so the Blender add-on calls `aacm` as a subprocess per D1).

## Key findings from P4.7 (already fixed in core, keep in mind for Phase 5)
1. **`.chr` `MtlName` chunk:** CryEngine resolves `<MtlName>.mtl` from the root `MtlName` chunk (v0x800, flag `0x01`, bytes 8..136). `build.set_mtl_name` updates it on LOD0/1/2.
2. **DB idempotency:** ArcheAge's `compact.sqlite3` omits `PRIMARY KEY` constraints on `id`, so `db12.to_sql` emits `DELETE` before `INSERT`.
3. **No Tempering on costumes:** `item_cap_scale_forbids` (plus `base_enchantable='f'`, `repairable='f'`) removes "Tempering Available" from tooltips.
4. **Designer UX request from user:** Make sure custom **name**, **description**, costume **code**, **IDs**, **heel heights**, and all material/texture/export controls are editable directly inside the Blender add-on N-panel (saved to `costume.json`).

## Phase 5 steps (`docs/project-plan.md`)
- **P5.1** Add-on shell: "AA Costume" N-panel, New Costume, two-way sync with `costume.json` (including name, description, code, IDs); actions call `aacm` as a subprocess (D1).
- **P5.2** Scene scaffolding and locks: nude reference, locked armature, no root weighting, locked skin slot.
- **P5.3** Variant matrix with status dots, Load Variant, and Transfer from Master (same gender only, D7).
- **P5.4** Material slots (restricted shader list, split/colour switch D6), texture inputs, and normal/specular sliders.
- **P5.5** ArcheAge preview shader in the viewport (Blinn-Phong, split gloss, sRGB spec, Y+ normals).
- **P5.6** Live pre-flight drawer with Select/Fix buttons, heel floor-plane preview, and rope bone picker.
- **P5.7** Test on 1.2 and Export Release buttons (done when P4.7 costume can be redone from the panel alone).

## In-game test routine (for P5.7)
- Client: user starts from a terminal with `~/Documents/AAEmu/run-client.sh` (configured windowed 3440×1440 on `DP-10`).
- Server: `~/Documents/AAEmu/run-server.sh` (restart needed after DB edits so `AAEmu.Game` reloads `compact.sqlite3`).
- Character: **Wasabiiii** (Nuian male, GM 100), e.g. `/item add self 9000001`.
- After testing: client closed → `paktool restore` → verify whole-pak SHA-256 `3b604a82b341cc983d5d17ec9186483de76a685a0f95b156cc117d676c8ea881`, and restore `.aacm-bak` DB backups if reverting to stock.
