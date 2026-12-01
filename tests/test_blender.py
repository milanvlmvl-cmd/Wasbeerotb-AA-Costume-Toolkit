"""Blender-side tests, run in a headless Blender subprocess (skipped when Blender is not installed)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
pytestmark = pytest.mark.skipif(shutil.which("blender") is None, reason="blender not installed")


@pytest.fixture(scope="module")
def export_results():
    out = subprocess.run(["blender", "-b", "--factory-startup", "--python", str(HERE / "blender" / "export_checks.py")],
                         capture_output=True, text=True, timeout=600)
    lines = [l for l in out.stdout.splitlines() if l.startswith("AACM_RESULT ")]
    assert lines, out.stdout[-3000:] + out.stderr[-3000:]
    return json.loads(lines[-1][len("AACM_RESULT "):])


def test_flat_cube_splits_every_face(export_results):
    r = export_results["flat_cube"]
    assert (r["welded"], r["render"], r["tris"]) == (8, 24, 12)
    assert r["independent"] == 24


def test_split_count_matches_blender(export_results):
    for case in ("smooth_cube", "two_materials", "sphere"):
        r = export_results[case]
        assert r["render"] == r["independent"], case


def test_materials_grouped(export_results):
    r = export_results["two_materials"]
    assert r["grouped"] and r["tri_materials"] == [10, 2]
    assert r["render"] > export_results["smooth_cube"]["render"]


def test_tangents_are_mikktspace_like(export_results):
    r = export_results["sphere"]
    assert r["max_t_dot_n"] < 1e-3
    assert 0.999 < r["tangent_len"][0] and r["tangent_len"][1] < 1.001
    assert set(r["signs"]) <= {-1, 1}


def test_weights_top4_prune_and_ignore(export_results):
    r = export_results["weights"]
    assert r["v0_bones"] == ["E", "D", "C", "B"]
    assert r["v0_weights"] == pytest.approx([0.5 / 1.4, 0.4 / 1.4, 0.3 / 1.4, 0.2 / 1.4], abs=1e-4)
    assert r["over_4"] == 1 and r["ignored"] == ["not_a_bone"]


def test_unweighted_vertex_blocks_export(export_results):
    assert "no bone weight" in export_results["unweighted_error"]


def test_bind_pose_exported(export_results):
    assert export_results["armature_ignored"] == pytest.approx(1.0)
