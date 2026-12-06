# AA Costume Maker — Complete UI Reference Manual

This manual documents every preference, unified workflow panel, drawer, field, toggle, list, and button in the **AA Costume** N-panel (`View3D → Press N → AA Costume`).

---

## 0. Add-on Preferences & Unified Progressive-Disclosure UI

Location: **Edit → Preferences → Add-ons → Object: AA Costume Maker**

| Control | Type | What It Does |
| --- | --- | --- |
| **Open AA Costume Studio on Launch** | Checkbox *(default ON)* | Automatically opens the clean **AA Costume** sidebar in **Material Preview** mode on Blender startup while keeping the 3D Viewport mode header accessible for Edit/Sculpt/Paint modes. |
| **aacm CLI Executable** | File Path | Full path to the `aacm` CLI binary (`aacm.exe`, `.venv/bin/aacm`, etc.). Leave blank to auto-detect from `$AACM_BIN`, `<repo>/.venv/bin/aacm`, or system `PATH`. |
| **Reference Library Folder** | Directory Path | Path to the extracted `refs/` directory containing `1.2/` and/or `aac35/`. Leave blank to auto-detect from `aacm.local.json` (`refs_dir`) or `<tool_root>/refs`. |

### Unified 5-Stage Pipeline + Quick-Focus Presets (v0.7+)
All tools live in **one unified 5-stage pipeline** (+ a collapsed **Workspace & Setup** panel) using collapsible drawers so nothing is ever hidden behind separate modes:
1. **1 · Project & Source (`AACM_PT_project`)** — First-time Quick Setup (when needed), **Modify Donor** / **New From Scratch** / **Open** quick-start, searchable 212-costume Donor Browser, Item Name/Tooltip, targets, Female/Male toggle, 6-race preview bar, plus collapsible **Code/IDs**, **Extras**, and **Localization** drawers.
2. **2 · Mesh, Parts & Rigging (`AACM_PT_mesh_rig`)** — Live Model Health strip, **Mesh Parts** checklist (`Scan Parts`, live highlight, non-destructive eye-toggle removal persisted across race/gender switches, `Isolate`, `Invert`, `Restore All`), Nude Body & Hair-Cut volume toggles, UV Map side-by-side viewer & PNG export, Face Orientation check, 5-pose deformation check, and a collapsible **Modeling, Skin & Rope Physics** drawer (`Load Nude + Locked Rig`, `Import Mesh (.fbx/.obj/.glb/.chr/.npz)`, `Extract Exposed Skin`, `Join Meshes in AA Costume`, `Auto-Copy Body Weights`, `Apply Transforms`, `Enforce Locks`, and `Rope Bones` + `Add Chain`).
3. **3 · Materials & Look (`AACM_PT_materials`)** — Drag-and-drop PNG/DDS diffuse textures onto the 3D Viewport, **Open in 2D Editor** / **Reload**, 40×40 Icon snapshot, inline live thumbnails (**Diffuse / Normal / Specular / Regions / Icon**), Material Slots, 1-click **Cloth / Leather / Metal** finish presets (updating both `_sp` curves and live `.mtl` shader shininess/specular), guardrail warnings, Viewport Inspection channels & lighting, plus collapsible **Paint Regions & High-Poly Bake** and **Advanced Normal (`_ddn`) & Specular (`_sp`) Layers** drawers.
4. **4 · Race Variants & Heels (`AACM_PT_variants`)** — Active variant **Heel Height (m)** + **Auto-Measure Heel** + **Floor Plane**, **Hair / Head Visibility** preset, **Auto-Fit All Same-Gender Races**, **Save Active Mesh**, and a collapsible **All 12 Race Variants** matrix (per-race overrides, `Transfer from nu_<g> (D7)`, and `LOD Generation Ratios`).
5. **5 · Pre-flight & Release (`AACM_PT_release`)** — Live + CLI Pre-flight checks with **Auto-Fix Safe** (auto-re-saving disk `.npz` when fixing mesh faults), **Quick Test (`Skip LODs`)** & **Textures/Meshes Only**, **Test In-Game (1.2)**, **Export Release (AAClassic & 1.2)**, `/item add self <id>` clipboard button, `1.2 Pak` status badge, and **Restore Stock 1.2 Pak & DB**.
6. **Workspace & Setup (`AACM_PT_config`, collapsed by default)** — Quick-Focus Preset selector, **Clean Studio View** / **Full Blender UI**, **Auto-Preview**, **Auto-Sync**, **Re-run Pak / Refs Setup**, and **Check CLI**.

### Native Drag-and-Drop (`bpy.types.FileHandler`, Blender 4.1+)
- Drop `.png`/`.dds`/`.tga`/`.jpg` onto an active AA Costume 3D Viewport to set it as Diffuse and refresh the live preview.
- Drop `.chr`/`.npz` onto the 3D Viewport to import into `AA Costume` (use **Import Mesh** in Panel 2 for `.fbx`/`.obj`/`.glb`/`.gltf`).
- Drop `costume.json` onto the 3D Viewport to open the project.

---

## 1. Project & Source (`AACM_PT_project`)

| Control | What It Does |
| --- | --- |
| **Modify Donor** | Focuses the UI on donor retexturing/part-removal and expands the Donor Browser. |
| **New From Scratch** | Opens the **New Costume** dialog with **Load Nude + Locked Rig Immediately** enabled and expands Modeling & Paint/Bake drawers. |
| **Open** | Opens a file picker to load an existing `costume.json`. |
| **Save / Reload** *(when a project is open)* | Manually saves or reloads `costume.json` from disk. |
| **Donor Browser (212 Costumes)** *(collapsible)* | Live-searchable AAClassic catalog with 40×40 icon previews. **Load Selected Costume** extracts (if not cached), auto-configures heels/materials/slots, and creates a separate `~/AA_Costumes/<slug>_custom` project whenever loading a different donor so earlier projects are never overwritten. |
| **Item Name / Tooltip / 1.2 / AAClassic 3.5** | Core item metadata and target client toggles. |
| **Female / Male** & **Race Preview** | Switches active gender and race (`Nui`, `Elf`, `Har`, `Fir`, `Dwf`, `Wrb`), auto-saving modified meshes/hidden parts before switching when **Auto-Save Edits on Switch** is ON. |
| **Code, IDs & Strict Mode** *(collapsible)* | `Costume Code`, custom IDs (`>= 9,000,000` per D11), `Non-Temperable`, and `Strict 1.2 Mode` (D9). |
| **Extras & Localization** *(collapsible)* | **Dyeing Variant**, **Colour Variants (`_vNNN`)**, **Hood Variant (`_h`)**, and `de`/`fr`/`ko` name/tooltip overrides. |

---

## 2. Mesh, Parts & Rigging (`AACM_PT_mesh_rig`)

| Control | What It Does |
| --- | --- |
| **Live Model Health** | Displays current triangle count vs `6k–9.5k` target, split render vertices vs `65,535` cap, UV status, unapplied transform alert (`Apply Now`), and unjoined multi-mesh alert (`Join Now`). |
| **Mesh Parts Checklist** | `Scan Parts` detects loose islands per material slot. Click a row to highlight in cyan; toggle the eye icon to hide/remove non-destructively (persisted across race/gender switches). `Isolate`, `Invert`, `Clear`, and `Restore All` manage part visibility. |
| **Show/Hide Nude Body & Hair-Cut Volumes** | Toggles the locked nude reference body and cyan wireframe preview for invisible `Shader='Cut'` hair-clipping volumes. |
| **Open UV Map View / Export UV PNG / Check Normals** | Opens a side-by-side UV Editor with the full-resolution diffuse texture, exports `textures/uv_layout_<g>.png` (with a red keep-out overlay marking the right-hand reserved skin-atlas L-zone), or toggles Face Orientation overlay. |
| **Pose Check** (`Bind`, `Run`, `Sit`, `Arms Up`, `Rope Swing`) | Non-destructive deformation tests on the locked armature (`Save Mesh` always exports bind pose). |
| **Modeling, Skin & Rope Physics** *(collapsible)* | `Load Nude + Rig`, `+ Donor Mesh`, `Import Mesh (.fbx/.obj/.glb/.chr/.npz)`, `Extract Exposed Skin`, `Join Meshes` (merges multi-piece scratch meshes & normalizes to one `UVMap`), `Auto-Copy Body Weights`, `Apply Transforms`, `Enforce Locks`, and `Rope Bones` (`Add` / `Chain`). |

---

## 3. Materials & Look (`AACM_PT_materials`)

| Control | What It Does |
| --- | --- |
| **Diffuse (`_df`) / Open in 2D Editor / Reload** | Sets the active gender's diffuse PNG/DDS (auto-detecting alpha cut-out for `Alpha Test`), converts `.dds` to PNG if needed for external editing, and reloads modified textures from disk. |
| **Icon (40x40) / Render 40x40 Icon** | Assigns or renders a transparent 40×40 inventory icon from the matching gender's costume mesh in bind pose. |
| **Live Map Previews** | Inline thumbnails of Diffuse, generated Normal (`_ddn`), Specular (`_sp`), Material Regions, and Icon. |
| **Material Slots & Finish Presets** | Manage CryEngine submaterials (`Illum`, `Cloth`, `Metal`, `Glass`, `Cut`, `Layeredmaterial`, locked `Humanskin`). **Cloth / Leather / Metal** buttons set both `_sp` curves and live `.mtl` `Shininess` / `Specular Level` with instant viewport feedback. |
| **Viewport Inspection** | Switch between `ArcheAge Lit`, `Diffuse + Alpha`, `Normal (Y+)`, `Specular (RGB/R/G/B)`, and `Material Regions` under `Outdoor Sun`, `Shade`, or `Studio` lighting. |
| **Paint Regions & High-Poly Bake** *(collapsible)* | `Paint Regions` creates `material_id_<g>.png` with the 5-swatch `AA Material Regions` palette and reveals brush tools; `Bake High-Poly` bakes Cycles tangent-space Y+ normals into the Bake Layer. |
| **Advanced Normal (`_ddn`) & Specular (`_sp`) Layers** *(collapsible)* | Full per-slot `Split Specular (R/G/B)` / `Per-Pixel Shininess (B)` (D6), raw `_sp` curve sliders, `Template .mtl` / `Dye Mask`, and `_ddn`/`_sp` bypass, height, diffuse-detail, and override layers. |

---

## 4. Race Variants & Heels (`AACM_PT_variants`)

| Control | What It Does |
| --- | --- |
| **Active Variant Heel Height & Floor Plane** | Calibrates `heel_offset_height` for the currently loaded variant (`Auto-Measure Heel` excludes `Cut` volumes) with a live `z = -heel` floor plane. |
| **Hair / Head Visibility** | Sets `item_assets.detail` (`0xE000` show hair, `0xF000` hide hair under hood/hat, `0xE800` partial hide, or custom hex). The web viewer's Studio reads the same values per race (Hair under headwear, `hd=0x…` in share links). Validate warns (`detail_custom`) for custom values, which the viewer can only approximate, and (`cut_volume_open`) for a Cut slot whose mesh is not closed. |
| **Auto-Fit All Same-Gender Races / Save Active Mesh** | LBS bind-pose retargeting from the active mesh to all other enabled same-gender races (Decision D7), optionally auto-measuring each race's heel height. |
| **All 12 Race Variants** *(collapsible)* | Status-coded 12-variant list (`Load Variant`, `Batch Save`, custom `LOD1`/`LOD2`/hood/donor overrides, `Transfer from nu_<g> (D7)`), plus `LOD Generation Ratios`. |

---

## 5. Pre-flight & Release (`AACM_PT_release`)

| Control | What It Does |
| --- | --- |
| **Pre-flight Checks** | Runs deduplicated live scene diagnostics + `aacm validate --json` (including a warning if non-skin UVs encroach on the right-hand reserved skin-atlas zone). `Select Problem Verts` highlights weight/UV issues in Edit Mode; `Auto-Fix Safe` / `Fix` repairs issues and automatically re-saves disk `.npz` files so fixes clear in one pass. |
| **Build Options** *(collapsible)* | `Release Output`, `Auto-Save Active Mesh on Build`, `Auto-Render Missing Icon` (supports dual-gender builds). |
| **Test In-Game (1.2) / Export Release** | Non-blocking builds with live progress. Supports `Fast Test (Skip LODs)` and `Textures/Meshes Only (Skip DB)` for rapid iteration. |
| **Output / Spawn / Restore** | `Open Output Folder`, `Copy /item add self <id>`, `1.2 Pak` status badge, and `Restore Stock 1.2 Pak & DB`. |

---

## 6. Workspace & Setup (`AACM_PT_config`)

- **Focus Preset:** Switches progressive-disclosure drawer expansion (`Start`, `Modify / Retexture`, `From Scratch`, `All Drawers Open`).
- **Clean Studio View / Full Blender UI:** Maximizes the 3D Viewport while keeping mode/tool headers accessible during editing and painting.
- **Auto-Preview / Auto-Sync / Re-run Setup / Check aacm CLI:** Global add-on behavior and diagnostic actions.
