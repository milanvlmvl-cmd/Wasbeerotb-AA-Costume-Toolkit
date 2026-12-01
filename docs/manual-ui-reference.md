# AA Costume Maker — Complete UI Reference Manual

This manual documents every preference, workflow mode, sub-panel, field, toggle, list, and button in the **AA Costume** N-panel (`View3D → Press N → AA Costume`).

---

## 0. Add-on Preferences & Launch Behavior

Location: **Edit → Preferences → Add-ons → Object: AA Costume Maker**

| Control | Type | What It Does |
| --- | --- | --- |
| **Open AA Costume Studio on Launch** | Checkbox *(default ON)* | Automatically opens the clean **AA Costume** sidebar in **Material Preview** mode on Blender startup and displays the ArcheAge Costume **Mode Picker** once configured (or a 1-click **Quick Setup** card on first run). |
| **aacm CLI Executable** | File Path | Full path to the `aacm` CLI binary (`aacm.exe`, `.venv/bin/aacm`, etc.). Leave blank to auto-detect from `$AACM_BIN`, `<repo>/.venv/bin/aacm`, or system `PATH`. |
| **Reference Library Folder** | Directory Path | Path to the extracted `refs/` directory containing `1.2/` and/or `aac35/`. Leave blank to auto-detect from `aacm.local.json` (`refs_dir`) or `<repo>/refs`. |

### Workflow Modes & Native Drag-and-Drop (v0.6+)
- **Start Screen (`START`):** Shown automatically on launch once configured — big buttons for **Modify / Retexture Costume**, **Create Costume From Scratch**, and **Open Existing Project (`costume.json`)**.
- **Modify / Retexture (`MODIFY` — SH Studio style):** 4 clean numbered steps:
  1. **Pick a Costume** — searchable 212-costume Donor Browser with 40×40 icon thumbnails and non-blocking **Load Selected Costume** (auto-creates `~/AA_Costumes/<slug>/` if no project is open).
  2. **Remove Parts & UV View** — **Mesh Parts** checklist (`Scan Parts`, click any part to highlight it on the 3D model, uncheck its eye icon to hide/remove it non-destructively on export, **Restore All**, **Clear Highlight**, and **Open/Close UV Map View**).
  3. **Texture & Material Look** — drag-and-drop PNG/DDS directly onto the 3D Viewport, live inline thumbnails for **Diffuse / Normal / Specular / Icon**, 3 big **Material Finish** buttons (**Cloth / Leather / Metal**), **Shininess / Normal Depth / Heel Height** sliders, debounced live 3D preview, and **Quick Pose Check** (**Stand / Run / Sit**).
  4. **Fit Races & Export** — **Apply to All Same-Gender Races**, **Render 40×40 Icon**, **Check**, **Test In-Game (1.2)** (`Quick Test` & `Textures/Meshes Only`), **Export for AAClassic & 1.2**, **Copy Spawn Command**, and **Restore Stock 1.2 Pak & DB**.
- **Create Costume From Scratch (`SCRATCH`):** 6 structured steps (**Reference Body & Rig** → **Model Health & UVs** with live triangle budget & **Check Normals** → **Materials, Paint & Bake** with live thumbnails → **Rigging & Rope Physics** with 1-click **Auto-Copy Body Weights from Nude** → **Fit All Races** → **Pre-flight & Export**).
- **Classic (`CLASSIC`):** Shows all original 6 sub-panels documented in detail below.
- **Configuration & Advanced (`AACM_PT_config`, collapsed by default):** Mode switcher, **Clean Studio View** / **Full Blender UI**, **Auto-Preview on Texture / Slider Change**, **Re-run Pak / Refs Setup**, and opt-in power-user toggles for IDs, `.mtl`/normal/specular bypass layers, LODs/extras, and CLI diagnostics.
- **Drag-and-Drop (`bpy.types.FileHandler`, Blender 4.1+):** Drop `.png`/`.dds`/`.tga` onto the 3D Viewport to apply as Diffuse and refresh live preview; drop `.chr`/`.npz` to import into `AA Costume`; drop `costume.json` to open a project.

---

## 1. Project & Metadata (`AACM_PT_project`)

Manages `costume.json`, donor browsing, item metadata, target selection, custom IDs, and LOD/extras configuration.

### Top Bar & Project File
| Control | What It Does |
| --- | --- |
| **New Costume** | Opens a dialog to create a new costume project directory (`meshes/`, `textures/`, `materials/`) and `costume.json`:<br>• **Project Directory:** Folder to create.<br>• **Item Name:** In-game item name; automatically generates a valid **Costume Code** slug (e.g. `Forest Spirit` → `sk_forest_spirit001`).<br>• **Costume Code:** Lowercase `sk_*` code used for all `.chr`/`.mtl`/`.dds` filenames.<br>• **Description:** In-game tooltip description.<br>• **Auto-Assign Free ID (>= 9,000,000):** Queries `aacm next-id` against your 1.2 DB and assigns the next collision-free block of 16 IDs.<br>• **Start from Donor (optional):** Leave blank for an empty scratch project, or enter a code like `sk_library001` to auto-fill heels, `.mtl`, material slots, and meshes immediately. |
| **Open** | Opens a file picker to load an existing `costume.json` into the panel (populates all fields, variants, and material slots). |
| **`costume.json` path field** *(shown when a project is open)* | Displays the currently loaded `costume.json` path. |
| **Save** *(checkmark icon)* | Manually writes all panel settings to `costume.json`. |
| **Reload** *(refresh icon)* | Discards unsaved panel changes and reloads `costume.json` from disk. |

### Donor Browser (AAClassic) *(collapsible)*
| Control | What It Does |
| --- | --- |
| **Donor Browser** header | Expands/collapses the searchable 212-costume AAClassic catalog (`donors.json`). |
| **Search box** *(magnifying glass)* | Filters the list live by English display name (e.g. `Witchcraft`) or internal `sk_*` code (e.g. `sk_library001`). |
| **Refresh** *(refresh icon)* / **Load All AAClassic Costumes** | Calls `aacm donors list` to load the catalog (showing each costume's name/code, variant count, and whether it is already extracted locally). |
| **Donor list** | Displays matching costumes; click one to select it. |
| **Extract & Auto-Fill Selected** | Extracts the selected donor's `.chr`, `.mtl`, and `.dds` files from `game_pak` (if not already cached in `refs/`) and auto-fills per-race heel heights, `detail` flags, `type_id`, `skin_kind_id`, template `.mtl`, material slots, analyzed normal/specular presets & sliders, starter meshes, and single-gender enablement. |

### Core Metadata & Targets
| Control | What It Does |
| --- | --- |
| **Costume Code** | Internal `sk_*` identifier (lowercase letters, digits, underscores only). Used in every output filename and `.chr` `MtlName` chunk. |
| **Item Name** | Display name shown in-game (written to `items` and `localized_texts`). |
| **Description** | Tooltip description shown in-game. |
| **1.2** *(toggle)* | Include ArcheAge 1.2 (8 variants) in validation and **Export Release**. |
| **AAClassic 3.5** *(toggle)* | Include AAClassic 3.5 (12 variants) in validation and **Export Release**. |
| **Non-Temperable** *(checkbox, default ON)* | Writes `item_cap_scale_forbids` and sets `base_enchantable='f'` so the costume does not display "Tempering Available" in tooltips. |
| **Strict 1.2 Mode** *(checkbox, default OFF)* | When ON, AAClassic-only shader features (`Layeredmaterial`, Cloth dye masks, AAC-only flags) become blocking errors on 1.2 builds instead of auto-converting with a warning (Decision D9). |

### IDs *(collapsible, default collapsed)*
All custom IDs must be ≥ `9,000,000` (Decision D11).
| Control | What It Does |
| --- | --- |
| **Item ID** | `items.id` (used in `/item add self <id>`). |
| **Armor Asset ID** | `armor_assets.id` (links the item to its variant meshes). |
| **Female Icon ID** | `icons.id` for the female 40×40 UI icon. |
| **Male Icon ID** | `icons.id` for the male 40×40 UI icon. |
| **Item Asset Start ID** | Starting `item_assets.id`; each enabled variant consumes consecutive IDs starting here. |

### LODs & Extras *(collapsible, default collapsed)*
| Control | What It Does |
| --- | --- |
| **Generate LOD1/LOD2** | Enables automatic LOD1 and LOD2 decimation during release builds. |
| **LOD1 Ratio** *(default `0.60`)* | Target triangle ratio for LOD1 (`0.10`–`0.95`). |
| **LOD2 Ratio** *(default `0.30`)* | Target triangle ratio for LOD2 (`0.05`–`0.80`). |
| **Dyeing Variant** | Generates optional `_dyeing` `.cdf` / `.mtl` extras. |
| **Hood Variant** | Generates optional `_h` hood/alt-mesh `.cdf` extras. |

### Footer
| Control | What It Does |
| --- | --- |
| **Auto-Sync costume.json** *(default ON)* | Automatically saves `costume.json` whenever you change a setting in any panel. |
| **CLI** | Runs `aacm --version` to verify the CLI subprocess is reachable and prints the result in the status line. |
| **Status line** | Displays the last operation summary (e.g. `Created sk_forest_spirit001 (ID 9000010)`). |

---

## 2. Scene & Rig Locks (`AACM_PT_scene_rig`)

Sets up the locked reference skeleton and nude body, previews heel heights, tests deformations with poses, and adds base-skeleton rope bones.

| Control | What It Does |
| --- | --- |
| **Active Variant** label | Shows the variant currently loaded in the scene (e.g. `nu_f`). |
| **Load Nude + Rig** | Creates the `AA Reference` collection containing the active variant's **locked nude reference mesh** and **locked base skeleton armature** (transforms locked, selection disabled, `Bip01` root bone `use_deform = False`). Does not import a donor mesh. |
| **+ Donor Mesh** | Same as **Load Nude + Rig**, plus imports the variant's donor costume mesh into the `AA Costume` collection with `Bip01` root weights stripped and a locked `Humanskin` slot ensured. |
| **Enforce Scene Locks** | Re-applies all safety locks to the scene: locks transforms/selection on the nude reference and armature, disables deform on `Bip01`, strips any `Bip01` vertex weights from the costume mesh, and ensures the locked `Humanskin` slot flag. |
| **Show Heel Floor Plane** / **Hide Heel Floor Plane** | Toggles a flat floor reference plane (`AACM_HeelFloorPlane`) at `z = -heel_offset_height` for the active variant so you can visually align heels/soles against the ground. Updates live as you drag **Heel Height (m)**. |
| **Pose Test (Non-Destructive)** — **Bind**, **Run**, **Sit**, **Arms Up**, **Rope Swing** | Applies test poses to the locked reference armature so you can inspect skinning, joint deformation, clipping, and rope-bone swing in the viewport. **Non-destructive:** `Save Mesh` always exports the exact bind pose regardless of the active test pose. Click **Bind** to return to the rest pose. |
| **Rope Bones** list + **Refresh** | Queries `aacm skeleton-info` for the active variant's base skeleton and lists all rope/cloth/skirt bones (e.g. `ropeRobe03_01`), indicating whether each bone is already in the donor or will be auto-added from the base skeleton during build (Decision D3). |
| **Add** *(per-row button in Rope Bones list)* | Adds a vertex group with that exact bone name to the active costume mesh so you can immediately weight-paint skirt/ribbon vertices to it. |

---

## 3. Variants (`AACM_PT_variants`)

Manages all 12 race/gender variants (8 in 1.2 + Dwarf/Warborn in AAClassic 3.5).

### Variant Matrix & Bulk Actions
| Control | What It Does |
| --- | --- |
| **12-Variant List** | Shows every variant (`nu_f` through `wa_m`) with an **Enabled** checkbox and a colour status dot:<br>• **Green (`ready`):** Mesh file exists and has no blocking errors or warnings.<br>• **Yellow (`warning`):** Mesh exists, but Pre-flight reported a warning or auto-fix for this variant.<br>• **Red (`error`):** Pre-flight reported a blocking error for this variant.<br>• **Empty dot (`empty`):** No mesh file assigned/found on disk yet. |
| **Load Variant** | Switches the active variant to the selected row, loads its locked nude reference + base rig, and imports its assigned `.npz` or `.chr` mesh (or falls back to the donor `.chr` if no mesh is assigned yet). |
| **Save Mesh** | Exports the active costume mesh in the viewport to `meshes/<variant>.npz` (triangulated, split at UV/normal seams, MikkTSpace tangents, top-4 normalized weights, bind pose) and links it to the variant row. |
| **Auto-Fit All Same-Gender** | Takes the active variant's mesh (e.g. `nu_f`) and retargets it onto all other enabled same-gender races (`el_f`, `ha_f`, `fe_f`, `dw_f`, `wa_f`) using Linear Blend Skinning (LBS) bind-pose bone retargeting. Preserves UVs and material slots, remaps weights strictly by bone name (Decision D7), and writes each variant's `.npz`. Blocks cross-gender transfer. |
| **Batch Save** | Exports all costume mesh objects currently present in the scene for enabled variants in one click. |

### Selected Variant Details
| Control | What It Does |
| --- | --- |
| **Heel Height (m)** | Sets `item_assets.heel_offset_height` in metres (e.g. `0.090` = 9 cm). Moves the **Heel Floor Plane** live when visible. |
| **Auto-Measure Heel** *(ruler icon next to Heel Height)* | Measures the lowest vertex Z of the active variant's mesh relative to the nude foot sole and fills in **Heel Height (m)** automatically. |
| **Donor** | Donor costume code (default `sk_library001`) whose `.chr` skeleton/metadata is patched for this variant (Pathway B). |
| **Mesh (.npz/.chr)** | Path to this variant's exported `.npz` or source `.chr` mesh. |
| **Custom LOD1** | Optional custom `.npz`/`.chr` mesh to use instead of automatic 60% decimation. |
| **Custom LOD2** | Optional custom `.npz`/`.chr` mesh to use instead of automatic 30% decimation. |
| **Transfer from `nu_<g>` (D7)** *(shown on non-Nuian variants)* | Transfers weights (by bone name) and UVs from the same-gender Nuian master mesh (`nu_f` or `nu_m`) onto the selected variant. Enforces Decision D7 (same gender only). |

---

## 4. Materials & Textures (`AACM_PT_materials`)

Configures per-gender textures, `.mtl` material slots, normal/specular map generation, viewport preview, and paint/bake helpers.

### Gender Switch & Texture Inputs
| Control | What It Does |
| --- | --- |
| **Female / Male** *(expanded toggle)* | Switches all controls below between female (`f`) and male (`m`) material/texture sheets. |
| **Diffuse (`_df`)** | Path to the diffuse texture (PNG or DDS, `2048×1024`). Selecting a file **auto-detects alpha cut-out** (any pixel with alpha < 250) and automatically sets `Alpha Test` to `0.5` (if cut-out) or `0.0` (if opaque) on non-skin slots. |
| **Icon (40x40)** | Path to the 40×40 UI icon PNG or DDS. |
| **Render 40×40 Icon** *(camera icon next to Icon)* | Renders a framed studio snapshot of the active costume mesh in the viewport as a 40×40 PNG and wires it straight into the **Icon (40x40)** field. |
| **Template `.mtl`** | Path to the base CryEngine `.mtl` XML file for this gender (race skin blocks are injected automatically on build). |
| **Dye Mask** | Optional channel-packed dye mask texture for `_dyeing` variants (Cloth dye masks are AAClassic-only per D9). |

### Material Slots
| Control | What It Does |
| --- | --- |
| **Material Slots list** + **`+`** / **`-`** | Lists the costume's submaterials in exact index order (must match mesh material slots). **`+`** adds a new slot; **`-`** removes the selected slot (refuses to delete a locked `Humanskin` slot unless unlocked). |
| **Load `.mtl`** | Reads submaterials, shaders, GenMask split/colour flags, shininess, specular level, alpha test, and double-sided flags from **Template `.mtl`** into the list. |
| **Write `.mtl`** | Writes the current Material Slots list back out to **Template `.mtl`** with exact CryEngine GenMask bits. |
| **Sync Mesh** | Synchronizes the active Blender costume mesh's material slots to match the list order and names. |

### Selected Material Slot Editor
*(If the selected slot is a locked `Humanskin` slot, it displays `<name> (Locked Humanskin Slot)` and is read-only — race skin blocks are substituted automatically at build time.)*

| Control | What It Does |
| --- | --- |
| **Slot Name** | Submaterial name (e.g. `cos`, `cos2`, `metal`). |
| **Shader** | Restricted to valid ArcheAge costume shaders: `Illum`, `Cloth`, `Glass`, `Cut`, `Layeredmaterial (AAC)`, `Humanskin (Locked)`. |
| **Split Specular (R/G/B)** | Decision D6: Sets `%SPLIT_GLOSS_MAP` (`0x8`) so `_sp` packs `R=spec`, `G=reflection`, `B=shininess`. Automatically disabled on `Cloth` (always colour mode). |
| **Per-Pixel Shininess (B)** *(shown when Split Specular is ON)* | Sets `%GLOSSNESS_GLOSSZ` (`0x800000000`) so the `_sp` blue channel multiplies the material's `Shininess`. |
| **Shininess** (`1.0`–`255.0`, default `32.0`) | CryEngine Blinn-Phong specular exponent. |
| **Specular Level** (`0.0`–`5.0`, default `1.0`) | Overall specular multiplier in the `.mtl`. |
| **Alpha Test** (`0.0`–`1.0`, default `0.5`) | Hard alpha cut-out threshold (`0.0` = disabled/opaque; `0.5`–`0.63` = cut-out lace/fringe). |
| **Double Sided** | Renders both front and back faces (use for thin capes, skirts, collars, or lace). |
| **Normal Multiplier** (`0.0`–`3.0`, default `1.0`) | Scales generated normal strength for this slot's UV region. |
| **Preset** (`Cloth` / `Leather` / `Metal` / `Skin`) | Loads tested default specular sliders for that material type (`Cloth`: base `0.04`, diffuse `0.3`, shininess `0.2`; `Leather`: `0.08`/`0.5`/`0.1`/`0.4`; `Metal`: `0.30`/`0.6`/`0.6`/`0.9`; `Skin`: all `0.0`). |
| **Base Level** (`0.0`–`1.0`) | Constant sRGB specular floor. Keep dark (~`0.04`–`0.08` for fabric/leather). |
| **Diffuse Contrib** (`0.0`–`2.0`) | Amount of desaturated diffuse luminance added to specular. |
| **Contrast / Gamma** (`0.1`–`4.0`, default `1.0`) | Gamma curve applied to the diffuse contribution. |
| **Cavity Darkening** (`0.0`–`2.0`, default `0.5`) | Darkens creases using curvature derived from the generated normal map. |
| **Colour Tint** (`0.0`–`1.0`, default `0.0`) | Blends diffuse hue into `_sp`. Leave at `0.0` unless intentionally tinting (the engine already tints via `X2CustomSpecularForActor`). |
| **Reflection (G)** *(Split mode only)* | Environment-map reflection strength written to `_sp` green channel (`0.0` cloth, `0.1` leather, `0.6` metal). |
| **Shininess (B)** *(Split mode only)* | Per-pixel shininess multiplier written to `_sp` blue channel (`0.2` cloth, `0.4` leather, `0.9` metal). |

### Normal Map (`_ddn`) Layers *(collapsible)*
| Control | What It Does |
| --- | --- |
| **Bypass `_ddn`** | Supply a hand-made normal map (PNG/DDS). Skips all generated layers below; only validates, normalises, pads, and encodes. Reveals **Flip Green (DX→GL)** (tick for DirectX Y- maps) and **Bypass Strength** (`0.0`–`3.0`). |
| **Bake Layer** + **Baked Normal** + **Str** | Enables and scales a high-poly → low-poly tangent-space normal bake (populated automatically by **Bake High-Poly**). |
| **Height Layer** + **Height Map** + **Strength** / **Blur** / **Invert** | Converts a painted greyscale height map to tangent-space normals via Sobel/Scharr. |
| **Diffuse Detail** + **Fine / Medium / Large / Strength / Ignore Colour Edges / Pre-Blur / Contrast / Invert** | Extracts subtle weave/stitching normals from diffuse luma. **Ignore Colour Edges** (default `0.7`) suppresses false bevels along printed patterns and colour boundaries. |
| **Override Mask** + **Override PNG** + **Opac** | Paintable mask to flatten printed emblems or boost specific areas. |

### Specular (`_sp`) Bypass & Override *(collapsible)*
| Control | What It Does |
| --- | --- |
| **Bypass `_sp`** | Supply a hand-made `_sp` map (PNG/DDS), skipping specular generation. |
| **Override PNG** + **Mode** (`Normal`/`Add`/`Multiply`) + **Opacity** | Composites a painted specular override image over the generated `_sp`. |
| **Full Res 2048x1024** | Encodes `_sp` at full `2048×1024` instead of the stock `1024×512` (larger file, sharper tiny trims). |

### ArcheAge Viewport Preview
| Control | What It Does |
| --- | --- |
| **Fast Half-Res Preview** *(default ON)* | Generates `1024×512` preview maps (~1 s) for rapid interactive slider tuning. Final builds always use full resolution. |
| **Apply Shader** | Builds and assigns the ArcheAge Blinn-Phong preview node tree to the active costume mesh using currently cached preview maps. |
| **Generate Maps + Preview** | Runs `aacm preview-maps` to regenerate `_df`/`_ddn`/`_sp` PNGs from your current sliders and immediately updates the viewport preview shader. |

### Paint & Bake Helpers
| Control | What It Does |
| --- | --- |
| **Paint Regions** | Creates a `2048×1024` flat-colour Material-ID texture (`textures/material_id_<g>.png`) and populates the 5-swatch **AA Material Regions** brush palette (`cloth`, `leather`, `metal`, `gold_trim`, `skin_flat`) for Texture Paint mode. |
| **Bake High-Poly** | Runs a Cycles CPU tangent-space Y+ normal bake from a high-poly mesh onto the active costume mesh (with configurable **Cage Extrusion**, default `0.02 m`), saves the baked PNG, and wires it straight into **Normal Map (`_ddn`) Layers → Bake Layer**. |

---

## 5. Pre-flight Checks (`AACM_PT_preflight`)

Combines live Blender scene checks with `aacm validate --json` across three severity levels: **E** (blocking Errors), **F** (Auto-Fixes applied automatically on build), and **W** (advisory Warnings).

| Control | What It Does |
| --- | --- |
| **Run Pre-flight** | Inspects the active scene mesh (root weights, unweighted vertices, >4 weights/vert, unnormalised weights, unlocked armature) and runs `aacm validate` on `costume.json`. Updates the `E / F / W` counters, issue list, and Variant Matrix status dots. |
| **E / F / W counters** | Live counts of blocking Errors, Auto-Fixes, and Warnings. |
| **Issues list** | Displays each issue's level, check ID, scope (e.g. `nu_f`, `gender:f`, `1.2`), and message. |
| **Select** *(per-issue button, shown on vertex issues)* | Switches to Edit Mode and selects the exact offending vertices (e.g. unweighted vertices, >4 weights, or `Bip01`-weighted vertices) so you can inspect or repaint them immediately. |
| **Fix** *(per-issue button, shown on fixable issues)* | Automatically fixes the issue in one click (strips `Bip01` root weights, prunes/normalises vertex weights to top-4, re-locks the armature, or bumps IDs below `9,000,000`). |

---

## 6. Build & Release (`AACM_PT_release`)

Runs non-blocking builds (Blender stays responsive with live progress updates) to test on your local 1.2 client or export both targets.

| Control | What It Does |
| --- | --- |
| **Release Output** | Directory where build outputs (`1.2/`, `aac35/`, `aaclassic_handoff/`) are written. Defaults to `<project_dir>/release` if left blank. |
| **Fast Test (Skip LODs)** | Skips LOD1/LOD2 decimation during quick 1.2 look-dev (~5–8 s instead of ~60 s). Uncheck for final testing and releases. |
| **Textures/Meshes Only (Skip DB)** | Patches only `game_pak` without modifying `compact.sqlite3`. Use this when iterating on textures, materials, or meshes for an item ID that is already in your 1.2 DB — **no 1.2 server restart needed** (only restart the game client). |
| **Auto-Save Active Mesh on Build** *(default ON)* | Automatically runs **Save Mesh** for the active viewport costume before building so you never accidentally test stale geometry. |
| **Auto-Render Missing Icon** *(default ON)* | If the active gender has no icon set, automatically renders a 40×40 viewport snapshot before **Test on 1.2**. |
| **Test on 1.2** | Runs `aacm release --target 1.2` followed by `aacm patch-12` (journaled pak write + optional DB update). Shows live step progress in the status box below. |
| **Export Release** | Builds all enabled targets (`1.2` and/or `aac35`, always with full LODs unless disabled in **LODs & Extras**) and stages the AAClassic 3.5 admin handoff folder (`export-aac`). |
| **Build status box** | Displays live progress while running (`Ready`, step messages, or final build summary/error). |
| **Copy `/item add self <id>`** | Copies the exact GM spawn command for your costume's current `Item ID` to the clipboard. |
| **1.2 Pak** status badge + **Refresh** | Shows whether your local 1.2 `game_pak` is **Stock (clean)** (green) or **Patched (journal active)** (yellow). Click the refresh icon to re-check via `aacm pak-status`. |
| **Restore 1.2 Pak & DB** | Runs `aacm restore-12 --restore-db` to revert your local 1.2 `game_pak` byte-for-byte from its journal and restore `.aacm-bak` `compact.sqlite3` backups. *(Close the 1.2 game client before restoring.)* |
