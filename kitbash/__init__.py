"""Kitbash foundation: shared IR contracts, recipe schema, and the Phase 0 asset profiler.

This package sits at the repository root, beside ``src/aacm``, so it can call the
existing exporter without becoming part of the ``aacm`` install layout. Later waves
(ingest, assemble, atlas, materials, propagate) import these contracts instead of
duplicating CHR, MTL, DDS, or database code.

Public entry points:

- :mod:`kitbash.ir` — frozen IR dataclasses and :class:`~kitbash.ir.ToolkitAdapter`
- :mod:`kitbash.recipe` — YAML/JSON :class:`~kitbash.recipe.KitbashSpec` parser
- :mod:`kitbash.profiler` — Phase 0 unpacked-tree scanner (``python -m kitbash.profiler``)
"""

from kitbash.ir import (
    VARIANTS_12,
    VARIANTS_AAC,
    AtlasTransformManifest,
    CatalogAsset,
    IslandTransform,
    NormalizedPartIR,
    PartSelector,
    ToolkitAdapter,
    ValidationIssue,
    ValidationReport,
    VariantBuildResult,
    aacm_target_name,
    variants_for,
)
from kitbash.profiler import ProfilerError, ProfileResult, main as profile_main, profile
from kitbash.recipe import KitbashSpec, PartEntry, RecipeError, load_recipe, parse_recipe

__all__ = [
    "VARIANTS_12",
    "VARIANTS_AAC",
    "AtlasTransformManifest",
    "CatalogAsset",
    "IslandTransform",
    "KitbashSpec",
    "NormalizedPartIR",
    "PartEntry",
    "PartSelector",
    "ProfileResult",
    "ProfilerError",
    "RecipeError",
    "ToolkitAdapter",
    "ValidationIssue",
    "ValidationReport",
    "VariantBuildResult",
    "aacm_target_name",
    "load_recipe",
    "parse_recipe",
    "profile",
    "profile_main",
    "variants_for",
]
