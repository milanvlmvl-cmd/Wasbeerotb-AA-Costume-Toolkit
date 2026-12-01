"""Command-line entry point for `aacm`."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from aacm import __version__, config


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aacm",
        description="ArcheAge costume maker: builds costumes for the 1.2 and AAClassic clients.",
    )
    parser.add_argument("--version", action="version", version=f"aacm {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<command>")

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
    b = sub.add_parser("build", help="build a costume .chr from a Blender export (.npz) and a donor .chr")
    b.add_argument("export", type=Path)
    b.add_argument("donor", type=Path)
    b.add_argument("out", type=Path)
    b.add_argument("--base", type=Path, help="race base skeleton (<r>_<g>_base.chr) for bones the donor lacks")
    b.add_argument("--materials", help="comma-separated .mtl submaterial index per Blender slot, e.g. 0,2,1")
    return parser


def cmd_build(args: argparse.Namespace) -> int:
    import json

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
    import json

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


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "refs":
        return cmd_refs(args)
    if args.command == "chr":
        return cmd_chr(args)
    if args.command == "build":
        return cmd_build(args)
    return 0
