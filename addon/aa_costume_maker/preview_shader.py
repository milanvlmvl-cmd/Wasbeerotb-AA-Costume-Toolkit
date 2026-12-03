"""P5.5 ArcheAge viewport preview shader: Blinn-Phong roughness, split/colour gloss, sRGB spec, Y+ normals."""

from __future__ import annotations

import math
from pathlib import Path

import bpy
from bpy.props import BoolProperty

from . import cli_bridge, common, scene_ops, sync

PREVIEW_TAG = "aacm_preview_shader"


def blinn_phong_roughness(shininess: float) -> float:
    """Convert Blinn-Phong exponent to GGX perceptual roughness: sqrt(2 / (n + 2))."""
    n = max(1.0, float(shininess))
    return max(0.04, min(1.0, math.sqrt(2.0 / (n + 2.0))))


def _ensure_decoded_image_path(path: Path) -> Path | None:
    """Decode CryEngine `.dds` textures to a cached full-res RGBA PNG (thin alias to `common.decode_dds_cached`)."""
    return common.decode_dds_cached(path, max_size=None)


def _load_image(path: Path | None, colorspace: str) -> bpy.types.Image | None:
    """Load an image into Blender (decoding `.dds` via `aacm.dds` first) and set its colorspace."""
    if path is None or not path.is_file():
        return None
    load_path = common.decode_dds_cached(path, max_size=None)
    if load_path is None or not load_path.is_file():
        return None
    img = bpy.data.images.load(str(load_path), check_existing=True)
    img.reload()
    img.colorspace_settings.name = colorspace
    return img


def _configure_material_alpha(
    mat: bpy.types.Material,
    *,
    alpha_test: float,
    blend: bool = False,
) -> None:
    """Configure alpha blending / clip settings safely across Blender 4.0–5.3."""
    if blend:
        if hasattr(mat, "blend_method"):
            mat.blend_method = "BLEND"
        if hasattr(mat, "surface_render_method"):
            mat.surface_render_method = "BLENDED"
    else:
        if hasattr(mat, "blend_method"):
            mat.blend_method = "CLIP" if alpha_test > 0.0 else "OPAQUE"
        if hasattr(mat, "alpha_threshold"):
            mat.alpha_threshold = float(alpha_test)
        if hasattr(mat, "surface_render_method"):
            mat.surface_render_method = "DITHERED"


def _add_rgba_mix(
    nodes: bpy.types.Nodes,
    links: bpy.types.NodeLinks,
    *,
    factor: float,
    color_a: tuple[float, float, float, float] | bpy.types.NodeSocket,
    color_b: tuple[float, float, float, float] | bpy.types.NodeSocket,
    location: tuple[int, int],
    name: str = "AA_SpecTintMix",
) -> bpy.types.NodeSocket:
    """Create a Blender 4.0–5.3 compatible `ShaderNodeMix` (RGBA) and return its Result RGBA output socket."""
    mix = nodes.new("ShaderNodeMix")
    mix.name = name
    mix.data_type = "RGBA"
    mix.location = location
    mix.inputs[0].default_value = float(factor)

    rgba_inputs = [inp for inp in mix.inputs if inp.type == "RGBA"]
    rgba_outputs = [outp for outp in mix.outputs if outp.type == "RGBA"]
    in_a, in_b = rgba_inputs[0], rgba_inputs[1]

    if isinstance(color_a, tuple):
        in_a.default_value = color_a
    else:
        links.new(color_a, in_a)

    if isinstance(color_b, tuple):
        in_b.default_value = color_b
    else:
        links.new(color_b, in_b)

    return rgba_outputs[0]


def build_cut_material_nodes(
    mat: bpy.types.Material,
    *,
    show_cut_volumes: bool = False,
) -> dict:
    """Build CryEngine `Shader='Cut'` (`NoDraw`) preview nodes: invisible by default, or translucent cyan."""
    mat.use_nodes = True
    mat[PREVIEW_TAG] = True
    mat["aacm_cut_volume"] = True
    mat["aacm_preview_mode"] = "cut"
    _configure_material_alpha(mat, alpha_test=0.5, blend=show_cut_volumes)
    if hasattr(mat, "show_transparent_back"):
        mat.show_transparent_back = False

    nt = mat.node_tree
    nodes = nt.nodes
    links = nt.links
    nodes.clear()

    out = nodes.new("ShaderNodeOutputMaterial")
    out.location = (420, 0)

    trans = nodes.new("ShaderNodeBsdfTransparent")
    trans.name = "AA_CutTransparent"
    trans.location = (0, 80)
    trans.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)

    if not show_cut_volumes:
        links.new(trans.outputs["BSDF"], out.inputs["Surface"])
    else:
        emit = nodes.new("ShaderNodeEmission")
        emit.name = "AA_CutEmission"
        emit.location = (0, -100)
        emit.inputs["Color"].default_value = (0.15, 0.85, 1.0, 1.0)
        emit.inputs["Strength"].default_value = 1.5

        mix = nodes.new("ShaderNodeMixShader")
        mix.name = "AA_CutMix"
        mix.location = (220, 0)
        mix.inputs["Fac"].default_value = 0.25
        links.new(trans.outputs["BSDF"], mix.inputs[1])
        links.new(emit.outputs["Emission"], mix.inputs[2])
        links.new(mix.outputs["Shader"], out.inputs["Surface"])

    return {
        "material": mat.name,
        "mode": "cut",
        "use_glossz": False,
        "has_diffuse": False,
        "has_normal": False,
        "has_specular": False,
    }


def _resolve_nude_texture(refs_dir: Path, target: str, variant: str, suffix: str) -> Path | None:
    """Resolve `refs/<target>/game/objects/characters/<race>/<gender>/nude/<variant>_nude_<suffix>.dds`."""
    try:
        v_folder = scene_ops.variant_folder(variant)
    except Exception:
        return None
    targets: list[str] = []
    for cand in (target, "aac35", "1.2"):
        if cand and cand not in targets:
            targets.append(cand)
    for t in targets:
        p = refs_dir / t / v_folder / "nude" / f"{variant}_nude_{suffix}.dds"
        if p.is_file():
            return p
    return None


def build_skin_material_nodes(
    mat: bpy.types.Material,
    variant: str,
    refs_dir: Path,
    target: str,
) -> dict:
    """Build a race-accurate `Humanskin` preview shader using extracted nude textures."""
    v = (variant or "nu_f").strip()
    if "_" not in v:
        v = "nu_f"

    mat.use_nodes = True
    mat["aacm_locked_skin"] = True
    mat["aacm_shader"] = "Humanskin"
    mat["aacm_skin_variant"] = v
    _configure_material_alpha(mat, alpha_test=0.0, blend=False)

    nt = mat.node_tree
    nodes = nt.nodes
    links = nt.links
    nodes.clear()

    out = nodes.new("ShaderNodeOutputMaterial")
    out.location = (550, 0)

    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.name = "AA_SkinBSDF"
    bsdf.location = (220, 0)
    bsdf.inputs["Roughness"].default_value = 0.55
    sss_input = bsdf.inputs.get("Subsurface Weight")
    if sss_input is not None:
        sss_input.default_value = 0.08
    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    df_img = _load_image(_resolve_nude_texture(refs_dir, target, v, "df"), "sRGB")
    if df_img is not None:
        df_node = nodes.new("ShaderNodeTexImage")
        df_node.name = "AA_SkinDiffuse"
        df_node.label = f"Skin Diffuse ({v})"
        df_node.location = (-400, 260)
        df_node.image = df_img
        links.new(df_node.outputs["Color"], bsdf.inputs["Base Color"])
    else:
        bsdf.inputs["Base Color"].default_value = (0.82, 0.65, 0.56, 1.0)

    ddn_img = _load_image(_resolve_nude_texture(refs_dir, target, v, "ddn"), "Non-Color")
    if ddn_img is not None:
        ddn_node = nodes.new("ShaderNodeTexImage")
        ddn_node.name = "AA_SkinNormal"
        ddn_node.label = f"Skin Normal ({v})"
        ddn_node.location = (-400, -260)
        ddn_node.image = ddn_img
        nmap = nodes.new("ShaderNodeNormalMap")
        nmap.name = "AA_SkinNormalMap"
        nmap.space = "TANGENT"
        nmap.uv_map = "UVMap"
        nmap.inputs["Strength"].default_value = 1.0
        nmap.location = (-80, -260)
        links.new(ddn_node.outputs["Color"], nmap.inputs["Color"])
        links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

    sp_img = _load_image(_resolve_nude_texture(refs_dir, target, v, "sp"), "sRGB")
    spec_level_input = bsdf.inputs.get("Specular IOR Level") or bsdf.inputs.get("Specular")
    if sp_img is not None and spec_level_input is not None:
        sp_node = nodes.new("ShaderNodeTexImage")
        sp_node.name = "AA_SkinSpecular"
        sp_node.label = f"Skin Specular ({v})"
        sp_node.location = (-400, 0)
        sp_node.image = sp_img
        bw = nodes.new("ShaderNodeRGBToBW")
        bw.name = "AA_SkinSpecLuma"
        bw.location = (-100, 0)
        links.new(sp_node.outputs["Color"], bw.inputs["Color"])
        links.new(bw.outputs["Val"], spec_level_input)

    return {
        "material": mat.name,
        "mode": "skin",
        "use_glossz": False,
        "has_diffuse": df_img is not None,
        "has_normal": ddn_img is not None,
        "has_specular": sp_img is not None,
    }


def _build_inspect_nodes(
    mat: bpy.types.Material,
    *,
    inspect_channel: str,
    alpha_test: float,
    shininess: float,
    is_split: bool,
    use_glossz: bool,
    diffuse_path: Path | None,
    normal_path: Path | None,
    specular_path: Path | None,
    regions_path: Path | None,
) -> dict:
    """Build a flat emission inspection shader for DIFFUSE/NORMAL/SPEC_*/REGIONS channels."""
    nt = mat.node_tree
    nodes = nt.nodes
    links = nt.links
    nodes.clear()

    out = nodes.new("ShaderNodeOutputMaterial")
    out.location = (550, 0)

    emit = nodes.new("ShaderNodeEmission")
    emit.name = "AA_InspectEmission"
    emit.location = (120, 0)
    emit.inputs["Strength"].default_value = 1.0

    df_img = _load_image(diffuse_path, "sRGB")
    ddn_img = _load_image(normal_path, "Non-Color")
    sp_img = _load_image(specular_path, "sRGB")
    reg_img = _load_image(regions_path, "sRGB") if inspect_channel == "REGIONS" else None

    df_node = None
    if df_img is not None:
        df_node = nodes.new("ShaderNodeTexImage")
        df_node.name = "AA_Diffuse"
        df_node.location = (-450, 240)
        df_node.image = df_img

    if inspect_channel == "DIFFUSE":
        if df_node is not None:
            links.new(df_node.outputs["Color"], emit.inputs["Color"])
    elif inspect_channel == "NORMAL":
        if ddn_img is not None:
            ddn_node = nodes.new("ShaderNodeTexImage")
            ddn_node.name = "AA_Normal"
            ddn_node.location = (-450, -60)
            ddn_node.image = ddn_img
            links.new(ddn_node.outputs["Color"], emit.inputs["Color"])
        else:
            emit.inputs["Color"].default_value = (0.5, 0.5, 1.0, 1.0)
    elif inspect_channel in ("SPEC_RGB", "SPEC_R", "SPEC_G", "SPEC_B"):
        if sp_img is not None:
            sp_node = nodes.new("ShaderNodeTexImage")
            sp_node.name = "AA_Specular"
            sp_node.location = (-450, -60)
            sp_node.image = sp_img
            if inspect_channel == "SPEC_RGB":
                links.new(sp_node.outputs["Color"], emit.inputs["Color"])
            else:
                sep = nodes.new("ShaderNodeSeparateColor")
                sep.name = "AA_InspectSplit"
                sep.location = (-160, -60)
                links.new(sp_node.outputs["Color"], sep.inputs["Color"])
                chan_map = {"SPEC_R": "Red", "SPEC_G": "Green", "SPEC_B": "Blue"}
                links.new(sep.outputs[chan_map[inspect_channel]], emit.inputs["Color"])
        else:
            emit.inputs["Color"].default_value = (0.0, 0.0, 0.0, 1.0)
    elif inspect_channel == "REGIONS":
        if reg_img is not None:
            reg_node = nodes.new("ShaderNodeTexImage")
            reg_node.name = "AA_Regions"
            reg_node.location = (-450, -60)
            reg_node.image = reg_img
            links.new(reg_node.outputs["Color"], emit.inputs["Color"])
        elif df_node is not None:
            links.new(df_node.outputs["Color"], emit.inputs["Color"])

    if alpha_test > 0.0 and df_node is not None:
        cut = nodes.new("ShaderNodeMath")
        cut.name = "AA_AlphaCut"
        cut.operation = "GREATER_THAN"
        cut.inputs[1].default_value = float(alpha_test)
        cut.location = (-120, 220)
        links.new(df_node.outputs["Alpha"], cut.inputs[0])

        trans = nodes.new("ShaderNodeBsdfTransparent")
        trans.location = (120, 180)
        mix = nodes.new("ShaderNodeMixShader")
        mix.location = (340, 60)
        links.new(cut.outputs["Value"], mix.inputs["Fac"])
        links.new(trans.outputs["BSDF"], mix.inputs[1])
        links.new(emit.outputs["Emission"], mix.inputs[2])
        links.new(mix.outputs["Shader"], out.inputs["Surface"])
    else:
        links.new(emit.outputs["Emission"], out.inputs["Surface"])

    mat[PREVIEW_TAG] = True
    mat["aacm_preview_mode"] = f"inspect:{inspect_channel.lower()}"
    mat["aacm_preview_shininess"] = float(shininess)
    return {
        "material": mat.name,
        "mode": "split" if is_split else "colour",
        "use_glossz": bool(is_split and use_glossz),
        "has_diffuse": df_img is not None,
        "has_normal": ddn_img is not None,
        "has_specular": sp_img is not None,
    }


def build_archeage_material_nodes(
    mat: bpy.types.Material,
    *,
    shader: str = "Illum",
    split_gloss: bool = True,
    use_glossz: bool = True,
    shininess: float = 32.0,
    specular_level: float = 1.0,
    alpha_test: float = 0.5,
    double_sided: bool = False,
    diffuse_path: Path | None = None,
    normal_path: Path | None = None,
    specular_path: Path | None = None,
    inspect_channel: str = "LIT",
    regions_path: Path | None = None,
) -> dict:
    """Build an ArcheAge-accurate Blinn-Phong preview node tree (or channel inspector) on `mat`."""
    if shader == "Cut":
        return build_cut_material_nodes(mat, show_cut_volumes=False)

    mat.use_nodes = True
    mat.use_backface_culling = not bool(double_sided)
    _configure_material_alpha(mat, alpha_test=float(alpha_test), blend=False)

    is_split = bool(split_gloss and shader != "Cloth")
    channel = (inspect_channel or "LIT").upper()
    if channel != "LIT":
        return _build_inspect_nodes(
            mat,
            inspect_channel=channel,
            alpha_test=float(alpha_test),
            shininess=float(shininess),
            is_split=is_split,
            use_glossz=use_glossz,
            diffuse_path=diffuse_path,
            normal_path=normal_path,
            specular_path=specular_path,
            regions_path=regions_path,
        )

    nt = mat.node_tree
    nodes = nt.nodes
    links = nt.links
    nodes.clear()

    out = nodes.new("ShaderNodeOutputMaterial")
    out.location = (600, 0)

    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.name = "AA_BSDF"
    bsdf.location = (250, 0)
    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    # 1. Diffuse (_df, sRGB) + hard alpha cut-out
    df_node = nodes.new("ShaderNodeTexImage")
    df_node.name = "AA_Diffuse"
    df_node.label = "Diffuse (_df sRGB)"
    df_node.location = (-500, 300)
    df_img = _load_image(diffuse_path, "sRGB")
    if df_img is not None:
        df_node.image = df_img
        links.new(df_node.outputs["Color"], bsdf.inputs["Base Color"])
        if alpha_test > 0.0:
            cut = nodes.new("ShaderNodeMath")
            cut.name = "AA_AlphaCut"
            cut.operation = "GREATER_THAN"
            cut.inputs[1].default_value = float(alpha_test)
            cut.location = (-100, 220)
            links.new(df_node.outputs["Alpha"], cut.inputs[0])
            links.new(cut.outputs["Value"], bsdf.inputs["Alpha"])

    # 2. Normal map (_ddn, Non-Color, Tangent-space Y+ OpenGL — Blender native)
    ddn_node = nodes.new("ShaderNodeTexImage")
    ddn_node.name = "AA_Normal"
    ddn_node.label = "Normal (_ddn Y+ Non-Color)"
    ddn_node.location = (-500, -320)
    ddn_img = _load_image(normal_path, "Non-Color")
    nmap = nodes.new("ShaderNodeNormalMap")
    nmap.name = "AA_NormalMap"
    nmap.space = "TANGENT"
    nmap.uv_map = "UVMap"
    nmap.inputs["Strength"].default_value = 1.0
    nmap.location = (-100, -320)
    if ddn_img is not None:
        ddn_node.image = ddn_img
        links.new(ddn_node.outputs["Color"], nmap.inputs["Color"])
        links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

    # 3. Specular map (_sp, sampled as sRGB per spec-normal-specular.md)
    sp_node = nodes.new("ShaderNodeTexImage")
    sp_node.name = "AA_Specular"
    sp_node.label = f"Specular (_sp sRGB · {'Split RGB' if is_split else 'Colour'})"
    sp_node.location = (-500, -20)
    sp_img = _load_image(specular_path, "sRGB")

    spec_level_input = bsdf.inputs.get("Specular IOR Level") or bsdf.inputs.get("Specular")
    spec_tint_input = bsdf.inputs.get("Specular Tint")
    coat_input = bsdf.inputs.get("Coat Weight")
    sep = None

    if sp_img is not None:
        sp_node.image = sp_img
        if is_split:
            sep = nodes.new("ShaderNodeSeparateColor")
            sep.name = "AA_SplitGloss"
            sep.location = (-220, -20)
            links.new(sp_node.outputs["Color"], sep.inputs["Color"])

            # R * specular_level -> Specular IOR Level
            mul_r = nodes.new("ShaderNodeMath")
            mul_r.name = "AA_SpecIntensity"
            mul_r.operation = "MULTIPLY"
            mul_r.inputs[1].default_value = float(specular_level)
            mul_r.location = (0, 60)
            links.new(sep.outputs["Red"], mul_r.inputs[0])
            if spec_level_input is not None:
                links.new(mul_r.outputs["Value"], spec_level_input)

            # G -> Coat Weight (env-map reflection approximation)
            if coat_input is not None:
                links.new(sep.outputs["Green"], coat_input)

            # Approximate X2CustomSpecularForActor subtle diffuse tinting on Specular Tint
            if spec_tint_input is not None and spec_tint_input.type == "RGBA" and df_img is not None:
                tint_out = _add_rgba_mix(
                    nodes,
                    links,
                    factor=0.25,
                    color_a=(1.0, 1.0, 1.0, 1.0),
                    color_b=df_node.outputs["Color"],
                    location=(0, 160),
                )
                links.new(tint_out, spec_tint_input)

            # B -> Blinn-Phong per-pixel shininess -> GGX roughness = sqrt(2 / (n + 2))
            if use_glossz:
                n_mul = nodes.new("ShaderNodeMath")
                n_mul.name = "AA_GlossZ_Shininess"
                n_mul.operation = "MULTIPLY"
                n_mul.inputs[1].default_value = max(1.0, float(shininess))
                n_mul.location = (-40, -100)
                links.new(sep.outputs["Blue"], n_mul.inputs[0])

                n_add = nodes.new("ShaderNodeMath")
                n_add.operation = "ADD"
                n_add.inputs[1].default_value = 2.0
                n_add.location = (40, -100)
                links.new(n_mul.outputs["Value"], n_add.inputs[0])

                n_div = nodes.new("ShaderNodeMath")
                n_div.operation = "DIVIDE"
                n_div.inputs[0].default_value = 2.0
                n_div.location = (100, -100)
                links.new(n_add.outputs["Value"], n_div.inputs[1])

                n_sqrt = nodes.new("ShaderNodeMath")
                n_sqrt.name = "AA_BlinnPhongRoughness"
                n_sqrt.operation = "POWER"
                n_sqrt.inputs[1].default_value = 0.5
                n_sqrt.use_clamp = True
                n_sqrt.location = (160, -100)
                links.new(n_div.outputs["Value"], n_sqrt.inputs[0])
                links.new(n_sqrt.outputs["Value"], bsdf.inputs["Roughness"])
            else:
                bsdf.inputs["Roughness"].default_value = blinn_phong_roughness(shininess)
        else:
            # Colour mode (Cloth or non-split Illum): RGB multiplies specular
            bw = nodes.new("ShaderNodeRGBToBW")
            bw.name = "AA_ColourSpecLuma"
            bw.location = (-160, 20)
            links.new(sp_node.outputs["Color"], bw.inputs["Color"])
            if spec_level_input is not None:
                mul_c = nodes.new("ShaderNodeMath")
                mul_c.name = "AA_SpecIntensity"
                mul_c.operation = "MULTIPLY"
                mul_c.inputs[1].default_value = float(specular_level)
                mul_c.location = (20, 40)
                links.new(bw.outputs["Val"], mul_c.inputs[0])
                links.new(mul_c.outputs["Value"], spec_level_input)
            if spec_tint_input is not None and spec_tint_input.type == "RGBA":
                if df_img is not None:
                    tint_out = _add_rgba_mix(
                        nodes,
                        links,
                        factor=0.25,
                        color_a=(1.0, 1.0, 1.0, 1.0),
                        color_b=df_node.outputs["Color"],
                        location=(20, 140),
                    )
                    links.new(tint_out, spec_tint_input)
                else:
                    links.new(sp_node.outputs["Color"], spec_tint_input)
            bsdf.inputs["Roughness"].default_value = blinn_phong_roughness(shininess)
    else:
        if spec_tint_input is not None and spec_tint_input.type == "RGBA" and df_img is not None:
            tint_out = _add_rgba_mix(
                nodes,
                links,
                factor=0.25,
                color_a=(1.0, 1.0, 1.0, 1.0),
                color_b=df_node.outputs["Color"],
                location=(20, 140),
            )
            links.new(tint_out, spec_tint_input)
        bsdf.inputs["Roughness"].default_value = blinn_phong_roughness(shininess)

    # 4. Shader-specific surface cues (Cloth sheen, Metal metallic/coat, Glass transmission)
    if shader == "Cloth":
        sheen_w = bsdf.inputs.get("Sheen Weight")
        if sheen_w is not None:
            sheen_w.default_value = 0.4
        sheen_r = bsdf.inputs.get("Sheen Roughness")
        if sheen_r is not None:
            sheen_r.default_value = 0.55
        sheen_t = bsdf.inputs.get("Sheen Tint")
        if sheen_t is not None and sheen_t.type == "RGBA" and df_img is not None:
            links.new(df_node.outputs["Color"], sheen_t)
    elif shader == "Metal":
        metal_in = bsdf.inputs.get("Metallic")
        if metal_in is not None:
            if sep is not None:
                links.new(sep.outputs["Red"], metal_in)
            else:
                metal_in.default_value = 0.75
    elif shader == "Glass":
        trans_w = bsdf.inputs.get("Transmission Weight")
        if trans_w is not None:
            trans_w.default_value = 0.75
        ior_in = bsdf.inputs.get("IOR")
        if ior_in is not None:
            ior_in.default_value = 1.45

    mat[PREVIEW_TAG] = True
    mat["aacm_preview_mode"] = "split" if is_split else "colour"
    mat["aacm_preview_shininess"] = float(shininess)
    return {
        "material": mat.name,
        "mode": "split" if is_split else "colour",
        "use_glossz": bool(is_split and use_glossz),
        "has_diffuse": df_img is not None,
        "has_normal": ddn_img is not None,
        "has_specular": sp_img is not None,
    }


def apply_preview_shader_to_mesh(
    mesh_obj: bpy.types.Object,
    gp,
    *,
    diffuse_path: Path | None = None,
    normal_path: Path | None = None,
    specular_path: Path | None = None,
    regions_path: Path | None = None,
) -> list[dict]:
    """Apply the ArcheAge preview shader to every material slot of `mesh_obj`, using gender props `gp`.

    Map paths left as None fall back to `.preview/preview_<g>_*.png` if present, then the project's
    diffuse / bypass / material-ID paths.
    """
    from . import live_preview

    scene = bpy.context.scene
    p = scene.aacm
    gender = p.active_gender or "f"
    variant = p.active_variant or f"nu_{gender}"
    inspect_channel = p.preview_channel
    show_cut = bool(p.show_cut_volumes)

    cached_maps = live_preview.get_preview_map_paths(scene, gender)
    df_p = diffuse_path or cached_maps.get("diffuse") or common.resolve_project_path(scene, gp.diffuse)
    ddn_p = normal_path or cached_maps.get("normal") or common.resolve_project_path(scene, gp.ddn_bypass_path)
    sp_p = specular_path or cached_maps.get("specular") or common.resolve_project_path(scene, gp.sp_bypass_path)
    reg_p = regions_path or cached_maps.get("regions") or (
        common.resolve_project_path(scene, gp.material_id_map) if gp.material_id_map else None
    )

    _, refs_dir = common.get_cli_env(bpy.context)
    skin_target = scene_ops.pick_target_for_variant(scene, variant)

    results: list[dict] = []
    for idx, mat in enumerate(mesh_obj.data.materials):
        if mat is None:
            continue
        slot = gp.slots[idx] if idx < len(gp.slots) else None
        if common.is_cut_slot(mat, slot):
            results.append(build_cut_material_nodes(mat, show_cut_volumes=show_cut))
            continue
        if common.is_skin_slot(mat, slot):
            results.append(build_skin_material_nodes(mat, variant, refs_dir, skin_target))
            continue

        res = build_archeage_material_nodes(
            mat,
            shader=slot.shader if slot else "Illum",
            split_gloss=slot.split_gloss if slot else True,
            use_glossz=slot.use_glossz if slot else True,
            shininess=slot.shininess if slot else 32.0,
            specular_level=slot.specular_level if slot else 1.0,
            alpha_test=slot.alpha_test if slot else 0.5,
            double_sided=slot.double_sided if slot else False,
            diffuse_path=df_p,
            normal_path=ddn_p,
            specular_path=sp_p,
            inspect_channel=inspect_channel,
            regions_path=reg_p,
        )
        results.append(res)
    mesh_obj.data.update()
    return results


def quick_update_material_params(mesh_obj: bpy.types.Object, gp) -> int:
    """Update shader-only parameters (shininess, specular_level, alpha_test, double_sided) live in-place."""
    updated = 0
    needs_rebuild = False
    for idx, mat in enumerate(mesh_obj.data.materials):
        if mat is None:
            continue
        slot = gp.slots[idx] if idx < len(gp.slots) else None
        if common.is_cut_slot(mat, slot) or common.is_skin_slot(mat, slot):
            continue
        if not mat.get(PREVIEW_TAG) or not mat.use_nodes or mat.node_tree is None:
            needs_rebuild = True
            continue
        nodes = mat.node_tree.nodes
        mat.use_backface_culling = not bool(slot.double_sided if slot else False)
        shininess = float(slot.shininess if slot else 32.0)
        spec_lvl = float(slot.specular_level if slot else 1.0)
        alpha_test = float(slot.alpha_test if slot else 0.5)

        _configure_material_alpha(mat, alpha_test=alpha_test, blend=False)

        bsdf = nodes.get("AA_BSDF")
        glossz = nodes.get("AA_GlossZ_Shininess")
        if glossz is not None:
            glossz.inputs[1].default_value = max(1.0, shininess)
        elif bsdf is not None:
            bsdf.inputs["Roughness"].default_value = blinn_phong_roughness(shininess)

        if bsdf is not None and slot is not None and slot.shader == "Cloth":
            sheen_w = bsdf.inputs.get("Sheen Weight")
            if sheen_w is not None:
                sheen_w.default_value = 0.4

        spec_mul = nodes.get("AA_SpecIntensity")
        if spec_mul is not None:
            spec_mul.inputs[1].default_value = spec_lvl

        alpha_cut = nodes.get("AA_AlphaCut")
        if alpha_cut is not None:
            if alpha_test > 0.0:
                alpha_cut.inputs[1].default_value = alpha_test
            else:
                needs_rebuild = True
        elif alpha_test > 0.0 and nodes.get("AA_Diffuse") and nodes["AA_Diffuse"].image is not None:
            needs_rebuild = True

        mat["aacm_preview_shininess"] = shininess
        updated += 1

    if needs_rebuild:
        from . import live_preview

        scene = bpy.context.scene
        maps = live_preview.get_preview_map_paths(scene, scene.aacm.active_gender or "f")
        apply_preview_shader_to_mesh(
            mesh_obj,
            gp,
            diffuse_path=maps["diffuse"],
            normal_path=maps["normal"],
            specular_path=maps["specular"],
            regions_path=maps.get("regions"),
        )
        updated = len(mesh_obj.data.materials)
    else:
        mesh_obj.data.update()
    return updated


def apply_viewport_lighting_preset(context, preset: str) -> None:
    """Adjust 3D Viewport Material Preview studio lighting for OUTDOOR, SHADE, or STUDIO presets."""
    presets = {
        "OUTDOOR": (("sunrise.exr", "courtyard.exr", "forest.exr", "city.exr"), 1.25, 0.4),
        "SHADE": (("forest.exr", "city.exr", "interior.exr"), 0.85, 1.2),
        "STUDIO": (("studio.exr", "interior.exr"), 1.0, 0.0),
    }
    candidates, intensity, rot_z = presets.get((preset or "OUTDOOR").upper(), presets["OUTDOOR"])

    prefs = getattr(context, "preferences", None)
    available_lights: set[str] = set()
    if prefs is not None and hasattr(prefs, "studio_lights"):
        available_lights = {sl.name for sl in prefs.studio_lights if getattr(sl, "type", "") == "WORLD"}
    chosen_light = next((c for c in candidates if c in available_lights), None)

    areas: list[bpy.types.Area] = []
    wm = getattr(context, "window_manager", None)
    if wm is not None:
        for win in wm.windows:
            if win.screen is not None:
                areas.extend(win.screen.areas)
    elif getattr(context, "screen", None) is not None:
        areas.extend(context.screen.areas)

    for area in areas:
        if area.type != "VIEW_3D":
            continue
        for space in area.spaces:
            if space.type != "VIEW_3D" or not hasattr(space, "shading"):
                continue
            sh = space.shading
            if chosen_light and hasattr(sh, "studio_light"):
                try:
                    sh.studio_light = chosen_light
                except Exception:
                    pass
            if hasattr(sh, "studiolight_intensity"):
                try:
                    sh.studiolight_intensity = intensity
                except Exception:
                    pass
            if hasattr(sh, "studiolight_rotate_z"):
                try:
                    sh.studiolight_rotate_z = rot_z
                except Exception:
                    pass
        area.tag_redraw()


def apply_preview_to_scene(
    scene,
    *,
    diffuse_path: Path | None = None,
    normal_path: Path | None = None,
    specular_path: Path | None = None,
    regions_path: Path | None = None,
) -> list[dict]:
    """Apply the ArcheAge preview shader to all material slots on the active costume mesh."""
    mesh_obj = scene_ops.find_scene_costume_mesh()
    if mesh_obj is None:
        raise RuntimeError("No costume mesh found in 'AA Costume' collection")
    return apply_preview_shader_to_mesh(
        mesh_obj,
        common.active_gender_props(scene),
        diffuse_path=diffuse_path,
        normal_path=normal_path,
        specular_path=specular_path,
        regions_path=regions_path,
    )


class AACM_OT_apply_preview_shader(bpy.types.Operator):
    bl_idname = "aacm.apply_preview_shader"
    bl_label = "Apply AA Preview Shader"
    bl_description = "Build ArcheAge Blinn-Phong preview shader (split/colour gloss, sRGB spec, Y+ normals) on active mesh"

    generate_maps: BoolProperty(name="Generate _ddn/_sp via CLI", default=False)

    def execute(self, context):
        p = context.scene.aacm
        df_p = ddn_p = sp_p = reg_p = None
        if self.generate_maps:
            if not p.costume_json:
                self.report({"ERROR"}, "Create or open a costume.json project first")
                return {"CANCELLED"}
            from . import material_ops

            gender = p.active_gender or "f"
            material_ops.ensure_project_template_mtl(context.scene, gender)
            sync.save_to_json(context.scene)
            exe, refs_dir = common.get_cli_env(context)
            prev_dir = Path(p.costume_json).resolve().parent / ".preview"
            res = cli_bridge.preview_maps(
                p.costume_json,
                gender,
                prev_dir,
                variant=p.active_variant or "",
                scale=0.5 if p.preview_half_res else 1.0,
                refs_dir=str(refs_dir) if refs_dir.is_dir() else "",
                executable=exe,
            )
            if not res.ok or not res.data or not res.data.get("ok"):
                self.report({"ERROR"}, f"preview-maps failed: {res.stderr or res.stdout}")
                return {"CANCELLED"}
            df_p = Path(res.data["diffuse_png"])
            ddn_p = Path(res.data["normal_png"])
            sp_p = Path(res.data["specular_png"])
            reg_p = Path(res.data["regions_png"]) if res.data.get("regions_png") else None

        try:
            applied = apply_preview_to_scene(
                context.scene,
                diffuse_path=df_p,
                normal_path=ddn_p,
                specular_path=sp_p,
                regions_path=reg_p,
            )
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        p.last_status = f"Preview shader applied to {len(applied)} slot(s)"
        common.redraw_viewports(context)
        self.report({"INFO"}, f"Applied ArcheAge preview shader to {len(applied)} material(s)")
        return {"FINISHED"}


CLASSES = (
    AACM_OT_apply_preview_shader,
)
