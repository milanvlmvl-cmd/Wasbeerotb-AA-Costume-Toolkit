# Hand-over: ArcheAge costume maker, Phase 3 (2026-12-01)

## Where things are
- Repo: ~/Documents/AAEmu/costume-maker (git, NOTHING committed; commit only if the user asks). Venv: .venv (numpy, pillow, pytest, etcpak just installed for evaluation only — not in pyproject).
- Plan (source of truth): `docs/project-plan.md` — tick `- [ ]` → `- [x]`; add progress-log rows directly under the log table's header (newest first). The original Claude Doc is no longer updated.
- Memory note: ~/.claude/projects/-home-milanvl-Documents-AAEmu/memory/costume-maker-plan.md
- Phases 0–2 done, all gates passed in game. 57 tests pass (`.venv/bin/pytest -q`; Blender tests run headless via subprocess, Blender 5.3 uses system Python 3.14 + numpy).
- 1.2 game_pak is restored to original SHA-256 3b604a82b341cc983d5d17ec9186483de76a685a0f95b156cc117d676c8ea881, no journal.

## Code map (src/aacm)
pak.py + tools/paktool (C#, journaled writes, `restore` works while server runs; build: `cd tools/paktool && dotnet build -c Release -o bin/Release`), refs.py (refs/1.2, refs/aac35 + manifest.json; `aacm refs build|check`), chunkfile.py/chunks.py (0x745 reader/writer, byte-identical on all 10,384 costume .chr), chr.py (CostumeChr, rule check, translate), skeleton.py (add_bones, bone order rule, apply_bone_remap for LODs, sync_bone_mapping), meshdata.py + blender/importer.py, exportdata.py + blender/exporter.py (ExportMesh .npz), build.py (build_chr, tangent encoding), dds.py (numpy BC1 encode/decode; `write_like(template, data)` keeps CryEngine header flag 0x40 + "CExtCEnd" trailer; `encode_normal_map` with renormalised mips). CLI: `aacm refs|chr|build`. Scripts: scripts/*.py. Corpus: ~/Documents/AAEmu/work/chr-corpus/{1.2,aac35}. Spec for Phase 3: docs/spec-normal-specular.md.

## Key facts
skin verts = render mesh rotated 180° about Z; LOD1/LOD2 index LOD0's bone list; costume skin is cut from the nude mesh; tangent stream t=dP/du, b=dP/dv (v down), w=sign(n·(t×b)); Blender→game: b=−s(N×T), w=−s; subset centre=bbox centre, radius=half diagonal; .mtl texture paths vary (case, game/ prefix, d:/work/... dev paths — refs.normalize_game_path); Ferre has two Humanskin submaterials; wa_m_sk_library001 has no LODs; male nu_m .mtl has an unused 3rd submaterial with Shader "Cut".
DDS layout: _df/_ddn 2048×1024 DXT1 9 mips (to 8×4), _sp 1024×512 DXT1 8 mips, icons 48×48 DXT5 6 mips; header flag 0x40 at byte 36, 8-byte "CExtCEnd" trailer.

## P3.1 in progress: encoder choice (measurements, RMSE on 0–255)
Fresh content (not already-BC1 data):
| content | numpy (ours) | Pillow 13 DDS writer | etcpak 0.9.15 |
| normal map (P2.4 bevelled squares) | 8.38 | **5.70** | 8.55 |
| gradient + noise | **5.57** | 7.34 | 5.90 |
| diffuse, re-gridded | **4.44** | 6.26 | 5.06 |
Re-encoding the game's own BC1 textures (biased: favours recovering endpoints): Pillow 2.04/1.71/0.69 (ddn/df/sp), numpy 8.10/2.17/3.03, etcpak 8.27/1.89/2.84.
Pillow: DXT1 keeps 1-bit alpha exactly; DXT5 works. Speed all <1 s per 2048×1024.
Not done yet: decide. Suggested direction: no single winner — consider improving the numpy encoder with a least-squares/cluster refinement (it already wins on colour content), or pick per map type (Pillow for normal maps). Then finish the DDS step: mip chains with exact counts, BC1 1-bit alpha for _df (AlphaTest cut-out), BC3 icons, writer from scratch when no template, tests. Done check in the doc: re-encoding original sk_library001 maps matches size/mips/format with an accepted quality score.

## Remaining Phase 3 steps (see doc)
P3.2 material-ID map rasteriser + 8–16 px padding; P3.3 normal generator (layers, RNM, per-region strength, renormalised mips, tilt check 0.03–0.3); P3.4 specular generator (presets, split R/G/B vs colour per Illum slot via %SPLIT_GLOSS_MAP 0x8 / %GLOSSNESS_GLOSSZ 0x800000000 — decision D6, sRGB, cavity, warnings); P3.5 .mtl generator (template + skin blocks from refs/<t>/skin/, GenMask via game/shaders/*.ext, 1.2 translation: %TESSELLATION 0x8000000000000000→0x8000, Layeredmaterial→Illum, clear AAC-only flags; done when regenerating all 8 (1.2) / 12 (AAC) sk_library001 .mtl files equals the originals); then STOP at P3.6 (user) in-game look check.

## In-game test routine
Patch with paktool `apply` (absolute paths in the list file), journaled. User's character Wasabiiii = Nuian male, GM 100 (`/item add self 33162` = Witchcraft Disciple). User starts the client from a Terminal-panel tab (`~/Documents/AAEmu/run-client.sh`), never via `!` (that kills it). Client must be closed before `restore`; after every gate restore and verify the whole-pak SHA-256 above.
