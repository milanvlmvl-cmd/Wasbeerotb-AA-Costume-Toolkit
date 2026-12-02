# AA Costume Maker (`aacm`)

AA Costume Maker is a Blender add-on and Python CLI toolchain for creating and modifying full-body ArcheAge costumes (`sk_*`, slot 31 / Cosplay). You author meshes, textures, material sliders, and metadata inside Blender's **AA Costume** N-panel, and the `aacm` CLI generates the CryEngine `.chr` meshes (with LOD1/LOD2), DDS textures (`_df`, `_ddn`, `_sp`, 40×40 UI icons), `.mtl` files, optional extras, and database rows for both a local **ArcheAge 1.2** test client/server and an **AAClassic 3.5** admin handoff folder.

---

## Documentation Index

| Document | Audience | What's Inside |
| --- | --- | --- |
| **Overview** (`README.md`, this file) | Everyone | Workflow summary, features, practical trade-offs, guardrails, and pitfalls |
| [UI Reference Manual](docs/manual-ui-reference.md) | Artists & Testers | Button-by-button reference for every panel, field, toggle, and operator in the **AA Costume** N-panel |
| [Guide: Retexturing & Modifying Existing Costumes](docs/guide-retexture-and-modify.md) | Artists | Step-by-step walkthrough starting from the 212-costume Donor Browser |
| [Retexture Conventions](docs/conventions-retexture.md) | Artists & Maintainers | Every naming, path, texture, material, mesh and DB rule a costume must follow to work in ArcheAge, with where each was learned |
| [Beginner's Guide: Making a Costume from Scratch](docs/guide-from-scratch.md) | Beginners & 3D Artists | End-to-end guide from planning and modeling to rigging, auto-fit, and release |
| [Install on Windows](docs/install-windows.md) | Windows Users | Precompiled bundle & from-source setup, Blender add-on install, `aacm.local.json` |
| [Install on Linux](docs/install-linux.md) | Linux Users | Precompiled bundle & from-source setup, Blender add-on install, 1.2 local server notes |
| [Install on macOS](docs/install-macos.md) | macOS Users | Precompiled bundle & from-source setup, Gatekeeper note, Apple Silicon vs Intel |
| [Technical Documentation](docs/technical.md) | Developers & Maintainers | Architecture, D1–D11, `.chr`/DDS/`.mtl`/DB formats, `costume.json` schema, CLI reference |

---

## How the Workflow Works

1. **Author in Blender (`AA Costume` N-panel):** Create a project (`costume.json`), either from scratch on a locked nude reference + rig or by extracting any of the 212 AAClassic donor costumes via the Donor Browser. Edit meshes, paint textures/regions, tune material sliders with the live ArcheAge viewport preview shader, test deformations with built-in poses, and run Pre-flight checks.
2. **Build via `aacm` CLI (triggered automatically from the panel or run headless):** The Python core reads `costume.json` and your extracted reference library (`refs/`), patches donor `.chr` files without `rc.exe`, generates LOD1/LOD2, builds normal/specular/diffuse/icon DDS files, writes per-race `.mtl` files, and generates database rows.
3. **Test on 1.2 & Export for AAClassic 3.5:**
   - **Test on 1.2** applies the built files to your local 1.2 `game_pak` using journaled writes (`paktool`) so you can revert to byte-identical stock at any time, and optionally updates `compact.sqlite3` (with `.aacm-bak` backups).
   - **Export Release** builds both targets and stages a clean AAClassic 3.5 handoff folder with exact pak paths plus neutral JSON/CSV database rows for server admins.

---

## Core Features & Practical Advantages

- **No CryEngine `rc.exe` required:** `.chr` files are built by patching vetted donor `.chr` files directly (Pathway B), writing CryEngine `0x745` files with `0x801` bone and skin-vertex chunks and Blender's native **MikkTSpace** tangents (verified in-game against raised bevel normal tests).
- **Automatic normal (`_ddn`) and specular (`_sp`) generation with full manual override:** Generates game-compliant maps from your diffuse, optional high-poly bake, height map, and per-region sliders, while letting you paint overrides or drop in hand-made bypass maps at any time.
- **ArcheAge viewport preview shader:** Approximates CryEngine Blinn-Phong lighting in Blender's viewport (split R/G/B vs colour specular, sRGB `_sp`, OpenGL Y+ `_ddn`, alpha cut-out) with a **Fast Half-Res Preview** (~1 s turnaround) for interactive slider tuning.
- **212-costume Donor Browser with auto-configuration:** Search AAClassic costumes by English name or `sk_*` code, extract meshes/textures/`.mtl` on demand, and automatically populate per-race heel heights, `detail` flags, `type_id`/`skin_kind_id`, analyzed normal/specular sliders, and single-gender availability.
- **Automatic LOD1/LOD2 generation:** Decimates LOD0 to 60% and 30% (configurable) in headless Blender while preserving material slots and transferring weights, with support for custom hand-made LOD overrides.
- **Same-gender Auto-Fit across races:** Retargets one master sculpt (e.g. `nu_f`) onto the other same-gender races (`el_f`, `ha_f`, `fe_f`, `dw_f`, `wa_f`) using bind-pose bone retargeting while keeping UVs and transferring weights strictly by bone name.
- **Cross-target translation (1.2 ↔ AAClassic 3.5):** Handles the differences between 1.2 (8 race/gender variants, 5 shaders) and AAClassic 3.5 (12 variants including Dwarf and Warborn, 6 shaders, extra bones). AAClassic-only bones are remapped to their nearest 1.2 ancestor on 1.2 builds.
- **Safe, fast 1.2 iteration:** Every write to `game_pak` is journaled so **Restore 1.2 Pak & DB** puts the pak back byte-for-byte. **Fast Test (Skip LODs)** cuts build time from ~60 s to ~5–8 s, and **Textures/Meshes Only (Skip DB)** lets you iterate on textures and meshes without restarting the 1.2 server.

---

## Guardrails & Pitfalls (Read Before Starting)

AA Costume Maker enforces ArcheAge's real engine limits and flags problems early, but there are constraints you should know up front:

- **Full-body `sk_*` costumes (slot 31 / Cosplay) only:** Separate armor pieces (head, chest, legs, hands, feet), capes, weapons, and custom skeletons/bones are out of scope.
- **Vertex & bone weight limits:**
  - Maximum **65,535 render vertices** per `.chr` *after* UV and hard-edge/normal splits (16-bit index limit). Aim for **6,000–9,500 triangles** for LOD0; Pre-flight warns above 12,000 triangles.
  - Maximum **4 bone weights per vertex**, normalized to sum to 1.0.
  - **`Bip01` (root bone) must never be weighted.** Weighting vertices to `Bip01` pins them in place or breaks animations. The add-on disables deform on `Bip01` and provides one-click stripping in Pre-flight.
- **Same-gender-only UV, weight, and Auto-Fit transfer (D7):** Female and male costumes use different texture sheets and UV layouts, and race skeletons differ in bone ordering. Never transfer UVs or Auto-Fit across genders; weights are always transferred by **bone name**, never by index.
- **Specular map mode depends on the shader (D6):**
  - `Illum` with **Split Specular (R/G/B)** (`%SPLIT_GLOSS_MAP`) packs **R = specular intensity**, **G = environment reflection**, and **B = per-pixel shininess** (when `%GLOSSNESS_GLOSSZ` is enabled).
  - `Cloth` is **always colour mode** (RGB multiplies specular/reflection). The panel automatically disables Split Specular on `Cloth` slots.
  - `_sp` maps are sampled in **sRGB** and should stay **dark** (game median ~0.06 sRGB) and **nearly grey**. The engine blends diffuse tint in the shader (`X2CustomSpecularForActor`), so pre-tinting or making `_sp` bright will make the costume look plastic or blown out in game.
- **Normal maps (`_ddn`) are OpenGL / Y+ and require valid blue (Z):**
  - Blender's native tangent-space normal convention (green = up) matches ArcheAge. If you import a DirectX (Y-) normal map via **Bypass `_ddn`**, tick **Flip Green (DX→GL)**.
  - CryEngine's `%_RT_NORMAL_DXT1` shader path uses **all three channels** and does *not* reconstruct Z from X/Y. Vectors must be unit length (the generator handles this automatically, including renormalising every mip level).
- **`Layeredmaterial` and Cloth dye masks are AAClassic-only (D9):** On 1.2 builds, `Layeredmaterial` slots are automatically converted to `Illum` and Cloth dye masks are cleared with a warning. Enable **Strict 1.2 Mode** if you want these to fail as blocking errors instead.
- **`Humanskin` slot is locked and optional (D10):** If your costume exposes skin (face/neck/hands/legs), keep the locked `skin` (`Humanskin`) slot — the build step automatically swaps in each race's skin block (including Ferre's double skin+fur slot). Fully covered costumes with no exposed skin may omit the `skin` slot.
- **Custom IDs must be ≥ `9,000,000` (D11):** All custom `item_id`, `armor_asset_id`, `icon_id`, and `item_asset_id` values must stay at or above `9,000,000` to avoid colliding with stock game items. **Non-Temperable** is enabled by default (`item_cap_scale_forbids` + `base_enchantable='f'`) so costumes do not show "Tempering Available" in tooltips.
- **When a 1.2 server restart is required:** Changing database rows (first build of a new item, changing item name/description, heel height, `detail`, or IDs) updates `compact.sqlite3` and requires restarting the 1.2 server and client. Changing only textures, materials, or mesh geometry with **Textures/Meshes Only (Skip DB)** does **not** require a server restart (only restarting the game client to reload `game_pak`).
- **AAClassic 3.5 cannot be tested live locally:** Because AAClassic uses encrypted paks and a remote server, AAClassic builds are verified automatically against extracted 3.5 skeletons, `.ext` shader tables, and `.chr` round-trip checks, then handed off to admins.
- **Never edit installed game files directly:** Keep a separate read-only copy of any AAClassic `game_pak` for reference extraction, and only let `paktool` patch your local 1.2 test `game_pak` (which is journaled and restorable).
