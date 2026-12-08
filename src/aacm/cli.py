"""Command-line entry point for `aacm`."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from aacm import __version__, config

# Configured via `db_paths` in aacm.local.json (empty by default for portability).
DEFAULT_12_DB_PATHS: list[Path] = []


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aacm",
        description="ArcheAge costume maker: builds costumes for the 1.2 and AAClassic clients.",
    )
    parser.add_argument("--version", action="version", version=f"aacm {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    # --- refs ---
    refs = sub.add_parser("refs", help="reference library extracted from a target's game_pak")
    refs_sub = refs.add_subparsers(dest="refs_command", metavar="<build|check>", required=True)
    for name, text in (("build", "extract the reference files and write the manifest"),
                       ("check", "verify the reference library against its manifest")):
        p = refs_sub.add_parser(name, help=text)
        p.add_argument("--target", required=True, help="1.2 or aac35")
        p.add_argument("--refs", type=Path, help="reference library folder (default: from aacm.local.json or ./refs)")
        if name == "build":
            p.add_argument("--pak", type=Path, help="game_pak to read (default: from aacm.local.json)")
            p.add_argument("--donor", default=None, help="donor costume code (default: sk_library001)")

    # --- chr ---
    chr_ = sub.add_parser("chr", help="inspect or patch a costume .chr")
    chr_sub = chr_.add_subparsers(dest="chr_command", metavar="<info|check|shift>", required=True)
    p = chr_sub.add_parser("info", help="print a summary of a .chr")
    p.add_argument("file", type=Path)
    p = chr_sub.add_parser("check", help="check that a .chr's chunks agree with each other")
    p.add_argument("file", type=Path)
    p = chr_sub.add_parser("shift", help="move the mesh relative to its skeleton (test patch for P1.3)")
    p.add_argument("file", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--x", type=float, default=0.0, help="metres")
    p.add_argument("--y", type=float, default=0.0, help="metres")
    p.add_argument("--z", type=float, default=0.0, help="metres (up)")

    # --- build ---
    b = sub.add_parser("build", help="build a costume .chr from a Blender export (.npz) and a donor .chr")
    b.add_argument("export", type=Path)
    b.add_argument("donor", type=Path)
    b.add_argument("out", type=Path)
    b.add_argument("--base", type=Path, help="race base skeleton (<r>_<g>_base.chr) for bones the donor lacks")
    b.add_argument("--materials", help="comma-separated .mtl submaterial index per Blender slot, e.g. 0,2,1")

    # --- project ---
    proj = sub.add_parser("project", help="create or inspect a costume.json project")
    proj_sub = proj.add_subparsers(dest="project_command", metavar="<init>", required=True)
    p = proj_sub.add_parser("init", help="create a new costume project folder and costume.json")
    p.add_argument("dir", type=Path, help="project directory to create")
    p.add_argument("--code", required=True, help="costume code, e.g. sk_mycostume001")
    p.add_argument("--name", required=True, help="in-game item name")
    p.add_argument("--description", default="", help="in-game item tooltip description")
    p.add_argument("--targets", default="1.2,aac35", help="comma-separated targets (1.2,aac35)")
    p.add_argument("--donor", default="sk_library001", help="default donor costume code")
    p.add_argument("--json", action="store_true", dest="as_json", help="emit JSON output")

    # --- validate ---
    v = sub.add_parser("validate", help="run pre-flight checks on a costume.json")
    v.add_argument("project", type=Path, help="path to costume.json")
    v.add_argument("--refs", type=Path, help="reference library folder")
    v.add_argument("--json", action="store_true", dest="as_json", help="emit JSON report")

    # --- release ---
    rel = sub.add_parser("release", help="build a full release for a target (1.2 or aac35)")
    rel.add_argument("project", type=Path, help="path to costume.json")
    rel.add_argument("--target", required=True, choices=("1.2", "aac35"))
    rel.add_argument("--out", type=Path, required=True, help="output release directory")
    rel.add_argument("--refs", type=Path, help="reference library folder")
    rel.add_argument("--no-lods", action="store_true", help="skip LOD1/LOD2 generation")
    rel.add_argument("--json", action="store_true", dest="as_json", help="emit JSON summary")

    # --- patch-12 ---
    p12 = sub.add_parser("patch-12", help="apply a 1.2 release into game_pak (journaled) and optionally compact.sqlite3")
    p12.add_argument("release_dir", type=Path, help="output directory from `aacm release --target 1.2`")
    p12.add_argument("--pak", type=Path, help="1.2 game_pak path (default: from aacm.local.json)")
    p12.add_argument("--apply-db", action="store_true", help="also apply DB rows to 1.2 compact.sqlite3 files")
    p12.add_argument("--db", type=Path, action="append", default=[], help="explicit compact.sqlite3 path(s)")
    p12.add_argument("--json", action="store_true", dest="as_json", help="emit JSON summary")

    # --- restore-12 ---
    r12 = sub.add_parser("restore-12", help="restore 1.2 game_pak from journal and optionally restore DB backups")
    r12.add_argument("--pak", type=Path, help="1.2 game_pak path (default: from aacm.local.json)")
    r12.add_argument("--restore-db", action="store_true", help="also restore .aacm-bak compact.sqlite3 backups")
    r12.add_argument("--db", type=Path, action="append", default=[], help="explicit compact.sqlite3 path(s)")
    r12.add_argument("--json", action="store_true", dest="as_json", help="emit JSON summary")

    # --- export-aac ---
    ea = sub.add_parser("export-aac", help="stage an AAClassic admin handoff folder from a release")
    ea.add_argument("release_dir", type=Path, help="output directory from `aacm release --target aac35`")
    ea.add_argument("--dest", type=Path, required=True, help="destination folder for AAClassic handoff")
    ea.add_argument("--json", action="store_true", dest="as_json", help="emit JSON summary")

    # --- skeleton-info ---
    si = sub.add_parser("skeleton-info", help="list base skeleton bones and rope bones for a variant")
    si.add_argument("--target", default="1.2", choices=("1.2", "aac35"))
    si.add_argument("--variant", required=True, help="variant prefix, e.g. nu_f")
    si.add_argument("--donor", default="", help="optional donor costume code, e.g. sk_library001")
    si.add_argument("--refs", type=Path, help="reference library folder")
    si.add_argument("--json", action="store_true", dest="as_json", help="emit JSON output")

    # --- preview-maps ---
    pm = sub.add_parser("preview-maps", help="generate preview _ddn.png and _sp.png for viewport preview")
    pm.add_argument("project", type=Path, help="path to costume.json")
    pm.add_argument("--gender", required=True, choices=("f", "m"))
    pm.add_argument("--out", type=Path, required=True, help="output directory for PNG previews")
    pm.add_argument("--variant", default=None, help="variant prefix for UV regions (default: nu_<gender>)")
    pm.add_argument("--scale", type=float, default=1.0, help="resolution scale (e.g. 0.5 for fast half-res preview)")
    pm.add_argument("--refs", type=Path, help="reference library folder")
    pm.add_argument("--json", action="store_true", dest="as_json", help="emit JSON summary")

    # --- pak-status ---
    ps = sub.add_parser("pak-status", help="check whether 1.2 game_pak is stock or journal-patched")
    ps.add_argument("--pak", type=Path, help="1.2 game_pak path (default: from aacm.local.json)")
    ps.add_argument("--json", action="store_true", dest="as_json", help="emit JSON summary")

    # --- next-id ---
    ni = sub.add_parser("next-id", help="return the next unused custom item ID (>= 9,000,000)")
    ni.add_argument("--db", type=Path, help="compact.sqlite3 path (default: 1.2 client DB)")
    ni.add_argument(
        "--projects", type=Path, action="append", default=None,
        help="folder of costume projects whose IDs count as taken (repeatable; default: ~/AA_Costumes and the repo out/)",
    )
    ni.add_argument("--json", action="store_true", dest="as_json", help="emit JSON summary")

    # --- donors ---
    dn = sub.add_parser("donors", help="browse or extract donor costumes from game_pak")
    dn_sub = dn.add_subparsers(dest="donors_command", metavar="<list|extract|heels|metadata>", required=True)
    p = dn_sub.add_parser("list", help="list all full-body sk_* donor costumes in game_pak")
    p.add_argument("--target", default="aac35", choices=("1.2", "aac35"))
    p.add_argument("--refs", type=Path, help="reference library folder")
    p.add_argument("--refresh", action="store_true", help="rescan game_pak instead of reading donors.json cache")
    p.add_argument("--json", action="store_true", dest="as_json", help="emit JSON output")
    p = dn_sub.add_parser("extract", help="extract a donor costume's meshes, .mtl, and textures into refs/")
    p.add_argument("code", help="costume code, e.g. sk_alice001")
    p.add_argument("--target", default="aac35", choices=("1.2", "aac35"))
    p.add_argument("--refs", type=Path, help="reference library folder")
    p.add_argument("--json", action="store_true", dest="as_json", help="emit JSON output")
    p = dn_sub.add_parser("heels", help="get per-race heel heights for a donor costume (1.2 DB + geometric fallback)")
    p.add_argument("code", help="costume code, e.g. sk_alice001")
    p.add_argument("--target", default="aac35", choices=("1.2", "aac35"))
    p.add_argument("--refs", type=Path, help="reference library folder")
    p.add_argument("--json", action="store_true", dest="as_json", help="emit JSON output")
    p = dn_sub.add_parser("metadata", help="get full auto-config metadata (name, heels, detail, type, materials)")
    p.add_argument("code", help="costume code, e.g. sk_library001")
    p.add_argument("--target", default="aac35", choices=("1.2", "aac35"))
    p.add_argument("--refs", type=Path, help="reference library folder")
    p.add_argument("--json", action="store_true", dest="as_json", help="emit JSON output")

    # --- bake (portable aa-kitbash wrapper) ---
    bk = sub.add_parser(
        "bake",
        add_help=False,
        help="bake modular armor/cape/costume mashups via aa-kitbash",
    )
    bk.add_argument("bake_args", nargs=argparse.REMAINDER)

    return parser


def cmd_build(args: argparse.Namespace) -> int:
    from aacm.build import BuildError, build_chr
    from aacm.chr import CostumeChr
    from aacm.chunkfile import ChunkFile
    from aacm.exportdata import ExportMesh

    base = CostumeChr(ChunkFile.read_file(args.base)).bones if args.base else None
    mats = [int(x) for x in args.materials.split(",")] if args.materials else None
    try:
        chr_, report = build_chr(ExportMesh.load(args.export), CostumeChr.read_file(args.donor), base, mats)
    except BuildError as e:
        print("error:", e, file=sys.stderr)
        return 1
    chr_.write_file(args.out)
    back = CostumeChr.read_file(args.out).check()
    report["round_trip_check"] = "OK" if not back else back
    print(json.dumps(report, indent=1))
    return 0 if not back else 1


def cmd_chr(args: argparse.Namespace) -> int:
    from aacm.chr import CostumeChr

    chr_ = CostumeChr.read_file(args.file)
    if args.chr_command == "info":
        print(json.dumps(chr_.summary(), indent=1))
        return 0
    if args.chr_command == "check":
        problems = chr_.check()
        for p in problems:
            print("problem:", p)
        print("OK" if not problems else f"{len(problems)} problem(s)")
        return 1 if problems else 0
    before = chr_.check()
    chr_.translate((args.x, args.y, args.z))
    after = chr_.check()
    if after != before:
        print("shift broke the file:", [p for p in after if p not in before], file=sys.stderr)
        return 1
    chr_.write_file(args.out)
    back = CostumeChr.read_file(args.out)
    print(f"wrote {args.out} ({args.out.stat().st_size} bytes), moved by ({args.x}, {args.y}, {args.z}) m; "
          f"re-read check: {'OK' if not back.check() else back.check()}")
    return 0


def cmd_refs(args: argparse.Namespace) -> int:
    from aacm import refs
    from aacm.pak import Pak
    from aacm.targets import DEFAULT_DONOR, get_target

    target = get_target(args.target)
    root = args.refs or config.refs_dir()
    if args.refs_command == "build":
        pak_path = args.pak or config.pak_for(target.name)
        if pak_path is None:
            print(f"no pak given for {target.name}: pass --pak or set paks.{target.name} in aacm.local.json",
                  file=sys.stderr)
            return 2
        result = refs.build(target, Pak(pak_path), root, args.donor or DEFAULT_DONOR)
        n = sum(len(e) for e in result.manifest["variants"].values()) + len(result.manifest["shared"])
        print(f"{target.name}: {n} entries in {root / target.name / 'manifest.json'}")
        for w in result.warnings:
            print("warning: optional file not in pak:", w)
        for m in result.missing_required:
            print("MISSING:", m)
        return 1 if result.missing_required else 0

    problems = refs.check(root, target)
    for p in problems:
        print("problem:", p)
    print(f"{target.name}: {'OK' if not problems else f'{len(problems)} problem(s)'}")
    return 1 if problems else 0


def cmd_project(args: argparse.Namespace) -> int:
    from aacm import project as proj, targets

    if args.project_command == "init":
        proj_dir = args.dir.resolve()
        proj_dir.mkdir(parents=True, exist_ok=True)
        (proj_dir / "meshes").mkdir(exist_ok=True)
        (proj_dir / "textures").mkdir(exist_ok=True)
        (proj_dir / "materials").mkdir(exist_ok=True)

        target_list = [t.strip() for t in args.targets.split(",") if t.strip()]
        seen: list[str] = []
        variants: dict[str, proj.VariantConfig] = {}
        for tname in target_list:
            t = targets.get_target(tname)
            for v in t.variants:
                if v.prefix not in seen:
                    seen.append(v.prefix)
                    variants[v.prefix] = proj.VariantConfig(
                        donor=args.donor,
                        enabled=True,
                    )

        cp = proj.CostumeProject(
            code=args.code,
            name=args.name,
            description=args.description,
            targets=target_list,
            non_temperable=True,
            genders={"f": proj.GenderConfig(), "m": proj.GenderConfig()},
            variants=variants,
        )
        out_json = proj_dir / "costume.json"
        cp.save(out_json)
        result = {"project_dir": str(proj_dir), "costume_json": str(out_json), "code": cp.code}
        if args.as_json:
            print(json.dumps(result, indent=2))
        else:
            print(f"Created {out_json}")
        return 0
    return 1


def cmd_validate(args: argparse.Namespace) -> int:
    from aacm import project as proj, validate

    p_path = args.project.resolve()
    cp = proj.CostumeProject.load(p_path)
    report = validate.validate(cp, base_dir=p_path.parent, refs_root=args.refs)
    if args.as_json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(report.to_markdown())
    return 0 if report.ok else 1


def cmd_release(args: argparse.Namespace) -> int:
    from aacm import package, project as proj, validate

    p_path = args.project.resolve()
    cp = proj.CostumeProject.load(p_path)
    try:
        rel = package.build_release(
            cp,
            args.target,
            args.out,
            base_dir=p_path.parent,
            refs_root=args.refs,
            generate_lods=False if args.no_lods else None,
        )
    except Exception as exc:
        if args.as_json:
            err_payload: dict[str, object] = {"ok": False, "error": str(exc)}
            if isinstance(exc, RuntimeError) and str(exc).startswith("pre-flight validation blocked build"):
                t_proj = proj.CostumeProject.from_dict(cp.to_dict())
                t_proj.targets = [args.target]
                report = validate.validate(t_proj, base_dir=p_path.parent, refs_root=args.refs)
                err_payload["validation"] = report.to_dict()
            print(json.dumps(err_payload, indent=2))
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 1

    summary = {
        "ok": True,
        "target": rel.target,
        "code": rel.code,
        "out_dir": str(rel.out_dir),
        "pak_file_count": len(rel.pak_files),
        "pak_files": sorted(rel.pak_files.keys()),
        "apply_list": str(rel.apply_list) if rel.apply_list else None,
        "report_md": str(rel.out_dir / "report.md"),
        "report_json": str(rel.out_dir / "report.json"),
    }
    if args.as_json:
        print(json.dumps(summary, indent=2))
    else:
        print(f"Built {rel.target} release for {rel.code}: {len(rel.pak_files)} pak files in {rel.out_dir}")
    return 0


def cmd_patch_12(args: argparse.Namespace) -> int:
    from aacm import db12, pak

    rel_dir = args.release_dir.resolve()
    apply_txt = rel_dir / "apply.txt"
    if not apply_txt.is_file():
        msg = f"apply.txt not found in {rel_dir}"
        if args.as_json:
            print(json.dumps({"ok": False, "error": msg}))
        else:
            print(f"error: {msg}", file=sys.stderr)
        return 1

    pak_path = args.pak or config.pak_for("1.2")
    if pak_path is None or not Path(pak_path).is_file():
        msg = f"1.2 game_pak not found: {pak_path}"
        if args.as_json:
            print(json.dumps({"ok": False, "error": msg}))
        else:
            print(f"error: {msg}", file=sys.stderr)
        return 2

    pairs: list[tuple[str, Path]] = []
    for line in apply_txt.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        pak_p, local_p = line.split("\t", 1)
        pairs.append((pak_p, Path(local_p)))

    pk = pak.Pak(pak_path)
    pk.apply(pairs)
    status = pk.status()

    applied_dbs: list[str] = []
    if args.apply_db:
        rows_json = rel_dir / "db" / "rows.json"
        if not rows_json.is_file():
            msg = f"db/rows.json not found in {rel_dir}"
            if args.as_json:
                print(json.dumps({"ok": False, "error": msg}))
            else:
                print(f"error: {msg}", file=sys.stderr)
            return 1
        rows = json.loads(rows_json.read_text(encoding="utf-8"))
        db_targets = args.db or config.db_paths() or DEFAULT_12_DB_PATHS
        for db_p in db_targets:
            if Path(db_p).is_file():
                db12.apply_sqlite(db_p, rows, backup=True)
                applied_dbs.append(str(db_p))

    out = {"ok": True, "pak": str(pak_path), "patched_files": len(pairs), "pak_status": status.strip(), "applied_dbs": applied_dbs}
    if args.as_json:
        print(json.dumps(out, indent=2))
    else:
        print(f"Patched {len(pairs)} files into {pak_path} ({status.strip()})")
        for d in applied_dbs:
            print(f"Applied DB rows to {d}")
    return 0


def cmd_restore_12(args: argparse.Namespace) -> int:
    import shutil
    from aacm import pak

    pak_path = args.pak or config.pak_for("1.2")
    if pak_path is None or not Path(pak_path).is_file():
        msg = f"1.2 game_pak not found: {pak_path}"
        if args.as_json:
            print(json.dumps({"ok": False, "error": msg}))
        else:
            print(f"error: {msg}", file=sys.stderr)
        return 2

    pk = pak.Pak(pak_path)
    pk.restore()
    status = pk.status()

    restored_dbs: list[str] = []
    if args.restore_db:
        db_targets = args.db or config.db_paths() or DEFAULT_12_DB_PATHS
        for db_p in db_targets:
            db_p = Path(db_p)
            bak = db_p.with_suffix(db_p.suffix + ".aacm-bak")
            if bak.is_file():
                shutil.copy2(bak, db_p)
                restored_dbs.append(str(db_p))

    out = {"ok": True, "pak": str(pak_path), "pak_status": status.strip(), "restored_dbs": restored_dbs}
    if args.as_json:
        print(json.dumps(out, indent=2))
    else:
        print(f"Restored {pak_path} ({status.strip()})")
        for d in restored_dbs:
            print(f"Restored DB backup {d}")
    return 0


def cmd_export_aac(args: argparse.Namespace) -> int:
    from aacm import package

    rel_dir = args.release_dir.resolve()
    rel = package.ReleaseBuild(target="aac35", code="", out_dir=rel_dir)
    dest = package.package_aaclassic_folder(rel, args.dest)
    out = {"ok": True, "dest": str(dest)}
    if args.as_json:
        print(json.dumps(out, indent=2))
    else:
        print(f"Staged AAClassic handoff folder at {dest}")
    return 0


def cmd_skeleton_info(args: argparse.Namespace) -> int:
    from aacm import profiles, targets
    from aacm.chr import CostumeChr

    prof = profiles.load_profile(args.target, args.refs)
    sk = prof.base_skeleton(args.variant)
    rope_bones = [b for b in sk.names if b.lower().startswith("rope") or "cloth" in b.lower() or "skirt" in b.lower()]

    donor_code = getattr(args, "donor", "") or targets.DEFAULT_DONOR
    race, gender = args.variant.split("_", 1)
    v_folder = targets.Variant(race, gender).folder
    donor_p = (
        prof.refs_root / args.target / v_folder / "costume"
        / f"{args.variant}_{donor_code}" / f"{args.variant}_{donor_code}.chr"
    )
    donor_bones: list[str] = []
    if donor_p.is_file():
        donor_bones = list(CostumeChr.read_file(donor_p).bones.names)
    donor_set = set(donor_bones)
    rope_bones_in_donor = [b for b in rope_bones if b in donor_set]

    out = {
        "target": args.target,
        "variant": args.variant,
        "root": sk.root,
        "bone_count": len(sk.names),
        "bones": list(sk.names),
        "rope_bones": rope_bones,
        "donor_bones": donor_bones,
        "rope_bones_in_donor": rope_bones_in_donor,
    }
    if args.as_json:
        print(json.dumps(out, indent=2))
    else:
        print(f"{args.target}:{args.variant}: {len(sk.names)} bones (root={sk.root}), {len(rope_bones)} rope bones")
    return 0


def cmd_preview_maps(args: argparse.Namespace) -> int:
    import numpy as np
    from PIL import Image

    from aacm import dds, lod, meshdata, normalgen as ng, package, project as proj, regions, specgen as sg
    from aacm.chr import CostumeChr

    p_path = args.project.resolve()
    base_dir = p_path.parent
    cp = proj.CostumeProject.load(p_path)
    g = args.gender
    gcfg = cp.genders.get(g)
    if gcfg is None or not gcfg.diffuse:
        msg = f"gender {g!r} has no diffuse texture configured"
        if args.as_json:
            print(json.dumps({"ok": False, "error": msg}))
        else:
            print(f"error: {msg}", file=sys.stderr)
        return 1

    diff_p = cp.resolve_path(gcfg.diffuse, base_dir)
    if diff_p is None or not diff_p.is_file():
        msg = f"diffuse file not found: {gcfg.diffuse}"
        if args.as_json:
            print(json.dumps({"ok": False, "error": msg}))
        else:
            print(f"error: {msg}", file=sys.stderr)
        return 1

    tpl_p = cp.resolve_path(gcfg.template_mtl, base_dir)
    if tpl_p is None or not tpl_p.is_file():
        msg = f"template_mtl not found: {gcfg.template_mtl}"
        if args.as_json:
            print(json.dumps({"ok": False, "error": msg}))
        else:
            print(f"error: {msg}", file=sys.stderr)
        return 1

    # Find representative variant mesh for UV region rasterisation
    rep_v = args.variant or f"nu_{g}"
    vc = cp.variants.get(rep_v)
    if vc is None or not vc.mesh:
        for k, v in cp.variants.items():
            if k.endswith(f"_{g}") and v.enabled and v.mesh:
                rep_v, vc = k, v
                break
    mesh_p = cp.resolve_path(vc.mesh, base_dir) if vc and vc.mesh else None
    if mesh_p is None or not mesh_p.is_file():
        msg = f"no mesh file found for gender {g!r}"
        if args.as_json:
            print(json.dumps({"ok": False, "error": msg}))
        else:
            print(f"error: {msg}", file=sys.stderr)
        return 1

    if mesh_p.suffix.lower() == ".npz":
        from aacm.exportdata import ExportMesh
        em = ExportMesh.load(mesh_p)
        s_mesh = meshdata.SkinnedMesh(
            positions=em.positions,
            faces=em.rv_vertex[em.triangles],
            loop_uv=em.rv_uv[em.triangles],
            loop_normal=em.rv_normal[em.triangles],
            face_material=em.tri_material,
            weight_bones=em.weight_bones,
            weights=em.weights,
            bone_names=em.bone_names,
            material_names=em.material_names,
        )
    else:
        s_mesh = meshdata.from_chr(CostumeChr.read_file(mesh_p))

    out_dir = args.out.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    scale = max(0.25, min(1.0, float(getattr(args, "scale", 1.0))))
    df_w = max(64, int(round(dds.DIFFUSE.width * scale)))
    df_h = max(32, int(round(dds.DIFFUSE.height * scale)))
    df_rgba, _ = package._load_rgba(diff_p, (df_w, df_h))
    slots = regions.slots_from_mtl(tpl_p)

    id_p = cp.resolve_path(gcfg.material_id_map, base_dir)
    id_rgb = ng.load_image(id_p, mode="RGB") if id_p is not None and id_p.is_file() else None

    ddn_w = max(64, int(round(dds.NORMAL.width * scale)))
    ddn_h = max(32, int(round(dds.NORMAL.height * scale)))
    ddn_spec = dds.MapSpec(ddn_w, ddn_h, 1, b"DXT1", dds.NORMAL.cry_flags)
    rm_ddn = regions.build(s_mesh, slots, ddn_w, ddn_h, padding=max(2, int(round(gcfg.normal.padding * scale))))
    if id_rgb is not None:
        rm_ddn = regions.apply_material_id_map(rm_ddn, id_rgb)
    ddn_res = ng.generate(df_rgba[..., :3], rm_ddn, gcfg.normal, ddn_spec, base_dir=base_dir)
    ddn_rgb = np.clip((ddn_res.normals * 0.5 + 0.5) * 255.0 + 0.5, 0, 255).astype(np.uint8)
    ddn_png = out_dir / f"preview_{g}_ddn.png"
    Image.fromarray(ddn_rgb, "RGB").save(ddn_png)

    base_sp = dds.MapSpec(2048, 1024, 9, b"DXT1", dds.CRY_SRGB) if gcfg.specular.full_res else dds.SPECULAR
    sp_w = max(64, int(round(base_sp.width * scale)))
    sp_h = max(32, int(round(base_sp.height * scale)))
    sp_spec = dds.MapSpec(sp_w, sp_h, 1, b"DXT1", dds.CRY_SRGB)
    rm_sp = regions.build(s_mesh, slots, sp_w, sp_h, padding=max(2, int(round(gcfg.specular.padding * scale))))
    if id_rgb is not None:
        rm_sp = regions.apply_material_id_map(rm_sp, id_rgb)
    sp_res = sg.generate(df_rgba[..., :3], ddn_res.normals, rm_sp, gcfg.specular, sp_spec, base_dir=base_dir)
    sp_rgb = np.clip(sp_res.rgb * 255.0 + 0.5, 0, 255).astype(np.uint8)
    sp_png = out_dir / f"preview_{g}_sp.png"
    Image.fromarray(sp_rgb, "RGB").save(sp_png)

    df_png = out_dir / f"preview_{g}_df.png"
    Image.fromarray(df_rgba, "RGBA").save(df_png)

    reg_png = out_dir / f"preview_{g}_regions.png"
    Image.fromarray(regions.preview(rm_ddn, df_rgba[..., :3]), "RGB").save(reg_png)

    out = {
        "ok": True,
        "gender": g,
        "variant": rep_v,
        "scale": scale,
        "size": [ddn_w, ddn_h],
        "diffuse_png": str(df_png),
        "normal_png": str(ddn_png),
        "specular_png": str(sp_png),
        "regions_png": str(reg_png),
        "tilt_median": round(float(ddn_res.tilt_median), 4),
        "specular_medians": {k: round(float(v), 4) for k, v in sp_res.medians.items()},
        "warnings": list(ddn_res.warnings) + list(sp_res.warnings),
    }
    if args.as_json:
        print(json.dumps(out, indent=2))
    else:
        print(f"Wrote preview maps ({ddn_w}x{ddn_h}) to {out_dir}")
    return 0


def cmd_pak_status(args: argparse.Namespace) -> int:
    from aacm import pak

    pak_path = args.pak or config.pak_for("1.2")
    if pak_path is None or not Path(pak_path).is_file():
        out = {"ok": False, "patched": False, "status": "pak not configured", "pak": str(pak_path or "")}
        print(json.dumps(out) if args.as_json else out["status"])
        return 1
    pk = pak.Pak(pak_path)
    st = pk.status().strip()
    patched = "journal" in st.lower() and "no journal" not in st.lower()
    out = {"ok": True, "patched": patched, "status": st, "pak": str(pak_path)}
    if args.as_json:
        print(json.dumps(out, indent=2))
    else:
        print(st)
    return 0


def cmd_next_id(args: argparse.Namespace) -> int:
    import sqlite3
    from aacm.project import MIN_CUSTOM_ID

    max_id = MIN_CUSTOM_ID
    db_path = args.db or config.client_db_path() or (DEFAULT_12_DB_PATHS[0] if DEFAULT_12_DB_PATHS else None)
    if db_path and Path(db_path).is_file():
        con = sqlite3.connect(str(db_path))
        try:
            cur = con.cursor()
            for tbl in ("items", "armor_assets", "item_assets", "icons"):
                row = cur.execute(f"SELECT MAX(id) FROM {tbl} WHERE id >= ?", (MIN_CUSTOM_ID,)).fetchone()
                if row and row[0] is not None:
                    max_id = max(max_id, int(row[0]))
        finally:
            con.close()
    # Projects that are not installed yet still own their IDs; without this, every project created
    # before the first install got the same block and installs overwrote each other's DB rows.
    default_roots = [Path.home() / "AA_Costumes", Path(__file__).resolve().parents[2] / "out"]
    for root in args.projects or default_roots:
        for cj in sorted(Path(root).expanduser().glob("*/costume.json")):
            try:
                ids = json.loads(cj.read_text(encoding="utf-8")).get("ids", {})
            except (OSError, ValueError):
                continue
            used = [int(v) for v in ids.values() if isinstance(v, int)]
            start = ids.get("item_asset_id_start")
            if isinstance(start, int):
                used.append(start + 11)  # up to 12 variant assets follow the start id
            for v in used:
                if v >= MIN_CUSTOM_ID:
                    max_id = max(max_id, v)
    # Reserve a clean block of 16 IDs (up to 12 variants + 2 icons)
    next_block = ((max_id - MIN_CUSTOM_ID) // 16 + 1) * 16 + MIN_CUSTOM_ID if max_id > MIN_CUSTOM_ID else MIN_CUSTOM_ID + 1
    out = {
        "ok": True,
        "item_id": next_block,
        "armor_asset_id": next_block,
        "icon_id_f": next_block,
        "icon_id_m": next_block + 1,
        "item_asset_id_start": next_block,
    }
    if args.as_json:
        print(json.dumps(out, indent=2))
    else:
        print(next_block)
    return 0


def cmd_donors(args: argparse.Namespace) -> int:
    from aacm import donors

    try:
        if args.donors_command == "list":
            items = donors.list_donors(args.target, refs_root=args.refs, refresh=args.refresh)
            if args.as_json:
                print(json.dumps({"ok": True, "target": args.target, "count": len(items), "donors": items}, indent=2))
            else:
                print(f"{len(items)} donor costumes in {args.target}:")
                for it in items:
                    mark = "*" if it["cached"] else " "
                    print(f" {mark} {it['code']} ({it['variant_count']}v)")
            return 0
        if args.donors_command == "extract":
            res = donors.extract_donor(args.code, args.target, refs_root=args.refs)
            if args.as_json:
                print(json.dumps(res, indent=2))
            else:
                print(f"Extracted {res['code']} ({len(res['extracted_variants'])} variants, {res['files_count']} files)")
            return 0
        if args.donors_command == "heels":
            heels = donors.donor_heels(args.code, args.target, refs_root=args.refs)
            if args.as_json:
                print(json.dumps({"ok": True, "code": args.code, "heels": heels}, indent=2))
            else:
                for v, h in sorted(heels.items()):
                    print(f"{v}: {h:.3f} m")
            return 0
        if args.donors_command == "metadata":
            meta = donors.donor_metadata(args.code, args.target, refs_root=args.refs)
            if args.as_json:
                print(json.dumps(meta, indent=2))
            else:
                print(f"{meta['code']} ({meta['display_name']}): type={meta['type_id']} skin={meta['skin_kind_id']}")
            return 0
    except Exception as exc:
        if args.as_json:
            print(json.dumps({"ok": False, "error": str(exc)}))
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 1
    return 1


def cmd_bake(args: argparse.Namespace) -> int:
    return _run_kitbash(args.bake_args)


def _run_kitbash(bake_args: list[str]) -> int:
    try:
        from aa_kitbash.cli import main as kitbash_main
    except ImportError as exc:
        print(
            f"aa_kitbash is not installed ({exc}); install aa-kitbash-baker or run `python -m aa_kitbash`",
            file=sys.stderr,
        )
        return 2
    return kitbash_main(bake_args)


def main(argv: list[str] | None = None) -> int:
    raw = sys.argv[1:] if argv is None else list(argv)
    if raw and raw[0] == "bake":
        return _run_kitbash(raw[1:])
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    dispatch = {
        "refs": cmd_refs,
        "chr": cmd_chr,
        "build": cmd_build,
        "project": cmd_project,
        "validate": cmd_validate,
        "release": cmd_release,
        "patch-12": cmd_patch_12,
        "restore-12": cmd_restore_12,
        "export-aac": cmd_export_aac,
        "skeleton-info": cmd_skeleton_info,
        "preview-maps": cmd_preview_maps,
        "pak-status": cmd_pak_status,
        "next-id": cmd_next_id,
        "donors": cmd_donors,
        "bake": cmd_bake,
    }
    fn = dispatch.get(args.command)
    return fn(args) if fn else 0
