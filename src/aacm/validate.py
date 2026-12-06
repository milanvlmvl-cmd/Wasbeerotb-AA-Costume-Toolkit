"""Pre-flight validator with three severity levels (ERROR, AUTOFIX, WARNING) and a structured RunReport."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path

import numpy as np
from PIL import Image

from aacm import config, dds, exportdata, mtl, regions, targets
from aacm.chr import CostumeChr
from aacm.chunks import STREAM_TEXCOORDS
from aacm.project import MIN_CUSTOM_ID, CostumeProject

MAX_VERTICES = 65_535
HIGH_TRIANGLES = 12_000
_CODE_RE = re.compile(r"^[a-z0-9_]+$")


class Level(str, Enum):
    ERROR = "error"  # blocking: build cannot proceed
    AUTOFIX = "autofix"  # handled automatically during build and logged
    WARNING = "warning"  # advisory only


@dataclass(frozen=True)
class Issue:
    level: Level
    check: str
    scope: str  # e.g. "project", "1.2", "nu_f", "gender:f"
    message: str


@dataclass
class RunReport:
    project_code: str
    targets: list[str]
    issues: list[Issue] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def add(self, level: Level, check: str, scope: str, message: str) -> None:
        self.issues.append(Issue(level, check, scope, message))

    def by_level(self, level: Level) -> list[Issue]:
        return [i for i in self.issues if i.level == level]

    @property
    def errors(self) -> list[Issue]:
        return self.by_level(Level.ERROR)

    @property
    def autofixes(self) -> list[Issue]:
        return self.by_level(Level.AUTOFIX)

    @property
    def warnings(self) -> list[Issue]:
        return self.by_level(Level.WARNING)

    @property
    def ok(self) -> bool:
        return not self.errors

    def check_ids(self) -> set[str]:
        return {i.check for i in self.issues}

    def to_dict(self) -> dict:
        return {
            "project_code": self.project_code,
            "targets": self.targets,
            "ok": self.ok,
            "counts": {
                "errors": len(self.errors),
                "autofixes": len(self.autofixes),
                "warnings": len(self.warnings),
            },
            "issues": [
                {"level": i.level.value, "check": i.check, "scope": i.scope, "message": i.message}
                for i in self.issues
            ],
            "notes": list(self.notes),
        }

    def to_markdown(self) -> str:
        lines = [
            f"# Pre-flight & Run Report: `{self.project_code}`",
            "",
            f"- **Targets:** {', '.join(self.targets)}",
            f"- **Status:** {'PASS' if self.ok else 'BLOCKED'} "
            f"({len(self.errors)} errors, {len(self.autofixes)} auto-fixes, {len(self.warnings)} warnings)",
        ]
        for label, lv in (("Blocking Errors", Level.ERROR), ("Auto-Fixes", Level.AUTOFIX), ("Warnings", Level.WARNING)):
            items = self.by_level(lv)
            if not items:
                continue
            lines.extend(["", f"## {label}"])
            for it in items:
                lines.append(f"- **[{it.check}]** (`{it.scope}`): {it.message}")
        if self.notes:
            lines.extend(["", "## Notes"])
            for n in self.notes:
                lines.append(f"- {n}")
        return "\n".join(lines) + "\n"

    def save(self, md_path: str | Path, json_path: str | Path | None = None) -> None:
        Path(md_path).write_text(self.to_markdown(), encoding="utf-8")
        if json_path is not None:
            Path(json_path).write_text(json.dumps(self.to_dict(), indent=2) + "\n", encoding="utf-8")


# --- Helpers ----------------------------------------------------------------------------------------------

def _image_size(path: Path) -> tuple[int, int] | None:
    if path.suffix.lower() == ".dds":
        info = dds.read_info(path.read_bytes())
        return info.width, info.height
    with Image.open(path) as im:
        return im.size


def _base_bone_names(target: str, variant: str, refs_root: Path) -> tuple[set[str], str | None]:
    """Return (set of bone names, root bone name) from refs/<target>/.../nude/<v>_base.chr."""
    race, gender = variant.split("_", 1)
    v = targets.Variant(race, gender)
    base_chr = refs_root / target / v.folder / "nude" / f"{variant}_base.chr"
    if not base_chr.is_file():
        return set(), None
    c = CostumeChr.read_file(base_chr)
    names_list = c.bones.names if c.bones is not None else []
    return set(names_list), (names_list[0] if names_list else None)


def _inspect_mesh(path: Path) -> dict:
    """Read basic mesh stats from either an ExportMesh (.npz) or a compiled .chr."""
    if path.suffix.lower() == ".npz":
        m = exportdata.ExportMesh.load(path)
        wsum = m.weights.sum(axis=-1)
        return {
            "n_verts": len(m.rv_vertex),
            "n_tris": len(m.triangles),
            "n_materials": len(m.material_names),
            "bone_names": list(m.bone_names),
            "used_bone_ids": set(int(i) for i in np.unique(m.weight_bones[m.weights > 1e-6])),
            "unweighted": int((wsum < 1e-4).sum()),
            "unnormalised": int(((wsum >= 1e-4) & (np.abs(wsum - 1.0) > 1e-2)).sum()),
            "tri_uv": m.rv_uv[m.triangles].astype(np.float64),
            "tri_mat": m.tri_material.astype(np.int64),
            "tri_pos": m.positions[m.rv_vertex[m.triangles]].astype(np.float64),
        }
    c = CostumeChr.read_file(path)
    pos = c.positions
    sv = c.skin_vertices
    if sv is not None:
        w = sv.verts["weights"]
        bids = sv.verts["bone_ids"]
        wsum = w.sum(axis=-1)
        used_ids = set(int(i) for i in np.unique(bids[w > 1e-6]))
    else:
        wsum = np.ones(len(pos))
        used_ids = set()
    bone_names = c.bones.names if c.bones is not None else []
    subs = c.subsets.subsets
    n_mats = int(subs["mat_id"].max()) + 1 if len(subs) else 0
    n_tris = len(c.indices) // 3
    tri_mat = np.zeros(n_tris, dtype=np.int64)
    for s in subs:
        tri_mat[int(s["first_index"]) // 3:(int(s["first_index"]) + int(s["num_indices"])) // 3] = int(s["mat_id"])
    tc = c.stream(STREAM_TEXCOORDS)
    tri_uv = tc.data.astype(np.float64)[c.indices.reshape(-1, 3)] if tc is not None else np.zeros((0, 3, 2), dtype=np.float64)
    return {
        "n_verts": len(pos),
        "n_tris": n_tris,
        "n_materials": n_mats,
        "bone_names": bone_names,
        "used_bone_ids": used_ids,
        "unweighted": int((wsum < 1e-4).sum()),
        "unnormalised": int(((wsum >= 1e-4) & (np.abs(wsum - 1.0) > 1e-2)).sum()),
        "tri_uv": tri_uv,
        "tri_mat": tri_mat,
        "tri_pos": np.asarray(pos, dtype=np.float64)[c.indices.reshape(-1, 3)],
    }


def open_edge_count(tri_pos: np.ndarray, weld: float = 1e-4) -> int:
    """Edges used by exactly one triangle after welding corners by position (0 = closed shell).

    Hair Cut volumes should be closed shapes: the web viewer tests hair against a closed volume exactly
    and falls back to the volume's bounding box when it is open, which cuts more hair than intended."""
    if len(tri_pos) == 0:
        return 0
    keys = np.round(tri_pos.reshape(-1, 3) / weld).astype(np.int64)
    _, ids = np.unique(keys, axis=0, return_inverse=True)
    ids = ids.reshape(-1, 3)
    edges = np.concatenate([ids[:, [0, 1]], ids[:, [1, 2]], ids[:, [2, 0]]])
    edges = np.sort(edges, axis=1)
    edges = edges[edges[:, 0] != edges[:, 1]]
    if len(edges) == 0:
        return 0
    _, counts = np.unique(edges, axis=0, return_counts=True)
    return int((counts == 1).sum())


# --- Validator --------------------------------------------------------------------------------------------

def validate(project: CostumeProject, base_dir: Path | None = None, refs_root: Path | None = None) -> RunReport:
    """Run all pre-flight checks on `project` and return a RunReport."""
    refs = refs_root or config.refs_dir()
    report = RunReport(project.code, list(project.targets))

    # 1. Project metadata & IDs
    if not project.code or not _CODE_RE.match(project.code):
        report.add(Level.ERROR, "invalid_code", "project",
                   f"costume code {project.code!r} must be lowercase alphanumeric/underscore")
    elif not project.code.startswith("sk_"):
        report.add(Level.WARNING, "code_prefix", "project",
                   f"full-body costume codes normally start with 'sk_' (got {project.code!r})")

    for field_name, val in (
        ("item_id", project.ids.item_id),
        ("armor_asset_id", project.ids.armor_asset_id),
        ("icon_id_f", project.ids.icon_id_f),
        ("icon_id_m", project.ids.icon_id_m),
        ("item_asset_id_start", project.ids.item_asset_id_start),
    ):
        if val < MIN_CUSTOM_ID:
            report.add(Level.ERROR, "id_below_minimum", "project",
                       f"ids.{field_name}={val} is below the custom ID floor {MIN_CUSTOM_ID} (D11)")

    valid_targets: list[targets.Target] = []
    for tname in project.targets:
        if tname not in targets.TARGETS:
            report.add(Level.ERROR, "invalid_target", tname, f"unknown target {tname!r}")
        else:
            valid_targets.append(targets.get_target(tname))

    # 2. Gender-level checks (diffuse, icon, template .mtl)
    active_genders = {k.split("_")[1] for k, v in project.variants.items() if v.enabled and "_" in k}
    parsed_mtls: dict[str, mtl.MaterialFile] = {}
    for g in sorted(active_genders):
        gcfg = project.genders.get(g)
        scope = f"gender:{g}"
        if gcfg is None:
            report.add(Level.ERROR, "missing_gender_diffuse", scope, f"no gender config for {g!r}")
            report.add(Level.ERROR, "missing_template_mtl", scope, f"no template .mtl for {g!r}")
            continue

        diff_p = project.resolve_path(gcfg.diffuse, base_dir)
        if not diff_p or not diff_p.is_file():
            report.add(Level.ERROR, "missing_gender_diffuse", scope, f"diffuse texture missing: {gcfg.diffuse!r}")
        else:
            sz = _image_size(diff_p)
            if sz and sz != (dds.DIFFUSE.width, dds.DIFFUSE.height):
                report.add(Level.AUTOFIX, "texture_resize", scope,
                           f"diffuse is {sz[0]}x{sz[1]}, will be resized to {dds.DIFFUSE.width}x{dds.DIFFUSE.height}")

        icon_p = project.resolve_path(gcfg.icon, base_dir)
        if not icon_p or not icon_p.is_file():
            report.add(Level.WARNING, "missing_icon", scope, f"icon not set or missing: {gcfg.icon!r}")
        else:
            sz = _image_size(icon_p)
            if sz and sz != (dds.ICON.width, dds.ICON.height):
                report.add(Level.AUTOFIX, "texture_resize", scope,
                           f"icon is {sz[0]}x{sz[1]}, will be resized to {dds.ICON.width}x{dds.ICON.height}")

        mtl_p = project.resolve_path(gcfg.template_mtl, base_dir)
        if not mtl_p or not mtl_p.is_file():
            report.add(Level.ERROR, "missing_template_mtl", scope, f"template .mtl missing: {gcfg.template_mtl!r}")
        else:
            mfile = mtl.parse(mtl_p)
            parsed_mtls[g] = mfile
            if not any(s.is_skin for s in mfile.submaterials):
                report.add(Level.WARNING, "missing_skin_slot", scope,
                           "template .mtl has no Humanskin slot (allowed per D10 for fully covered costumes)")
            # Check 1.2 translation on template .mtl
            if any(t.name == "1.2" for t in valid_targets):
                sample_v = f"nu_{g}"
                try:
                    res = mtl.generate(mfile, "1.2", sample_v, src_target="aac35", strict=project.strict, refs_root=refs)
                    for w in res.warnings:
                        report.add(Level.AUTOFIX, "mtl_12_translation", scope, w)
                except mtl.MtlTranslationError as exc:
                    report.add(Level.ERROR, "strict_mtl_error", scope, str(exc))

    # 3. Variant coverage per target
    for t in valid_targets:
        for v in t.variants:
            vc = project.variants.get(v.prefix)
            if vc is None or not vc.enabled:
                report.add(Level.WARNING, "missing_variant", f"{t.name}:{v.prefix}",
                           f"variant {v.prefix} is not enabled for target {t.name}")

    # 4. Per-variant mesh & skeleton checks
    for prefix, vc in project.variants.items():
        if not vc.enabled:
            continue
        if "_" not in prefix:
            report.add(Level.ERROR, "invalid_variant", prefix, f"invalid variant prefix {prefix!r}")
            continue
        race, gender = prefix.split("_", 1)
        if not (0.0 <= vc.heel_offset_height <= 0.25):
            report.add(Level.WARNING, "heel_height_range", prefix,
                       f"heel_offset_height={vc.heel_offset_height} m is outside typical 0.0-0.25 m range")

        mesh_p = project.resolve_path(vc.mesh, base_dir)
        if not mesh_p or not mesh_p.is_file():
            report.add(Level.ERROR, "missing_variant_file", prefix, f"mesh file missing: {vc.mesh!r}")
            continue

        info = _inspect_mesh(mesh_p)
        if info["n_verts"] > MAX_VERTICES:
            report.add(Level.ERROR, "vertex_limit_exceeded", prefix,
                       f"mesh has {info['n_verts']} vertices (16-bit limit is {MAX_VERTICES})")
        if info["n_tris"] > HIGH_TRIANGLES:
            report.add(Level.WARNING, "high_triangle_count", prefix,
                       f"LOD0 has {info['n_tris']} triangles (typical game costumes are 6,000-9,500)")
        if info["unweighted"] > 0:
            report.add(Level.ERROR, "unweighted_vertices", prefix,
                       f"{info['unweighted']} vertices have zero bone weight")
        if info["unnormalised"] > 0:
            report.add(Level.AUTOFIX, "unnormalised_weights", prefix,
                       f"{info['unnormalised']} vertices have non-unit weight sums (will be renormalised)")

        # Check non-skin costume triangles against the right-hand reserved skin-atlas L-zone
        tri_uv = info["tri_uv"]
        tri_mat = info["tri_mat"]
        if len(tri_uv) > 0 and len(tri_uv) == len(tri_mat):
            ignored_mats: set[int] = set()
            if gender in parsed_mtls:
                for idx, sub in enumerate(parsed_mtls[gender].submaterials):
                    if sub.is_skin or sub.shader.lower() == "cut":
                        ignored_mats.add(idx)
            non_skin_mask = ~np.isin(tri_mat, list(ignored_mats)) if ignored_mats else np.ones(len(tri_mat), dtype=bool)
            total_non_skin = int(non_skin_mask.sum())
            if total_non_skin > 0:
                bad_mask = regions.uv_in_skin_reserved_zone(tri_uv[non_skin_mask, :, 0], tri_uv[non_skin_mask, :, 1]).any(axis=1)
                bad_tris = int(bad_mask.sum())
                if bad_tris > 0:
                    pct = 100.0 * bad_tris / total_non_skin
                    report.add(
                        Level.WARNING,
                        "uv_in_skin_reserved_zone",
                        prefix,
                        f"{bad_tris} non-skin triangle(s) ({pct:.1f}%) have UVs in the right-hand reserved skin-atlas zone "
                        "(U>0.75 top / U>0.875 bottom) — game skin textures may bleed onto costume",
                    )

        # Hair Cut volumes (shader Cut) should be closed shapes
        tri_pos = info.get("tri_pos")
        if gender in parsed_mtls and tri_pos is not None and len(tri_pos) == len(tri_mat):
            cut_ids = [i for i, sub in enumerate(parsed_mtls[gender].submaterials) if sub.shader.lower() == "cut"]
            for cid in cut_ids:
                sel = tri_pos[tri_mat == cid]
                if len(sel) == 0:
                    continue
                n_open = open_edge_count(sel)
                if n_open:
                    report.add(Level.WARNING, "cut_volume_open", prefix,
                               f"Cut volume (slot {cid}) is not closed ({n_open} open edges): close it so it only "
                               "clips the hair inside it (the web viewer treats an open Cut volume as its bounding box)")

        # Hair visibility flag (item_assets.detail)
        if vc.detail not in (0xE000, 0xE800, 0xF000):
            report.add(Level.WARNING, "detail_custom", prefix,
                       f"detail=0x{vc.detail:04X} is not one of the presets 0xE000/0xE800/0xF000: "
                       "the web viewer can only approximate its hair visibility")

        # Material slot count check vs template .mtl
        if gender in parsed_mtls:
            tpl_m = parsed_mtls[gender]
            non_skin = sum(1 for s in tpl_m.submaterials if not s.is_skin)
            has_skin = any(s.is_skin for s in tpl_m.submaterials)
            # Check against each target that includes this variant
            for t in valid_targets:
                if race not in t.races:
                    continue
                skin_count = len(mtl.load_skin_block(t.name, prefix, refs)) if has_skin else 0
                expected = non_skin + skin_count
                if info["n_materials"] > expected:
                    report.add(Level.ERROR, "material_slot_mismatch", f"{t.name}:{prefix}",
                               f"mesh has {info['n_materials']} material slots, expected at most {expected} from template + skin")
                elif info["n_materials"] < expected:
                    report.add(Level.WARNING, "unused_mtl_slot", f"{t.name}:{prefix}",
                               f"mesh uses {info['n_materials']} material slots while template + skin has {expected}")

        # Skeleton bone check per target
        used_names = [info["bone_names"][i] for i in sorted(info["used_bone_ids"]) if i < len(info["bone_names"])]
        aac_bones, _ = _base_bone_names("aac35", prefix, refs)
        for t in valid_targets:
            if race not in t.races:
                continue
            base_bones, root_name = _base_bone_names(t.name, prefix, refs)
            if not base_bones:
                continue
            if root_name and root_name in used_names:
                report.add(Level.ERROR, "root_bone_weighted", f"{t.name}:{prefix}",
                           f"vertices are weighted to root bone {root_name!r} (never allowed)")
            for bn in used_names:
                if bn not in base_bones:
                    if t.name == "1.2" and bn in aac_bones:
                        report.add(Level.AUTOFIX, "aac_bone_remap", f"{t.name}:{prefix}",
                                   f"AAClassic-only bone {bn!r} will be remapped to nearest 1.2 ancestor")
                    else:
                        report.add(Level.ERROR, "unknown_bone", f"{t.name}:{prefix}",
                                   f"bone {bn!r} does not exist in {t.name} {prefix} base skeleton")

    return report
