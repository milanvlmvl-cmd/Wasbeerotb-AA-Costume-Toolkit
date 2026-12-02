# Retexture conventions: what a costume must look like to work and fit in ArcheAge

Dec 2, 2026. This is the single list of rules we found during Phases 0–5 for configuring a retextured (or lightly modified) full-body costume so it loads, renders and behaves like a stock ArcheAge costume. Each rule says what to do and, briefly, why or where we learned it (step id from `docs/project-plan.md`, or a measurement from `docs/spec-normal-specular.md`). The tool enforces most of these automatically; this page is the reference for when you configure something by hand or wonder why the tool does what it does.

---

## 1. Scope and identity

| Convention | Value | Why / source |
| --- | --- | --- |
| Costume type | Full-body `sk_*` costume only, equipment slot **31** (Cosplay) | Pieces, capes and new skeletons are out of scope (plan, scope). |
| Costume code | Lowercase `a–z`, `0–9`, `_` only, starting with `sk_`, ending in a 3-digit number: `sk_forest_spirit001` | `validate.py` blocks other characters (`invalid_code`) and warns without `sk_` (`code_prefix`). The code names every file and the `.mtl`. |
| Custom IDs | `item_id`, `armor_asset_id`, `icon_id_f`, `icon_id_m`, `item_asset_id_start` all **≥ 9,000,000**, taken as a free block of 16 (`aacm next-id`) | Avoids stock IDs (D11). `id_below_minimum` is a blocking error. |
| Best starting donor | Retexture an existing costume; `sk_library001` (Witchcraft Disciple, item `33162`) is the vetted default | Every format check was proven on it (P1–P4.7). |
| Donor bind pose | Only donors that use the **base/nude bind pose** (~85% of stock costumes) | A re-posed leg chain would not match the nude reference (D4). |

## 2. Variants, genders and texture sheets

- **Targets:** `1.2` has 8 variants (`nu`, `el`, `ha`, `fe` × `f`/`m`); `aac35` has 12 (adds `dw` dwarf and `wa` warborn).
- **One texture sheet per gender, shared by all races.** Every race of a gender reads the same `_df`/`_ddn`/`_sp` from the Nuian folder (`nu_<g>_<code>`). So you retexture **once per gender**, not per race.
- **Never move UVs or textures across genders.** Female and male sheets have different UV layouts (D7). Male sheets even keep leftover art (an unused hood) in unused UV space (P3.2) — leave it alone, it is never sampled.
- **Weights transfer by bone name, never by index**, because bone order differs per race (D7).
- **Single-gender donors:** disable the variants the donor lacks; `char_gender_id` then becomes `1` (male only) or `2` (female only), `0` for both.

## 3. Pak paths and file names

Everything is lowercase and lives under `game/objects/characters/<race>/<gender>/` with race folders `nuian`, `elf`, `hariharan`, `ferre`, `dwarf`, `warborn` and gender folders `female`, `male`.

| File | Pak path |
| --- | --- |
| LOD0 mesh | `…/<race>/<gender>/costume/<v>_<code>/<v>_<code>.chr` |
| LOD1 / LOD2 | `…/costume/<v>_<code>/<v>_<code>_lod1.chr`, `_lod2.chr` |
| Material | `…/costume/<v>_<code>/<v>_<code>.mtl` (one per variant) |
| Diffuse / normal / specular | `…/nuian/<gender>/costume/nu_<g>_<code>/nu_<g>_<code>_df.dds`, `_ddn.dds`, `_sp.dds` (shared per gender) |
| UI icon | `game/ui/icon/costume_set/nu_<g>_<code>.dds` (DB `icons.filename` = `costume_set/nu_<g>_<code>.dds`) |
| Dye mask | `…/nuian/<gender>/costume/mask/nu_<g>_<code>_mask.dds` |
| Extras | `<v>_<code>_dyeing.cdf/.mtl`, `<v>_<code>_vNNN.cdf/.mtl` (diffuse `nu_<g>_<code>_vNNN_df.dds`), `<v>_<code>_h.cdf/.chr` |

Rules found along the way:

- **The `.chr` names its own material.** CryEngine loads `<MtlName>.mtl` from the root `MtlName` chunk (v0x800, flag `0x01`, bytes 8..136), not from the file name. When a donor is renamed, this chunk must be rewritten on **LOD0, LOD1 and LOD2** or the costume renders with the donor's material (P4.7; `build.set_mtl_name`).
- **Texture paths inside `.mtl` files** are relative to `game/` in stock files, but vary in case, sometimes carry a `game/` prefix and even `d:/work/...` dev paths. Always write clean lowercase pak paths; when reading, normalise (`refs.normalize_game_path`) (P0.3).
- **`.cdf` files** are the 3-line `CharacterDefinition` XML, with `File` and `Material` paths **without** the `game/` prefix.

## 4. Mesh rules (when you also modify the shape)

| Rule | Value | Why / source |
| --- | --- | --- |
| Render vertices | ≤ **65,535** after UV and hard-edge splits | 16-bit indices (`vertex_limit_exceeded`). |
| Triangle budget | LOD0 about **6,000–9,500**; warning above 12,000 | Stock range; `sk_library001` nu_f is 9,074. |
| Weights | Max **4 bones per vertex**, normalised to 1.0, no unweighted vertices | Engine skin format; pre-flight blocks. |
| Root bone | **`Bip01` is never weighted** | Weighted verts pin or break animation (`root_bone_weighted`). |
| Bones | Only bones from `<r>_<g>_base.chr`. Rope bones the donor lacks are added automatically with their ancestors and base bind pose | P1.5/P1.6: added rope chains simulate in game (D3). |
| Skin under the costume | A costume's skin is **cut from the nude mesh** (median 0 mm offset; ~5% of female skin reshaped up to 3 cm). Keep exposed skin faces on the nude surface | P2.1. |
| Material slots | One mesh subset per material slot, in `.mtl` order. Mesh may use fewer slots than the `.mtl` (warning `unused_mtl_slot`), never more (error) | P4.6: `nu_m_sk_library001` has an unused trailing `Cut` slot. |
| LODs | LOD1 ≈ 60%, LOD2 ≈ 30% of LOD0, same slot order, **no bone list** (they index LOD0's bones and must be renumbered with it) | D5, P1.5. `wa_m_sk_library001` has no stock LODs, so LODs come from another donor of the same variant. |
| Heel height | `heel_offset_height` per variant, from the donor (typical 0.0–0.25 m) | Wrong values float or sink the character (`heel_height_range`). |
| Tangents | Blender MikkTSpace, written as `t = dP/du`, `b = dP/dv` (v down), `w = sign(n·(t×b))`; from Blender `b = −s(N×T)`, `w = −s` | Verified in game with a bevel test (P2.4). |

## 5. Material slots and `.mtl`

- **Allowed shaders:** `1.2`: `Illum`, `Cloth`, `Glass`, `Cut`, `Humanskin`. `aac35` adds `Layeredmaterial`.
- **Submaterial names are free; only order matters** (D10). Stock names are `cos`, `cos2`, `skin`.
- **The `skin` (`Humanskin`) slot** is expected but optional (D10). Keep it whenever skin shows. The build replaces it with **each race's own skin block** from `refs/<target>/skin/<variant>.xml`; Ferre has **two** Humanskin submaterials (skin + fur). Never paint skin into the costume sheet: skin regions sample the race's nude texture.
- **GenMask flags** are read and written through the shader `.ext` tables (`refs/<target>/game/shaders/*.ext`), never as hand-typed hex.
- **Specular mode per `Illum` slot (D6):** split mode = `%SPLIT_GLOSS_MAP` (`0x8`), per-pixel shininess = `%GLOSSNESS_GLOSSZ` (`0x800000000`). **`Cloth` is always colour mode.** In `sk_library001`, `cos` (Illum `0x280100889c`) is split and `cos2` (Cloth) is colour mode, both reading the same `_sp` in different UV regions.
- **AAClassic → 1.2 translation (D9):** `%TESSELLATION` is `0x8000000000000000` on aac35 and `0x8000` on 1.2; `Layeredmaterial` → `Illum`; Cloth dye masks and AAC-only flags are cleared (warning, or blocking error with `strict: true`).
- **Dwarf/Warborn (aac35)** submaterials put `<RecursiveData>` before `<Textures>`; keep that order (P3.5).
- **Alpha:** `AlphaTest` `0.5` (stock also uses `0.63`) on slots whose diffuse has cut-outs, `0.0` on opaque ones. The panel sets this automatically when the diffuse has pixels with alpha < 250.
- Stock `.mtl` attribute order and `<TexMod />` spacing differ between files; this is formatting only and harmless (P3.5).

## 6. Diffuse `_df`

| Property | Value |
| --- | --- |
| Size / format | **2048×1024**, BC1 (DXT1), **9 mips** (down to 8×4), sRGB (CryEngine flag `0x800`) |
| Alpha | Hard **1-bit cut-out** only (0 or 255). Soft alpha snaps to a hard edge at the AlphaTest threshold. |
| Layout | Paint on the donor's UV layout; leave skin and unused regions as they are. |
| Bleed | Extend colour **8–12 px** past every UV island so mips don't pull background onto seams. |
| Values | Albedo roughly 0.08–0.80; avoid pure black (crushes folds) and pure white (clips in sunlight). |
| Header | DDS header with CryEngine flag word at offset 36, `FYRC` tag at offset 124 and 8-byte `CExtCEnd` trailer (the writer does this). |

A PNG of the wrong size is resized at build time (`texture_resize` auto-fix), but painting at 2048×1024 avoids resampling blur.

## 7. Normal map `_ddn`

| Property | Value | Why / source |
| --- | --- | --- |
| Size / format | 2048×1024, BC1, 9 mips, linear, CryEngine flag `0x40`, no alpha | measured |
| Convention | Tangent space, **OpenGL / Y+ (green up)** = Blender's default. Flip green only for a DirectX source. | curl test on 132/155 stock maps; P2.4 in game |
| Channels | **All three channels are used.** The DXT1 path (`%_RT_NORMAL_DXT1`) does not rebuild Z, so blue must be correct and vectors **unit length on every mip level** | shader source; stock length median 1.001 |
| Strength | Gentle: stock median tilt `|xy|` ≈ 0.08 (~5°); only seams, folds and trims are strong. Tool warns outside 0.03–0.30. | measured |
| Skin and unused regions | Flat `(128, 128, 255)` | keeps mips clean |
| Island borders | Fade tilt to flat over 3 px at UV seams, and continue the diffuse outward (push-pull) before deriving detail, or island edges read as fake folds | P3.3 |
| Painted patterns | Raise *Ignore Colour Edges* (0.8–0.9) so prints and stripes don't become bumps | P3.3 tuning |

## 8. Specular map `_sp`

| Property | Value | Why / source |
| --- | --- | --- |
| Size / format | **1024×512** (half the diffuse), BC1, **8 mips**, no alpha (`full_res` keeps 2048×1024) | measured |
| Colour space | **Sampled as sRGB** (`GLOSSMAP sRGBLookup = true`); author and judge in sRGB | `fxsamplerdefs.cfi` |
| Brightness | **Very dark:** stock median ≈ **0.06** sRGB, 95th percentile 0.35. Bright values only for metal, gems, buckles. Tool warns above median 0.35. | measured |
| Colour | **Nearly grey, tint 0.** The engine (`X2CustomSpecularForActor`) already blends in a saturated copy of the diffuse; pre-tinting looks like plastic. Tool warns above tint 0.2. | `common.cfi` |
| Split slots | R = specular intensity, G = reflection/env, B = per-pixel shininess (multiplies `.mtl` `Shininess`) | `illum.cfx` |
| Colour slots | RGB = same grey value in all channels | `illum.cfx` |
| Skin and unused | Black (0) | measured |
| Cavity | Darken creases using the generated normal map | P3.4 |

Starting presets (base / diffuse amount / reflection G / shininess B):

| Preset | Base | Diffuse | Reflection | Shininess |
| --- | --- | --- | --- | --- |
| cloth | 0.04 | 0.3 | 0.0 | 0.2 |
| leather | 0.08 | 0.5 | 0.1 | 0.4 |
| metal | 0.30 | 0.6 | 0.6 | 0.9 |

The default cloth preset came out slightly brighter and shinier than the original `sk_library001` in game (shininess 0.2 vs stock ~0.13) — lower it for matte fabric (P3.6).

## 9. UI icon

- File: `game/ui/icon/costume_set/nu_<g>_<code>.dds`, one per gender (`icon_id_f` / `icon_id_m`).
- The game file is written as **48×48 BC3 (DXT5), 6 mips** in the **plain DDS layout** (linear size set, **no** `FYRC` tag, **no** `CExtCEnd` trailer). Source PNGs (the Blender snapshot renders 40×40) are resized to 48×48 at build time (`src/aacm/dds.py`, `ICON`).
- Stock 1.2 icons are mostly DXT1, AAClassic mostly DXT5; DXT5 works on both (P3.1, P4.7).
- Framing: front three-quarter torso shot with clear contrast; it is read at a small size.

> Note: `README.md`, `docs/technical.md` and the UI manual describe the icon as "40×40 BC3, 1 mip". The code writes 48×48 with 6 mips, which is what the P4.7 in-game test used. Treat 48×48 as the convention until we decide otherwise.

## 10. Optional extras

- **`_dyeing`:** dye mask in the `Custom` texture slot, one channel per dye zone chosen by `DyeingChannelMask` (default `1,0,0`), mask at `…/costume/mask/nu_<g>_<code>_mask.dds`. On Illum the dye flag is set through the `.ext` table. **Cloth dye masks are AAClassic-only** (D9).
- **`_vNNN` colour variants:** same mesh, new `.mtl` pointing at `nu_<g>_<code>_vNNN_df.dds`; suffix like `v100`.
- **`_h` hood/alt mesh:** separate `<v>_<code>_h.chr` bound by `<v>_<code>_h.cdf`.

## 11. Database rows (1.2)

| Table / field | Convention | Why / source |
| --- | --- | --- |
| `armor_assets.slot_type_id` | `31` | Cosplay slot |
| `item_assets` | one row per enabled variant: `path`, `detail`, `heel_offset_height` copied from the donor (e.g. `detail = 57344`) | donor metadata |
| `items` | `category_id = 10`, `auction_a_category_id = 5`, `icon_id = icon_id_f`, `male_icon_id = icon_id_m` | stock costumes |
| `item_armors` | `type_id` and `skin_kind_id` copied from the donor; `char_gender_id` 0/1/2 | stock costumes |
| No tempering | **`item_cap_scale_forbids` row** plus `base_enchantable='f'`, `repairable='f'`, `grade_enchantable='f'`, `disenchantable='f'`. `base_enchantable='f'` alone still shows "Tempering Available". | P4.7 |
| Name and description | `localized_texts` (`en_us` plus any extra locale) | P4.5 |
| Idempotent SQL | `DELETE` then `INSERT`: `compact.sqlite3` has **no `PRIMARY KEY` on `id`**, so `INSERT OR REPLACE` duplicates rows | P4.7 |
| Client DB | The 1.2 client reads the **loose** `game/db/compact.sqlite3`; update both client and server copies | P0.4 |
| AAClassic | Table schema unknown: ship neutral `db/rows.json` + CSVs for the admins | plan, open questions |

## 12. Testing conventions

- **Tier A** (swap over a stock costume, no DB change) for format experiments; **Tier B** (new item ≥ 9,000,000) for real costumes (D11).
- Every `game_pak` write is **journaled** by `paktool`; `restore` must give back the original whole-pak SHA-256 (`3b604a82…c8ea881` for the 1.2 test pak). Close the client before restoring.
- **DB changes** (first build, name, description, heel, `detail`, IDs) need a **server and client restart**. Texture, material and mesh-only changes need only a **client restart** (`Textures/Meshes Only`).
- Check in game in sunlight, shade and motion (run, jump, sit, emotes), and at distance for LOD switches.
- Never write to installed AAClassic files; read only from a copy of its `game_pak`. AAClassic output is verified by automatic checks against 3.5 skeletons and `.ext` files, then tested by the admins.
- 1.2 builds of an aac35 source merge **AAC-only bones** (19–29 per variant, e.g. `ropeTail01_01` → `Bip01 Pelvis`) onto their nearest 1.2 ancestor and list them in the report.

## 13. Quick checklist for a retexture

1. New project, code `sk_<name>NNN`, auto IDs ≥ 9,000,000, non-temperable on.
2. Pick a bind-pose donor (default `sk_library001`) and auto-fill heels, `detail`, `type_id`, `skin_kind_id`, template `.mtl` and slots.
3. Paint one 2048×1024 diffuse **per gender** on the donor UVs, 8–12 px bleed, hard alpha, skin regions untouched.
4. Keep slot order; `Cloth` colour mode, `Illum` split where the donor had it; AlphaTest 0.5 only on cut-out slots.
5. Generate `_ddn` (Y+, gentle) and `_sp` (dark, grey, tint 0); check pre-flight warnings.
6. Icon per gender; pre-flight with zero errors.
7. Test on 1.2 (first build with DB, then textures-only loops); restore the pak when done; export the AAClassic folder.
