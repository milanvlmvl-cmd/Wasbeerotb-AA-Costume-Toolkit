"""Headless Blender checks for P5.13: Material-ID Paint Helper & High-Poly Normal Bake."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import bmesh
import bpy
import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "addon"))
sys.path.insert(0, str(REPO_ROOT / "src"))

import aa_costume_maker  # noqa: E402
from aa_costume_maker import paint_bake_ops, sync  # noqa: E402


def _make_uv_plane(name: str, collection: bpy.types.Collection, *, subdivisions: int = 0, bump: float = 0.0) -> bpy.types.Object:
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=max(1, subdivisions + 1), y_segments=max(1, subdivisions + 1), size=1.0)
    if bump != 0.0:
        for v in bm.verts:
            # Smooth dome/wave displacement in Z for non-trivial tangent-space normals
            r2 = v.co.x * v.co.x + v.co.y * v.co.y
            v.co.z = bump * (1.0 - min(1.0, r2))
    uv_layer = bm.loops.layers.uv.new("UVMap")
    for face in bm.faces:
        face.smooth = True
        for loop in face.loops:
            u = (loop.vert.co.x + 1.0) * 0.5
            v = (loop.vert.co.y + 1.0) * 0.5
            loop[uv_layer].uv = (u, v)
    bm.to_mesh(me)
    bm.free()
    me.update()

    obj = bpy.data.objects.new(name, me)
    collection.objects.link(obj)
    return obj


def _load_png_rgba_float(path: Path) -> tuple[int, int, np.ndarray]:
    img = bpy.data.images.load(str(path), check_existing=False)
    try:
        w, h = int(img.size[0]), int(img.size[1])
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        return w, h, buf.reshape(h, w, 4)
    finally:
        bpy.data.images.remove(img, do_unlink=True)


def main() -> None:
    aa_costume_maker.register()
    registered_extra = []
    for cls in paint_bake_ops.CLASSES:
        if not hasattr(bpy.types, cls.__name__):
            bpy.utils.register_class(cls)
            registered_extra.append(cls)

    try:
        with tempfile.TemporaryDirectory(prefix="aacm_p5_13_") as tmp:
            proj_dir = Path(tmp)
            scene = bpy.context.scene
            scene.aacm.active_gender = "f"
            cj_path = sync.save_to_json(scene, proj_dir / "costume.json")

            # 1. Test Material-ID map creation & palette population
            id_res = bpy.ops.aacm.create_material_id_map(width=256, height=128)
            id_status = scene.aacm.last_status
            id_png = proj_dir / "textures" / "material_id_f.png"
            id_exists = id_png.is_file()
            id_size = [0, 0]
            id_mean_rgb = [0.0, 0.0, 0.0]
            if id_exists:
                w, h, rgba = _load_png_rgba_float(id_png)
                id_size = [w, h]
                id_mean_rgb = [float(rgba[:, :, c].mean()) for c in range(3)]

            pal = bpy.data.palettes.get("AA Material Regions")
            pal_count = len(pal.colors) if pal is not None else 0
            pal_colors = [[float(c.color[0]), float(c.color[1]), float(c.color[2])] for c in pal.colors] if pal else []

            # 2. Create UV-unwrapped low-poly mesh in "AA Costume" and displaced high-poly mesh
            cos_col = bpy.data.collections.get("AA Costume") or bpy.data.collections.new("AA Costume")
            if cos_col.name not in scene.collection.children:
                scene.collection.children.link(cos_col)
            hp_col = bpy.data.collections.new("AA HighPoly")
            scene.collection.children.link(hp_col)

            low_obj = _make_uv_plane("nu_f_costume", cos_col, subdivisions=0, bump=0.0)
            low_mat = bpy.data.materials.new("cos_test")
            if hasattr(low_mat, "use_nodes") and not low_mat.use_nodes:
                low_mat.use_nodes = True
            low_obj.data.materials.append(low_mat)
            nodes_before = len(low_mat.node_tree.nodes)

            high_obj = _make_uv_plane("nu_f_highpoly", hp_col, subdivisions=6, bump=0.03)

            # Record pre-bake render state & selection
            scene.render.engine = "BLENDER_EEVEE" if "BLENDER_EEVEE" in [e.identifier for e in scene.render.bl_rna.properties["engine"].enum_items] else scene.render.engine
            engine_before = scene.render.engine
            samples_before = scene.cycles.samples if hasattr(scene, "cycles") else None
            scene.cycles.samples = 16
            samples_before = scene.cycles.samples

            for o in bpy.context.view_layer.objects:
                o.select_set(False)
            low_obj.select_set(True)
            bpy.context.view_layer.objects.active = low_obj

            # 3. Run high-poly normal bake
            bake_res = bpy.ops.aacm.bake_highpoly_normal(
                highpoly_name=high_obj.name,
                cage_extrusion=0.05,
                width=128,
                height=64,
            )

            nodes_after = len(low_mat.node_tree.nodes)
            temp_nodes_remaining = [n.name for n in low_mat.node_tree.nodes if n.name.startswith("AACM_TempBake")]
            engine_after = scene.render.engine
            samples_after = scene.cycles.samples if hasattr(scene, "cycles") else None
            active_after = bpy.context.view_layer.objects.active.name if bpy.context.view_layer.objects.active else None

            bake_png = proj_dir / "textures" / "baked_f_ddn.png"
            bake_exists = bake_png.is_file()
            bake_bytes = bake_png.stat().st_size if bake_exists else 0
            bake_size = [0, 0]
            bake_mean_rgb = [0.0, 0.0, 0.0]
            bake_std_rg = [0.0, 0.0]
            if bake_exists:
                bw, bh, brgba = _load_png_rgba_float(bake_png)
                bake_size = [bw, bh]
                bake_mean_rgb = [float(brgba[:, :, c].mean()) for c in range(3)]
                bake_std_rg = [float(brgba[:, :, 0].std()), float(brgba[:, :, 1].std())]

            cj_data = json.loads(cj_path.read_text(encoding="utf-8"))
            cj_bake = cj_data["genders"]["f"]["normal"]["bake"]

            result = {
                "palette_keys": list(paint_bake_ops.REGION_PALETTE_COLORS.keys()),
                "id_res": list(id_res),
                "id_status": id_status,
                "id_exists": id_exists,
                "id_size": id_size,
                "id_mean_rgb": id_mean_rgb,
                "pal_count": pal_count,
                "pal_colors": pal_colors,
                "bake_res": list(bake_res),
                "bake_exists": bake_exists,
                "bake_bytes": bake_bytes,
                "bake_size": bake_size,
                "bake_mean_rgb": bake_mean_rgb,
                "bake_std_rg": bake_std_rg,
                "cj_bake_path": cj_bake["path"],
                "cj_bake_enabled": cj_bake["enabled"],
                "nodes_before": nodes_before,
                "nodes_after": nodes_after,
                "temp_nodes_remaining": temp_nodes_remaining,
                "engine_before": engine_before,
                "engine_after": engine_after,
                "samples_before": samples_before,
                "samples_after": samples_after,
                "active_after": active_after,
            }
    finally:
        for cls in reversed(registered_extra):
            bpy.utils.unregister_class(cls)
        aa_costume_maker.unregister()

    print("AACM_RESULT " + json.dumps(result))


if __name__ == "__main__":
    main()
