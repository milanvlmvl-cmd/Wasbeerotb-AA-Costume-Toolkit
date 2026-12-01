# Normal and specular map generation: requirements

Dec 1, 2026. Goal: generate the `_ddn` (normal) and `_sp` (specular) maps automatically from the designer's diffuse, without taking creative control away. Every step has sliders, can be overridden by painting, and can be bypassed with a hand-made map. The rules below come from the 1.2 and AAClassic shader sources (`game/shaders/hwscripts/cryfx/*.cfx|.cfi`, `*.ext`) and measurements of 113 real `_ddn` and 153 real `_sp` costume maps. Both clients behave the same unless noted.

## 1. What the game expects (hard requirements)

### Normal map `_ddn`
| Property | Requirement | Source |
| --- | --- | --- |
| Size / format | 2048×1024, **DXT1 RGB**, 9 mips down to 8×4, no alpha used | measured; alpha < 128 on 0% of pixels (median) |
| Decode | `n = rgb*2-1` and **all three channels are used**. With DXT1 the engine does *not* rebuild Z from X/Y (`%_RT_NORMAL_DXT1` path in `common.cfi GetNormalMap`), so **blue must be correct and the vector unit length**, or lighting brightens or darkens | shader; measured length median 1.001 |
| Space / convention | Tangent space, **green = up the image (OpenGL / Y+, Blender default)** | curl test, 132 of 155 maps |
| Typical strength | Gentle: median tilt `|xy|` 0.08 (~5°), 95th percentile 0.63. Only seams, folds and trims are strong | measured |
| Tangent basis | Must match the tangents stored in the .chr (16-byte tangent stream per vertex). **Our .chr writer must export Blender's MikkTSpace tangents**, so a map baked or generated in Blender matches the game | Assumed; verify with the first in-game test |
| Unused UV space | Free; originals contain junk there. Fill with flat `(128,128,255)` so mips stay clean | measured blue p1 = 0 on 10% of maps |

### Specular map `_sp`
| Property | Requirement | Source |
| --- | --- | --- |
| Size / format | 1024×512 (half the diffuse), **DXT1 RGB**, 8 mips, no alpha | measured |
| Colour space | **Sampled as sRGB** (`GLOSSMAP … sRGBLookup = true`); author and preview in sRGB | `fxsamplerdefs.cfi` |
| Value range | Very dark: median luma **0.06**, 95th percentile 0.35 (sRGB). Bright values are reserved for metal, gems and buckles | measured |
| Colour | Nearly grey (R/G correlation 0.96, colourfulness 0.04). Tint comes mostly from the shader | measured |
| Relation to diffuse | Only partly derived from it (luma correlation median 0.49, range −0.06 to 0.87). Real maps are painted per material, not one formula | measured |
| **Channel meaning depends on the submaterial's GenMask** | **Colour mode** (Cloth; Illum without `%SPLIT_GLOSS_MAP`): RGB multiplies specular and reflection. **Split mode** (Illum with `%SPLIT_GLOSS_MAP` 0x8): **R = specular intensity, G = reflection/env strength, B = per-pixel shininess** (if `%GLOSSNESS_GLOSSZ` 0x800000000 is set; multiplies the .mtl `Shininess`) | `illum.cfx` lines 846–1044 |
| Split mode is common | 333/786 (1.2) and 1,299/3,527 (AAC) Illum costume submaterials use it. In `sk_library001`, `cos` (Illum `0x280100889c`) is **split** and `cos2` (Cloth) is **colour mode**, both reading the *same* `_sp` file in different UV regions | decoded GenMasks |
| Engine adds tint | On characters, `X2CustomSpecularForActor` blends the map with a saturated copy of the diffuse (engine-set weight), then multiplies by the .mtl `Specular` colour and `SpecularLevel`. So the map must **not** be pre-tinted with the diffuse colour | `common.cfi` |

### Diffuse alpha and dye mask (same pass, for completeness)
- `_df` alpha is a hard cut-out (DXT1 1-bit; AlphaTest 0.63 / 0.5).
- Dye masks (`[1] Custom` slot, `nuian/<g>/costume/mask/…_mask.dds`) use one channel per dye zone, selected by `DyeingChannelMask`. Masks can be painted or generated from the material-ID map below. Cloth dye masks are AAClassic-only.

## 2. The key enabler: a material-ID map from the mesh

The specular *mode* and the sensible *defaults* change per submaterial, and the submaterials share one texture sheet. So the tool first **rasterises each submaterial's UV islands** (from the Blender mesh or our .chr reader) into a region mask: `cos` / `cos2` / `skin` / unused. That map drives:
- which `_sp` encoding to write per pixel (split vs colour), read automatically from the template .mtl GenMask;
- per-region slider presets (cloth, leather, metal, skin);
- flattening the `skin` and unused regions (the race's nude textures cover skin);
- edge padding (dilate every island 8–16 px so mips don't bleed across seams).

Designers can add their own sub-regions (e.g. "gold trim", "lace") by painting one extra ID map. Each sub-region gets its own slider set.

## 3. Normal map generator

Source layers, combined in this order. Every layer has an enable toggle, so any of them can be turned off.

| Layer | Input | Sliders | Notes |
| --- | --- | --- | --- |
| **Bypass** | Designer's own `_ddn` (PNG/DDS, any convention) | Flip green, strength (re-scale XY) | Only validated and converted. Skips everything below |
| **Baked forms** | High-poly → game mesh bake in Blender (headless `blender -b` script that our tool drives) | Cage distance, strength | Best quality; the only source for big folds |
| **Height map** | Designer-painted height PNG | Strength, blur radius, invert | Sobel/Scharr to normal; the cleanest manual control |
| **Diffuse detail** | Diffuse luma, frequency-split | Fine strength, medium strength, large strength, blur radius, contrast, invert, *ignore colour edges* | Fallback for stitching and weave only. Measured correlation with real maps is weak (0.31), so the defaults are low |
| **Paint overrides** | Designer's PNG "flatten here / boost here" mask | Opacity | Removes print/emblem edges that shouldn't look raised |

Combine with a **reoriented normal blend** (whiteout/RNM), not a linear mix, then apply per region: strength multiplier per material ID, and force flat in skin/unused regions.
**Fixed post-steps (no sliders):** renormalise, Y+ convention, island padding, build a mip chain that is renormalised per level, DXT1 encode (high-quality encoder; no alpha), and a tilt check that warns when the median tilt is outside 0.03–0.3.

## 4. Specular map generator

Per region (preset first, then sliders):

| Slider | Effect | Default (cloth / leather / metal / skin) |
| --- | --- | --- |
| Base level | Constant specular (sRGB) | 0.04 / 0.08 / 0.30 / – |
| Diffuse contribution | Adds diffuse luma (desaturated) × amount | 0.3 / 0.5 / 0.6 / – |
| Contrast / gamma | Shapes that contribution | 1.0 |
| Cavity darkening | Darkens creases using curvature from the final normal map | 0.5 |
| Colour tint | 0 = grey (game default) … 1 = diffuse hue; defaults to 0 because the engine tints | 0 |
| Reflection (G, split only) | Env-map strength | 0.0 / 0.1 / 0.6 / – |
| Shininess (B, split only) | Per-pixel gloss multiplier for `Shininess` | 0.2 / 0.4 / 0.9 / – |
| Paint override | Designer's PNG painted over the result (normal, add or multiply) | – |

- **Bypass:** a designer-supplied `_sp` is passed through. A **split-mode bypass** can be three greyscale PNGs (spec / reflection / shininess) that the tool packs.
- **Encoding is automatic:** in split regions the tool packs R/G/B; in colour regions it writes the grey (or tinted) value to all three channels.
- **Guard rails, warnings only:** a region whose median is above 0.35 sRGB, or a tint above 0.2, gets flagged against the measured game range. Nothing is clamped silently.
- **Fixed post-steps:** downscale to 1024×512 (with an option to keep full res), island padding, mips to 8×4, DXT1.

## 5. Keeping creative control

- **Non-destructive:** all slider values and paths are saved in one `costume.json` next to the source files. Re-running gives the same result for 1.2 and AAClassic.
- **Live preview:** a Blender add-on panel with the sliders and a viewport material that copies the game maths (Blinn-Phong with the .mtl `Shininess`, split-gloss channels, sRGB spec, Y+ normals). The designer sees changes in their own scene. The final check is still in game (Tier A swap).
- **Every automatic step can be skipped** per map and per region. Hand-made maps go through only the format checks.
- **Reports, not surprises:** each run writes a short report: maps generated or bypassed, the regions, the warnings, and what was flattened.

## 6. Open points

- Verify the tangent assumption (MikkTSpace from Blender = game tangents) in the first in-game test, using a bake with a strong bevelled square.
- Pick the DXT1 encoder (texconv or NVIDIA Texture Tools; both run under Linux/Wine or natively) and check that our mip-renormalisation output survives its compression.
- The engine-side actor specular weight (`X2CustomBalanceParamsA.w`) isn't in the files; the in-game preview check covers it.
