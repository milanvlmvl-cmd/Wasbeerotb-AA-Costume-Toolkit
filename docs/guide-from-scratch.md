# Beginner's Guide: Making an ArcheAge Costume from Scratch

This guide walks you step-by-step through creating a brand-new full-body ArcheAge costume from zero — covering planning, modeling around the locked nude reference, UV unwrapping, material slots, high-poly baking, painting, weight painting with rope bones, Auto-Fitting across races, validation, and release.

---

## Part 1 — Creative Direction & Technical Budget (Plan Before Modeling)

Spending 10 minutes planning avoids the most common beginner mistakes:

- **Scope:** Full-body `sk_*` costume (slot 31 / Cosplay). It replaces the character's entire body mesh from neck to toes (head/hair remain separate).
- **Polygon budget:** Aim for **6,000–9,500 triangles** for LOD0 (stock ArcheAge costumes average ~7,500–9,100 tris).
  - Pre-flight warns above **12,000 triangles**.
  - Hard engine cap: **65,535 render vertices** *after* UV seams and sharp edges split vertices.
- **Silhouette & animation clearance:** ArcheAge characters sprint, mount, sit, glide, and swing weapons. Give skirts, coats, and sleeves breathing room around the hips, thighs, and shoulders, and put clean edge loops at elbows, knees, waist, and hips so joints bend smoothly.
- **Material breakup:** The best-looking costumes combine **2–3 contrasting material responses** — for example matte woven cloth (`Cloth` or low-spec `Illum`), semi-gloss leather straps/boots, and crisp metallic buckles/trim (`Illum` with Split Specular).
- **Exposed skin vs fully covered (Decision D10):**
  - If your design shows neck, arms, midriff, or legs, you will keep those skin faces from the nude reference assigned to the locked **`Humanskin`** slot (the tool automatically swaps in each race's skin texture, including Ferre's fur).
  - If your design covers 100% of the body (e.g. full plate armor or a hooded bodysuit), you can omit the `Humanskin` slot entirely.
- **Dynamic cloth / rope bones:** ArcheAge skeletons include pre-simulated **rope bone chains** (skirts, robes, ribbons, coats). Plan long hanging flaps so they align naturally with the base skeleton's rope chains (we'll inspect them in Step 9).
- **Texture sheet layout:** One **`2048×1024` (2:1 aspect ratio)** UV sheet per gender (`f` and `m`). All costume slots for that gender share this single sheet.

---

## Step 1 — Create an Empty Project

1. Open Blender, press **`N`** → **AA Costume** tab.
2. In **Project & Metadata**, click **New Costume**.
3. Set:
   - **Project Directory:** e.g. `~/costumes/ironwood_ranger`
   - **Item Name:** e.g. `Ironwood Ranger` (auto-generates `Costume Code`: `sk_ironwood_ranger001`)
   - **Description:** Short in-game tooltip.
   - **Auto-Assign Free ID (>= 9,000,000):** Checked.
   - **Start from Donor (optional):** Leave **blank**.
4. Click **OK**.
5. Decide which targets you are building (**`1.2`** and/or **`AAClassic 3.5`** toggles) and whether **Non-Temperable** stays checked (recommended).

---

## Step 2 — Load the Locked Nude Reference & Base Rig

1. Open the **Variants** sub-panel and select **`nu_f`** (Nuian Female) as your female master (or **`nu_m`** if starting with male).
2. Open **Scene & Rig Locks** and click **Load Nude + Rig**.
   - Blender creates `AA Reference` containing the **locked nude mesh** and **locked base skeleton armature**.
   - **Guardrail:** Never unlock, move, rotate, or scale the nude reference or armature. Your costume must be modeled in this exact world-space bind pose (character facing `-Y`, `+Z` up, units in metres).
3. Create your new costume mesh object inside the **`AA Costume`** collection (or create a collection named `AA Costume` and move your mesh into it).

---

## Step 3 — Model Your Costume Around the Nude Reference

1. Model your clothing around the locked nude mesh, keeping a small offset (2–5 mm) so skin does not poke through during animation.
2. **Exposed skin (if applicable):**
   - Open **2 · Mesh, Parts & Rigging → Modeling, Skin & Rope Physics** and click **Extract Exposed Skin** (duplicates the nude reference safely into `AA Costume`), delete faces hidden under clothing, keep a 1-ring overlap tucked inside sleeves/collars/hems, and click **Join Meshes** to merge everything cleanly into one costume mesh.
   - **Tip:** Keep the neck seam vertices at the exact nude neck-ring positions so there is no visible gap where the character's head meets the costume!
3. **Heel height & boots:**
   - If your costume has heels or thick boots, open **Scene & Rig Locks** and click **Show Heel Floor Plane**.
   - In **Variants**, drag **Heel Height (m)** (e.g. `0.060` for 6 cm heels) until the floor plane sits cleanly under the soles, or click the **Auto-Measure Heel** ruler icon next to **Heel Height (m)** to measure it from your mesh automatically.
   - **Guardrail:** Model the soles resting at `z = -heel_offset_height` (on the floor plane) rather than lifting the entire body upward — the game engine uses `heel_offset_height` to lift the character cleanly.
4. **Topology checklist before UVs:**
   - Apply Scale and Rotation (`Ctrl+A → Rotation & Scale`) on your costume mesh — transforms must be `(0, 0, 0)` / `(1, 1, 1)`.
   - Check face normals (**Viewport Overlays → Face Orientation** — all outward faces should be blue, not red). For thin single-sided skirts/capes that need to be visible from behind, either give them thickness or enable **Double Sided** on their material slot later.
   - Keep triangle count around 6,000–9,500 tris (check **Statistics** overlay).

---

## Step 4 — UV Unwrap onto a Single `2048×1024` Sheet

1. Make sure your costume mesh has **one** UV map named **`UVMap`**.
2. Set your UV Editor background to a **`2048×1024` (2:1)** test grid so you can judge texel density accurately (remember: standard square packing stretches 2:1 if you don't account for the aspect ratio; pack with a 2:1 image loaded or scale UVs appropriately).
3. **UV Guardrails:**
   - Keep **exposed skin faces** on their original nude UVs — do **not** repack or move skin UVs!
   - **Leave the right-hand skin-atlas space empty:** ArcheAge reserves an L-shaped zone on the right side of the `2048×1024` sheet for the game's runtime skin/head material — **top-right `512×512`** (`U > 0.75` when Blender `V > 0.50`) and **bottom-right `256×512`** (`U > 0.875` when Blender `V < 0.50`). Keep all non-skin costume islands to the left of that boundary (shown in red on **Export UV PNG**), or skin textures will bleed onto your outfit in-game.
   - Pack all costume islands (`cos`, `cos2`, etc.) cleanly inside `[0, 1] × [0, 1]` with **at least 12–16 px margin** between islands so mipmap padding doesn't bleed across seams.
   - Hide UV seams along natural garment seams (underarms, inner legs, side torso, waist belt).
   - Give higher texel density to focal areas (chest, shoulders, ornaments) and slightly less to boot soles or inner linings.

---

## Step 5 — Set Up Material Slots & Template `.mtl`

1. Open **Materials & Textures** and select **Female** (or **Male**).
2. Under **Material Slots**, click **`+`** to create your slots in the exact order you want them on the mesh, for example:
   - Slot 0: `cos` — Shader: **`Illum`**, **Split Specular (R/G/B)** ON, **Per-Pixel Shininess (B)** ON (great for mixed fabric/leather/metal).
   - Slot 1 *(optional)*: `cos2` — Shader: **`Cloth`** (automatically uses colour-mode specular, D6 — good for soft flowing fabric or secondary cloth).
   - Slot 2 *(if skin is exposed)*: `skin` — Shader: **`Humanskin (Locked)`** (locked automatically; replaced per race on build).
3. Assign each face of your costume mesh to the matching material slot, then click **Sync Mesh** to verify slot names and order match.
4. Set **Template `.mtl`** to `materials/costume_f.mtl` (inside your project folder) and click **Write `.mtl`** to generate the valid CryEngine XML file.
   - **Guardrail (D9):** If you are targeting **1.2**, avoid `Layeredmaterial` unless you want it auto-converted to `Illum` (or blocked in **Strict 1.2 Mode**).

---

## Step 6 — Optional High-Poly Sculpt & Normal Bake (`Bake High-Poly`)

For crisp cloth folds, stitched seams, and sculpted metal details, a high-poly normal bake produces far better results than diffuse-only normals:

1. Duplicate your low-poly costume mesh (e.g. `Costume_HighPoly`), subdivide/sculpt folds, creases, buckles, and piping.
2. In **Materials & Textures → Paint & Bake Helpers**, click **Bake High-Poly**:
   - Select your high-poly mesh and set **Cage Extrusion** (start at `0.02 m`; increase slightly if rays miss raised buckles).
   - The operator runs a Cycles CPU **tangent-space OpenGL (Y+)** bake at `2048×1024`, saves the PNG to `textures/`, and automatically wires it into **Normal Map (`_ddn`) Layers → Bake Layer**.
3. Hide or move the high-poly object out of `AA Costume` so it isn't exported.

---

## Step 7 — Paint Diffuse (`_df`) & Material Regions

1. Create or paint your `2048×1024` diffuse texture (in Blender Texture Paint, Substance, Krita, or Photoshop) and save it to `textures/<name>_f_df.png`.
2. Assign it in **Materials & Textures → Diffuse (`_df`)**.
   - If your diffuse uses alpha cut-outs (lace, feathers, tattered hems), the panel automatically detects transparent pixels and sets **Alpha Test** to `0.5`.
3. *(Optional)* If one slot mixes cloth, leather, and metal, click **Paint Regions** under **Paint & Bake Helpers** to create `textures/material_id_f.png` and paint flat material zones with the **AA Material Regions** palette.
4. Enable **Fast Half-Res Preview** and click **Generate Maps + Preview** under **ArcheAge Viewport Preview**.
5. Tune each slot's **Preset** (`Cloth` / `Leather` / `Metal`), **Normal Multiplier**, **Base Level**, **Diffuse Contrib**, **Cavity Darkening**, **Reflection (G)**, and **Shininess (B)** until the viewport shading reads cleanly.
   - **Pitfall check:** Keep **Colour Tint = `0.0`** and don't crank `Base Level` high; ArcheAge's engine adds diffuse specular tint automatically.

---

## Step 8 — Rigging, Weight Painting & Rope Bones

1. Parent your costume mesh to the locked base armature in `AA Reference` with an **Armature** modifier (`Object → Parent → Armature Deform`, or add an **Armature** modifier pointing at the reference armature).
2. **Fast starting weights:** Use a **Data Transfer** modifier (Vertex Data → Vertex Groups, Nearest Face Interpolated) from the locked nude reference mesh onto your costume mesh, then apply the modifier. This gives you clean body weights in seconds.
3. **Add Rope Bones for skirts, coats, ribbons, or dangling trim (Decision D3):**
   - In **Scene & Rig Locks**, open **Rope Bones** and click **Refresh**.
   - Browse the base skeleton's rope chains (e.g. `ropeRobe03_01`, `ropeRobe03_02`, `ropeRobe03_03`, or skirt/coat chains).
   - Click **Add** on each bone you want — this creates the exact vertex group on your costume mesh. (Even if the default donor lacks that rope bone, `aacm` automatically extends the `.chr` bone list from the base skeleton during build!)
   - In Weight Paint mode, smoothly blend the lower skirt/flap vertices down the chain (`_01` near hips → `_02` mid → `_03` hem).
4. **Weight Painting Guardrails:**
   - **Never weight anything to `Bip01`** (the root bone). Click **Enforce Scene Locks** in **Scene & Rig Locks** to guarantee `Bip01` deform is off and root weights are stripped.
   - **Max 4 bone influences per vertex**, normalized to `1.0`. (Pre-flight can prune and normalize this automatically with one click on **Fix**.)
   - **No unweighted vertices** — every vertex must have total weight > 0.
5. **Test deformations live:** In **Scene & Rig Locks → Pose Test**, click **Run**, **Sit**, **Arms Up**, and **Rope Swing**. Fix any pinching or clipping in Weight Paint mode, then click **Bind**.

---

## Step 9 — Save Master & Auto-Fit All Same-Gender Races (D7)

1. In **Variants**, select `nu_f` and click **Save Mesh** (exports `meshes/nu_f.npz` in the exact bind pose).
2. Click **Auto-Fit All Same-Gender**.
   - This retargets your `nu_f` sculpt onto all other enabled female races (`el_f`, `ha_f`, `fe_f`, plus `dw_f` and `wa_f` if AAClassic 3.5 is enabled), preserving UVs and material slots and remapping weights strictly by **bone name** (Decision D7).
3. **Polish each race:** Click `el_f`, `ha_f`, `fe_f` (and `dw_f`/`wa_f`) one by one in **Variants** → **Load Variant**.
   - Check against that race's locked nude reference (pay special attention to Dwarf proportions, Warborn proportions, and Ferre feet/tail area).
   - Adjust **Heel Height (m)** with **Show Heel Floor Plane** / **Auto-Measure Heel** for each race.
   - Run **Pose Test** (`Run`, `Sit`), make any small sculpt/weight fixes, and click **Save Mesh** (or **Batch Save** if you have multiple variants in scene).
4. **Male version (`m`):** Repeat Steps 2–9 starting from `nu_m` if your costume supports both genders. *(If your costume is female-only or male-only, simply uncheck the **Enabled** checkbox on the unused gender's rows in **Variants** — `db12` will automatically set `char_gender_id` to restrict equipping.)*

---

## Step 10 — Render Icon, Run Pre-flight & Test on 1.2

1. Frame your costume in the 3D Viewport and click **Render 40×40 Icon** (camera icon next to **Icon (40x40)** in **Materials & Textures**).
2. Open **Pre-flight Checks** and click **Run Pre-flight**.
   - Resolve every **`E` (Error)** using **Select** (highlights exact vertices in Edit Mode) and **Fix** (one-click automated fixes).
   - Check **`W` (Warnings)** for specular brightness, normal tilt, triangle count, or 1.2 shader conversions.
3. Open **Build & Release**:
   - Check **Fast Test (Skip LODs)** for your first quick check (leave **Textures/Meshes Only** unchecked so DB rows are created).
   - Click **Test on 1.2**, wait for the status box to report completion, and click **Copy `/item add self <id>`**.
   - Restart your 1.2 server and client, spawn the item, and inspect it in-game.
   - For follow-up texture/material/mesh tweaks, check **Textures/Meshes Only (Skip DB)** so you only have to restart the 1.2 client.

---

## Step 11 — Final Build & AAClassic 3.5 Export

1. Uncheck **Fast Test (Skip LODs)** and **Textures/Meshes Only (Skip DB)**.
2. Run a final **Test on 1.2** to verify LOD1 (60%) and LOD2 (30%) look clean when zooming the camera out in-game. (If automatic decimation distorts a delicate accessory, model a clean LOD and assign it in **Variants → Custom LOD1 / Custom LOD2**.)
3. Click **Export Release** to generate both the 1.2 package and the **AAClassic 3.5** admin handoff folder (`game/...` pak tree + `db/rows.json` + `db/*.csv` + `report.md`).
4. When finished testing locally, close the 1.2 client and click **Restore 1.2 Pak & DB** to return your 1.2 client to stock.
