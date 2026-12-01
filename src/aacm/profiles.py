"""Target profiles for 1.2 and aac35: variant lists, base bone sets, AAC-only bone remap, and allowed shader flags."""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

import numpy as np

from aacm import config, exportdata, mtl, targets
from aacm.chr import CostumeChr


@dataclass(frozen=True)
class BaseSkeleton:
    target: str
    variant: str
    names: tuple[str, ...]
    parent_of: dict[str, str | None]

    @property
    def name_set(self) -> frozenset[str]:
        return frozenset(self.names)

    @property
    def root(self) -> str:
        return self.names[0]


@dataclass(frozen=True)
class BoneRemapEntry:
    source_bone: str
    target_bone: str
    vertex_count: int
    total_weight: float


@dataclass(frozen=True)
class TargetProfile:
    target: targets.Target
    refs_root: Path
    shader_flags: dict[str, mtl.ShaderFlags]

    @property
    def name(self) -> str:
        return self.target.name

    @property
    def variants(self) -> list[targets.Variant]:
        return self.target.variants

    @property
    def variant_prefixes(self) -> list[str]:
        return [v.prefix for v in self.target.variants]

    def has_variant(self, prefix: str) -> bool:
        return prefix in self.variant_prefixes

    def allowed_shaders(self) -> tuple[str, ...]:
        return self.target.shaders

    def allowed_flags(self, shader: str) -> frozenset[str]:
        tbl = self.shader_flags.get(shader.lower())
        return frozenset(tbl.name_to_mask.keys()) if tbl is not None else frozenset()

    def base_skeleton(self, variant: str) -> BaseSkeleton:
        return load_base_skeleton(self.name, variant, self.refs_root)

    def aac_only_remap(self, variant: str) -> dict[str, str]:
        """For 1.2, map every AAClassic-only bone in `variant` to its nearest ancestor in the 1.2 base skeleton."""
        if self.name != "1.2":
            return {}
        sk12 = self.base_skeleton(variant)
        sk35 = load_base_skeleton("aac35", variant, self.refs_root)
        remap: dict[str, str] = {}
        for bn in sk35.names:
            if bn in sk12.name_set:
                continue
            cur = sk35.parent_of.get(bn)
            while cur is not None and cur not in sk12.name_set:
                cur = sk35.parent_of.get(cur)
            if cur is None:
                cur = sk12.root
            remap[bn] = cur
        return remap

    def remap_mesh(self, mesh: exportdata.ExportMesh, variant: str) -> tuple[exportdata.ExportMesh, list[BoneRemapEntry]]:
        """Remap any AAC-only bones in `mesh` onto their nearest supported ancestor for this target.

        Merges duplicate bone influences per vertex, keeps top 4 sorted descending, and renormalises to 1.0.
        Raises ValueError if any weighted bone is unknown in both the target and AAClassic base skeletons.
        """
        sk = self.base_skeleton(variant)
        remap = self.aac_only_remap(variant)

        # Build new bone name list and index mapping
        new_names: list[str] = []
        name_to_new: dict[str, int] = {}

        def intern(bname: str) -> int:
            idx = name_to_new.get(bname)
            if idx is None:
                idx = len(new_names)
                new_names.append(bname)
                name_to_new[bname] = idx
            return idx

        old_to_new: dict[int, int] = {}
        remapped_indices: dict[int, tuple[str, str]] = {}  # old_idx -> (src_name, dst_name)
        used_old = set(int(i) for i in np.unique(mesh.weight_bones[mesh.weights > 1e-6]))

        for old_i, bname in enumerate(mesh.bone_names):
            if bname in sk.name_set:
                old_to_new[old_i] = intern(bname)
            elif bname in remap:
                dst = remap[bname]
                old_to_new[old_i] = intern(dst)
                remapped_indices[old_i] = (bname, dst)
            elif old_i in used_old:
                raise ValueError(f"bone {bname!r} is not in {self.name} {variant} base skeleton (and not remappable)")
            else:
                old_to_new[old_i] = 0  # unused bone slot

        if not remapped_indices:
            return mesh, []

        # Track stats and rebuild per-vertex top-4 merged weights
        vert_counts: dict[str, int] = {}
        weight_sums: dict[str, float] = {}
        n_verts = len(mesh.positions)
        new_wb = np.zeros((n_verts, 4), np.int64)
        new_wt = np.zeros((n_verts, 4), np.float64)

        for v in range(n_verts):
            acc: dict[int, float] = {}
            seen_src: set[str] = set()
            for slot in range(4):
                w = float(mesh.weights[v, slot])
                if w <= 1e-8:
                    continue
                old_b = int(mesh.weight_bones[v, slot])
                if old_b in remapped_indices:
                    src_name, _ = remapped_indices[old_b]
                    weight_sums[src_name] = weight_sums.get(src_name, 0.0) + w
                    if src_name not in seen_src:
                        vert_counts[src_name] = vert_counts.get(src_name, 0) + 1
                        seen_src.add(src_name)
                nb = old_to_new[old_b]
                acc[nb] = acc.get(nb, 0.0) + w
            if acc:
                top = sorted(acc.items(), key=lambda kv: kv[1], reverse=True)[:4]
                tot = sum(w for _, w in top)
                for j, (nb, w) in enumerate(top):
                    new_wb[v, j] = nb
                    new_wt[v, j] = w / tot if tot > 0 else 0.0

        report = [
            BoneRemapEntry(src, dst, vert_counts[src], round(weight_sums[src], 6))
            for src, dst in sorted({pair for pair in remapped_indices.values()})
            if src in vert_counts
        ]
        out_mesh = replace(mesh, weight_bones=new_wb, weights=new_wt, bone_names=new_names)
        return out_mesh, report


@lru_cache(maxsize=64)
def load_base_skeleton(target: str, variant: str, refs_root: Path | None = None) -> BaseSkeleton:
    root = refs_root or config.refs_dir()
    race, gender = variant.split("_", 1)
    v = targets.Variant(race, gender)
    p = root / target / v.folder / "nude" / f"{variant}_base.chr"
    if not p.is_file():
        raise FileNotFoundError(f"missing base skeleton {p}")
    c = CostumeChr.read_file(p)
    names = tuple(c.bones.names)
    parents = c.bones.parents
    parent_of = {names[i]: (names[parents[i]] if parents[i] is not None else None) for i in range(len(names))}
    return BaseSkeleton(target, variant, names, parent_of)


@lru_cache(maxsize=8)
def load_profile(target: str, refs_root: Path | None = None) -> TargetProfile:
    root = refs_root or config.refs_dir()
    t = targets.get_target(target)
    flags: dict[str, mtl.ShaderFlags] = {}
    for sh in t.shaders:
        tbl = mtl.load_shader_flags(target, sh, root)
        if tbl is not None:
            flags[sh] = tbl
    return TargetProfile(t, root, flags)
