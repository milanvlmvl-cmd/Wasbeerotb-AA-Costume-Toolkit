# ArcheAge costume maker: project plan

Dec 1, 2026 · @Milan van Londen

## Goal and scope

We build a costume maker that turns one Blender source project into a working ArcheAge costume for the 1.2 test client and for AAClassic 3.5. A designer models, paints and sets sliders; the tool writes every game file, database row and package.

**In scope:** full-body `sk_*` costumes (slot 31, Cosplay) for all race/gender variants: 8 for 1.2, 12 for AAClassic. This covers the mesh and LODs, `.mtl` files, `_df`/`_ddn`/`_sp` textures, icons, the optional `_dyeing`/`_vNNN`/`_h` extras, the database rows and the packaging.

**Out of scope for now:** costume pieces (head, chest, legs, hands, feet), capes, new skeletons or bones, and anything that needs the AAClassic encryption key or its test server.

**Done means:** one custom costume, made only through the tool, shows up as a new item on the 1.2 test server for all 8 variants, renders and animates correctly, and its AAClassic handoff folder passes every automatic check against the 3.5 skeletons and shaders.

## How we work through this plan

We do one step per session, in order, and a step is only ticked when its done check has passed. Each step below is a task with an id (`P1.3`), what to build, and how we prove it works.

1. Start a session with "do the next step" (or name one, e.g. "do P1.3"). Claude reads this doc, finds the first unticked step and checks that the steps it depends on are ticked.
2. Claude builds it, runs its tests and the done check, and reports the result honestly. Failed checks stay unticked, with a note under the step.
3. Steps marked **(you)** need you: playing the game, Blender judgment, or contact with the admins. Claude prepares everything and tells you exactly what to check.
4. After each step Claude ticks it here, adds one line to the progress log at the end of the doc, and updates the open questions if something new was learned.
5. A gate (marked **Gate**) stops the plan: if it fails, we fix or rethink before any later phase starts.

Code lives in `~/Documents/AAEmu/costume-maker/` as a git repository; nothing outside it changes except backed-up test paks.

## Architecture

The Blender add-on only edits `costume.json` and calls the CLI; the Python core owns every file format and target difference (D1).

_(Architecture diagram omitted in this export: Blender add-on → costume.json → `aacm` CLI core (6 modules) → targets 1.2 and aac35.)_

Because the core reads only `costume.json` and the reference library, every build can run, and be tested, without Blender. Phases 1–4 build the core; Phase 5 adds the panel on top.

## Design decisions

These decisions build on the research notes and fix the gaps the fact check found. Change one only by editing this table and noting why.

| # | Decision | Why |
| --- | --- | --- |
| D1 | Core in **Python 3** (numpy, Pillow), run as the CLI `aacm`. Pak access stays in our C# `paktool` (AAPak), extended with write commands. | Blender and its add-on are Python, so mesh code is shared. AAPak only exists in C#, and `paktool` already opens both paks. |
| D2 | **Pathway B:** patch a donor `.chr`, never call `rc.exe`. | No stock compiler writes the 0x801 bone and skin-vertex chunks. |
| D3 | The writer can **add bones** from `<r>_<g>_base.chr` to the donor's bone list (with the base bind pose) and renumber bone ids. | Donors hold only 46–113 of the 157+ base bones; a designer may weight to a rope bone the donor lacks. |
| D4 | Donors come only from costumes that use the **base/nude bind pose** (about 85% do). The tool keeps a vetted donor list per target and variant. | A donor with a re-posed leg chain would not match the nude reference body. |
| D5 | LOD1/LOD2 use their own write path **without** the bone-list chunk. A donor without LOD files borrows them from another donor of the same variant. | LOD files carry skin data only; `wa_m_sk_library001` has no LODs. |
| D6 | Specular mode is a **per-Illum-slot switch** (split R/G/B or colour) that sets `%SPLIT_GLOSS_MAP` and `%GLOSSNESS_GLOSSZ`. Cloth is always colour mode. | Illum can be either; the shader name alone doesn't decide it. |
| D7 | UVs transfer only **within one gender**; weights transfer **by bone name**, never by index. | Each gender has its own texture sheet, and bone order differs per race. |
| D8 | DDS encoding uses a **native Linux encoder** (picked in P3.1); texconv under Wine is the fallback. | texconv is a Windows tool. |
| D9 | `Layeredmaterial` and Cloth dye masks on 1.2: auto-converted with a warning by default; **strict mode** turns that into a blocking error. | One rule instead of two conflicting ones. |
| D10 | The `skin` (Humanskin) slot is **expected but optional**; a fully covered costume may skip it. | Submaterial names are free; only order matters. |
| D11 | Testing: **Tier A** swaps files over `sk_library001` in a backed-up 1.2 pak; **Tier B** adds a real item with ids from 9,000,000. | Tier A needs no database change and is easy to undo. |

## Phase 0: setup

Phase 0 gives us a repository, safe pak writing and a complete reference library, so later steps never touch a pak by hand.

- [x] **P0.1** Create the `costume-maker/` git repository: Python package `aacm`, `pyproject.toml`, pytest, and a CLI entry point.

  Done when: `aacm --version` runs and an empty test suite passes.
- [x] **P0.2** Extend `paktool` with `list`, `replace`, `add`, `apply`, `extractlist`, `status` and `restore`. Every write is journaled first (the original file table plus the original bytes of each overwritten region), because a full copy of the 24.9 GB pak per write would fill the disk.

  Done when: on a copy of the 1.2 pak, a replaced file re-extracts byte-identical, and `restore` gives back a pak with the original hash.
- [x] **P0.3** Build the reference library `refs/1.2/` and `refs/aac35/`: base skeletons, nude meshes, `.cal`/`.bonelodxml`, skin `.mtl` blocks, shader `.ext` files and donor costumes per variant. Reuse what is already in `work/extracted/`.

  Done when: a manifest lists every file each variant needs, and a check finds all of them present.
- [x] **P0.4 (you)** Start the 1.2 server and client, spawn item 8000001, and check that its name and icon show.

  Done when: confirmed, which proves the client reads the loose `compact.sqlite3`.

## Phase 1: prove our own .chr loads in game

Phase 1 settles the biggest risk: whether a file we write ourselves loads on 1.2.

- [x] **P1.1** Chunk-file reader for 0x745 files: header, chunk table and every chunk costumes use (CompiledBones 0x801, IntSkinVertices 0x801, IntFaces, Ext2IntMap, MeshSubsets, DataStreams, Mesh, Node, physics chunks).

  Done when: it parses every costume `.chr` in both paks without error, and spot values match the notes (e.g. `nu_f_sk_library001`: 55 bones, 9,074 triangles).
- [x] **P1.2** Chunk-file writer with an identity round trip.

  Done when: read-then-write gives byte-identical files for all costumes, or every difference is explained (padding) and harmless.
- [x] **P1.3** Mesh-shift patch: move every vertex 10 cm in all streams that hold positions, and update the bounding boxes.

  Done when: our reader shows the shift and the rule check still passes. (The Blender import check moves to P2.1, since cgf-converter isn't installed and our own importer comes then; P1.4 is the independent check.)
- [x] **P1.4 (you) Gate:** Tier A test. Swap the shifted `nu_m_sk_library001.chr` into a backed-up 1.2 pak, wear Witchcraft Disciple as a Nuian male (Wasabiiii) and walk, run and emote.

  Done when: the costume renders 10 cm off and animates normally. Restore the pak afterwards.
- [x] **P1.5** Bone-list extension (D3): add a base-skeleton rope bone the donor lacks and re-weight a few skirt vertices to it.
- [x] **P1.6 (you) Gate:** Tier A test of P1.5.

  Test: nu\_m\_sk\_library001 (all 3 LODs) with ropeRobe03\_01–03 added and the lower back-centre of the robe blended onto it. Done when: the back of the robe swings on its own when running (instead of following the calves) and nothing else changed.

## Phase 2: from Blender to .chr

Phase 2 turns a Blender mesh into a `.chr` and proves that Blender's tangents and normal maps match the game.

- [x] **P2.1** Reference import: our own reader loads a nude body, a donor costume and its skeleton into Blender, with correct axes and bone names that keep their spaces. This replaces cgf-converter and its 180° fix-up.

  Done when: the imported donor lines up with its nude body and every bone name matches the base skeleton.
- [x] **P2.2** Headless mesh export (`blender -b`): evaluated mesh, triangulated, split at UV and normal seams, MikkTSpace tangents, top-4 normalised weights, one subset per material slot. Output is an intermediate file the core reads.

  Done when: unit tests on a cube pass, and the split vertex count equals Blender's own count.
- [x] **P2.3** Build a `.chr` from that mesh plus a donor: replace the mesh and skin chunks, rebuild Ext2IntMap, subsets, the bone-mapping stream and bounding boxes, then run the round-trip check.

  Done when: donor → Blender → `.chr` reproduces positions, UVs and weights within tolerance.
- [x] **P2.4 (you) Gate:** tangent test. Put raised bevelled squares (a Y+ tangent-space normal map) on nu\_m\_sk\_library001 rebuilt from its Blender export (Tier A, its `_ddn` swapped too).

  Done when: the bevel lights correctly from every side and green is not flipped.

## Phase 3: textures and materials

Phase 3 generates every texture and `.mtl` file from the designer's diffuse and sliders.

- [x] **P3.1** Pick the DDS encoder (D8) and write the DDS step: BC1 with 1-bit alpha, BC3 for icons, exact sizes and mip counts.

  Done when: re-encoding the original `sk_library001` maps matches their size, mips and format, with a quality score we accept.
- [x] **P3.2** Material-ID map: rasterise each slot's UV islands, plus 8–16 px padding.

  Done when: the map for `sk_library001` shows `cos`, `cos2`, `skin` and unused areas correctly.
- [x] **P3.3** Normal map generator: layers (bypass, bake, height, diffuse detail, paint override), RNM blending, per-region strength, renormalised mips and the tilt check.
- [x] **P3.4** Specular generator: presets, sliders, split/colour packing per slot (D6), sRGB, cavity darkening, range warnings.
- [x] **P3.5** `.mtl` generator: one template plus each race's skin block, GenMask read and written through the `.ext` flag tables, and the 1.2 translation.

  Done when: regenerating all 8 (1.2) and 12 (AAClassic) `sk_library001` `.mtl` files gives the same XML as the originals.
- [x] **P3.6 (you)** In-game look check: the test costume with generated `_ddn` and `_sp` next to the original maps.

  Done when: you judge the generated look acceptable, or we note which sliders to tune.

## Phase 4: variants, LODs, data and packaging

Phase 4 makes a full release from one `costume.json`: every variant, LODs, database rows and packages for both clients.

- [x] **P4.1** `costume.json` schema and the pre-flight validator with three levels (blocking errors, auto-fixes, warnings), plus a run report.

  Done when: a test project with known faults triggers each check once.
- [x] **P4.2** Target profiles for `1.2` and `aac35`: variant list, base bone sets, the AAC-only bone remap (with report) and the allowed shader flags.
- [x] **P4.3** LOD generation: decimate to about 60% and 30%, transfer weights, keep slots, and write LOD files without a bone list (D5). Custom LOD meshes override the decimated ones.

  Done when: LODs of the test costume pass the round-trip check and keep slot order.
- [x] **P4.4** Optional extras from templates: `_dyeing`, `_vNNN` and `_h` (`.cdf`, `.mtl`, textures).
- [x] **P4.5** 1.2 database adapter: rows for the 6 tables plus `localized_texts`, ids from 9,000,000, written as SQL for the server and into the loose client `compact.sqlite3`.
- [x] **P4.6** Packagers: a 1.2 pak patch (with backup), and an AAClassic folder with exact pak paths plus a neutral JSON/CSV row file.
- [x] **P4.7 (you) Gate:** Tier B. Rebuild `sk_library001` from extracted sources entirely through the tool, as a new item.

  Done when: the new item can be bought or spawned and works on all 8 variants in 1.2.

## Phase 5: Blender add-on

Phase 5 puts the working CLI behind an N-panel, so the designer never leaves Blender for authoring.

- [x] **P5.1** Add-on shell: the "AA Costume" N-panel, New Costume, and two-way sync with `costume.json`; actions call `aacm` as a subprocess.
- [x] **P5.2** Scene scaffolding and locks: nude reference, locked armature, no root weighting, the locked skin slot.
- [x] **P5.3** Variant matrix with status dots, Load Variant, and Transfer from Master (same gender only, D7).
- [x] **P5.4** Material slots (restricted shader list, split/colour switch), texture inputs and the normal/specular sliders.
- [x] **P5.5** ArcheAge preview shader in the viewport (Blinn-Phong, split gloss, sRGB spec, Y+ normals).
- [x] **P5.6** Live pre-flight drawer with Select/Fix buttons, the heel floor-plane preview and the rope bone picker.
- [ ] **P5.7** Test on 1.2 and Export Release buttons.

  Done when: you can redo the P4.7 costume from the panel alone.

## Phase 5.5: artist workflow & speed-ups

Phase 5.5 removes the manual friction discovered during the first panel-built costume tests, making iteration fast and intuitive for artists without giving up any low-level control.

- [x] **P5.8** Non-blocking builds, live status & fast 1.2 loop: run `Test on 1.2`, `Export Release`, and `Generate Maps + Preview` via a modal subprocess runner (`Popen` + timer) with live step progress; show build status, pak state badge (`Stock` vs `Patched: N files`), and a `Copy /item add self <id>` button inside **Build & Release**; add `Fast Test (Skip LODs)` and `Textures/Meshes Only` (pak-only re-patch without DB changes / server restart); add a single-instance port/lock guard to `run-server.sh`.

  Done when: a `Fast Test` build runs without freezing Blender, reports progress and pak status in-panel, and `run-server.sh` refuses to launch a duplicate instance.
- [x] **P5.9** Clean collapsible UI & auto-IDs: auto-assign the next free custom ID (≥ 9,000,000) on `New Costume`, store portable project-relative paths by default, and tuck advanced sections (`IDs`, `LOD Ratios`, `Normal/Specular Bypass & Override`) into collapsible sub-boxes (all controls remain 100% accessible).

  Done when: a new project gets collision-free IDs automatically and all advanced sections toggle cleanly while staying synced with `costume.json`.
- [x] **P5.10** "Start from Existing Costume" wizard: let `New Costume` (or a donor-import action) pick an existing costume and auto-populate per-variant heel heights, template `.mtl`, material slots, icons, and optional starter meshes in one click.

  Done when: starting a retexture of `sk_library001` (item `33162`) requires only picking the donor and dropping in the new diffuse texture.
- [x] **P5.11** Fast half-res viewport preview & one-click icon snapshot: add a fast half/quarter-res mode to `aacm preview-maps` (~1 s turnaround for interactive normal/specular slider tuning, while releases always build full res), plus a `Render 40×40 Icon` operator that frames the active costume and writes directly into the gender's `Icon` field.

  Done when: half-res preview updates in ~1 s in headless Blender and `Render 40×40 Icon` outputs a valid 40×40 PNG wired into `costume.json`.
- [x] **P5.12** Pose test library: add non-destructive pose presets (*Bind / T-Pose*, *Run*, *Sit*, *Arms Raised*, *Rope Swing*) on the reference armature so artists can inspect skinning, clipping, and rope weights in Blender before launching the game.

  Done when: switching poses deforms the costume in the viewport while `Save Mesh` still exports the exact bind pose.
- [x] **P5.13** Material-ID paint helper & high-poly normal bake: add `Paint Material Regions` (creates a 2048×1024 flat-colour region map with cloth/leather/metal/trim swatches in Texture Paint mode, driving per-region `normalgen`/`specgen` sliders without splitting mesh slots) and `Bake High-Poly → _ddn` (cage distance slider, wired into `NormalSettings.bake.path`).

  Done when: a painted region mask drives distinct metal/cloth specular zones on one UV sheet and a headless high-poly → low-poly bake populates the `_ddn` bake layer cleanly.
- [x] **P5.14** Same-gender Auto-Fit across races (D7) & batch export: use a nude-body delta / Surface Deform cage (`nu_f` → `el_f`/`ha_f`/`fe_f`/`dw_f`/`wa_f`; `nu_m` → male races) combined with D7 bone-name weight and UV transfer to auto-fit all same-gender variants from one master sculpt, plus `Batch Export All Enabled Variants`.

  Done when: one master `nu_f` mesh auto-fits onto `el_f`/`ha_f`/`fe_f` with valid bone-name weights, UVs, and zero pre-flight errors.

## Phase 6: first real costume

Phase 6 is the proof: a new costume, made through the tool by a designer, on the server.

- [ ] **P6.1 (you)** Make a new costume end to end in Blender, for all 8 1.2 variants (12 if the admins are ready).
- [ ] **P6.2** Release it on the 1.2 test server, and hand the AAClassic folder and row file to the admins.
- [ ] **P6.3** Write a short designer guide based on what P6.1 showed was unclear.

## Risks and open questions

The two gates in Phases 1 and 2 carry most of the risk; everything after them is ordinary engineering.

| Risk | Hits | Fallback |
| --- | --- | --- |
| The client rejects our `.chr` (P1.4) | Everything | Diff our file against the donor field by field; ask the admins which exporter they use. |
| Added bones break skinning (P1.6) | Rope chains the donor lacks | Limit the rope picker to the donor's own bones and pick a donor that has the chain. |
| Blender tangents differ from the game's (P2.4) | Normal maps | Write the donor's tangent method instead, or flip the basis per test. |
| DXT1 compression breaks unit-length normals | Lighting on folds | Pick a higher-quality encoder setting; measure length after encoding. |
| AAClassic can't be tested in game | Dwarf/Warborn and 3.5 output | Automatic checks against the 3.5 skeletons and `.ext` files; the admins test it. |
| The AAClassic table schema stays unknown | AAClassic DB rows | Ship the neutral row file; the admins map it. |

**Needed from the admins**

- [ ] The `CREATE TABLE` statements for `items`, `item_armors`, `armor_assets`, `item_armor_assets`, `item_assets`, `icons` and `localized_texts` in AAClassic.
- [ ] How they ship pak and database patches through their launcher, and who tests AAClassic builds.
- [ ] Which exporter and compiler they used for their converted `.blend` (could shortcut P1 if it fails).

## Progress log

| Date | Step | Result |
| --- | --- | --- |
| 2026-12-01 | P5.14 | Done. `addon/aa_costume_maker/autofit_ops.py`: LBS bone-retarget Auto-Fit across same-gender races (`nu_f` → `el_f`/`ha_f`/`fe_f`/`dw_f`/`wa_f` and `nu_m` → male races) preserving UVs/material slots, remapping weights strictly by bone name (D7, blocking cross-gender), and `Batch Export Scene Variants`. Check: `el_f` 1.644m > `nu_f` 1.569m > `ha_f` 1.411m, 0 `aacm validate` errors. scripts/p5\_14\_autofit\_check.py. |
| 2026-12-01 | P5.13 | Done. `addon/aa_costume_maker/paint_bake_ops.py`: `Paint Material Regions` (creates 2048×1024 flat-colour ID map + 5-swatch `AA Material Regions` palette) and `Bake High-Poly -> _ddn` (Cycles CPU tangent-space Y+ normal bake wired straight into `NormalSettings.bake.path` with full scene cleanup). scripts/p5\_13\_paint\_bake\_check.py. |
| 2026-12-01 | P5.12 | Done. `addon/aa_costume_maker/pose_ops.py`: 5 non-destructive pose presets (`BIND`, `RUN`, `SIT`, `ARMS_UP`, `ROPE_SWING`) on the locked reference armature; viewport deforms (`RUN` delta 1.02m, 85/85 rope bones @ 25°) while export keeps exact bind pose (`diff = 0.0`). scripts/p5\_12\_pose\_check.py. |
| 2026-12-01 | P5.8–P5.11 | Done. P5.8: non-blocking modal `Popen` + timer builds in `release_ops.py`, in-panel build status & 1.2 pak badge (`aacm pak-status`), `Copy /item add self <id>`, `Fast Test (Skip LODs)`, `Textures/Meshes Only`, and single-instance port/process guard in `run-server.sh`. P5.9: `aacm next-id` collision-free auto-IDs + collapsible advanced UI boxes in `panels.py`. P5.10: `wizard_ops.py` 1-click `Auto-Fill from Donor` (heels, `.mtl`, slots, icons, starter meshes). P5.11: `--scale` half-res `preview-maps` (1024×512) + `icon_ops.py` `Render 40×40 Icon` studio snapshot. scripts/p5\_8\_to\_11\_workflow\_check.py. |
| 2026-12-01 | Plan | Expanded plan with **Phase 5.5: artist workflow & speed-ups** (`P5.8`–`P5.14`): non-blocking progress & fast 1.2 loop + `run-server.sh` single-instance guard, collapsible advanced UI & auto-IDs, Start from Existing Costume wizard, fast half-res preview & 40×40 icon snapshot, pose test library, Material-ID paint helper & high-poly bake, and same-gender Auto-Fit across races (D7). |
| 2026-12-01 | P5.6 | Done. `addon/aa_costume_maker/preflight_ops.py`: live pre-flight drawer combining Blender scene checks (root weights, unweighted verts, >4 weights, unnormalised weights, unlocked armature) with `aacm validate --json`, per-issue `Select` (exact offending vertices in Edit Mode) and `Fix` operators, live heel floor-plane preview (`AACM_HeelFloorPlane` tracking `z = -heel_offset_height`), and rope bone picker (`aacm skeleton-info` → 85 rope bones for `nu_f`, one-click vertex group add per D3). scripts/p5\_6\_preflight\_check.py; 107 tests passing. |
| 2026-12-01 | P5.5 | Done. `addon/aa_costume_maker/preview_shader.py`: builds ArcheAge viewport preview node tree (Blinn-Phong roughness `sqrt(2/(n+2))` with per-pixel `%GLOSSNESS_GLOSSZ` B channel, split R/G/B vs Cloth colour specular sampled as sRGB, tangent-space Y+ Non-Color normal map, and alpha cut-out); `Generate Maps + Preview` calls `aacm preview-maps` via subprocess and wires generated `_df`/`_ddn`/`_sp` PNGs live. scripts/p5\_5\_preview\_shader\_check.py; 106 tests passing. |
| 2026-12-01 | P5.4 | Done. `addon/aa_costume_maker/material_ops.py` + `AACM_PT_materials`: per-gender texture inputs (`_df`, icon, template `.mtl`, dye mask), material slots UIList with restricted shader enum (`Illum`/`Cloth`/`Glass`/`Cut`/`Layeredmaterial`/`Humanskin`), D6 split/colour switch (auto-disabled on `Cloth`), locked skin slot protection, `.mtl` XML read/write with exact GenMask bits, and all normal-layer + specular preset/region sliders synced two-way with `costume.json`. scripts/p5\_4\_materials\_check.py; 105 tests passing. |
| 2026-12-01 | P5.3 | Done. `addon/aa_costume_maker/variant_ops.py`: 12-variant UIList matrix with status dots (`ready`/`warning`/`error`/`empty`) and per-variant heel height/donor/mesh/LOD overrides, `Load Variant` (supports `.npz`, `.chr`, or donor fallback), `Save Variant Mesh (.npz)`, and `Transfer from Master` enforcing same-gender-only transfer with bone-name weights and UVs (D7). scripts/p5\_3\_variants\_check.py; 104 tests passing. |
| 2026-12-01 | P5.2 | Done. `addon/aa_costume_maker/scene_ops.py`: scaffolds "AA Reference" (locked nude reference mesh + locked base skeleton armature with `Bip01` root `use_deform=False`) and "AA Costume" (optional donor costume mesh with root weights stripped and locked `Humanskin` slot), plus `Enforce Scene Locks` operator. scripts/p5\_2\_scene\_locks\_check.py; 103 tests passing. |
| 2026-12-01 | P5.1 | Done. Extended `src/aacm/cli.py` with `project init`, `validate`, `release`, `patch-12`, `restore-12`, `export-aac`, `skeleton-info`, and `preview-maps` (all JSON-capable for subprocess calls per D1) plus `non_temperable` default in `project.py`/`db12.py`. Built `addon/aa_costume_maker/` ("AA Costume" N-panel, New Costume / Open / Save / Reload / Check CLI operators, thin `cli_bridge.py` subprocess wrapper, and two-way sync with `costume.json` for code, name, description, IDs, targets, LODs, extras, and non-temperable flag). scripts/p5\_1\_addon\_shell\_check.py; 102 tests passing. |
| 2026-12-01 | P4.7 Gate | Passed (in game). Rebuilt sk\_library001 from extracted sources through aacm.package.build\_release as a brand-new Tier B item (id 9000001, `sk_aacm_test001`, "AACM Witchcraft Test", 40 pak files across all 8 1.2 variants + LOD0/1/2 + generated \_ddn/\_sp/.mtl + icons + 8 DB tables). Spawned via `/item add self 9000001`, equipped with custom name, description, icon, full textures/normals/specular, and no Tempering text. Three real-world fixes caught and fixed during the gate: (1) CryEngine loads `<MtlName>.mtl` from the `.chr`'s root `MtlName` chunk (v0x800, flag 0x01, bytes 8..136), so `build.set_mtl_name` now rewrites it on LOD0/1/2; (2) `compact.sqlite3` omits SQLite `PRIMARY KEY` constraints on `id`, so `db12.to_sql` now emits `DELETE` before `INSERT`; (3) `item_cap_scale_forbids` (not just `base_enchantable='f'`) removes "Tempering Available" from costume tooltips. 1.2 pak and DB backups restored; whole-pak SHA-256 verified identical. Phase 4 complete. |
| 2026-12-01 | P4.6 | Done. aacm.package: end-to-end build\_release (validation → bone remap → LOD0/1/2 .chr → \_df/\_ddn/\_sp/icon DDS → .mtl + extras → DB SQL & neutral JSON/CSV → report), patch\_12\_pak (journaled paktool apply), and package\_aaclassic\_folder (exact pak-path tree + db/rows.json + CSVs + report). Check: 1.2 release (10 pak files) patches into synthetic pak, re-extracts byte-identical and restores cleanly; AAClassic handoff folder stages all pak paths + neutral DB rows + report. Finding: nu\_m\_sk\_library001.chr uses 2 slots while its .mtl has a trailing unused Cut slot, so validate.py now treats fewer-used slots as WARNING (unused\_mtl\_slot) and only blocks when mesh slots exceed .mtl slots. scripts/p4\_6\_package\_check.py; 98 tests. |
| 2026-12-01 | P4.5 | Done. aacm.db12: builds exact 1.2 rows for all 6 tables (icons, armor\_assets, item\_assets, item\_armor\_assets, items, item\_armors) + localized\_texts with IDs ≥ 9,000,000 (D11), renders idempotent INSERT OR REPLACE and DELETE rollback SQL, applies/removes cleanly on SQLite with automatic .aacm-bak backup, and exports neutral JSON + per-table CSVs. Check: inserts cleanly into both real 1.2 server and client schemas (23 rows across 7 tables for 8 variants). scripts/p4\_5\_db\_check.py; 97 tests. |
| 2026-12-01 | P4.4 | Done. aacm.extras: generates CryEngine 3-line .cdf XML (paths relative to game/) and variant .mtl files for \_dyeing (Illum on 1.2 & aac35; Cloth dye mask on aac35 only per D9), \_vNNN colour variants (shared nuian diffuse), and \_h hood/alt-mesh variants. Check: all 3 extras parse cleanly as XML with exact game pak paths on both 1.2 and aac35. scripts/p4\_4\_extras\_check.py; 94 tests. |
| 2026-12-01 | P4.3 | Done. aacm.build.build\_lod\_chr (LOD writer without CompiledBones chunk, D5, indexing LOD0's skeleton), aacm.blender.decimate + aacm.lod (single headless Blender Collapse Decimate for 60%/30% with DATA\_TRANSFER weight fallback, custom LOD overrides, D5 donor fallback). Check: nu\_f (5444/9074 = 60.0%, 2721 = 30.0%, slots [0,1,2]) and nu\_m (4551/7586 = 60.0%, 2275 = 30.0%, slots [0,1]) round-trip cleanly with bones=None and 0 rule violations. scripts/p4\_3\_lod\_check.py; 91 tests. |
| 2026-12-01 | P4.2 | Done. aacm.profiles: TargetProfile for 1.2 (8 variants, 5 shaders) and aac35 (12 variants, 6 shaders), base skeleton loader, data-driven AAC-only bone remap (19–29 bones per shared variant mapped to nearest 1.2 ancestor, e.g. ropeTail01\_01 → Bip01 Pelvis, bone\_cover\_fl\_01 → Bip01 L Thigh, ropeAccArm01\_01 → Bip01 L UpperArm), and ExportMesh weight-merging remap with BoneRemapEntry report. Check: all 8 shared 1.2 skeletons are subsets of aac35 and all remapped ancestors exist in 1.2; all 4 aac35-only bases load (dw\_f 201, dw\_m 168, wa\_f 193, wa\_m 164). scripts/p4\_2\_profiles\_check.py; 88 tests. |
| 2026-12-01 | P4.1 | Done. aacm.project (CostumeProject schema + JSON save/load for costume.json) and aacm.validate (3-level pre-flight validator: ERROR / AUTOFIX / WARNING, plus Markdown/JSON RunReport). Check: clean real nu\_f\_sk\_library001 passes with 0 errors/autofixes; faulty test project triggers all 17 checks across all 3 levels (8 errors, 4 autofixes, 10 warnings; strict mode escalates 1.2 .mtl conversions to blocking errors). scripts/p4\_1\_validate\_check.py; 85 tests. |
| 2026-12-01 | P3.6 | Passed (in game). Generated \_ddn, \_sp and .mtl for nu\_m\_sk\_library001 render cleanly in game with natural folds/seams and no UV/normal artifacts; looks slightly brighter and shinier than the original (default cloth preset shininess 0.2 vs orig 0.13, diffuse\_amount 0.3 on white fabric — tunable per-region via sliders). Pak restored via paktool `restore`; whole-pak SHA-256 verified identical (`3b604a82b341cc983d5d17ec9186483de76a685a0f95b156cc117d676c8ea881`). Phase 3 complete. |
| 2026-12-01 | P3.5 | Done. aacm.mtl: parses/writes CryEngine .mtl XML, loads shader flag tables from refs/<t>/game/shaders/\*.ext, injects race skin blocks from refs/<t>/skin/<v>.xml (stripping aacmSlotIndex, preserving Ferre double skin and D10 skinless templates), sets split/colour specular flags (D6), and translates aac35 → 1.2 (%TESSELLATION 0x8000000000000000 ↔ 0x8000, Layeredmaterial → Illum and Cloth dye masks/AAC-only flags cleared with warning or error in strict mode, D9). Check: all 8 (1.2) + 12 (aac35) sk\_library001 .mtl regenerate semantically equal (formatting-only differences: attribute order, spacing); single-template nu\_f → el\_f/ha\_f/fe\_f equal on both targets; aac35 dw\_f 800000280100089c → 1.2 280100889c exact. Finding: aac35 Dwarf/Warborn submaterials place `<RecursiveData>` before `<Textures>` (preserved via leading\_children). scripts/p3\_5\_mtl\_check.py; 82 tests. |
| 2026-12-01 | P3.4 | Done. aacm.specgen: presets (cloth/leather/metal/skin), per-region sliders, split R/G/B vs colour mode per slot via GenMask (%SPLIT\_GLOSS\_MAP 0x8, %GLOSSNESS\_GLOSSZ 0x800000000; Cloth always colour, D6), sRGB, cavity darkening from generated normals, paint override (normal/add/multiply), RGB & 3-channel split bypass, 8 px padding, guard-rail warnings (median > 0.35, tint > 0.2). Check: nu\_m/nu\_f/fe\_m sk\_library001 match game layout (1024×512 DXT1 8 mips, identical header/size), unused/skin zero, cavity active (dR 0.008–0.010), medians close to originals with default cloth preset (nu\_m R 0.111 vs 0.118, nu\_f cos R 0.096 vs 0.063 & cos2 colour 0.208 vs 0.217, fe\_m R 0.115 vs 0.129), no warnings. scripts/p3\_4\_specular\_check.py; 76 tests. |
| 2026-12-01 | P3.3 | Done. aacm.normalgen: bypass, bake, height, diffuse detail (3 bands, ignore colour edges), override mask; RNM blend; per-slot strength; skin/unused flat; 3 px seam fade at island borders; padding; tilt check. Check used (the doc had none): from the diffuse alone, defaults, nu\_m/nu\_f/fe\_m give game layout, decoded length 1.001, skin/unused exactly flat, tilt median 0.062/0.069/0.067 (originals 0.148/0.111/0.144), no warnings. Findings: island borders read as folds unless the diffuse is first continued outward from the islands (push-pull fill); strong tilt on UV seams needs fading. scripts/p3\_3\_normal\_check.py; 69 tests. |
| 2026-12-01 | P3.2 | Done. aacm.regions rasterises each slot's UV islands from the .chr onto the sheet (slots read from the .mtl), labels skin (it samples the nude texture) and unused, and pads islands 12 px; pad\_image extends pixel values the same way for the generated maps. nu\_f sk\_library001: cos 53.4%, cos2 24.1%, skin 8.0%, unused 14.4% (cos/cos2 overlap 0.5%); 99.7% of the diffuse's cut-out pixels fall in costume regions; every triangle centre carries its own label (nu\_m, fe\_m too). Finding: male sheets keep leftover art (an unused hood) in their unused space. Previews: out/p3.2/\*\_regions.png; scripts/p3\_2\_regions\_check.py; 62 tests. |
| 2026-12-01 | P3.1 | Done. D8 = our own numpy encoder, upgraded: principal-axis + bounding-box endpoints, 3 least-squares refinements, best per block. RMSE on fresh content: normal map 4.48 (Pillow 13: 5.71), gradient 4.39 (7.10), diffuse 2.18 (3.42); about 2.7 s per 2048×1024, no new dependency. Writers for \_df (BC1, 1-bit alpha cut-out), \_ddn (renormalised mips), \_sp and icons (BC3). Re-encoding nu\_m/nu\_f/fe\_m sk\_library001 df/ddn/sp and a DXT5 icon: size, mips, format and header bytes identical, RMSE 0.16–0.70, cut-out alpha exact (nu\_f 3.5% cut-out px). Finding: UI icons use a plain DDS layout (linear size set, no FYRC tag or CExtCEnd trailer); 1.2 icons are mostly DXT1, AAClassic mostly DXT5. scripts/p3\_1\_dds\_check.py; 59 tests. |
| 2026-12-01 | P2.4 Gate | Passed (in game). Raised bevelled squares (Y+ normal map) on the costume rebuilt from its Blender export look like the Blender reference render, so Blender's MikkTSpace tangents and Y+ normal maps match the game. Pak restored, whole-pak SHA-256 equals the original. Phase 2 complete; work continues in a new session from Phase 3. |
| 2026-12-01 | P2.3 | Done. aacm build (export + donor → .chr): donor → Blender → .chr gives identical skin positions, weights, triangles and subsets; normals dot ≥ 0.99996. Tangent stream decoded: t = dP/du, b = dP/dv (v down), w = sign(n·(t×b)); from Blender: b = −s(N×T), w = −s. Subset centre = bbox centre, radius = half diagonal. Started aacm.dds (BC1 encode/decode, keeps CryEngine header flag + CExtCEnd trailer). 50 tests. |
| 2026-12-01 | P2.1–P2.2 | Done. Importer in the skin frame (faces −Y, bones line up, no 180° fix); checked on 8 variants of both clients: exact positions, bone names match base. Finding: a costume's skin is cut from the nude mesh (median 0 mm; females have \~5% reshaped skin up to 3 cm). Exporter: 7 Blender tests pass; split counts match Blender's; donor export matches the file exactly (4,981 vs 5,130 render verts: the original split more finely). P1.3's Blender check done here. |
| 2026-12-01 | P1.6 Gate | Passed (in game). The robe's back flap swings on the added ropeRobe03 chain, so bones added from the base skeleton are simulated by the game. Pak restored, whole-pak SHA-256 equals the original. Phase 1 complete. |
| 2026-12-01 | P1.5 | Done. aacm.skeleton adds base bones (with ancestors, base pose, CRC32 ids) in the game's bone order (children block, then recurse; rebuild of game lists is byte-identical) and rebuilds the 8-bit bone mapping. Finding: LOD1/LOD2 index LOD0's bone list, so they must be renumbered with it (affects D5). Test files patched into the 1.2 pak (journaled). 37 tests pass. |
| 2026-12-01 | P1.4 Gate | Passed (in game). Our patched nu\_m\_sk\_library001.chr renders 10 cm up and animates normally, so the 1.2 client loads a .chr we wrote. Pak restored: whole-pak SHA-256 equals the original (3b604a82…). paktool restore now works while the server runs. |
| 2026-12-01 | P1.3 | Done. aacm chr shift moves positions, skin vertices (in their 180° frame), bbox and subset centres; only those 4 chunk kinds change and the rule check passes. Test file nu\_m\_sk\_library001 (+10 cm up, Wasabiiii is Nuian male) is patched into the real 1.2 pak, journaled. Blender import check deferred to P2.1. |
| 2026-12-01 | P1.1–P1.2 | Done. All 10,384 costume .chr files (1,264 in 1.2, 9,120 in AAClassic) parse and write back byte-identical. Findings: skin vertices are the render mesh rotated 180° about Z; IntFaces = same triangles reordered; bone-mapping ids are per-subset indices; Controller 0x826 chunks carry a stale header offset (-20); 96–99% of files follow these rules. |
| 2026-12-01 | P0.4 | Done (in game). /item add self 8000001 gave APEX with its custom icon, so the 1.2 client reads the loose game/db/compact.sqlite3. Phase 0 complete. |
| 2026-12-01 | P0.3 | Done. aacm refs build/check: 1.2 has 193 entries (38 MB), AAClassic 287 (52 MB), both check OK. Findings: Ferre's skin block has two Humanskin submaterials (skin + fur); .mtl texture paths vary in case, game/ prefix and even hold d:/work/... dev paths (normalised); wa\_m\_sk\_library001 has no LODs and its skin block points at a missing wa\_m\_nude\_ddn.dds. |
| 2026-12-01 | P0.2 | Done. paktool moved into costume-maker/tools/paktool with journaled writes; 9 pytest cases on a synthetic pak. On a copy of the real 1.2 pak: in-place replace, appended replace and add all re-extract identical; restore gave the original SHA-256 (journal 71 MB). Copy deleted. |
| 2026-12-01 | P0.1 | Done. costume-maker/ repo with the aacm package (src layout, no runtime deps yet), venv in .venv, pytest 3/3 passing, aacm --version prints 0.1.0. Not committed yet. |
| 2026-12-01 | Plan | Plan written from the research notes and the fact check. |
