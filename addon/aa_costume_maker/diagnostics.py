"""Human-readable error & pre-flight diagnostics catalog for AA Costume Maker.

Translates internal check IDs, validator messages, and CLI/paktool errors into plain English:
  - what went wrong (`title`)
  - what happens in-game if left unfixed (`impact`)
  - how to fix it (`fix_hint`)
  - whether 1-click Auto-Fix All Safe can resolve it (`auto_fix_safe`)
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class DiagnosticSpec:
    title: str
    impact: str
    fix_hint: str
    auto_fix_safe: bool = False


_CATALOG: dict[str, DiagnosticSpec] = {
    # --- Live Blender Scene Checks ---
    "scene_root_weighted": DiagnosticSpec(
        title="Root Bone (Bip01) Has Weights",
        impact="ArcheAge refuses or mis-animates costumes weighted to the Bip01 root bone.",
        fix_hint="Click Fix to strip Bip01 weights and re-normalise vertex weights automatically.",
        auto_fix_safe=True,
    ),
    "root_bone_weighted": DiagnosticSpec(
        title="Root Bone (Bip01) Has Weights",
        impact="ArcheAge refuses or mis-animates costumes weighted to the Bip01 root bone.",
        fix_hint="Click Fix to strip Bip01 weights and re-normalise, then re-save the mesh.",
        auto_fix_safe=True,
    ),
    "scene_unweighted_vertices": DiagnosticSpec(
        title="Unweighted Vertices (0% Skin Weight)",
        impact="Unweighted vertices snap to the world origin or spike wildly in-game.",
        fix_hint="Click Select (crosshair) to highlight those vertices in Edit Mode, then weight-paint them or run Auto-Copy Body Weights from Nude.",
        auto_fix_safe=False,
    ),
    "unweighted_vertices": DiagnosticSpec(
        title="Unweighted Vertices (0% Skin Weight)",
        impact="Unweighted vertices snap to the world origin or spike wildly in-game.",
        fix_hint="Load the variant, click Select to highlight unweighted vertices, paint weights, and re-save.",
        auto_fix_safe=False,
    ),
    "scene_over_4_weights": DiagnosticSpec(
        title="Too Many Bone Weights (>4 per Vertex)",
        impact="CryEngine .chr stores at most 4 bones per vertex; extra influences are dropped and can tear joints.",
        fix_hint="Click Fix to keep the top 4 weights per vertex and re-normalise to 100%.",
        auto_fix_safe=True,
    ),
    "scene_unnormalised_weights": DiagnosticSpec(
        title="Bone Weights Don't Sum to 1.0",
        impact="Vertices whose bone weights don't add up to 100% drift or shrink during character animations.",
        fix_hint="Click Fix to re-normalise all vertex weights to sum 1.0.",
        auto_fix_safe=True,
    ),
    "unnormalised_weights": DiagnosticSpec(
        title="Bone Weights Don't Sum to 1.0",
        impact="Vertices whose bone weights don't add up to 100% drift or shrink during animations.",
        fix_hint="Automatically re-normalised on build, or click Fix now to update the mesh.",
        auto_fix_safe=True,
    ),
    "scene_armature_unlocked": DiagnosticSpec(
        title="Reference Skeleton Is Unlocked",
        impact="Moving or scaling the reference armature breaks bind-pose alignment in-game.",
        fix_hint="Click Fix to re-lock the reference skeleton and nude body.",
        auto_fix_safe=True,
    ),
    "scene_unapplied_transforms": DiagnosticSpec(
        title="Unapplied Mesh Location / Rotation / Scale",
        impact="The exporter reads raw vertex coordinates; unapplied transforms make your costume float, shrink, or rotate in-game.",
        fix_hint="Click Fix to apply Location, Rotation, and Scale (Ctrl+A) to the costume mesh.",
        auto_fix_safe=True,
    ),
    "scene_missing_uv": DiagnosticSpec(
        title="Mesh Has No UV Map",
        impact="Textures and normal maps cannot render without a UVMap, and .chr export will fail.",
        fix_hint="Open the UV Editor and unwrap your costume onto the 2048x1024 texture sheet.",
        auto_fix_safe=False,
    ),
    "scene_multiple_uvs": DiagnosticSpec(
        title="Mesh Has Multiple UV Maps (Game Allows 1)",
        impact="CryEngine costume .chr files support only one UV channel; export blocks when >1 UV map exists.",
        fix_hint="Click Fix to remove extra UV layers and keep only the active UVMap.",
        auto_fix_safe=False,
    ),
    "scene_uv_out_of_bounds": DiagnosticSpec(
        title="UV Islands Outside [0, 1] Sheet",
        impact="UVs outside 0..1 wrap across unrelated parts of the texture sheet and cause mipmap bleeding.",
        fix_hint="Click Select to highlight affected vertices, then move their UVs inside the 0..1 sheet.",
        auto_fix_safe=False,
    ),
    "scene_uv_in_skin_zone": DiagnosticSpec(
        title="Non-Skin UVs in Reserved Skin-Atlas Zone",
        impact="ArcheAge's runtime character atlas reserves the right-hand L-zone (top-right 512x512, bottom-right 256x512) for the game's skin/head material; costume UVs placed there get overwritten with skin textures in-game.",
        fix_hint="Click Select Problem Verts to highlight affected vertices in Edit Mode, then pack non-skin UVs left of U=0.75 (top half) / U=0.875 (bottom half).",
        auto_fix_safe=False,
    ),
    "uv_in_skin_reserved_zone": DiagnosticSpec(
        title="Non-Skin UVs in Reserved Skin-Atlas Zone",
        impact="ArcheAge's runtime character atlas reserves the right-hand L-zone (top-right 512x512, bottom-right 256x512) for the game's skin/head material; costume UVs placed there get overwritten with skin textures in-game.",
        fix_hint="Repack non-skin costume UVs left of U=0.75 (top half) and U=0.875 (bottom half), leaving only Humanskin UVs on the right.",
        auto_fix_safe=False,
    ),
    "scene_missing_armature_mod": DiagnosticSpec(
        title="Missing Armature Modifier Link",
        impact="The costume won't follow test poses or verify weights against the locked reference skeleton.",
        fix_hint="Click Fix to link the costume mesh to the locked reference armature.",
        auto_fix_safe=True,
    ),
    "scene_vertex_limit_exceeded": DiagnosticSpec(
        title="Vertex Count Exceeds 65,535 Cap",
        impact="ArcheAge .chr uses 16-bit vertex indices; meshes over 65,535 split vertices cannot compile.",
        fix_hint="Decimate or merge vertices, or smooth sharp/UV seams to reduce split render vertices below 65,535.",
        auto_fix_safe=False,
    ),
    "scene_high_triangles": DiagnosticSpec(
        title="High Triangle Count (>12,000 tris)",
        impact="Stock ArcheAge LOD0 costumes average 6,000–9,500 tris; overly dense meshes hurt FPS in crowds.",
        fix_hint="Consider simplifying dense geometry or relying on LOD1/LOD2 decimation.",
        auto_fix_safe=False,
    ),
    "scene_slot_mismatch": DiagnosticSpec(
        title="Mesh Material Slots Exceed Template .mtl",
        impact="Faces assigned to extra slots beyond the .mtl submaterials render with missing or wrong materials.",
        fix_hint="Sync Mesh Slots in Materials or remove unused material slots on the costume object.",
        auto_fix_safe=False,
    ),
    "scene_multiple_costume_objects": DiagnosticSpec(
        title="Multiple Unjoined Meshes in AA Costume",
        impact="Only one mesh object per variant is exported; extra separate objects in AA Costume would be omitted.",
        fix_hint="Click Fix (or Join Meshes in AA Costume) to merge all pieces cleanly into one costume mesh.",
        auto_fix_safe=True,
    ),

    # --- Project & Metadata Checks ---
    "invalid_code": DiagnosticSpec(
        title="Invalid Costume Code Format",
        impact="Filenames and .chr MtlName chunks require lowercase letters, digits, and underscores only.",
        fix_hint="Rename Costume Code to lowercase e.g. sk_mycostume001.",
        auto_fix_safe=False,
    ),
    "code_prefix": DiagnosticSpec(
        title="Costume Code Missing 'sk_' Prefix",
        impact="Full-body costumes normally follow ArcheAge's sk_<code> naming convention.",
        fix_hint="Optional: prefix Costume Code with 'sk_' for clean asset paths.",
        auto_fix_safe=False,
    ),
    "id_below_minimum": DiagnosticSpec(
        title="Custom ID Below 9,000,000 Floor",
        impact="IDs under 9,000,000 collide with stock ArcheAge items and overwrite real game items.",
        fix_hint="Click Fix to assign safe IDs >= 9,000,000.",
        auto_fix_safe=True,
    ),
    "invalid_target": DiagnosticSpec(
        title="Unknown Target Client",
        impact="Only '1.2' and 'aac35' targets are supported.",
        fix_hint="Enable '1.2' and/or 'AAClassic 3.5' in project targets.",
        auto_fix_safe=False,
    ),

    # --- Textures, Materials & Look-Dev Checks ---
    "missing_gender_diffuse": DiagnosticSpec(
        title="Missing Diffuse Texture (_df)",
        impact="Every enabled gender needs a diffuse PNG/DDS texture before building.",
        fix_hint="Drop a PNG/DDS onto the 3D viewport or browse for Diffuse (_df) in Step 3 / Materials.",
        auto_fix_safe=False,
    ),
    "missing_template_mtl": DiagnosticSpec(
        title="Missing Template Material (.mtl)",
        impact="The build needs a template .mtl describing shaders and submaterials for each enabled gender.",
        fix_hint="Click Save .mtl / Write .mtl in Materials, or load a donor costume.",
        auto_fix_safe=False,
    ),
    "missing_icon": DiagnosticSpec(
        title="No Inventory Icon Set",
        impact="The costume will have a blank icon in your inventory unless an icon is set or auto-rendered.",
        fix_hint="Click Render 40x40 Icon (or keep Auto-Render Missing Icon enabled).",
        auto_fix_safe=False,
    ),
    "texture_resize": DiagnosticSpec(
        title="Texture Will Be Auto-Resized",
        impact="ArcheAge expects 2048x1024 diffuse and 40x40 icons; non-standard sizes are resized during build.",
        fix_hint="No action needed — handled automatically during build.",
        auto_fix_safe=False,
    ),
    "missing_skin_slot": DiagnosticSpec(
        title="No Locked Skin Slot (Humanskin)",
        impact="Fine for fully-covered outfits (D10), but any exposed skin faces won't get per-race skin tones.",
        fix_hint="Ignore if your costume covers 100% of the body; otherwise add a locked Humanskin slot.",
        auto_fix_safe=False,
    ),
    "mtl_12_translation": DiagnosticSpec(
        title="AAClassic Shader Translated for 1.2",
        impact="1.2 does not support Layeredmaterial or Cloth dye masks; they are auto-converted to Illum/cleared.",
        fix_hint="Enable Strict 1.2 Mode if you want these blocked instead of auto-converted.",
        auto_fix_safe=False,
    ),
    "strict_mtl_error": DiagnosticSpec(
        title="Shader Not Supported on 1.2 (Strict Mode)",
        impact="Strict 1.2 Mode blocked an AAClassic-only shader (Layeredmaterial or Cloth dye mask).",
        fix_hint="Switch the slot shader to Illum/Cloth in Materials, or disable Strict 1.2 Mode.",
        auto_fix_safe=False,
    ),
    "material_slot_mismatch": DiagnosticSpec(
        title="Mesh Slots Exceed Template .mtl",
        impact="The exported mesh uses more material slots than the template .mtl defines.",
        fix_hint="Sync Mesh Slots with your .mtl or re-save the variant mesh.",
        auto_fix_safe=False,
    ),
    "unused_mtl_slot": DiagnosticSpec(
        title="Unused Trailing Material Slot",
        impact="The .mtl defines more slots than the mesh currently uses (harmless, common on stock donors).",
        fix_hint="No action required unless a material slot was unintentionally left unassigned.",
        auto_fix_safe=False,
    ),
    "specular_warning": DiagnosticSpec(
        title="Specular Too Bright or Over-Tinted",
        impact="Median _sp > 0.35 sRGB or tint > 0.20 makes fabric look like wet plastic because ArcheAge adds diffuse tint in-engine.",
        fix_hint="Lower Base Level / Diffuse Contrib or keep Colour Tint near 0.0 in Material Finish.",
        auto_fix_safe=False,
    ),
    "normal_warning": DiagnosticSpec(
        title="Normal Map Tilt Outside Typical Range",
        impact="Median normal tilt outside 0.03–0.30 can make surfaces look completely flat or overly noisy/faceted.",
        fix_hint="Adjust Normal Depth (Normal Multiplier) or Diffuse Detail Strength.",
        auto_fix_safe=False,
    ),

    # --- Variants, Skeletons & Heels ---
    "missing_variant": DiagnosticSpec(
        title="Variant Disabled for Target",
        impact="Characters of this race/gender won't be able to see or equip this costume properly.",
        fix_hint="Enable the variant and run Auto-Fit All Same-Gender if you intend to support all races.",
        auto_fix_safe=False,
    ),
    "missing_variant_file": DiagnosticSpec(
        title="Enabled Variant Has No Mesh File",
        impact="This race/gender is enabled for build, but its .npz/.chr mesh file does not exist yet.",
        fix_hint="Run Apply to All Same-Gender Races (Auto-Fit) or Save Mesh for this variant, or uncheck it.",
        auto_fix_safe=False,
    ),
    "heel_height_range": DiagnosticSpec(
        title="Heel Height Outside 0.00–0.25 m",
        impact="Extreme heel_offset_height values can sink characters into the ground or float them in air.",
        fix_hint="Use Show Floor Plane + Auto-Measure Heel to calibrate heel height.",
        auto_fix_safe=False,
    ),
    "vertex_limit_exceeded": DiagnosticSpec(
        title="Exported Mesh Exceeds 65,535 Vertices",
        impact="CryEngine .chr uses 16-bit vertex indices and cannot store >65,535 render vertices.",
        fix_hint="Reduce mesh density or UV/normal splits and re-save the variant mesh.",
        auto_fix_safe=False,
    ),
    "high_triangle_count": DiagnosticSpec(
        title="High LOD0 Triangle Count (>12,000 tris)",
        impact="Exceeds typical ArcheAge LOD0 budget (6,000–9,500 tris); may reduce performance.",
        fix_hint="Optional: simplify mesh or ensure LOD1/LOD2 generation is enabled.",
        auto_fix_safe=False,
    ),
    "aac_bone_remap": DiagnosticSpec(
        title="AAClassic Bone Auto-Remapped for 1.2",
        impact="This AAClassic-only bone doesn't exist in 1.2, so weights are safely merged onto its 1.2 parent bone.",
        fix_hint="Handled automatically on 1.2 builds (cloth on that bone stays attached, without extra swing).",
        auto_fix_safe=False,
    ),
    "unknown_bone": DiagnosticSpec(
        title="Unknown Bone Not in Race Base Skeleton",
        impact="The game cannot animate vertices weighted to custom/renamed bones that don't exist in the race's base .chr.",
        fix_hint="Rename or transfer weights onto valid base skeleton bones (keep spaces like 'Bip01 L Thigh').",
        auto_fix_safe=False,
    ),
    "stale_race_variants": DiagnosticSpec(
        title="Other Race Meshes May Be Outdated",
        impact="You edited the master mesh more recently than other enabled races, so they won't include your latest edits.",
        fix_hint="Click Fix (or Apply to All Same-Gender Races) to re-fit all same-gender variants.",
        auto_fix_safe=False,
    ),
}


def describe_issue(check: str, raw_message: str, scope: str = "") -> dict[str, object]:
    """Return human-readable title, impact, fix_hint, and auto_fix_safe for any check ID."""
    spec = _CATALOG.get(check)
    if spec is None:
        nice = check.replace("_", " ").strip().title() or "Issue"
        return {
            "title": nice,
            "impact": raw_message,
            "fix_hint": "Review the message and update the corresponding setting.",
            "auto_fix_safe": False,
        }
    return {
        "title": spec.title,
        "impact": spec.impact,
        "fix_hint": spec.fix_hint,
        "auto_fix_safe": spec.auto_fix_safe,
    }


def humanize_cli_error(raw: str) -> str:
    """Turn raw CLI / paktool / validation stderr/stdout into a clear user-facing summary."""
    text = (raw or "").strip()
    if not text:
        return "Unknown error (check Blender system console for details)"

    low = text.lower()
    if "pre-flight validation blocked build" in low:
        # Extract the first bullet line from report.to_markdown() if present
        m = re.search(r"-\s*\*\*\[([^\]]+)\]\*\*\s*\(`([^`]+)`\):\s*(.+)", text)
        if m:
            chk, scp, msg = m.group(1), m.group(2), m.group(3).strip()
            desc = describe_issue(chk, msg, scp)
            return f"Blocked [{scp}] {desc['title']}: {msg}"
        return "Build blocked by Pre-flight Errors — open Pre-flight Checks to inspect & fix."

    if "game_pak" in low and ("locked" in low or "sharing violation" in low or "used by another process" in low or "permission" in low):
        return "Cannot modify 1.2 game_pak — close the ArcheAge 1.2 client first, then retry."

    if "sqlite" in low and ("locked" in low or "busy" in low):
        return "Cannot update compact.sqlite3 — close the 1.2 game server/client first, then retry."

    if "no such file" in low or "not found" in low:
        # Return the concise first meaningful line instead of a traceback
        for line in reversed(text.splitlines()):
            s = line.strip()
            if s and not s.startswith("File ") and not s.startswith("Traceback"):
                return s[:220]

    # Strip Python traceback noise and return last concrete error line
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for ln in reversed(lines):
        if not ln.startswith("File ") and ln != "Traceback (most recent call last):":
            return ln[:240]
    return text[:240]
