"""P4.6 release builder & packagers:
  - builds a full costume release (meshes, LODs, .mtl, _df/_ddn/_sp, icons, extras, DB rows, report)
  - patches a 1.2 game_pak via journaled paktool apply
  - stages an AAClassic admin handoff folder (exact pak paths + neutral JSON/CSV DB rows + report)
"""

from __future__ import annotations

import inspect
import json
import shutil
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

from aacm import (
    build,
    config,
    db12,
    dds,
    exportdata,
    extras,
    lod,
    meshdata,
    mtl,
    normalgen as ng,
    pak,
    profiles,
    regions,
    specgen as sg,
    targets,
    validate,
)
from aacm.chr import CostumeChr
from aacm.project import CostumeProject


@dataclass
class ReleaseBuild:
    target: str
    code: str
    out_dir: Path
    pak_files: dict[str, Path] = field(default_factory=dict)  # pak path -> absolute local path
    db_rows: dict[str, list[dict]] = field(default_factory=dict)
    apply_list: Path | None = None
    report: validate.RunReport | None = None


def _load_rgba(path: Path, size: tuple[int, int]) -> tuple[np.ndarray, bool]:
    """Load PNG/DDS as (H, W, 4) uint8 resized to `size`=(W, H), returning (rgba, has_cutout_alpha)."""
    if path.suffix.lower() == ".dds":
        px = dds.read_level0(path.read_bytes())
        has_alpha = bool((px[..., 3] < 255).any())
        if px.shape[1::-1] != size:
            im = Image.fromarray(px, "RGBA").resize(size, Image.BICUBIC)
            px = np.asarray(im, dtype=np.uint8)
        return px, has_alpha
    im = Image.open(path)
    has_alpha = "A" in im.getbands()
    rgba = im.convert("RGBA")
    if rgba.size != size:
        rgba = rgba.resize(size, Image.BICUBIC)
    arr = np.asarray(rgba, dtype=np.uint8)
    has_alpha = has_alpha and bool((arr[..., 3] < 255).any())
    return arr, has_alpha


def _write_pak_file(pak_root: Path, pak_path: str, data: bytes, registry: dict[str, Path]) -> Path:
    dest = (pak_root / pak_path).resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    registry[pak_path] = dest
    return dest


def _load_and_remap_mesh(
    mesh_p: Path,
    prof: profiles.TargetProfile,
    prefix: str,
) -> tuple[exportdata.ExportMesh, list]:
    """Load an .npz or .chr mesh and remap any target-incompatible bones via `prof`."""
    if mesh_p.suffix.lower() == ".npz":
        em = exportdata.ExportMesh.load(mesh_p)
    else:
        em = lod.export_mesh_from_chr(CostumeChr.read_file(mesh_p))
    return prof.remap_mesh(em, prefix)


def _apply_material_id_if_present(rm: regions.RegionMap, id_p: Path | None) -> regions.RegionMap:
    """Apply an optional RGB material-ID override image onto `rm` at `rm.shape`."""
    if id_p is None or not id_p.is_file() or not hasattr(regions, "apply_material_id_map"):
        return rm
    id_rgb = ng.load_image(id_p, (rm.shape[1], rm.shape[0]), "RGB")
    updated = regions.apply_material_id_map(rm, id_rgb)
    return updated if updated is not None else rm


def build_release(
    project: CostumeProject,
    target: str,
    out_dir: str | Path,
    *,
    base_dir: Path | None = None,
    refs_root: Path | None = None,
    generate_lods: bool | None = None,
) -> ReleaseBuild:
    """Build all files for `project` targeting `target` ('1.2' or 'aac35') into `out_dir`."""
    refs = refs_root or config.refs_dir()
    out = Path(out_dir).resolve()
    pak_root = out / "pak"
    db_dir = out / "db"
    pak_root.mkdir(parents=True, exist_ok=True)
    db_dir.mkdir(parents=True, exist_ok=True)

    # Pre-flight validation for this target
    t_proj = CostumeProject.from_dict(project.to_dict())
    t_proj.targets = [target]
    report = validate.validate(t_proj, base_dir=base_dir, refs_root=refs)
    if not report.ok:
        raise RuntimeError("pre-flight validation blocked build:\n" + report.to_markdown())

    prof = profiles.load_profile(target, refs)
    code = project.code
    do_lods = project.lods.enabled if generate_lods is None else generate_lods
    pak_files: dict[str, Path] = {}

    # 1. Load meshes per enabled variant of this target (remapping AAC-only bones for 1.2)
    variant_meshes: dict[str, exportdata.ExportMesh] = {}
    variant_chrs: dict[str, CostumeChr] = {}
    variant_donors: dict[str, tuple[str, Path, Path]] = {}
    for v in prof.variants:
        vc = project.variants.get(v.prefix)
        if vc is None or not vc.enabled:
            continue
        mesh_p = project.resolve_path(vc.mesh, base_dir)
        assert mesh_p is not None
        em, remap_rep = _load_and_remap_mesh(mesh_p, prof, v.prefix)
        for entry in remap_rep:
            report.notes.append(
                f"{target}:{v.prefix} remapped bone {entry.source_bone!r} -> {entry.target_bone!r} "
                f"({entry.vertex_count} verts)"
            )
        variant_meshes[v.prefix] = em

        # Build LOD0 .chr from donor (fall back to vetted sk_library001 if donor is AAClassic-only)
        donor_code = vc.donor
        donor_p = refs / target / v.folder / "costume" / f"{v.prefix}_{donor_code}" / f"{v.prefix}_{donor_code}.chr"
        if not donor_p.is_file() and donor_code != targets.DEFAULT_DONOR:
            donor_code = targets.DEFAULT_DONOR
            donor_p = refs / target / v.folder / "costume" / f"{v.prefix}_{donor_code}" / f"{v.prefix}_{donor_code}.chr"
        base_p = refs / target / v.folder / "nude" / f"{v.prefix}_base.chr"
        variant_donors[v.prefix] = (donor_code, donor_p, base_p)
        donor_chr = CostumeChr.read_file(donor_p)
        base_chr = CostumeChr.read_file(base_p) if base_p.is_file() else None
        mtl_stem = f"{v.prefix}_{code}"
        built_chr, brep = build.build_chr(em, donor_chr, base_chr.bones if base_chr else None, mtl_name=mtl_stem)
        variant_chrs[v.prefix] = built_chr
        vdir = extras.variant_dir(v.prefix, code)
        _write_pak_file(pak_root, f"{vdir}/{v.prefix}_{code}.chr", built_chr.cf.to_bytes(), pak_files)
        report.notes.append(
            f"{target}:{v.prefix} LOD0: {brep['triangles']} tris, {brep['render_vertices']} rverts, "
            f"bones_added={brep['bones_added'] or 'none'}"
        )

        # Build LOD1 / LOD2 (D5: without bone list)
        if do_lods:
            d1 = lod.find_lod_donor(target, v.prefix, donor_code, 1, refs)
            d2 = lod.find_lod_donor(target, v.prefix, donor_code, 2, refs)
            c1 = project.resolve_path(vc.lod1, base_dir)
            c2 = project.resolve_path(vc.lod2, base_dir)
            if d1 is not None or d2 is not None:
                lods_built = lod.generate_lods(
                    em, built_chr, d1, d2,
                    ratios=(project.lods.lod1_ratio, project.lods.lod2_ratio),
                    custom_lod1=c1, custom_lod2=c2,
                    mtl_name=mtl_stem,
                )
                for lvl, (lchr, lrep) in lods_built.items():
                    _write_pak_file(
                        pak_root, f"{vdir}/{v.prefix}_{code}_lod{lvl}.chr", lchr.cf.to_bytes(), pak_files
                    )
                    report.notes.append(f"{target}:{v.prefix} LOD{lvl} ({lrep['source']}): {lrep['triangles']} tris")

    # 2. Per-gender shared textures (_df, _ddn, _sp) and icon
    active_genders = sorted({p.split("_")[1] for p in variant_chrs})
    gender_tex_paths: dict[str, dict[str, str]] = {}
    ng_kwargs = {"base_dir": base_dir} if "base_dir" in inspect.signature(ng.generate).parameters else {}
    sg_kwargs = {"base_dir": base_dir} if "base_dir" in inspect.signature(sg.generate).parameters else {}
    for g in active_genders:
        gcfg = project.genders[g]
        tdir = extras.shared_texture_dir(g, code)
        df_pak = f"{tdir}/nu_{g}_{code}_df.dds"
        ddn_pak = f"{tdir}/nu_{g}_{code}_ddn.dds"
        sp_pak = f"{tdir}/nu_{g}_{code}_sp.dds"
        gender_tex_paths[g] = {
            "Diffuse": df_pak,
            "Normalmap": ddn_pak,
            "Bumpmap": ddn_pak,
            "Specular": sp_pak,
        }

        diff_p = project.resolve_path(gcfg.diffuse, base_dir)
        assert diff_p is not None
        df_rgba, has_alpha = _load_rgba(diff_p, (dds.DIFFUSE.width, dds.DIFFUSE.height))
        df_bytes = dds.write_diffuse(df_rgba[..., :3], df_rgba[..., 3] if has_alpha else None)
        _write_pak_file(pak_root, df_pak, df_bytes, pak_files)

        # Representative variant for region map (prefer nu_<g>)
        rep_v = f"nu_{g}" if f"nu_{g}" in variant_chrs else next(p for p in variant_chrs if p.endswith(f"_{g}"))
        tpl_p = project.resolve_path(gcfg.template_mtl, base_dir)
        assert tpl_p is not None
        slots = regions.slots_from_mtl(tpl_p)
        s_mesh = meshdata.from_chr(variant_chrs[rep_v])
        id_p = project.resolve_path(getattr(gcfg, "material_id_map", None), base_dir)

        rm_ddn = regions.build(s_mesh, slots, dds.NORMAL.width, dds.NORMAL.height, padding=gcfg.normal.padding)
        rm_ddn = _apply_material_id_if_present(rm_ddn, id_p)
        ddn_res = ng.generate(df_rgba[..., :3], rm_ddn, gcfg.normal, **ng_kwargs)
        _write_pak_file(pak_root, ddn_pak, ddn_res.dds, pak_files)
        for w in ddn_res.warnings:
            report.add(validate.Level.WARNING, "normal_warning", f"{target}:{g}", w)

        sp_spec = dds.MapSpec(2048, 1024, 9, b"DXT1", dds.CRY_SRGB) if gcfg.specular.full_res else dds.SPECULAR
        rm_sp = regions.build(s_mesh, slots, sp_spec.width, sp_spec.height, padding=gcfg.specular.padding)
        rm_sp = _apply_material_id_if_present(rm_sp, id_p)
        sp_res = sg.generate(df_rgba[..., :3], ddn_res.normals, rm_sp, gcfg.specular, sp_spec, **sg_kwargs)
        _write_pak_file(pak_root, sp_pak, sp_res.dds, pak_files)
        for w in sp_res.warnings:
            report.add(validate.Level.WARNING, "specular_warning", f"{target}:{g}", w)

        icon_p = project.resolve_path(gcfg.icon, base_dir)
        if icon_p and icon_p.is_file():
            icon_rgba, _ = _load_rgba(icon_p, (dds.ICON.width, dds.ICON.height))
            icon_pak = f"game/ui/icon/costume_set/nu_{g}_{code}.dds"
            _write_pak_file(pak_root, icon_pak, dds.write_icon(icon_rgba), pak_files)

        # Extras binary DDS textures (dye mask, dyeing diffuse fallback, colour variant diffuses)
        if project.extras.dyeing:
            mask_p = project.resolve_path(gcfg.dye_mask, base_dir)
            if mask_p and mask_p.is_file():
                mask_rgba, _ = _load_rgba(mask_p, (dds.DIFFUSE.width, dds.DIFFUSE.height))
                mask_bytes = dds.write_diffuse(mask_rgba[..., :3], None)
                _write_pak_file(pak_root, extras.default_dye_mask_path(g, code), mask_bytes, pak_files)
            dyeing_df_pak = f"{tdir}/nu_{g}_{code}_dyeing_df.dds"
            if dyeing_df_pak not in pak_files:
                _write_pak_file(pak_root, dyeing_df_pak, df_bytes, pak_files)

        for cv in project.extras.colour_variants:
            cv_rel = cv.diffuse_f if g == "f" else cv.diffuse_m
            cv_p = project.resolve_path(cv_rel, base_dir)
            if cv_p and cv_p.is_file():
                cv_rgba, cv_alpha = _load_rgba(cv_p, (dds.DIFFUSE.width, dds.DIFFUSE.height))
                cv_bytes = dds.write_diffuse(cv_rgba[..., :3], cv_rgba[..., 3] if cv_alpha else None)
                suf = cv.suffix.lstrip("_")
                _write_pak_file(pak_root, f"{tdir}/nu_{g}_{code}_{suf}_df.dds", cv_bytes, pak_files)

    # 3. Per-variant .mtl + optional extras
    for prefix in variant_chrs:
        _, g = prefix.split("_", 1)
        gcfg = project.genders[g]
        tpl_p = project.resolve_path(gcfg.template_mtl, base_dir)
        assert tpl_p is not None
        tpl = mtl.parse(tpl_p)

        mres = mtl.generate(
            tpl, target, prefix,
            src_target="aac35" if target == "1.2" else target,
            textures=gender_tex_paths[g],
            strict=project.strict,
            refs_root=refs,
        )
        vdir = extras.variant_dir(prefix, code)
        _write_pak_file(pak_root, f"{vdir}/{prefix}_{code}.mtl", mres.xml.encode("utf-8"), pak_files)
        for w in mres.warnings:
            report.notes.append(f"{target}:{prefix} mtl: {w}")

        # Optional extras
        if project.extras.dyeing:
            db = extras.build_dyeing(
                mres.material, target, prefix, code, strict=project.strict, refs_root=refs
            )
            for p_rel, raw in db.files.items():
                _write_pak_file(pak_root, p_rel, raw, pak_files)
        for cv in project.extras.colour_variants:
            cb = extras.build_colour_variant(
                mres.material, target, prefix, code, cv.suffix, strict=project.strict, refs_root=refs
            )
            for p_rel, raw in cb.files.items():
                _write_pak_file(pak_root, p_rel, raw, pak_files)
        if project.extras.hood.enabled and prefix in project.extras.hood.meshes:
            hood_p = project.resolve_path(project.extras.hood.meshes[prefix], base_dir)
            hood_chr_bytes: bytes | None = None
            hood_lod1_bytes: bytes | None = None
            hood_lod2_bytes: bytes | None = None
            if hood_p and hood_p.is_file():
                hood_em, _ = _load_and_remap_mesh(hood_p, prof, prefix)
                donor_code, donor_p, base_p = variant_donors[prefix]
                donor_chr = CostumeChr.read_file(donor_p)
                base_chr = CostumeChr.read_file(base_p) if base_p.is_file() else None
                mtl_stem = f"{prefix}_{code}"
                hood_chr, _ = build.build_chr(
                    hood_em, donor_chr, base_chr.bones if base_chr else None, mtl_name=mtl_stem
                )
                hood_chr_bytes = hood_chr.cf.to_bytes()
                if do_lods:
                    d1 = lod.find_lod_donor(target, prefix, donor_code, 1, refs)
                    d2 = lod.find_lod_donor(target, prefix, donor_code, 2, refs)
                    if d1 is not None or d2 is not None:
                        hood_lods = lod.generate_lods(
                            hood_em, hood_chr, d1, d2,
                            ratios=(project.lods.lod1_ratio, project.lods.lod2_ratio),
                            mtl_name=mtl_stem,
                        )
                        if 1 in hood_lods:
                            hood_lod1_bytes = hood_lods[1][0].cf.to_bytes()
                        if 2 in hood_lods:
                            hood_lod2_bytes = hood_lods[2][0].cf.to_bytes()
            hb = extras.build_hood_variant(
                prefix, code,
                hood_chr_bytes=hood_chr_bytes,
                hood_lod1_bytes=hood_lod1_bytes,
                hood_lod2_bytes=hood_lod2_bytes,
            )
            for p_rel, raw in hb.files.items():
                _write_pak_file(pak_root, p_rel, raw, pak_files)

    # 4. DB rows + SQL + neutral JSON/CSV
    rows = db12.build_rows(project, target)
    (db_dir / "insert.sql").write_text(db12.to_sql(rows), encoding="utf-8")
    (db_dir / "delete.sql").write_text(db12.to_delete_sql(rows), encoding="utf-8")
    db12.export_neutral(rows, db_dir)

    # 5. paktool apply list (absolute paths) + run report
    apply_list = out / "apply.txt"
    apply_list.write_text(
        "".join(f"{pak_p}\t{local_p.resolve()}\n" for pak_p, local_p in sorted(pak_files.items())),
        encoding="utf-8",
    )
    report.save(out / "report.md", out / "report.json")
    return ReleaseBuild(target, code, out, pak_files, rows, apply_list, report)


def patch_12_pak(release: ReleaseBuild, pak_path: str | Path) -> str:
    """Apply a 1.2 ReleaseBuild into a game_pak via journaled paktool apply. Returns paktool status."""
    pk = pak.Pak(pak_path)
    pk.apply(sorted(release.pak_files.items()))
    return pk.status()


def package_aaclassic_folder(release: ReleaseBuild, dest_dir: str | Path) -> Path:
    """Stage an AAClassic admin handoff folder with exact pak paths + neutral JSON/CSV DB rows + report."""
    dest = Path(dest_dir).resolve()
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(release.out_dir / "pak", dest)
    shutil.copytree(release.out_dir / "db", dest / "db")
    shutil.copy2(release.out_dir / "report.md", dest / "report.md")
    shutil.copy2(release.out_dir / "report.json", dest / "report.json")
    return dest


def stage_web_sfx_zip(
    zip_path: str | Path,
    pak_root: Path,
    variant_prefix: str,
    code: str,
    registry: dict[str, Path],
) -> bool:
    """Stage .cdf and sfx/game/** files from a web-viewer baked ZIP whose manifest has hasSfx=true.

    Returns True if SFX assets (including .cdf) were staged, False otherwise.
    When True, callers should pass `use_cdf=True` (or `sfx_variants`) to `db12.build_rows()`
    so `item_assets.path` points to the `.cdf` instead of `.chr`.
    """
    zp = Path(zip_path)
    if not zp.is_file():
        return False
    with zipfile.ZipFile(zp, "r") as zf:
        names = zf.namelist()
        manifest_name = next((n for n in names if n == "manifest.json" or n.endswith("/manifest.json")), None)
        if not manifest_name:
            return False
        manifest = json.loads(zf.read(manifest_name).decode("utf-8"))
        if not manifest.get("hasSfx"):
            return False
        sfx_info = manifest.get("sfx") or {}
        cdf_name = sfx_info.get("cdfFile") or manifest.get("assetEntryFile")
        prefix = manifest_name[: -len("manifest.json")]
        vdir = extras.variant_dir(variant_prefix, code)
        staged = False
        if cdf_name:
            cdf_entry = prefix + cdf_name
            if cdf_entry in names:
                _write_pak_file(pak_root, f"{vdir}/{variant_prefix}_{code}.cdf", zf.read(cdf_entry), registry)
                staged = True
        sfx_prefix = prefix + "sfx/"
        for entry in names:
            if not entry.startswith(sfx_prefix) or entry.endswith("/"):
                continue
            rel_pak = entry[len(sfx_prefix):].lstrip("/")
            if rel_pak.startswith("game/"):
                _write_pak_file(pak_root, rel_pak, zf.read(entry), registry)
                staged = True
        return staged
