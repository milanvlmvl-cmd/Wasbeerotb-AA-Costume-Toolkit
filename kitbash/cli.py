"""Kitbash commands: profile, build, validate, and swap-test.

Paths come from flags or the profiler environment variables. Nothing here
invents unpacked game files. ``build`` and ``swap-test`` stop when the unpacked
tree or the Phase 0 catalog is absent.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

from kitbash.profiler import main as profile_main
from kitbash.recipe import RecipeError, load_recipe
from kitbash.validator import preflight


def main(argv: Sequence[str] | None = None) -> int:
    """Run one kitbash command. Returns 0 when the command finished cleanly, 1 on a failed check, 2 on usage or a missing root."""

    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        _parser().print_help(sys.stderr)
        return 2 if not args else 0
    if args[0] == "profile":
        return profile_main(args)
    parser = _parser()
    try:
        parsed = parser.parse_args(args)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    try:
        spec = load_recipe(parsed.recipe)
    except RecipeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if parsed.command == "validate":
        report = preflight(spec)
        _print_report(report)
        return 0 if report.ok else 1
    if parsed.command == "swap-test":
        return _swap_test(spec, parsed.catalog)
    if parsed.command == "build":
        return _build(spec, parsed)
    print(f"unknown command {parsed.command}", file=sys.stderr)
    return 2


def recipe_yaml_from_records(
    *,
    costume_code: str,
    target_client: str,
    genders: Sequence[str],
    parts: Sequence[Mapping[str, Any]],
    metadata: Mapping[str, Any],
    name: str = "",
    description: str = "",
) -> str:
    """YAML recipe for a Blender selection. The result is meant to be parsed by :func:`kitbash.recipe.load_recipe`."""

    document: dict[str, Any] = {
        "costume_code": costume_code,
        "name": name or costume_code,
        "description": description,
        "target_client": target_client,
        "genders": list(genders),
        "parts": [dict(part) for part in parts],
        "metadata": dict(metadata),
    }
    return _to_yaml(document)


def _build(spec, parsed) -> int:
    root = _root_for(spec.target_client, parsed)
    if root is None:
        flag = "--root-1.2" if spec.target_client == "1.2" else "--root-aaclassic"
        print(
            f"build needs an unpacked {spec.target_client} tree ({flag} or KITBASH_ROOT_12 / KITBASH_ROOT_AAC). "
            "Run `kitbash profile` against the real parts/ and costume/ folders before trusting Mode A in game.",
            file=sys.stderr,
        )
        return 2
    from kitbash.ingest import IngestError, ingest

    out = Path(parsed.out)
    out.mkdir(parents=True, exist_ok=True)
    try:
        for variant in spec.variants:
            ingest(spec, client_root=root, variant=variant)
    except IngestError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(
        f"ingested {len(spec.variants)} variants into memory; "
        "writing chr/dds still requires the atlas and nude bases from that unpack.",
        file=sys.stderr,
    )
    return 1


def _swap_test(spec, catalog: str | None) -> int:
    if not catalog:
        print(
            "swap-test refuses to claim an in-game result without a Phase 0 catalog. "
            "Pass --catalog after `kitbash profile` writes kitbash.sqlite.",
            file=sys.stderr,
        )
        return 2
    path = Path(catalog)
    if not path.is_file():
        print(f"catalog does not exist: {path}", file=sys.stderr)
        return 2
    from kitbash.profiler import read_sqlite

    catalog_result = read_sqlite(path)
    keys = {(asset.client, asset.variant, asset.asset_key) for asset in catalog_result.assets}
    missing = []
    for variant in spec.variants:
        for part in spec.parts:
            if (spec.target_client, variant, part.asset) not in keys:
                missing.append(f"{variant}:{part.asset}")
    if missing:
        print("swap-test blocked, catalog has no row for:\n- " + "\n- ".join(missing), file=sys.stderr)
        return 1
    print(f"catalog covers {len(spec.variants)} variants for {spec.costume_code}")
    return 0


def _root_for(client: str, parsed) -> Path | None:
    if client == "1.2":
        raw = parsed.root_12 or os.environ.get("KITBASH_ROOT_12")
    else:
        raw = parsed.root_aaclassic or os.environ.get("KITBASH_ROOT_AAC")
    if not raw:
        return None
    path = Path(raw)
    return path if path.is_dir() else None


def _print_report(report) -> None:
    for issue in report.errors:
        print(f"ERROR {issue.rule}: {issue.message}")
    for issue in report.warnings:
        print(f"WARN {issue.rule}: {issue.message}")
    if report.ok:
        print("preflight ok")
    else:
        print(f"preflight failed with {len(report.errors)} error(s)", file=sys.stderr)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="kitbash")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("profile", help="scan unpacked parts/ and costume/ trees")
    build = sub.add_parser("build", help="ingest a recipe from an unpacked client tree")
    validate = sub.add_parser("validate", help="run the preflight validator")
    swap = sub.add_parser("swap-test", help="check a profile catalog covers the recipe")
    for command in (build, validate, swap):
        command.add_argument("--recipe", required=True, help="YAML or JSON KitbashSpec")
    build.add_argument("--root-1.2", dest="root_12")
    build.add_argument("--root-aaclassic", dest="root_aaclassic")
    build.add_argument("--out", required=True)
    swap.add_argument("--catalog", help="SQLite catalog written by kitbash profile")
    return parser


def _to_yaml(value: Any, indent: int = 0) -> str:
    pad = "  " * indent
    if isinstance(value, dict):
        lines: list[str] = []
        for key, item in value.items():
            if isinstance(item, (dict, list)):
                lines.append(f"{pad}{key}:")
                lines.append(_to_yaml(item, indent + 1))
            else:
                lines.append(f"{pad}{key}: {_scalar(item)}")
        return "\n".join(lines) + ("\n" if indent == 0 else "")
    if isinstance(value, list):
        lines = []
        for item in value:
            if isinstance(item, dict):
                body = _to_yaml(item, indent + 1).splitlines()
                if not body:
                    lines.append(f"{pad}- {{}}")
                    continue
                first = body[0].lstrip()
                lines.append(f"{pad}- {first}")
                extra = "  " * (indent + 1)
                for line in body[1:]:
                    lines.append(line if line.startswith(extra) else f"{extra}{line.lstrip()}")
            else:
                lines.append(f"{pad}- {_scalar(item)}")
        return "\n".join(lines)
    return f"{pad}{_scalar(value)}"


def _scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    return json.dumps(str(value), ensure_ascii=False)
