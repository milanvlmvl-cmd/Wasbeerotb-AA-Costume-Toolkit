"""Tests for the native 3D model viewer, texture exporter, and live GIMP file watcher."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from aacm.viewer.model_loader import decode_image_file, export_texture_to_file, load_model

SAMPLE_CHR = (
    Path(__file__).resolve().parent.parent
    / "refs"
    / "aac35"
    / "game"
    / "objects"
    / "characters"
    / "nuian"
    / "male"
    / "costume"
    / "nu_m_sk_christmas005"
    / "nu_m_sk_christmas005.chr"
)


@pytest.mark.skipif(not SAMPLE_CHR.is_file(), reason="Sample donor .chr not extracted in refs/")
def test_load_model_and_export_textures(tmp_path: Path):
    model = load_model(SAMPLE_CHR)
    assert model.num_verts > 1000
    assert model.num_tris > 1000
    assert model.normals.shape == (model.num_verts, 3)
    assert model.uvs.shape == (model.num_verts, 2)
    assert model.tangents.shape == (model.num_verts, 4)
    assert len(model.materials) >= 4

    loaded_textures = [t for t in model.textures.values() if t.rgba is not None]
    assert len(loaded_textures) >= 3

    diffuse = next(t for t in loaded_textures if t.map_kind.lower() == "diffuse")
    out_png = tmp_path / "exported_df.png"
    export_texture_to_file(diffuse.rgba, out_png, diffuse.map_kind)
    assert out_png.is_file()

    reloaded = decode_image_file(out_png)
    assert reloaded.shape == diffuse.rgba.shape
    assert np.array_equal(reloaded, diffuse.rgba)

    # Also test DDS round-trip export on a small 64x64 texture
    small = np.full((64, 64, 4), [200, 100, 50, 255], dtype=np.uint8)
    out_dds = tmp_path / "exported_df.dds"
    export_texture_to_file(small, out_dds, "Diffuse")
    assert out_dds.is_file()
    dds_back = decode_image_file(out_dds)
    assert dds_back.shape == (64, 64, 4)


def test_live_watcher_detects_gimp_atomic_save(tmp_path: Path):
    from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer
    from aacm.viewer.gimp_bridge import TextureLiveWatcher

    app = QCoreApplication.instance() or QCoreApplication([])

    tex_file = tmp_path / "retex_df.png"
    Image.fromarray(np.full((32, 32, 4), [10, 20, 30, 255], dtype=np.uint8), "RGBA").save(tex_file)

    watcher = TextureLiveWatcher()
    events: list[tuple[str, str]] = []
    loop = QEventLoop()

    def on_mod(key: str, path: str):
        events.append((key, path))
        loop.quit()

    watcher.textureModified.connect(on_mod)
    watcher.watch("tex_key_1", tex_file)

    # Simulate GIMP atomic save: write to temp file in same dir, then os.replace over target
    def simulate_gimp_save():
        tmp_save = tmp_path / ".retex_df.png.tmp"
        Image.fromarray(np.full((32, 32, 4), [250, 40, 80, 255], dtype=np.uint8), "RGBA").save(tmp_save, format="PNG")
        os.replace(tmp_save, tex_file)

    QTimer.singleShot(80, simulate_gimp_save)
    QTimer.singleShot(2500, loop.quit)
    loop.exec()

    watcher.clear()
    assert len(events) == 1
    assert events[0][0] == "tex_key_1"
    assert Path(events[0][1]).resolve() == tex_file.resolve()
    updated = decode_image_file(tex_file)
    assert int(updated[0, 0, 0]) == 250
