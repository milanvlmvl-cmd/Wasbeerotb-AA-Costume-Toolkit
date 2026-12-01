# Artist Guide: Retexturing & Modifying an Existing Costume

This walkthrough takes you button-by-button from picking an existing ArcheAge costume in the **Donor Browser** to testing your retextured or modified version in-game on 1.2 and exporting a clean AAClassic 3.5 handoff package.

---

## Before You Start

- Make sure you have completed the [Installation Guide](../README.md#documentation-index) for your OS and that clicking **CLI** in the **AA Costume** N-panel (`N` key in 3D Viewport) reports a valid `aacm` version.
- Have your image editor ready (Photoshop, GIMP, Krita, Substance Painter, or Blender Texture Paint).

---

## Step 1 — Create the Project

1. Open Blender, press **`N`** in the 3D Viewport, and open the **AA Costume** tab.
2. In **Project & Metadata**, click **New Costume**.
3. Fill in the dialog:
   - **Project Directory:** Choose an empty folder for your costume (e.g. `~/costumes/forest_spirit`).
   - **Item Name:** Enter the in-game name (e.g. `Forest Spirit`). Notice **Costume Code** auto-fills to a valid `sk_*` slug (`sk_forest_spirit001`). You can edit the code if you prefer, using only lowercase letters, digits, and underscores.
   - **Description:** Optional tooltip text shown in-game.
   - **Auto-Assign Free ID (>= 9,000,000):** Leave **checked**. This queries your 1.2 DB and assigns a collision-free block of 16 IDs so you never overwrite another costume.
   - **Start from Donor (optional):** Leave blank for now — we'll use the searchable Donor Browser next.
4. Click **OK**. The panel saves `costume.json` and creates `meshes/`, `textures/`, and `materials/` inside your project folder.

---

## Step 2 — Pick & Extract a Donor Costume

1. In **Project & Metadata**, expand **Donor Browser (AAClassic)**.
2. If the list is empty, click **Load All AAClassic Costumes** (loads the 212-costume catalog).
3. Type an English name or internal code into the search bar — for example `Witchcraft` or `sk_library001`.
4. Select the costume in the list and click **Extract & Auto-Fill Selected**.

### What "Extract & Auto-Fill Selected" Does Automatically
- Extracts the donor's `.chr` meshes, `.mtl` templates, and `.dds` textures into `refs/` (if not already cached).
- Sets exact per-race **Heel Height (m)** and **`detail`** flags from the 1.2 database (with geometric `.chr` fallback for AAClassic-only costumes).
- Sets `type_id` and `skin_kind_id` to match the donor.
- Loads the donor's **Template `.mtl`** and populates **Material Slots** with the right shaders (`Illum`, `Cloth`, locked `Humanskin`, etc.) and D6 split/colour flags.
- Analyzes the donor's original `_ddn` and `_sp` maps to pre-fill sensible per-slot presets, `Base Level`, `Reflection (G)`, `Shininess (B)`, and `Normal Multiplier`.
- **Single-gender costumes:** Automatically disables any race/gender variants the donor does not support so you don't hit missing-mesh errors.

---

## Step 3 — Inspect the Costume in the Viewport

1. Open the **Variants** sub-panel. You should see green status dots (`ready`) on all supported variants.
2. Select **`nu_f`** (Nuian Female) — or **`nu_m`** if working on the male version first — and click **Load Variant**.
   - Blender creates two collections: `AA Reference` (locked nude body + locked base skeleton) and `AA Costume` (your editable costume mesh).
3. Switch viewport shading to **Material Preview** (`Z` → Material Preview).
4. In **Materials & Textures**, make sure **Female** (or **Male**) is selected to match the variant you loaded, and click **Apply Shader** under **ArcheAge Viewport Preview** to see the donor's baseline look.

---

## Step 4 — Retexture the Diffuse (`_df`)

1. Locate the extracted donor diffuse (`nu_f_<donor>_df.dds` in `refs/` — its path is shown in **Materials & Textures → Diffuse (`_df`)**) and open it in your 2D editor, or convert/save a working copy into `<your_project>/textures/my_costume_f_df.png` at **`2048×1024`**.
2. Paint your retexture on top of the existing UV layout.

### Creative Direction & Practical UV Tips
- **Respect the UV islands:** Don't paint across island borders without checking where seams land. Leave at least 8–12 px of bleed outside UV islands so mipmaps don't pull dark background colours onto seams.
- **Keep value contrast deliberate:** ArcheAge's lighting is fairly bright outdoors. Avoid pure `#000000` blacks (crushes folds) and pure `#FFFFFF` whites (clips under sun bloom). Aim for albedo values between ~`0.08` and `0.80`.
- **Alpha cut-out (lace, frayed hems, feathers):** Use a clean, crisp alpha channel (`0` or `255`). Remember `_df` encodes as **BC1 1-bit alpha** — semi-transparent soft fades will snap to a hard edge at `Alpha Test` (`0.5`–`0.63`).
- **Skin areas:** Leave exposed skin UV regions alone; they are rendered using each race's own nude skin texture via the locked `Humanskin` slot.

3. Back in Blender, in **Materials & Textures → Diffuse (`_df`)**, select your new `textures/my_costume_f_df.png`.
   - **Auto-detect guardrail:** The panel automatically checks whether your PNG has transparent pixels (alpha < 250) and updates `Alpha Test` (`0.5` if cut-out, `0.0` if opaque) on non-skin slots.

---

## Step 5 — Tune Materials, Normals & Specular with Fast Preview

1. In **Materials & Textures → ArcheAge Viewport Preview**, make sure **Fast Half-Res Preview** is **checked** (~1 second turnaround at `1024×512`).
2. Click **Generate Maps + Preview**. Look at the costume under viewport lighting and rotate around it.
3. Select each non-skin slot in **Material Slots** (e.g. `cos`, `cos2`) and tune:
   - **Preset:** Start from `Cloth`, `Leather`, or `Metal`, then fine-tune sliders.
   - **Guardrail (Specular brightness):** Keep `_sp` **dark** (`Base Level` ~`0.04` for cloth, `0.08` for leather, `0.25–0.35` for metal) and **Colour Tint at `0.0`**. ArcheAge's `X2CustomSpecularForActor` adds diffuse tint in-engine; raising tint or pushing median `_sp` above `0.35` makes fabric look like shiny plastic in-game.
   - **Split vs Colour mode (D6):** On `Illum` slots with **Split Specular (R/G/B)** checked, you can dial **Reflection (G)** (env reflections on metal/gems) and **Shininess (B)** (tight vs broad highlights) independently. `Cloth` slots are always colour mode.
   - **Normal Multiplier:** Lower to `0.5–0.8` if fabric weave looks noisy, or expand **Normal Map (`_ddn`) Layers → Diffuse Detail** and raise **Ignore Colour Edges** (e.g. `0.8–0.9`) if painted patterns/stripes are creating unwanted raised bumps.
4. Click **Generate Maps + Preview** after each adjustment. When you change `.mtl` properties (`Shader`, `Split Specular`, `Shininess`, `Specular Level`, `Alpha Test`, `Double Sided`), click **Write `.mtl`** to save them into your **Template `.mtl`**.

### Optional: Multi-Material Zones Without Splitting the Mesh (`Paint Regions`)
If a single `cos` slot contains both matte cloth and shiny metal buckles:
1. Click **Paint Regions** under **Paint & Bake Helpers**. This creates `textures/material_id_<g>.png` (`2048×1024`) and loads the 5-swatch **AA Material Regions** palette (`cloth`, `leather`, `metal`, `gold_trim`, `skin_flat`) in Texture Paint mode.
2. Paint flat colours over the zones you want to separate (no anti-aliasing/soft brushes — use a hard brush), save the image, and assign per-region overrides in `costume.json` if needed.

---

## Step 6 — Optional Mesh Edits (Trimming, Reshaping, Removing Pieces)

If you also want to tweak the silhouette (shorten a skirt, remove a shoulder pad, adjust a collar):
1. Edit the mesh inside the `AA Costume` collection in Edit Mode or Sculpt Mode.
2. **Guardrails while editing:**
   - **Never unlock or move the armature or nude reference** in `AA Reference`.
   - **Do not delete vertices with skin exposure** without checking if the nude body underneath is covered or if you need to keep the `Humanskin` faces.
   - If you change boot/shoe height, click **Show Heel Floor Plane** in **Scene & Rig Locks**, adjust **Heel Height (m)** (or click the **Auto-Measure Heel** ruler icon next to it) so the soles sit cleanly on the floor plane.
3. Test deformations in **Scene & Rig Locks → Pose Test**: click **Run**, **Sit**, **Arms Up**, and **Rope Swing**. Check for armpit pinching, thigh clipping, or floating accessories. Click **Bind** when done.
4. In **Variants**, click **Save Mesh** to export `meshes/nu_f.npz`.
5. If you edited `nu_f` and want the same mesh changes propagated to the other female races (`el_f`, `ha_f`, `fe_f`, `dw_f`, `wa_f`), click **Auto-Fit All Same-Gender** in **Variants**. (Load each race afterwards to double-check for minor clipping and click **Save Mesh** after any tweaks.)
   - **Repeat for Male (`m`)** if your costume supports both genders — never Auto-Fit or transfer UVs across genders (Decision D7).

---

## Step 7 — Render an Icon & Run Pre-flight

1. Frame the costume nicely in the 3D Viewport (front 3/4 bust/torso shot with good contrast).
2. In **Materials & Textures**, click the camera button (**Render 40×40 Icon**) next to **Icon (40x40)**. Repeat for the other gender if applicable.
3. Open **Pre-flight Checks** and click **Run Pre-flight**.
   - Check the **`E / F / W`** counters:
     - **`E` (Errors)** block the build — use **Select** to highlight offending vertices in Edit Mode, or **Fix** for one-click fixes (root weights, >4 weights, unnormalised weights, unlocked armature, IDs < `9,000,000`).
     - **`F` (Auto-Fixes)** will be handled automatically at build time (e.g. remapping AAClassic-only bones on 1.2).
     - **`W` (Warnings)** are advisory (e.g. high specular median, unused `.mtl` slot, high triangle count). Review them so nothing surprises you in game.

---

## Step 8 — Fast Iteration Loop on 1.2

### First Test Build (Creates DB Rows)
1. Open **Build & Release**.
2. Check **Fast Test (Skip LODs)** (~5–8 s build instead of ~60 s).
3. Leave **Textures/Meshes Only (Skip DB)** **unchecked** for this first build so the new item ID is inserted into `compact.sqlite3`.
4. Leave **Auto-Save Active Mesh on Build** and **Auto-Render Missing Icon** checked.
5. Click **Test on 1.2**. Watch the live progress in the status box (Blender stays responsive).
6. Click **Copy `/item add self <id>`**.
7. **Restart your 1.2 server and client**, log in as a GM character, paste `/item add self <id>` in chat, and equip the costume. Check it in sunlight, shade, and motion (running, jumping, sitting, emotes).

### Subsequent Texture / Material / Mesh Tweaks (No Server Restart!)
1. Adjust your diffuse, sliders, or mesh in Blender.
2. In **Build & Release**, keep **Fast Test (Skip LODs)** checked and now **check `Textures/Meshes Only (Skip DB)`**.
3. Close the 1.2 game client (leave the 1.2 server running!), click **Test on 1.2**, and relaunch only the client. Your equipped costume updates immediately.

---

## Step 9 — Final Release & AAClassic 3.5 Handoff

1. In **Build & Release**, **uncheck `Fast Test (Skip LODs)`** and **uncheck `Textures/Meshes Only (Skip DB)`**.
2. Run **Test on 1.2** one last time to verify LOD1/LOD2 transitions at distance in-game.
3. Click **Export Release**. This builds all enabled targets (`1.2` and `aac35`, full resolution, full LODs) into your **Release Output** folder (default `<project>/release/`), including:
   - `1.2/` — 1.2 pak files, `apply.txt`, `db/insert.sql`, `db/rows.json`, `report.md`.
   - `aaclassic_handoff/` — Clean folder with exact `game/...` pak paths, `db/rows.json`, `db/*.csv`, and `report.md` ready to zip and hand to AAClassic admins.
4. When you want your local 1.2 client back to stock, close the client and click **Restore 1.2 Pak & DB** (the **1.2 Pak** badge will return to **Stock (clean)**).
