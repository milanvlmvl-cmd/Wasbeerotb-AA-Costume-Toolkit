"""P5.5 ArcheAge viewport preview shader: Blinn-Phong roughness, split/colour gloss, sRGB spec, Y+ normals."""

from __future__ import annotations

import math
from pathlib import Path

import bpy
from bpy.props import BoolProperty

from . import cli_bridge, material_ops, scene_ops, sync, variant_ops

PREVIEW_TAG = "aacm_preview_shader"


def blinn_phong_roughness(shininess: float) -> float:
    """Convert Blinn-Phong exponent to GGX perceptual roughness: sqrt(2 / (n + 2))."""
    n = max(1.0, float(shininess))
    return max(0.04, min(1.0, math.sqrt(2.0 / (n + 2.0))))


def _load_image(path: Path | None, colorspace: str) -> bpy.types.Image | None:
    if path is None or not path.is_file():
        return None
    img = bpy.data.images.load(str(path), check_existing=True)
    img.reload()
    img.colorspace_settings.name = colorspace
    return img


def build_archeage_material_nodes(
    mat: bpy.types.Material,
    *,
    shader: str = "Illum",
    split_gloss: bool = True,
    use_glossz: bool = True,
    shininess: float = 32.0,
    specular_level: float = 1.0,
    alpha_test: float = 0.5,
    diffuse_path: Path | None = None,
    normal_path: Path | None = None,
    specular_path: Path | None = None,
) -> dict:
    """Build an ArcheAge-accurate Blinn-Phong preview node tree on `mat`."""
    mat.use_nodes = True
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

    # 3. Specular map (_sp, sampled as sRGB per spec-normal-specular.md!)
    is_split = bool(split_gloss and shader != "Cloth")
    sp_node = nodes.new("ShaderNodeTexImage")
    sp_node.name = "AA_Specular"
    sp_node.label = f"Specular (_sp sRGB · {'Split RGB' if is_split else 'Colour'})"
    sp_node.location = (-500, -20)
    sp_img = _load_image(specular_path, "sRGB")

    spec_level_input = bsdf.inputs.get("Specular IOR Level") or bsdf.inputs.get("Specular")
    spec_tint_input = bsdf.inputs.get("Specular Tint")
    coat_input = bsdf.inputs.get("Coat Weight")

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
                mul_c.operation = "MULTIPLY"
                mul_c.inputs[1].default_value = float(specular_level)
                mul_c.location = (20, 40)
                links.new(bw.outputs["Val"], mul_c.inputs[0])
                links.new(mul_c.outputs["Value"], spec_level_input)
            if spec_tint_input is not None and spec_tint_input.type == "RGBA":
                links.new(sp_node.outputs["Color"], spec_tint_input)
            bsdf.inputs["Roughness"].default_value = blinn_phong_roughness(shininess)
    else:
        bsdf.inputs["Roughness"].default_value = blinn_phong_roughness(shininess)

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
) -> list[dict]:
    """Apply the ArcheAge preview shader to every non-skin material slot of `mesh_obj`, using gender props `gp`.

    Map paths left as None fall back to the project's own diffuse / bypass maps.
    """
    scene = bpy.context.scene
    df_p = diffuse_path or variant_ops.resolve_project_path(scene, gp.diffuse)
    ddn_p = normal_path or variant_ops.resolve_project_path(scene, gp.ddn_bypass_path)
    sp_p = specular_path or variant_ops.resolve_project_path(scene, gp.sp_bypass_path)

    results: list[dict] = []
    for idx, mat in enumerate(mesh_obj.data.materials):
        if mat is None or mat.get("aacm_locked_skin"):
            continue
        slot = gp.slots[idx] if idx < len(gp.slots) else None
        if slot is not None and slot.is_skin:
            continue
        res = build_archeage_material_nodes(
            mat,
            shader=slot.shader if slot else "Illum",
            split_gloss=slot.split_gloss if slot else True,
            use_glossz=slot.use_glossz if slot else True,
            shininess=slot.shininess if slot else 32.0,
            specular_level=slot.specular_level if slot else 1.0,
            alpha_test=slot.alpha_test if slot else 0.5,
            diffuse_path=df_p,
            normal_path=ddn_p,
            specular_path=sp_p,
        )
        results.append(res)
    mesh_obj.data.update()
    return results


def apply_preview_to_scene(
    scene,
    *,
    diffuse_path: Path | None = None,
    normal_path: Path | None = None,
    specular_path: Path | None = None,
) -> list[dict]:
    """Apply the ArcheAge preview shader to all non-skin material slots on the active costume mesh."""
    mesh_obj = scene_ops.find_scene_costume_mesh()
    if mesh_obj is None:
        raise RuntimeError("No costume mesh found in 'AA Costume' collection")
    return apply_preview_shader_to_mesh(
        mesh_obj,
        material_ops.active_gender_props(scene),
        diffuse_path=diffuse_path,
        normal_path=normal_path,
        specular_path=specular_path,
    )


class AACM_OT_apply_preview_shader(bpy.types.Operator):
    bl_idname = "aacm.apply_preview_shader"
    bl_label = "Apply AA Preview Shader"
    bl_description = "Build ArcheAge Blinn-Phong preview shader (split/colour gloss, sRGB spec, Y+ normals) on active mesh"

    generate_maps: BoolProperty(name="Generate _ddn/_sp via CLI", default=False)

    def execute(self, context):
        p = context.scene.aacm
        df_p = ddn_p = sp_p = None
        if self.generate_maps:
            if not p.costume_json:
                self.report({"ERROR"}, "Create or open a costume.json project first")
                return {"CANCELLED"}
            sync.save_to_json(context.scene)
            addon = context.preferences.addons.get(__package__)
            exe = addon.preferences.aacm_executable if addon else ""
            refs_cfg = addon.preferences.refs_dir if addon else ""
            prev_dir = Path(p.costume_json).resolve().parent / ".preview"
            res = cli_bridge.preview_maps(
                p.costume_json,
                p.active_gender,
                prev_dir,
                variant=p.active_variant or "",
                scale=0.5 if p.preview_half_res else 1.0,
                refs_dir=refs_cfg,
                executable=exe,
            )
            if not res.ok or not res.data or not res.data.get("ok"):
                self.report({"ERROR"}, f"preview-maps failed: {res.stderr or res.stdout}")
                return {"CANCELLED"}
            df_p = Path(res.data["diffuse_png"])
            ddn_p = Path(res.data["normal_png"])
            sp_p = Path(res.data["specular_png"])

        try:
            applied = apply_preview_to_scene(
                context.scene,
                diffuse_path=df_p,
                normal_path=ddn_p,
                specular_path=sp_p,
            )
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        p.last_status = f"Preview shader applied to {len(applied)} slot(s)"
        self.report({"INFO"}, f"Applied ArcheAge preview shader to {len(applied)} material(s)")
        return {"FINISHED"}


CLASSES = (
    AACM_OT_apply_preview_shader,
)
