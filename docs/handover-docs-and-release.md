# Hand-over: Documentation, User Guides, Cross-OS Precompiled Releases & Private GitHub Repo (2026-12-01)

This hand-over gives a fresh agent everything needed to write **complete, accurate documentation & artist manuals** for **AA Costume Maker (`aacm` + Blender add-on)**, then prepare a clean **private GitHub repository** with **precompiled releases for Windows, Linux, and macOS**.

---

## 1. Current Project State & Ground Rules

- **Repo location:** `/home/milanvl/Documents/AAEmu/costume-maker`
- **Git status:** **Nothing has been committed yet** in `costume-maker/` (do not commit until ready for the GitHub release step, and double-check `.gitignore` so game files, `refs/`, `out/`, `.venv/`, and `aacm.local.json` are NEVER committed!).
- **Runtime state on this machine:**
  - `.venv/bin/pytest -q` — full suite passing (108+ tests including headless Blender 5.3 tests).
  - Blender 5.3.0 installed (Python 3.14 + numpy); add-on symlinked at `~/.config/blender/5.3/scripts/addons/aa_costume_maker`.
  - **DO NOT restore the 1.2 `game_pak` or `compact.sqlite3`!** The user is actively playing with their custom costume (`9000010` "Forest Spirit") on the local 1.2 server.
  - **Rule:** Never touch the installed AAClassic game files; only the read-only copy at `/home/milanvl/Documents/AAEmu/work/aaclassicgamepak-copy/game_pak` (and extracted `refs/aac35/`) is allowed.
- **Project plan status:** Phases 0–4 complete, **P5.1–P5.6** and **P5.8–P5.14** complete and ticked in `docs/project-plan.md` (P5.7 left unticked only because the user kept the patched pak for playing).

---

## 2. Deliverables Requested by the User

### Part A — Documentation & Manuals (write in `docs/` + `README.md`)
Tone requirement: **clear, practical, honest, user-friendly — do NOT make it sound like an advertisement.** Explain real guardrails, trade-offs, and pitfalls plainly.

1. **User-Friendly Overview (`README.md` / `docs/overview.md`)**
   - What AA Costume Maker is, who it's for, and how the workflow works (Blender N-panel → `costume.json` → `aacm` CLI → 1.2 test client & AAClassic 3.5 handoff).
   - Core features and practical advantages (no `rc.exe`, MikkTSpace tangents, automatic normal/specular generation with full manual override, automatic LODs, bone-name weight transfer, 1.2 + AAClassic cross-target translation, browseable 212-costume donor library, automatic heel heights & material matching).
   - **Guardrails & pitfalls explained honestly:**
     - Full-body `sk_*` costumes (slot 31, Cosplay) only; separate pieces/capes/custom skeletons are out of scope.
     - 16-bit vertex limit (65,535 render verts after UV/normal splits), max 4 bone weights per vertex, `Bip01` root bone never weighted.
     - Same-gender-only UV/weight/Auto-Fit transfer (D7) — female and male sheets have different UV layouts and race skeletons differ in bone ordering.
     - Specular split vs colour mode (D6): `Illum` with `%SPLIT_GLOSS_MAP` uses R=spec, G=reflection, B=shininess (`%GLOSSNESS_GLOSSZ`); `Cloth` is always colour mode. Maps are sampled as **sRGB** and should stay dark (median ~0.06) and desaturated because the engine adds diffuse tint (`X2CustomSpecularForActor`).
     - Normal maps `_ddn` are tangent-space **OpenGL / Y+** (Blender native), unit length with all 3 channels used by DXT1 (`%_RT_NORMAL_DXT1` does not reconstruct Z).
     - `Layeredmaterial` and Cloth dye masks are AAClassic-only (auto-converted on 1.2 with warning, or blocked in Strict Mode, D9).
     - `Humanskin` slot is locked and automatically replaced with each race's skin block (including Ferre's double skin+fur slot); optional for fully covered costumes (D10).
     - Custom IDs must stay ≥ `9,000,000` (D11), non-temperable by default (`item_cap_scale_forbids`).
     - Server restart required when DB rows change (`compact.sqlite3`), NOT when only textures/meshes change (`Textures/Meshes Only`).

2. **Technical Documentation (`docs/technical.md`)**
   - Architecture diagram (Mermaid): Blender Add-on (`addon/aa_costume_maker/`) → `costume.json` → `aacm` CLI (`src/aacm/`) → C# `paktool` (AAPak, journaled writes) → 1.2 `game_pak` + `compact.sqlite3` & AAClassic 3.5 handoff folder.
   - Design decisions D1–D11 (source: `docs/project-plan.md`).
   - `.chr` Pathway B patching (`0x745`, `CompiledBones 0x801`, `IntSkinVertices 0x801`, `MtlName 0x800`, LOD1/LOD2 without bone list, D3 base-skeleton bone extension).
   - Texture & DDS specs (source: `docs/spec-normal-specular.md`): `_df` 2048×1024 BC1 1-bit alpha, `_ddn` 2048×1024 BC1 9 renormalised mips, `_sp` 1024×512 BC1 sRGB 8 mips, UI icon 40×40 BC3.
   - `.mtl` XML generation, `.ext` GenMask flag tables, 1.2 ↔ aac35 shader/bone translation.
   - 1.2 database schema (8 tables: `icons`, `armor_assets`, `item_assets`, `item_armor_assets`, `items`, `item_armors`, `item_cap_scale_forbids`, `localized_texts`) & AAClassic neutral JSON/CSV export.
   - Complete `costume.json` schema and `aacm` CLI command reference (every subcommand & flag in `src/aacm/cli.py`).

3. **OS-Specific Installation Guides (`docs/install-windows.md`, `docs/install-linux.md`, `docs/install-macos.md`)**
   - Cover both **precompiled release** install (unzip release + install Blender add-on zip + configure `aacm.local.json` / Add-on Preferences) and **from-source** install (Python ≥ 3.11, `.venv`, `pip install -e .`, .NET 10 SDK for `paktool`).
   - Include exact Blender add-on install paths & preferences for each OS:
     - **Windows:** `%APPDATA%\Blender Foundation\Blender\<ver>\scripts\addons\` (or Edit → Preferences → Add-ons → Install from Disk), `aacm.exe` / `paktool.exe` paths, PowerShell commands, antivirus/SmartScreen note for unsigned local binaries.
     - **Linux:** `~/.config/blender/<ver>/scripts/addons/`, symlink or zip install, `chmod +x` on precompiled binaries, MariaDB / `run-server.sh` / `run-client.sh` notes for local 1.2 testing.
     - **macOS:** `~/Library/Application Support/Blender/<ver>/scripts/addons/`, Gatekeeper quarantine removal (`xattr -dr com.apple.quarantine`) for unsigned binaries, Apple Silicon (`osx-arm64`) vs Intel (`osx-x64`), note that macOS is authoring + AAClassic handoff (Windows/Wine needed for running the 1.2 game client).

4. **Complete Button-by-Button Reference Manual (`docs/manual-ui-reference.md`)**
   - Document **every single sub-panel, field, toggle, list, and button** in the **AA Costume** N-panel (`addon/aa_costume_maker/panels.py` + `props.py` + all `*_ops.py`):
     1. **Add-on Preferences** (`aacm_executable`, `refs_dir`)
     2. **Project & Metadata** (`New Costume` with auto-slug & auto-ID, `Open`, `Save`, `Reload`, `Donor Browser (AAClassic)` with search + `Load All AAClassic Costumes` + `Extract & Auto-Fill Selected`, `Costume Code`, `Item Name`, `Description`, `1.2` / `AAClassic 3.5` targets, `Non-Temperable`, `Strict 1.2 Mode`, collapsible `IDs`, collapsible `LODs & Extras`, `Auto-Sync`, `CLI`)
     3. **Scene & Rig Locks** (`Load Nude + Rig`, `+ Donor Mesh`, `Enforce Scene Locks`, `Show/Hide Heel Floor Plane`, `Pose Test` (`Bind`, `Run`, `Sit`, `Arms Up`, `Rope Swing`), `Rope Bones` list + `Refresh` + `Add`)
     4. **Variants** (12-variant matrix with status dots `ready`/`warning`/`error`/`empty`, `Load Variant`, `Save Mesh`, `Auto-Fit All Same-Gender`, `Batch Save`, per-variant `Heel Height (m)` + `Auto-Measure Heel` ruler button, `Donor`, `Mesh`, `LOD1`, `LOD2`, `Transfer from Master (D7)`)
     5. **Materials & Textures** (`Female`/`Male` switch, `Diffuse (_df)` with alpha cut-out auto-detect, `Icon (40x40)` + `Render 40x40 Icon` button, `Template .mtl`, `Dye Mask`, `Material Slots` list + `+`/`-` + `Load .mtl` + `Write .mtl` + `Sync Mesh`, restricted shader dropdown, D6 `Split Specular (R/G/B)` & `Per-Pixel Shininess (B)`, `Shininess`, `Specular Level`, `Alpha Test`, `Double Sided`, `Normal Multiplier`, `Preset` (`cloth`/`leather`/`metal`/`skin`) + specular sliders, collapsible `Normal Map (_ddn) Layers`, collapsible `Specular (_sp) Bypass & Override`, `ArcheAge Viewport Preview` with `Fast Half-Res Preview` + `Apply Shader` + `Generate Maps + Preview`, `Paint & Bake Helpers` with `Paint Regions` + `Bake High-Poly`)
     6. **Pre-flight Checks** (`Run Pre-flight`, `E / F / W` counters, issue list with per-issue `Select` and `Fix` buttons)
     7. **Build & Release** (`Release Output`, `Fast Test (Skip LODs)`, `Textures/Meshes Only (Skip DB)`, `Auto-Save Active Mesh on Build`, `Auto-Render Missing Icon`, `Test on 1.2`, `Export Release`, live build status box, `Copy /item add self <id>`, `1.2 Pak` status badge + refresh, `Restore 1.2 Pak & DB`)

5. **Two Complete Step-by-Step Artist Guides**
   - **Guide 1: Modifying / Retexturing an Existing Costume (`docs/guide-retexture-and-modify.md`)**
     - Exact button-by-button walkthrough from **New Costume** → **Donor Browser** (searching by English name or `sk_*` code, e.g. Witchcraft Disciple / `sk_library001`) → **Extract & Auto-Fill Selected** (explaining what gets auto-configured: heels, `detail`, `type_id`, material sliders, single-gender disabling) → swapping diffuse texture (with UV tips, alpha cut-out tips, creative direction for palette/material contrast) → tuning material presets & normal/specular sliders with **Fast Half-Res Preview** → **Paint Regions** for multi-material zones → **Pose Test** & **Pre-flight** → **Fast Test (Skip LODs)** → **Textures/Meshes Only** iteration loop → final **Test on 1.2** & **Export Release**.
   - **Guide 2: Beginner's Guide — Making a Costume from Scratch (`docs/guide-from-scratch.md`)**
     - Detailed beginner-friendly walkthrough covering creative direction (silhouette, budget 6,000–9,500 tris, material breakup between cloth/leather/metal, deciding where skin is exposed vs covered per D10, planning rope-bone flow for skirts/capes/ribbons).
     - Exact buttons: **New Costume** → **Load Nude + Rig** → modeling around the locked nude reference (never moving/unlocking the rig, keeping `Bip01` unweighted, heel height & **Show Heel Floor Plane** + **Auto-Measure Heel**) → UV unwrapping on a single `UVMap` (`2:1` aspect ratio `2048×1024`) → material slot setup (restricted shaders, D6 split vs colour, locked `Humanskin` slot) → high-poly sculpt + **Bake High-Poly** → painting diffuse + **Paint Regions** → weight painting + **Rope Bones** picker + **Pose Test** (`Run`/`Sit`/`Arms Up`/`Rope Swing`) → **Save Mesh** → **Auto-Fit All Same-Gender** (D7) + polish per race → **Render 40×40 Icon** → **Run Pre-flight** (`Select`/`Fix`) → **Test on 1.2** & **Export Release** (with guardrails, common mistakes, and tips & tricks throughout).

---

### Part B — Clean GitHub Repository + Precompiled Releases for Windows, Linux, macOS

1. **Sanitize & Prepare Repo:**
   - Verify `.gitignore` excludes: `.venv/`, `refs/`, `out/`, `aacm.local.json`, `*.bak`, `*.aacm-bak`, `__pycache__/`, `*.egg-info/`, `dist/`, `build/`, `tools/paktool/bin/`, `tools/paktool/obj/`.
   - **Check hardcoded local paths** before publishing:
     - `src/aacm/cli.py` (`DEFAULT_12_DB_PATHS`)
     - `src/aacm/donors.py` (`DEFAULT_12_CLIENT_DB`)
     - `addon/aa_costume_maker/wizard_ops.py` (`DEFAULT_ICONS_DIR`)
     - Make those read from `aacm.local.json` (`db_paths`, `icons_dir`) with empty/platform-safe defaults instead of `/home/milanvl/...`!
   - **Check `tools/paktool/*.csproj`:** currently has `<ProjectReference Include="../../../server/AAEmu.Commons/AAEmu.Commons.csproj" />`. Document this cleanly (or vendor minimal build instructions) and compile self-contained `paktool` binaries before creating the release!
2. **Build Precompiled Bundles for 3 OSes (`win-x64`, `linux-x64`, `osx-arm64` / `osx-x64`):**
   - **C# `paktool`:** `dotnet publish tools/paktool/paktool.csproj -c Release -r <rid> --self-contained true -p:PublishSingleFile=true -o dist/paktool-<rid>/` (check which .NET runtime packs are installed; `dotnet publish` cross-compiles all 3 OSes from Linux cleanly!).
   - **Python `aacm` + Blender Add-on:**
     - Package `aa_costume_maker.zip` (installable directly via Blender's *Install from Disk*) — works identically on Windows, Linux, and macOS!
     - Package per-OS release archives (`aacm-<version>-<os>.zip` / `.tar.gz`) containing `aa_costume_maker.zip`, the OS-specific precompiled `paktool` binary, Python wheel (`aacm-*.whl` or PyInstaller binary if available — note PyInstaller can build native Linux binary here, and note clearly if Windows/macOS `aacm` uses a wheel/venv or GitHub Actions CI matrix to produce native `aacm.exe` / macOS binary!).
     - Even better: add a `.github/workflows/release.yml` workflow that builds native `aacm` (PyInstaller) + `paktool` (`dotnet publish`) + `aa_costume_maker.zip` for **Windows, Linux, and macOS** on every git tag!
3. **Create Private GitHub Repo & Upload Release:**
   - Check `gh auth status` (if authenticated, create the private repo with `gh repo create --private`, push, and attach precompiled release artifacts via `gh release create`). If `gh` isn't logged in, ask the user to authenticate or confirm the repo name before pushing.

---

## 3. Complete Codebase Map for Reference

### Core Python (`src/aacm/`)
- `cli.py` — CLI entry point: `refs build|check`, `chr info|check|shift`, `build`, `project init`, `validate`, `release`, `patch-12`, `restore-12`, `export-aac`, `skeleton-info`, `preview-maps`, `pak-status`, `next-id`, `donors list|extract|heels|metadata`.
- `donors.py` — 212-costume AAClassic catalog (`donors.json`), 1.2 DB metadata (English names, heels, `detail`, `type_id`, `skin_kind_id`), geometric `.chr` heel measurement, `_ddn`/`_sp` material analysis, on-demand pak extractor.
- `project.py` — `CostumeProject` schema (`costume.json`), `non_temperable` default `True`, IDs floor `9,000,000`.
- `validate.py` — 3-level pre-flight validator (`ERROR`, `AUTOFIX`, `WARNING`) + Markdown/JSON `RunReport`.
- `profiles.py` — `1.2` (8 variants) and `aac35` (12 variants) profiles, base skeletons, AAC-only bone remap.
- `package.py` — `build_release`, `patch_12_pak`, `package_aaclassic_folder`.
- `db12.py` — 8-table 1.2 SQLite/SQL adapter (with `char_gender_id`, `item_cap_scale_forbids`, idempotent `DELETE`+`INSERT`, `.aacm-bak` backups, neutral JSON/CSV).
- `mtl.py`, `normalgen.py`, `specgen.py`, `regions.py`, `dds.py`, `extras.py`, `lod.py`, `build.py`, `skeleton.py`, `chr.py`, `chunkfile.py`, `chunks.py`, `meshdata.py`, `exportdata.py`, `pak.py`, `config.py`, `refs.py`, `targets.py`.

### Blender Add-on (`addon/aa_costume_maker/`)
- `__init__.py` — `bl_info`, `AACMAddonPreferences`, registration of all modules.
- `cli_bridge.py` — Thin subprocess wrapper calling `aacm` CLI (`run_aacm`, `spawn_aacm` for modal `Popen`).
- `props.py` — All `PropertyGroup`s, two-way sync callbacks, alpha cut-out auto-detection, live heel plane update.
- `sync.py` — Two-way JSON sync between `Scene.aacm` and `costume.json`.
- `panels.py` — `"AA Costume"` N-panel (6 sub-panels) + `New Costume` (auto-slug + auto-ID).
- `scene_ops.py` — Locked nude reference, locked base armature (`Bip01` deform off), root weight strip, locked skin slot.
- `variant_ops.py` — 12-variant matrix with status dots, `Load Variant`, `Save Mesh`, `Transfer from Master (D7)`, `Auto-Measure Heel`.
- `autofit_ops.py` — LBS bone-retarget Same-Gender Auto-Fit across races (D7) + `Batch Save`.
- `wizard_ops.py` — Searchable 212-costume AAClassic Donor Browser + `Extract & Auto-Fill Selected` (heels, `detail`, `type_id`, `skin_kind_id`, analyzed `_ddn`/`_sp` presets, single-gender disabling).
- `material_ops.py` — Restricted shader slots, D6 split/colour switch, `.mtl` XML read/write, mesh slot sync.
- `preview_shader.py` — ArcheAge Blinn-Phong viewport shader (split/colour gloss, sRGB `_sp`, Y+ `_ddn`, alpha cut-out, half-res fast preview).
- `icon_ops.py` — One-click `Render 40×40 Icon` studio snapshot.
- `pose_ops.py` — 5 non-destructive pose presets (`BIND`, `RUN`, `SIT`, `ARMS_UP`, `ROPE_SWING`).
- `paint_bake_ops.py` — `Paint Material Regions` (2048×1024 ID map + 5-swatch palette) & `Bake High-Poly -> _ddn`.
- `preflight_ops.py` — Live pre-flight drawer (`Select`/`Fix`), heel floor-plane, rope bone picker.
- `release_ops.py` — Non-blocking modal `Test on 1.2` & `Export Release`, `Fast Test (Skip LODs)`, `Textures/Meshes Only`, auto-save mesh, auto-render missing icon, pak status badge, `Copy /item add self <id>`, `Restore 1.2 Pak & DB`.

### Key Existing Docs to Read First
1. `docs/project-plan.md` — Design decisions D1–D11 and progress log.
2. `docs/spec-normal-specular.md` — Shader-verified `_ddn` / `_sp` rules and measurements.
3. `addon/aa_costume_maker/panels.py` — Exact UI labels and layout of every button.
