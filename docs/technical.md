# AA Costume Maker — Technical Documentation

This document covers the architecture, design decisions (D1–D11), file formats (`.chr`, DDS, `.mtl`, `.ext`, SQLite/neutral DB), `costume.json` schema, `aacm.local.json` configuration, and the full `aacm` CLI reference.

---

## 1. Architecture

The Blender add-on (`addon/aa_costume_maker/`) is a thin UI layer that edits `costume.json` and invokes the `aacm` Python CLI (`src/aacm/`) as a subprocess (Decision D1). All binary formats, validation rules, DDS encoding, `.mtl` translation, LOD decimation, and packaging live in `src/aacm/` so builds are reproducible and testable without interactive Blender.

```mermaid
flowchart LR
    subgraph Blender["Blender Add-on (addon/aa_costume_maker/)"]
        UI["AA Costume N-Panel\n(6 sub-panels)"]
        Sync["Two-Way Sync\n(props.py / sync.py)"]
        Bridge["Subprocess Bridge\n(cli_bridge.py)"]
    end

    JSON["costume.json\n+ meshes/*.npz\n+ textures/*.png"]

    subgraph Core["aacm Python Core (src/aacm/)"]
        Val["validate.py\n(Pre-flight E/F/W)"]
        Chr["chr.py / build.py / skeleton.py\n(Pathway B 0x745 writer)"]
        Lod["lod.py + blender/decimate.py\n(LOD1 60% / LOD2 30%)"]
        Tex["regions.py / normalgen.py\nspecgen.py / dds.py"]
        Mtl["mtl.py / extras.py / profiles.py\n(.ext GenMask & 1.2<->aac35)"]
        Db["db12.py / package.py\n(8-table SQL + neutral rows)"]
    end

    PakTool["C# paktool (tools/paktool/)\nAAPak + Journaled Writes"]
    Refs["Reference Library\nrefs/1.2/ & refs/aac35/"]

    Out12["1.2 Test Client & Server\ngame_pak + compact.sqlite3"]
    OutAAC["AAClassic 3.5 Handoff Folder\npak tree + db/rows.json + CSVs"]

    UI <--> Sync <--> JSON
    UI --> Bridge --> Core
    JSON --> Core
    Refs --> Core
    Core --> PakTool --> Out12
    Core --> OutAAC
```

### Codebase Layout

- **`src/aacm/`** — Core Python package (`aacm` CLI):
  - `cli.py` — Command-line entry point and JSON-capable subcommands.
  - `project.py` — `CostumeProject` dataclasses and `costume.json` serializer.
  - `config.py` — Machine-local configuration loader (`aacm.local.json`).
  - `refs.py`, `targets.py`, `profiles.py` — Reference library builder/checker, 1.2 (8 variants) and `aac35` (12 variants) profiles, base skeletons, and AAC-only bone remapping.
  - `chunkfile.py`, `chunks.py`, `chr.py`, `meshdata.py`, `exportdata.py`, `skeleton.py`, `build.py` — CryEngine `0x745` `.chr` reader/writer, bone-list extension (D3), MikkTSpace tangent packing, and `.npz` intermediate mesh format.
  - `lod.py`, `blender/importer.py`, `blender/exporter.py`, `blender/decimate.py` — Headless Blender helpers for `.chr` import, `.npz` export, and LOD1/LOD2 decimation.
  - `regions.py`, `normalgen.py`, `specgen.py`, `dds.py` — UV material-ID rasteriser, layered normal generator, split/colour specular generator, and native numpy BC1/BC3 DDS encoder (D8).
  - `mtl.py`, `extras.py` — `.mtl` XML reader/writer, `.ext` GenMask flag tables, race skin injection, 1.2 ↔ `aac35` translation, and `_dyeing`/`_vNNN`/`_h` `.cdf` extras.
  - `db12.py`, `package.py`, `validate.py` — 8-table 1.2 SQLite/SQL adapter, neutral JSON/CSV export, release packager, and 3-level pre-flight validator.
  - `donors.py` — 212-costume AAClassic catalog (`donors.json`), 1.2 DB metadata reader, geometric heel measurement, `_ddn`/`_sp` analyzer, and on-demand pak extractor.
  - `pak.py` — Subprocess wrapper around `tools/paktool`.
- **`tools/paktool/`** — C# (.NET 10) CLI built on AAEmu's `AAPak` library with journaled `replace`/`add`/`apply`/`status`/`restore` operations.
- **`addon/aa_costume_maker/`** — Blender 4.0+ (tested on Blender 5.3) N-panel add-on (`panels.py`, `props.py`, `sync.py`, `cli_bridge.py`, `scene_ops.py`, `variant_ops.py`, `autofit_ops.py`, `wizard_ops.py`, `material_ops.py`, `preview_shader.py`, `icon_ops.py`, `pose_ops.py`, `paint_bake_ops.py`, `preflight_ops.py`, `release_ops.py`).

---

## 2. Design Decisions (D1–D11)

| ID | Decision | Rationale |
| --- | --- | --- |
| **D1** | Core in **Python 3** (`numpy`, `Pillow`) exposed as `aacm` CLI; pak access stays in C# `paktool` (`AAPak`) with journaled write commands. | Blender's embedded Python shares mesh code directly; `AAPak` only exists in C# and opens both 1.2 and 3.5 paks. |
| **D2** | **Pathway B:** patch a vetted donor `.chr` instead of calling CryEngine `rc.exe`. | No stock CryEngine compiler writes ArcheAge's `0x801` `CompiledBones` and `IntSkinVertices` chunks. |
| **D3** | The `.chr` writer can **add bones** from `<r>_<g>_base.chr` to the donor's bone list (with base bind pose and CRC32 IDs) and renumber bone indices. | Donors contain only 46–113 of the 157+ base bones; artists may weight skirts/ribbons to rope bones missing from the donor. |
| **D4** | Donors come only from costumes using the **base/nude bind pose** (~85% of stock costumes). | A donor with a re-posed leg chain will not match the nude reference body. |
| **D5** | LOD1/LOD2 use a dedicated write path **without** the `CompiledBones` chunk (they index LOD0's bone list). Donors missing LODs borrow them from another donor of the same variant. | LOD files store skin/mesh data only; e.g. `wa_m_sk_library001` has no stock LOD files. |
| **D6** | Specular mode is a **per-`Illum`-slot switch** (`split_gloss` / `use_glossz`) controlling `%SPLIT_GLOSS_MAP` (`0x8`) and `%GLOSSNESS_GLOSSZ` (`0x800000000`). `Cloth` is always colour mode. | `Illum` can be either split or colour; shader name alone does not determine mode. |
| **D7** | UVs and Auto-Fit transfer **within one gender only**; weights transfer **by bone name**, never by index. | Female and male costumes use separate texture sheets/UV layouts, and bone ordering differs per race. |
| **D8** | DDS encoding uses our **native numpy BC1/BC3 encoder** (principal-axis + bounding-box endpoints, 3 least-squares refinements per block). | Zero external binary dependencies; runs natively on Linux, Windows, and macOS. |
| **D9** | `Layeredmaterial` and Cloth dye masks on 1.2: **auto-converted with a warning** by default (`Layeredmaterial` → `Illum`, unsupported flags cleared); **Strict Mode** escalates them to blocking errors. | Provides safe cross-target defaults without hiding lossy translations. |
| **D10** | The `skin` (`Humanskin`) slot is **expected but optional**; fully covered costumes may omit it. | Submaterial names are free; only slot order matters when mapping mesh subsets to `.mtl` submaterials. |
| **D11** | Testing tiers: **Tier A** swaps files over an existing costume in a journaled 1.2 pak; **Tier B** adds a real custom item with all IDs ≥ `9,000,000`. | Tier A needs no DB edits; Tier B avoids collisions with stock game IDs. |

---

## 3. Binary & Asset Formats

### 3.1 CryEngine `.chr` (Pathway B, Version `0x745`)

ArcheAge character meshes are CryEngine `0x745` chunk files. `aacm` parses and writes back all 10,384 stock costume `.chr` files across 1.2 and AAClassic byte-identically.

Key chunks patched during build (`src/aacm/build.py`):
- **`CompiledBones` (`0x801`):** Skeleton hierarchy, bind-pose `bone_to_world` / `world_to_bone` 3×4 matrices, and CRC32 bone IDs. Present on LOD0 only; **omitted on LOD1/LOD2 (D5)** because LODs index LOD0's bone table.
- **`IntSkinVertices` (`0x801`):** Skinned vertex positions in the skin frame (rotated **180° about Z** relative to render positions), top-4 bone indices, and normalized weights.
- **`IntFaces` & `Ext2IntMap`:** Triangle table and render-vertex-to-skin-vertex mapping.
- **`MeshSubsets`:** Per-material-slot triangle/vertex ranges, bounding sphere centre/radius, and subset bone palette.
- **`DataStreams`:** Render vertex positions, normals, UVs (`v` flipped down), 16-byte tangent stream, and 8-bit per-subset bone mapping stream.
  - **Tangent convention (verified in-game, P2.4):** `t = dP/du`, `b = dP/dv` (`v` down), `w = sign(n · (t × b))`. From Blender MikkTSpace `(N, T, s)`: `b = -s * (N × T)`, `w = -s`.
- **`MtlName` (`0x800`, flag `0x01`, bytes `8..136`):** Root material name. CryEngine loads `<MtlName>.mtl` from this chunk, so `build.set_mtl_name()` rewrites it on LOD0, LOD1, and LOD2 to match the new costume code.
- **Bone-list extension (D3):** If the exported mesh weights to base-skeleton bones absent from the donor (such as `ropeRobe03_01..03`), `skeleton.py` inserts the missing bones and their ancestors from `<r>_<g>_base.chr` in CryEngine's breadth-first children order and renumbers bone indices across LOD0/LOD1/LOD2 consistently.

### 3.2 Texture & DDS Specifications

All rules below come from ArcheAge's `.cfx`/`.cfi`/`.ext` shaders and measurements of 113 `_ddn` and 153 `_sp` stock maps (see `docs/spec-normal-specular.md`):

| Map | Resolution | Format | Mips | Colour Space | CryEngine Flags / Notes |
| --- | --- | --- | --- | --- | --- |
| Diffuse (`_df`) | `2048×1024` | BC1 (`DXT1`) | 9 (to `8×4`) | sRGB | Hard 1-bit alpha cut-out (`AlphaTest` `0.5` / `0.63`). `FYRC` + `CExtCEnd` trailer. |
| Normal (`_ddn`) | `2048×1024` | BC1 (`DXT1`) | 9 (to `8×4`) | Linear | Tangent-space **OpenGL / Y+** (green = up). All 3 channels used (`%_RT_NORMAL_DXT1` does **not** reconstruct Z); every mip level is renormalised to unit length. Unused/skin UV regions filled flat `(128, 128, 255)`. |
| Specular (`_sp`) | `1024×512` (or `2048×1024` if `full_res`) | BC1 (`DXT1`) | 8 (to `4×2`) | **sRGB** | `GLOSSMAP` uses `sRGBLookup = true`. Very dark (median ~`0.06`, p95 ~`0.35`) and nearly grey (`X2CustomSpecularForActor` adds diffuse tint). Per-slot split vs colour encoding (D6). |
| UI Icon | `40×40` | BC3 (`DXT5`) | 1 | sRGB | Plain DDS layout (linear size set, **no** `FYRC` tag or `CExtCEnd` trailer). |

#### Normal Generator Pipeline (`src/aacm/normalgen.py`)
1. **Material-ID rasterisation (`regions.py`):** Rasterises each `.mtl` slot's UV islands onto the sheet (`cos`, `cos2`, `skin`, `unused`) with 12 px dilation padding.
2. **Layers (each toggleable):**
   - **Bypass:** Validates/converts a hand-made `_ddn` (optional DX→GL green flip + XY strength scale) and skips all generated layers.
   - **Bake:** High-poly → low-poly tangent-space normal map.
   - **Height:** Greyscale height PNG converted via Sobel/Scharr (`strength`, `blur`, `invert`).
   - **Diffuse Detail:** Frequency-split luma (`fine`, `medium`, `large`, `blur`, `contrast`, `invert`, `ignore_colour_edges`) with push-pull fill outside UV islands to avoid false border bevels.
   - **Paint Override:** Flatten/boost mask (`opacity`).
3. **Combination & post-steps:** Reoriented Normal Mapping (RNM) blend → per-slot `normal_strength` multiplier → flatten `skin`/`unused` → 3 px seam fade at UV borders → renormalise → 12 px island padding → renormalised mip chain → tilt check (warns if median `|xy|` outside `0.03–0.30`).

#### Specular Generator Pipeline (`src/aacm/specgen.py`)
Per-slot presets (`cloth`, `leather`, `metal`, `skin`) and sliders (`base`, `diffuse_amount`, `gamma`, `cavity`, `tint`, `reflection`, `shininess`):
- **Split mode (`Illum` with `%SPLIT_GLOSS_MAP` `0x8`):** `R` = specular intensity, `G` = reflection/env strength, `B` = per-pixel shininess (multiplies `.mtl` `Shininess` when `%GLOSSNESS_GLOSSZ` `0x800000000` is set).
- **Colour mode (`Cloth`, or `Illum` without split):** RGB holds greyscale (or tinted) specular/reflection.
- **Guard-rail warnings (never silently clamped):** Flags regions with median > `0.35` sRGB or tint > `0.20`.

### 3.3 `.mtl` XML & `.ext` Shader Translation (`src/aacm/mtl.py`)

- Reads shader flag bitmasks directly from `refs/<target>/game/shaders/*.ext`.
- Injects each race's skin submaterial block from `refs/<target>/skin/<variant>.xml` (handling Ferre's double skin+fur slot and D10 skinless costumes).
- Preserves AAClassic `<RecursiveData>` ordering on Dwarf/Warborn submaterials.
- **AAClassic → 1.2 translation:**
  - Remaps `%TESSELLATION` bit (`0x8000000000000000` ↔ `0x8000`).
  - Converts `Layeredmaterial` → `Illum` and clears AAClassic-only shader flags and Cloth dye masks (warning by default; blocking error when `strict: true`, D9).

### 3.4 Target Profiles & Bone Remapping (`src/aacm/profiles.py`)

| Target | Variants | Allowed Shaders |
| --- | --- | --- |
| `1.2` | 8 (`nu_f`, `nu_m`, `el_f`, `el_m`, `ha_f`, `ha_m`, `fe_f`, `fe_m`) | `Illum`, `Cloth`, `Glass`, `Cut`, `Humanskin` |
| `aac35` | 12 (all 8 above + `dw_f`, `dw_m`, `wa_f`, `wa_m`) | `Illum`, `Cloth`, `Glass`, `Cut`, `Layeredmaterial`, `Humanskin` |

When building for `1.2`, any weights on AAClassic-only bones (19–29 bones per shared variant, e.g. `ropeTail01_01`, `bone_cover_fl_01`, `ropeAccArm01_01`) are automatically merged onto their nearest `1.2` ancestor bone and logged in the build report.

### 3.5 Database Schema (`src/aacm/db12.py`)

#### 1.2 SQLite / SQL (8 Tables)
All IDs must be ≥ `9,000,000` (D11). `db12.to_sql()` emits `DELETE` before `INSERT` because `compact.sqlite3` omits `PRIMARY KEY` constraints on `id`. Applying to SQLite automatically creates a `.aacm-bak` backup if one does not already exist.

1. `icons` — Female and male 40×40 icon entries (`costume_set/nu_<g>_<code>.dds`).
2. `armor_assets` — Costume asset group (`slot_type_id = 31`).
3. `item_assets` — One row per enabled variant (`model_id`, `path`, `detail`, `heel_offset_height`).
4. `item_armor_assets` — Join table linking `armor_assets` to `item_assets`.
5. `items` — Item definition (`id`, `name`, `description`, `category_id = 10`, `icon_id`, `base_enchantable`).
6. `item_armors` — Links `item_id` to `armor_asset_id`, `type_id`, `skin_kind_id`, and `char_gender_id` (`0` = both, `1` = male only, `2` = female only).
7. `item_cap_scale_forbids` — Written when `non_temperable: true` so the client hides "Tempering Available" in tooltips.
8. `localized_texts` — Localized `name` and `description` strings (`en_us` plus any extra locales in `costume.json`).

#### AAClassic 3.5 Handoff Folder (`export-aac`)
Stages a self-contained directory containing:
- `game/...` — Exact pak-relative paths for all `.chr`, LODs, `.mtl`, `.dds`, icons, and extras.
- `db/rows.json` and `db/*.csv` — Neutral table rows ready for admin schema mapping.
- `report.md` and `report.json` — Pre-flight and build summary.

---

## 4. `costume.json` Schema

Paths inside `costume.json` are resolved relative to the folder containing `costume.json` (or used as-is if absolute).

```json
{
  "schema_version": 1,
  "code": "sk_forest_spirit001",
  "name": "Forest Spirit",
  "description": "Woven bark and moss costume.",
  "localized": {
    "en_us": { "name": "Forest Spirit", "description": "Woven bark and moss costume." }
  },
  "ids": {
    "item_id": 9000010,
    "armor_asset_id": 9000010,
    "icon_id_f": 9000010,
    "icon_id_m": 9000011,
    "item_asset_id_start": 9000010
  },
  "targets": ["1.2", "aac35"],
  "strict": false,
  "non_temperable": true,
  "type_id": 5,
  "skin_kind_id": 3,
  "lods": {
    "enabled": true,
    "lod1_ratio": 0.6,
    "lod2_ratio": 0.3
  },
  "extras": {
    "dyeing": false,
    "colour_variants": [
      { "suffix": "v100", "diffuse_f": "textures/df_f_v100.png", "diffuse_m": null, "name": "Autumn" }
    ],
    "hood": { "enabled": false, "meshes": {} }
  },
  "genders": {
    "f": {
      "diffuse": "textures/forest_f_df.png",
      "icon": "textures/icon_f.png",
      "template_mtl": "materials/forest_f.mtl",
      "dye_mask": null,
      "normal": {
        "bypass": { "path": null, "flip_green": false, "strength": 1.0 },
        "bake": { "enabled": true, "path": null, "strength": 1.0 },
        "height": { "enabled": true, "path": null, "strength": 4.0, "blur": 0.0, "invert": false },
        "diffuse": {
          "enabled": true, "fine": 0.6, "medium": 0.3, "large": 0.0,
          "blur": 0.5, "contrast": 1.0, "invert": false,
          "ignore_colour_edges": 0.7, "strength": 1.8
        },
        "override": { "enabled": true, "path": null, "opacity": 1.0 },
        "region_strength": { "cos": 1.0 },
        "padding": 12,
        "seam_fade": 3
      },
      "specular": {
        "bypass": { "path": null, "r": null, "g": null, "b": null },
        "default": {
          "base": 0.04, "diffuse_amount": 0.3, "gamma": 1.0,
          "cavity": 0.5, "tint": 0.0, "reflection": 0.0, "shininess": 0.2
        },
        "regions": {},
        "override": { "enabled": true, "path": null, "mode": "normal", "opacity": 1.0 },
        "padding": 8,
        "full_res": false
      }
    },
    "m": { "...": "same structure as f" }
  },
  "variants": {
    "nu_f": {
      "mesh": "meshes/nu_f.npz",
      "lod1": null,
      "lod2": null,
      "donor": "sk_library001",
      "heel_offset_height": 0.09,
      "detail": 57344,
      "enabled": true
    }
  }
}
```

---

## 5. `aacm.local.json` Configuration

Machine-local paths live in `aacm.local.json` at the repository (or installation) root. This file is git-ignored so local paths are never committed.

```json
{
  "paks": {
    "1.2": "/path/to/ArcheAge 1.2/game_pak",
    "aac35": "/path/to/read-only-copy/aaclassic/game_pak"
  },
  "refs_dir": "/path/to/costume-maker/refs",
  "db_paths": [
    "/path/to/ArcheAge 1.2/game/db/compact.sqlite3",
    "/path/to/AAEmu.Game/Data/compact.sqlite3"
  ],
  "icons_dir": "/optional/path/to/extracted/game/ui/icon/costume_set",
  "paktool": "/optional/path/to/paktool"
}
```

| Key | Purpose |
| --- | --- |
| `paks.1.2` | Path to your local 1.2 test client `game_pak` (patched with journaled writes). |
| `paks.aac35` | Path to a **read-only copy** of the AAClassic 3.5 `game_pak` (used only for extracting reference files and donors). |
| `refs_dir` | Optional override for the extracted reference library (defaults to `<repo>/refs`). |
| `db_paths` | List of 1.2 `compact.sqlite3` files updated by `patch-12 --apply-db`, restored by `restore-12 --restore-db`, and queried by `next-id` / donor metadata. The first existing path is used for `next-id` and donor metadata lookups. |
| `icons_dir` | Optional fallback directory for stock costume icons (`nu_<g>_<donor>.dds`) if not present in `refs/`. |
| `paktool` | Optional explicit path to the `paktool` binary (can also be set via the `AACM_PAKTOOL` environment variable). |

---

## 6. `aacm` CLI Reference

Run `aacm --version` or `aacm <command> --help` for quick help. Most commands support `--json` for structured output (used by the Blender add-on).

| Command | Arguments & Flags | Description |
| --- | --- | --- |
| `aacm refs build` | `--target <1.2\|aac35>` `[--refs DIR]` `[--pak FILE]` `[--donor CODE]` | Extract base skeletons, nude meshes, skin `.mtl` blocks, `.ext` shaders, and default donor into `refs/<target>/` and write `manifest.json`. |
| `aacm refs check` | `--target <1.2\|aac35>` `[--refs DIR]` | Verify every file listed in `refs/<target>/manifest.json` is present. |
| `aacm chr info` | `<file.chr>` | Print JSON summary of a `.chr` (bones, vertices, triangles, subsets, bbox). |
| `aacm chr check` | `<file.chr>` | Validate internal consistency of a `.chr`'s chunks. |
| `aacm chr shift` | `<in.chr> <out.chr>` `[--x M] [--y M] [--z M]` | Translate mesh positions/skin vertices/bboxes by `(x, y, z)` metres (diagnostic/Tier A tool). |
| `aacm build` | `<export.npz> <donor.chr> <out.chr>` `[--base base.chr]` `[--materials 0,1,2]` | Build a single `.chr` from a Blender `.npz` export and a donor `.chr` (with optional D3 base-skeleton extension). |
| `aacm project init` | `<dir>` `--code CODE` `--name NAME` `[--description TXT]` `[--targets 1.2,aac35]` `[--donor CODE]` `[--json]` | Create a new project folder (`meshes/`, `textures/`, `materials/`) and starter `costume.json`. |
| `aacm validate` | `<costume.json>` `[--refs DIR]` `[--json]` | Run all pre-flight checks (`ERROR`, `AUTOFIX`, `WARNING`). Exits `0` if no blocking errors, `1` otherwise. |
| `aacm release` | `<costume.json>` `--target <1.2\|aac35>` `--out DIR` `[--refs DIR]` `[--no-lods]` `[--json]` | Build a full release (`.chr` + LODs, DDS maps, `.mtl`, extras, DB SQL/JSON/CSV, `apply.txt`, `report.md`/`.json`). |
| `aacm patch-12` | `<release_dir>` `[--pak FILE]` `[--apply-db]` `[--db FILE ...]` `[--json]` | Apply a `1.2` release to `game_pak` via journaled `paktool apply` and optionally update `compact.sqlite3`. |
| `aacm restore-12` | `[--pak FILE]` `[--restore-db]` `[--db FILE ...]` `[--json]` | Restore `1.2` `game_pak` from its journal and optionally restore `.aacm-bak` database backups. |
| `aacm export-aac` | `<release_dir>` `--dest DIR` `[--json]` | Stage an AAClassic admin handoff folder from an `aac35` release directory. |
| `aacm skeleton-info` | `--variant PREFIX` `[--target 1.2\|aac35]` `[--refs DIR]` `[--json]` | List all base skeleton bones and detected rope/cloth/skirt bones for a variant. |
| `aacm preview-maps` | `<costume.json>` `--gender <f\|m>` `--out DIR` `[--variant PREFIX]` `[--scale 0.5]` `[--refs DIR]` `[--json]` | Generate `_df.png`, `_ddn.png`, and `_sp.png` preview images for the Blender viewport shader. |
| `aacm pak-status` | `[--pak FILE]` `[--json]` | Check whether the `1.2` `game_pak` is stock or has an active journal patch. |
| `aacm next-id` | `[--db FILE]` `[--json]` | Query `compact.sqlite3` and return the next unused custom ID block (≥ `9,000,000`, aligned in blocks of 16). |
| `aacm donors list` | `[--target aac35\|1.2]` `[--refs DIR]` `[--refresh]` `[--json]` | List all full-body `sk_*` costumes found in `game_pak` (cached in `donors.json`). |
| `aacm donors extract` | `<code>` `[--target aac35\|1.2]` `[--refs DIR]` `[--json]` | Extract a donor costume's `.chr`, `.mtl`, and `.dds` files into `refs/<target>/`. |
| `aacm donors heels` | `<code>` `[--target aac35\|1.2]` `[--refs DIR]` `[--json]` | Return per-race heel heights (from 1.2 DB with geometric `.chr` fallback). |
| `aacm donors metadata` | `<code>` `[--target aac35\|1.2]` `[--refs DIR]` `[--json]` | Return full auto-config metadata (English display name, heels, `detail`, `type_id`, `skin_kind_id`, analyzed `_ddn`/`_sp` presets). |
