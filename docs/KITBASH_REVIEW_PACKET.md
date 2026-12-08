# Kitbash review packet

This packet is the external review surface for the `kitbash/` pipeline on branch `cursor/kitbash-pipeline-477a`. It maps every new file onto the existing `aacm` exporter, lists what still depends on a real `kitbash profile` of unpacked game trees, and names the function that enforces each requirement id.

Give this file to one reviewer with `git diff master --stat` and `kitbash/ingest.py`, `kitbash/assemble.py`, `kitbash/atlas_bake.py`, `kitbash/propagate.py` for CryEngine / ArcheAge rule compliance (F1–D9). Give the same packet to a second reviewer for Blender `bpy` / `bmesh` / Cycles edges: Non-Color buffers, `BVHTree` spaces, and MikkTSpace on the active UV.

## Architecture

Recipes enter as YAML or JSON (`kitbash/recipe.py`) and become a `KitbashSpec`. Phase 0 (`kitbash/profiler.py`) records unpacked `parts/` and `costume/` trees in SQLite or JSON. Ingest turns one variant's donors into `NormalizedPartIR` plus an `IngestMesh` (`kitbash/ingest.py`). Assembly welds that mesh onto the nude base (`kitbash/assemble.py`) and exposes `AssembledMesh.to_export_mesh()`, which is the `aacm.exportdata.ExportMesh` passed to `aacm.build.build_chr`. Atlas packing records an `AtlasTransformManifest` (`kitbash/atlas_bake.py`) and encodes DDS through `aacm.dds`. Materials reuse `aacm.mtl`. The validator (`kitbash/validator.py`) is the gate. Propagation (`kitbash/propagate.py`) replays the manifest per race or refits the master Nuian mesh, builds LOD1/LOD2, and hands rows to `aacm.db12`.

`kitbash/ir.py` `ToolkitAdapter` names the existing functions. Kitbash code calls those functions. It does not reimplement the 0x745 chunk writer, the MTL parser, the DDS header, or the SQL schema.

| File | Role | Existing hook |
|---|---|---|
| `kitbash/__init__.py` | Package marker | none |
| `kitbash/ir.py` | Frozen dataclasses and `ToolkitAdapter` | documents `aacm.chunkfile`, `aacm.chr`, `aacm.build`, `aacm.mtl`, `aacm.dds`, `aacm.db12`, `aacm.package` |
| `kitbash/recipe.py` | YAML/JSON `KitbashSpec` | ids must be `>= 9_000_000`, same floor as `aacm.project.MIN_CUSTOM_ID` |
| `kitbash/profiler.py` | Phase 0 catalog | `ChunkFile` for chunk versions, `aacm.dds.read_info` for texture size |
| `kitbash/ingest.py` | Mode A/B/C ingest and LBS | `CostumeChr.read_file`, `meshdata.from_chr`, `CompiledBones` 0x801. CDF `File` / `Material` win over `MtlName` |
| `kitbash/assemble.py` | Nude lock, culling, skinning hygiene | `aacm.skeleton.quantize_weights`. `to_export_mesh()` feeds `aacm.build.build_chr` |
| `kitbash/atlas_bake.py` | 2:1 pack, two-pass normals, DDS | `aacm.dds.write_diffuse`, `write_normal`, `write_specular`, `encode_bc1` |
| `kitbash/materials.py` | Slot order and 1.2 GenMask sanitizing | `aacm.mtl.load_skin_block`, `translate_genmask`, `SubMaterial` |
| `kitbash/validator.py` | Preflight `ValidationReport` | separate from `aacm.validate.validate` |
| `kitbash/propagate.py` | Per-race replay/refit, LOD, DB, icon | `aacm.db12.build_rows` / `to_sql` / `apply_sqlite` / `export_neutral`, `aacm.dds.write_icon`, `aacm.build.set_mtl_name` |
| `kitbash/cli.py` | `profile`, `build`, `validate`, `swap-test` | `profile` forwards to `kitbash.profiler.main` |
| `addon/aa_costume_maker/kitbash_ops.py` | N-panel operator | writes a recipe via `kitbash.cli.recipe_yaml_from_records`. Registered from `addon/aa_costume_maker/__init__.py` |
| `addon/aa_costume_maker/__init__.py` | Registers the new panel | existing add-on, one import and one class tuple entry |
| `examples/kitbash/*.yaml` | Mode A, B, and C samples | parsed by `load_recipe` |
| `scripts/smoke_test_blender.py` | Headless Blender smoke | imports `replay_loop_uv`, builds a 1-triangle mesh |
| `tests/test_*.py` | Unit gates | synthetic fixtures only |
| `pyproject.toml` | `pythonpath = [".", "src"]` | so `kitbash` and `aacm` import together |

Client ids in recipes are `1.2` and `aaclassic`. `kitbash.ir.aacm_target_name("aaclassic")` is `aac35`, which is what `aacm.targets.get_target` accepts.

1.2 variants (8): `nu_f`, `nu_m`, `el_f`, `el_m`, `ha_f`, `ha_m`, `fe_f`, `fe_m`.

AAClassic variants (12): those eight plus `dw_f`, `dw_m`, `wa_f`, `wa_m`.

## What a real `kitbash profile` still has to prove

Unit tests use synthetic meshes. They do not read `game_pak`. The following stay unverified until `python -m kitbash.cli profile` is pointed at unpacked 1.2 (r208022) and AAClassic 3.5 (v298) trees:

- Cross-race UV parity of real `parts/` armor. If a part's UVs are not shared, propagation must take strategy 2 (`master_refit`) and that variant is flagged for visual inspection.
- Normal-map Y polarity (`y_plus` vs `y_minus`) on real `_ddn` files. The profiler records it. `invert_normal_y` on a part is a recipe choice, not something the tests infer from a pak.
- CDF path layouts (`game/` prefix or not, `Model File` / `Material` attribute spelling) on real armor. Ingest resolves the same way the profiler does and fails if the file is absent.
- Bind-pose delta of donor `bone_to_world` against `<race>/<gender>/nude/<variant>_base.chr`, including whatever Y offset the cgf converter left. Ingest applies the 180° Z skin frame only when the donor is not already in that frame (`CostumeChr` / `SKIN_FRAME = (-1, -1, 1)`).
- Whether Ferre donors really ship two skin submaterials (skin and fur) in the stock MTL `load_skin_block` reads. The compiler expands `fe_f` / `fe_m` only when that block is present. It does not invent a Humanskin shader.
- Chunk versions other than file `0x745` and `CompiledBones` / `CompiledIntSkinVertices` `0x801`. `ChunkFile` rejects a different file version.
- Real triangle counts against the 9,500 warning and 12,000 soft cap, and real post-split vertex counts against 65,535.
- Rope-chain collisions across real accessory donors.
- AAClassic-only bones on real donors (`bone_cover_fl_*`, `ropeTail01_01`, `ropeAccArm01_*`, extra fingers) beyond the name patterns the hygiene pass remaps.
- Specular luma of real baked sheets against the stock norm (median about 0.06, 95th percentile under 0.35).
- `build` does not write `.chr` bytes. After ingest succeeds it still returns a failure telling you the atlas and nude bases from that unpack are required before `build_chr`. `swap-test` without a catalog returns exit code 2.

Do not treat a green unit run as permission to skip `kitbash profile` before the first in-game swap.

## Tests

Command: `python3 -m pytest tests/test_recipe_profiler.py tests/test_ingest.py tests/test_assemble.py tests/test_atlas_bake.py tests/test_materials_validator.py tests/test_propagate.py -q`

Result: **72 passed**.

| File | Passed | What it locks |
|---|---|---|
| `tests/test_recipe_profiler.py` | 12 | F1 code, client id, gender id, id floor, profiler catalog, missing-root failure |
| `tests/test_ingest.py` | 11 | LBS rotated-knee error `< 1e-6`, CDF material over `MtlName`, selectors for modes A/B/C |
| `tests/test_assemble.py` | 15 | Neck preservation, alpha-cutout exclusion, root-weight purge, 4-weight normalization, 1.2 bone remap, finger collapse |
| `tests/test_atlas_bake.py` | 13 | 2:1 non-stretch, 16 px gutter, 9/8 mip sizes, normal renormalization `< 1e-3`, affine round-trip, DDS header stamps |
| `tests/test_materials_validator.py` | 13 | Ferre skin+fur, GenMask strip, slot mismatch, 65,535 vertex limit, 1.2 Dwarf/Warborn block |
| `tests/test_propagate.py` | 8 | 8-variant replay vs refit, 12-variant plan, LOD ratios, heel `z = -heel`, delete-before-insert SQL, CLI refusal without a catalog |

`scripts/smoke_test_blender.py` is the headless Blender check. This environment has no `blender` binary, so that script was not executed here. The pure-Python replay it calls is covered by `tests/test_propagate.py`.

The pre-existing suite, run before any kitbash file existed, was **20 failed, 55 passed, 53 skipped**. The failures are missing `refs/1.2/.../nu_f_base.chr`, missing shader `.ext` files, and `PySide6` absent in `test_viewer.py`. Kitbash tests do not change those.

## Known edge cases

- LOD collapse will not delete neck vertices, material-boundary vertices, or UV-seam vertices to hit a ratio. On a strip with those locks the count still lands on the 60% and 30% targets (see the 10-quad test). A mesh that is entirely seams will stop above the ratio and keep the locks. That is a loud geometric limit, not a skipped check.
- Strategy 2 copies the master Nuian surface and rebinds by exact bone name. It does not run a Blender surface deform. The variant is flagged `visual_inspection`. A weighted bone missing on the target skeleton raises `PropagateError`.
- `propagate` welds every donor of a variant before LOD. The neck lock is the highest open boundary of that weld (`assemble.detect_neck_ring`). A closed shell has no boundary, so the ring stays empty instead of a guessed loop. `propagate` does not yet call `assemble()` or `build_chr`, because those need `<r>_<g>_nude.chr` and `<r>_<g>_base.chr` from the unpack. `AssembledMesh.to_export_mesh()` is the handoff those files plug into.
- `bake_atlas_cycles` imports `bpy` only inside the call. Tests use `bake_atlas_numpy`, which applies the same resolutions, the 0.5 alpha cut, the Y flip, and the tangent → object → tangent normal path.
- `hemisphere_occlusion_bvh` imports `mathutils` only inside the call. Tests use the NumPy occluder.
- Heel stored in `item_assets.heel_offset_height` is the positive footwear value. The mesh translation that goes with it is `mesh_offset_z = -heel_offset_height`.
- Detail mask defaults to `0xE000` (57344) when the headwear donor has no mask.
- 1.2 database rows include `item_cap_scale_forbids` because the generated `CostumeProject` is non-temperable. AAClassic receives the same rows as JSON plus one CSV per table via `export_neutral`. SQLite update runs only when the file already exists.

## Requirement index

The preflight gate is `kitbash.validator.preflight`. `RULE_COVERAGE` is the Must-rule map. `check_triangle_budget` (M5) and `check_neck_drift` (M8) are warnings and are not in that map. Builders enforce the same ids while they still have the mesh in hand. A later preflight that is missing an input records an error for that rule instead of skipping it.

| Id | Validator | Also enforced while building |
|---|---|---|
| F1 | `check_f1` | `recipe._CODE_RE` |
| F2 | `check_f2` | `recipe.parse_recipe` client and variant paths |
| F3 | `check_f3` | `recipe.parse_recipe` |
| F4 | `check_f4` | `recipe.parse_recipe` |
| F5 | `check_f5` | `propagate.mtl_name_for`, `propagate.patch_lod_mtl_names`, `propagate.build_lods` |
| F6 | `check_f6` | `materials.costume_texture_path` |
| S1 | `check_s1` | `assemble.restore_bone_name` |
| S2 | `check_s2` | `ingest.normalize_bind_pose` (exact bone names), `assemble.restore_bone_name` |
| S3 | `check_s3` | `assemble.purge_root_weights` |
| S4 | `check_s4` | `assemble.normalize_influences` |
| S5 | `check_s5` | `assemble.normalize_influences` (raises `UnweightedVertexError`) |
| S6 | `check_s6` | `assemble.normalize_influences` drops weights `< 0.004`; leftovers warn |
| S7 | `check_s7` | `ingest.normalize_bind_pose`; `assemble.assemble` rejects `bind_normalized=False` |
| S8 | `check_s8` | `ingest.normalize_bind_pose`, `assemble.apply_skinning_hygiene` |
| S9 | `check_s9` | `assemble.audit_rope_chains` |
| S10 | `check_s10` | `assemble.build_client_bone_remap` |
| M1 | `check_m1` | assembly output consumed by preflight `MeshReport` |
| M2 | `check_m2` | assembly output consumed by preflight `MeshReport` |
| M3 | `check_m3` | assembly output consumed by preflight `MeshReport` |
| M4 | `check_m4` | post-split vertex count `<= 65535` |
| M5 | `check_triangle_budget` | warning above 9,500, soft cap above 12,000 |
| M6 | `check_m6` | preflight |
| M7 | `check_m7` | `assemble.nude_base_from_arrays` keeps nude UVs |
| M8 | `check_neck_drift` | warning above 0.5 mm; `assemble.detect_neck_ring` / `cull_skin` never delete the ring; `propagate.decimate_lod` refuses to drop it |
| M9 | (culling, not a separate Must id in `RULE_COVERAGE`) | `assemble.cull_skin`, `assemble.cull_layered_clothing` |
| M10 | `check_m10` | preflight |
| M11 | `check_m11` | preflight |
| M12 | `check_m12` | preflight |
| M13 | LOD donor shape | `propagate.build_lods` at 0.60 and 0.30, bone subset of LOD0, shared MtlName |
| A1 | `check_a1` | `materials.consolidate_materials` slot order |
| A2 | `check_a2` | `materials.consolidate_materials` |
| A3 | `check_a3` | `materials.consolidate_materials` omits skin when `skin_tri_count == 0` |
| A5 | `check_a5` | `materials.costume_texture_path` |
| A6 | `check_a6` | `materials.consolidate_materials` |
| A7 | `check_a7` | `materials.consolidate_materials` |
| A8 | `check_a8` | `materials.consolidate_materials` |
| A9 | `check_a9` | `materials.sanitize_genmask`, `materials.sanitize_submaterial`; recipe rejects `Layeredmaterial` on 1.2 |
| T1 | `check_t1` | `atlas_bake.mip_chain_sizes`, `encode_atlas_dds` |
| T2 | `check_t2` | `atlas_bake.threshold_cutout` |
| T3 | `check_t3` | `atlas_bake.encode_atlas_dds` |
| T4 | `check_t4` | `atlas_bake.two_pass_reencode_normals` |
| T5 | `check_t5` | `atlas_bake.two_pass_reencode_normals`, `validate_cage`, `bake_atlas_cycles` (`UV_Source` then `UV_Atlas` only) |
| T6 | `check_t6` | `atlas_bake.unit_normal_mips` |
| T8 | (normal fill, checked with the bake) | `atlas_bake.finish_normal_map` writes unused texels to `(128, 128, 255)` |
| T9 | `check_t9` | `atlas_bake.audit_specular` |
| T10 | `check_t10` | `atlas_bake.audit_specular` |
| T11 | `check_t11` | `atlas_bake.remap_specular`, `audit_specular` |
| T12 | (padding) | `atlas_bake.dilate_color` 12–16 px |
| T13 | (DDS container) | `aacm.dds.write_dds` stamps `0x40` or the sRGB flag at byte 36, `FYRC` at 124, `CExtCEnd` trailer. Asserted in `tests/test_atlas_bake.py` |
| R1 | `check_r1` | `ir.variants_for` |
| R2 | `check_r2` | `recipe._parse_variants`, `assemble.assemble`, `propagate.plan_variant`, `propagate.database_handoff` |
| R3 | `check_r3` | preflight |
| R5 | `check_r5` | `assemble.explicit_12_destination`, `assemble.build_client_bone_remap` |
| D1 | `check_d1` | `propagate.database_handoff` via `aacm.db12.build_rows` |
| D2 | `check_d2` | `propagate.database_handoff` |
| D3 | `check_d3` | `propagate.heel_and_detail` |
| D4 | `check_d4` | `propagate.heel_and_detail` (`mesh_offset_z = -heel`) |
| D6 | `check_d6` | `recipe._parse_gender_id` |
| D7 | `check_d7` | `propagate.database_handoff` |
| D8 | `check_d8` | `recipe._parse_metadata` (`>= 9_000_000`) |
| D9 | `check_d9` | `aacm.db12.to_sql` delete-before-insert, including `item_cap_scale_forbids` |

M9, M13, T8, T12, and T13 are enforced in the builders named above. They are not keys of `RULE_COVERAGE`. A review that only walks `RULE_COVERAGE` will miss them; use this table.
