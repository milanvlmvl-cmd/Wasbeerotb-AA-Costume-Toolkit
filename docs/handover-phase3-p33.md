# Hand-over: costume maker Phase 3, P3.1–P3.3 done, next is P3.4 (2026-12-01)

Read first: `docs/handover-phase3.md` (the previous note) (code map, pak SHA-256, in-game routine, plan-doc ids). This note only adds what happened since.

**Source of truth from now on: `docs/project-plan.md`** (exported from the Claude Doc at rev 27; the Claude Doc is no longer updated, so ignore any doc/block ids below and in the previous note). To tick a step, change its `- [ ]` to `- [x]`. To log, add a row directly under the header of the "Progress log" table at the end (newest first): `| date | step | result |`. Phase 3 spec: `docs/spec-normal-specular.md`.

Repo: ~/Documents/AAEmu/costume-maker. Nothing committed (commit only if the user asks). Tests: `.venv/bin/pytest -q`.

## Done and ticked in the plan doc (with progress-log rows)
- **P3.1** — D8 = our own numpy encoder, upgraded in `src/aacm/dds.py`: PCA + bbox endpoints, 3 least-squares refinements, best per block. RMSE: normal 4.48 (Pillow 5.71), gradient 4.39 (7.10), diffuse 2.18 (3.42). Writers `write_diffuse` (BC1, 1-bit alpha), `write_normal`, `write_specular`, `write_icon` (BC3, plain DDS layout: linear size set, no FYRC/CExtCEnd, like game/ui/icon/*.dds). Header from scratch is byte-identical to the game's. Check: `scripts/p3_1_dds_check.py` (PASS). Tests: tests/test_dds.py.
- **P3.2** — `src/aacm/regions.py`: `slots_from_mtl`, `build(mesh, slots, W, H)` → RegionMap (labels: slot index / SKIN -2 / UNUSED -1, `core`, `overlap`, 12 px padding), `pad_image`, `fill_holes` (push-pull), `edge_distance`, `preview`. Check: `scripts/p3_2_regions_check.py` (PASS; previews in out/p3.2). Finding: male sheets keep leftover art (an unused hood) in unused UV space.

## P3.3 normal generator — DONE, ticked and logged (69 tests pass)
- `src/aacm/normalgen.py`: layers bypass (flip green, strength), bake, height (Scharr, Y+), diffuse detail (fine/medium/large bands, contrast, invert, ignore-colour-edges), override mask (128 neutral, 0 flat, 255 ×2); RNM blend; per-slot `region_strength`; skin/unused flat; `seam_fade` 3 px (tilt → flat at island borders = UV seams); padding from core; diffuse source is `fill_holes`-ed from the islands minus a 1-px rim so island borders don't read as folds; tilt check 0.03–0.3.
- `scripts/p3_3_normal_check.py` PASS: nu_m tilt 0.062 (orig 0.148), nu_f 0.069 (0.111), fe_m 0.067 (0.144); decoded length 1.001; skin/unused exactly flat; header identical. Output: out/p3.3/*_ddn.dds + png (looked clean).
- Log row added; the done check used is the script above (the plan had none).

## Remaining
- **P3.4** specular generator: presets cloth/leather/metal/skin from the spec §4, split R/G/B vs colour per Illum slot via GenMask %SPLIT_GLOSS_MAP 0x8 (+ %GLOSSNESS_GLOSSZ 0x800000000 for B), Cloth always colour; sRGB; cavity darkening from the generated normal map; tint 0; warnings (median > 0.35 sRGB, tint > 0.2); 1024×512 8 mips via `dds.write_specular`. Region map at sp size: `regions.build(..., 1024, 512, padding=8)`.
- **P3.5** .mtl generator: done = regenerating all 8 (1.2) and 12 (AAC) sk_library001 .mtl gives the same XML. Notes: originals differ in attribute order (1.2 often Name-first; AAC alphabetical; some 1.2 files alphabetical too), `<TexMod />` vs `<TexMod/>`, skin params differ between clients; aac35 dw_f cos GenMask `800000280100089c` = 1.2 `280100889c` (TESSELLATION 0x8000000000000000 ↔ 0x8000). GenMask names via refs/<t>/game/shaders/*.ext. Plan: compare XML semantically (tags, attributes, child order), report formatting differences separately.
- **P3.6 (you)** gate: generated _ddn + _sp (and .mtl) for nu_m_sk_library001 patched into the 1.2 pak with paktool `apply` (journaled), user checks in game (Wasabiiii, Nuian male, `/item add self 33162`), client started from a Terminal-panel tab via ~/Documents/AAEmu/run-client.sh, never `!`. After: client closed → `restore` → verify whole-pak SHA-256 3b604a82b341cc983d5d17ec9186483de76a685a0f95b156cc117d676c8ea881.
