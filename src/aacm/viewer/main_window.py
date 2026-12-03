"""Main Qt6 window for the AA Costume Model Previewer & Live GIMP Retexture Studio."""

from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PySide6.QtCore import QSettings, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QDragEnterEvent, QDropEvent, QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSplitter,
    QStatusBar,
    QTabWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from aacm import config, donors
from aacm.viewer.gimp_bridge import TextureLiveWatcher, find_gimp_command, launch_in_gimp
from aacm.viewer.gl_viewport import ModelGLViewport
from aacm.viewer.model_loader import (
    LoadedModel,
    TextureAsset,
    decode_image_file,
    discover_local_models,
    export_texture_to_file,
    load_model,
)

_RACE_FOLDERS = {
    "nu": "nuian",
    "el": "elf",
    "ha": "hariharan",
    "fe": "ferre",
    "dw": "dwarf",
    "wa": "warborn",
}
_GENDER_FOLDERS = {"f": "female", "m": "male"}


def _rgba_to_pixmap(rgba: np.ndarray | None, max_size: int = 64) -> QPixmap:
    if rgba is None or rgba.size == 0:
        pm = QPixmap(max_size, max_size)
        pm.fill(Qt.GlobalColor.darkGray)
        return pm
    h, w = rgba.shape[:2]
    arr = np.ascontiguousarray(rgba, dtype=np.uint8)
    qimg = QImage(arr.data, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
    return QPixmap.fromImage(qimg).scaled(
        max_size, max_size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
    )


class DonorExtractWorker(QThread):
    finished = Signal(bool, str, str)  # (ok, chr_path, message)

    def __init__(self, code: str, variant: str, target: str = "aac35", parent=None):
        super().__init__(parent)
        self.code = code
        self.variant = variant
        self.target = target

    def run(self) -> None:
        try:
            refs = config.refs_dir()
            race, gender = self.variant.split("_", 1)
            chr_p = (
                refs
                / self.target
                / "game"
                / "objects"
                / "characters"
                / _RACE_FOLDERS[race]
                / _GENDER_FOLDERS[gender]
                / "costume"
                / f"{self.variant}_{self.code}"
                / f"{self.variant}_{self.code}.chr"
            )
            if not chr_p.is_file():
                donors.extract_donor(self.code, self.target)
            if not chr_p.is_file():
                self.finished.emit(False, "", f"Variant {self.variant} not found for {self.code}.")
                return
            self.finished.emit(True, str(chr_p), f"Loaded {self.variant}_{self.code}")
        except Exception as exc:
            self.finished.emit(False, "", f"Extract failed: {exc}")


class TextureCard(QFrame):
    """Inspector card for a single texture with instant Export, Edit in GIMP, Override, Save DDS, and Reset."""

    exportRequested = Signal(str)
    editGimpRequested = Signal(str)
    loadOverrideRequested = Signal(str)
    saveDdsRequested = Signal(str)
    resetRequested = Signal(str)

    def __init__(self, asset: TextureAsset, parent=None):
        super().__init__(parent)
        self.tex_key = asset.key
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setObjectName("TextureCard")

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)

        self.thumb = QLabel()
        self.thumb.setFixedSize(64, 64)
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb.setStyleSheet("background: #1a1c22; border: 1px solid #353945; border-radius: 4px;")
        top.addWidget(self.thumb)

        info = QVBoxLayout()
        info.setSpacing(2)
        self.name_lbl = QLabel(asset.display_name)
        self.name_lbl.setStyleSheet("font-weight: 600; color: #eef1f7;")
        self.name_lbl.setWordWrap(True)
        info.addWidget(self.name_lbl)

        self.meta_lbl = QLabel()
        self.meta_lbl.setStyleSheet("color: #9aa3b2; font-size: 11px;")
        info.addWidget(self.meta_lbl)

        self.live_lbl = QLabel()
        self.live_lbl.setStyleSheet("font-size: 11px;")
        self.live_lbl.setWordWrap(True)
        info.addWidget(self.live_lbl)
        info.addStretch(1)
        top.addLayout(info, 1)
        root.addLayout(top)

        btn_row1 = QHBoxLayout()
        btn_row1.setSpacing(4)
        self.btn_gimp = QPushButton("Edit in GIMP")
        self.btn_gimp.setObjectName("PrimaryButton")
        self.btn_gimp.setToolTip("Export to PNG, start live save-watcher, and open directly in GIMP")
        self.btn_gimp.clicked.connect(lambda: self.editGimpRequested.emit(self.tex_key))
        btn_row1.addWidget(self.btn_gimp, 1)

        self.btn_export = QPushButton("Export PNG")
        self.btn_export.setToolTip("Immediately export this texture as PNG")
        self.btn_export.clicked.connect(lambda: self.exportRequested.emit(self.tex_key))
        btn_row1.addWidget(self.btn_export)
        root.addLayout(btn_row1)

        btn_row2 = QHBoxLayout()
        btn_row2.setSpacing(4)
        self.btn_override = QPushButton("Load File...")
        self.btn_override.setToolTip("Bind an existing PNG/TGA/DDS file and watch it live")
        self.btn_override.clicked.connect(lambda: self.loadOverrideRequested.emit(self.tex_key))
        btn_row2.addWidget(self.btn_override)

        self.btn_save_dds = QPushButton("Save DDS")
        self.btn_save_dds.setToolTip("Export the current edited texture back to a CryEngine .dds file")
        self.btn_save_dds.clicked.connect(lambda: self.saveDdsRequested.emit(self.tex_key))
        btn_row2.addWidget(self.btn_save_dds)

        self.btn_reset = QPushButton("Reset")
        self.btn_reset.setToolTip("Revert to original game texture")
        self.btn_reset.clicked.connect(lambda: self.resetRequested.emit(self.tex_key))
        btn_row2.addWidget(self.btn_reset)
        root.addLayout(btn_row2)

        self.refresh(asset)

    def refresh(self, asset: TextureAsset) -> None:
        self.thumb.setPixmap(_rgba_to_pixmap(asset.rgba, 64))
        has_img = asset.rgba is not None
        dims = f"{asset.width}×{asset.height}" if has_img else "missing"
        self.meta_lbl.setText(f"{asset.map_kind}  •  {dims}")
        self.btn_gimp.setEnabled(has_img)
        self.btn_export.setEnabled(has_img)
        self.btn_save_dds.setEnabled(has_img)
        self.btn_reset.setEnabled(asset.override_path is not None)

        if asset.override_path is not None:
            self.live_lbl.setText(f"● LIVE: {asset.override_path.name}")
            self.live_lbl.setStyleSheet("color: #4ade80; font-size: 11px; font-weight: 600;")
        elif not has_img:
            self.live_lbl.setText("Texture file not found on disk")
            self.live_lbl.setStyleSheet("color: #f87171; font-size: 11px;")
        else:
            self.live_lbl.setText("Original game texture")
            self.live_lbl.setStyleSheet("color: #7b8494; font-size: 11px;")


class MainWindow(QMainWindow):
    def __init__(self, initial_path: str | None = None):
        super().__init__()
        self.setWindowTitle("AA Costume Viewer & Live GIMP Retexture Studio")
        self.resize(1380, 860)
        self.setAcceptDrops(True)

        self._settings = QSettings("AAEmu", "AACostumeViewer")
        self._model: LoadedModel | None = None
        self._tex_cards: dict[str, TextureCard] = {}
        self._donor_records: list[dict[str, Any]] = []
        self._extract_worker: DonorExtractWorker | None = None

        self._watcher = TextureLiveWatcher(self)
        self._watcher.textureModified.connect(self._on_watched_texture_saved)

        self._build_ui()
        self._apply_dark_theme()
        self._populate_local_models()
        self._populate_donors()

        if initial_path and Path(initial_path).is_file():
            self.open_model_file(Path(initial_path))
        elif self.local_list.count() > 0:
            # Auto-load first cached model so the user immediately sees a 3D preview!
            first_path = self.local_list.item(0).data(Qt.ItemDataRole.UserRole)
            if first_path:
                self.open_model_file(Path(first_path))

    # --- UI Setup ----------------------------------------------------------------------------------------

    def _build_ui(self) -> None:
        tb = QToolBar("Main Toolbar")
        tb.setMovable(False)
        self.addToolBar(tb)

        act_open = QAction("Open .chr...", self)
        act_open.setShortcut("Ctrl+O")
        act_open.triggered.connect(self._prompt_open_chr)
        tb.addAction(act_open)

        act_export_all = QAction("Export All Textures (PNG)", self)
        act_export_all.setShortcut("Ctrl+Shift+E")
        act_export_all.triggered.connect(self._export_all_textures)
        tb.addAction(act_export_all)

        tb.addSeparator()

        act_reset_cam = QAction("Reset Camera (R)", self)
        act_reset_cam.triggered.connect(lambda: self.viewport.frame_model())
        tb.addAction(act_reset_cam)

        self.act_wireframe = QAction("Wireframe (W)", self)
        self.act_wireframe.setCheckable(True)
        self.act_wireframe.toggled.connect(lambda c: self.viewport.set_wireframe(c))
        tb.addAction(self.act_wireframe)

        self.act_grid = QAction("Grid", self)
        self.act_grid.setCheckable(True)
        self.act_grid.setChecked(True)
        self.act_grid.toggled.connect(lambda c: self.viewport.set_show_grid(c))
        tb.addAction(self.act_grid)

        act_bg = QAction("BG: Dark", self)
        act_bg.triggered.connect(lambda: act_bg.setText(f"BG: {self.viewport.cycle_background()}"))
        tb.addAction(act_bg)

        tb.addSeparator()

        tb.addWidget(QLabel(" Shading: "))
        self.shading_combo = QComboBox()
        self.shading_combo.addItems(["Lit", "Diffuse (Unlit)", "Normals", "Specular"])
        self.shading_combo.currentIndexChanged.connect(self._on_shading_changed)
        tb.addWidget(self.shading_combo)

        tb.addWidget(QLabel("  Light: "))
        self.light_slider = QSlider(Qt.Orientation.Horizontal)
        self.light_slider.setRange(-180, 180)
        self.light_slider.setValue(-45)
        self.light_slider.setFixedWidth(110)
        self.light_slider.valueChanged.connect(lambda v: self.viewport.set_light_azimuth(float(v)))
        tb.addWidget(self.light_slider)

        tb.addSeparator()

        act_gimp_cfg = QAction("Set GIMP Path...", self)
        act_gimp_cfg.triggered.connect(self._configure_gimp_path)
        tb.addAction(act_gimp_cfg)

        # Main 3-pane splitter
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.setCentralWidget(splitter)

        # LEFT PANEL: Model Browser
        left_tabs = QTabWidget()
        left_tabs.setMinimumWidth(250)

        # Tab 1: Local / Extracted Models
        local_page = QWidget()
        local_lay = QVBoxLayout(local_page)
        local_lay.setContentsMargins(6, 6, 6, 6)
        local_top = QHBoxLayout()
        self.local_filter = QLineEdit()
        self.local_filter.setPlaceholderText("Filter cached .chr models...")
        self.local_filter.textChanged.connect(self._filter_local_models)
        local_top.addWidget(self.local_filter)
        btn_refresh = QPushButton("↻")
        btn_refresh.setFixedWidth(28)
        btn_refresh.setToolTip("Rescan refs/ and out/ for .chr files")
        btn_refresh.clicked.connect(self._populate_local_models)
        local_top.addWidget(btn_refresh)
        local_lay.addLayout(local_top)

        self.local_list = QListWidget()
        self.local_list.itemActivated.connect(self._on_local_item_activated)
        self.local_list.itemClicked.connect(self._on_local_item_activated)
        local_lay.addWidget(self.local_list, 1)

        btn_open_chr = QPushButton("Browse Any .chr File...")
        btn_open_chr.clicked.connect(self._prompt_open_chr)
        local_lay.addWidget(btn_open_chr)
        left_tabs.addTab(local_page, "Local Models")

        # Tab 2: Donor Catalog
        donor_page = QWidget()
        donor_lay = QVBoxLayout(donor_page)
        donor_lay.setContentsMargins(6, 6, 6, 6)
        self.donor_filter = QLineEdit()
        self.donor_filter.setPlaceholderText("Search 212 costumes (name or sk_*)...")
        self.donor_filter.textChanged.connect(self._filter_donors)
        donor_lay.addWidget(self.donor_filter)

        self.donor_list = QListWidget()
        self.donor_list.currentItemChanged.connect(self._on_donor_selected)
        self.donor_list.itemDoubleClicked.connect(lambda _item: self._extract_selected_donor())
        donor_lay.addWidget(self.donor_list, 1)

        var_row = QHBoxLayout()
        var_row.addWidget(QLabel("Variant:"))
        self.variant_combo = QComboBox()
        self.variant_combo.currentTextChanged.connect(lambda _t: self._update_donor_button_label())
        var_row.addWidget(self.variant_combo, 1)
        donor_lay.addLayout(var_row)

        self.btn_extract_donor = QPushButton("Preview Costume")
        self.btn_extract_donor.setObjectName("PrimaryButton")
        self.btn_extract_donor.clicked.connect(self._extract_selected_donor)
        donor_lay.addWidget(self.btn_extract_donor)
        left_tabs.addTab(donor_page, "Donor Catalog")

        splitter.addWidget(left_tabs)

        # CENTER: 3D OpenGL Viewport
        center_box = QWidget()
        center_lay = QVBoxLayout(center_box)
        center_lay.setContentsMargins(0, 0, 0, 0)
        center_lay.setSpacing(0)

        self.viewport = ModelGLViewport()
        center_lay.addWidget(self.viewport, 1)

        hint_bar = QLabel(
            "  Left-drag: Orbit  •  Right/Middle-drag: Pan  •  Scroll: Zoom  •  R: Reset  •  "
            "In GIMP: press Ctrl+E (Overwrite) to live-update the 3D preview"
        )
        hint_bar.setStyleSheet("background: #171920; color: #8b94a5; padding: 5px 8px; font-size: 11px;")
        center_lay.addWidget(hint_bar)
        splitter.addWidget(center_box)

        # RIGHT PANEL: Textures & Materials
        right_panel = QWidget()
        right_panel.setMinimumWidth(310)
        right_lay = QVBoxLayout(right_panel)
        right_lay.setContentsMargins(8, 8, 8, 8)
        right_lay.setSpacing(8)

        # Export folder bar
        exp_lbl = QLabel("Export / Retexture Work Folder")
        exp_lbl.setStyleSheet("font-weight: 600; color: #cfd6e3;")
        right_lay.addWidget(exp_lbl)

        exp_row = QHBoxLayout()
        self.export_dir_edit = QLineEdit()
        self.export_dir_edit.setPlaceholderText("<model folder>/retexture_work")
        saved_dir = str(self._settings.value("export_dir", "") or "")
        if saved_dir:
            self.export_dir_edit.setText(saved_dir)
        exp_row.addWidget(self.export_dir_edit, 1)
        btn_exp_dir = QPushButton("...")
        btn_exp_dir.setFixedWidth(30)
        btn_exp_dir.clicked.connect(self._choose_export_dir)
        exp_row.addWidget(btn_exp_dir)
        btn_open_exp = QPushButton("Open")
        btn_open_exp.setToolTip("Open export folder in file manager")
        btn_open_exp.clicked.connect(self._open_export_dir)
        exp_row.addWidget(btn_open_exp)
        right_lay.addLayout(exp_row)

        btn_export_all_side = QPushButton("Export All Textures Now (PNG)")
        btn_export_all_side.clicked.connect(self._export_all_textures)
        right_lay.addWidget(btn_export_all_side)

        # Right sub-tabs: Textures & Submaterials
        right_tabs = QTabWidget()

        tex_scroll = QScrollArea()
        tex_scroll.setWidgetResizable(True)
        tex_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.tex_container = QWidget()
        self.tex_layout = QVBoxLayout(self.tex_container)
        self.tex_layout.setContentsMargins(2, 2, 2, 2)
        self.tex_layout.setSpacing(8)
        self.tex_layout.addStretch(1)
        tex_scroll.setWidget(self.tex_container)
        right_tabs.addTab(tex_scroll, "Textures")

        mat_scroll = QScrollArea()
        mat_scroll.setWidgetResizable(True)
        mat_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.mat_container = QWidget()
        self.mat_layout = QVBoxLayout(self.mat_container)
        self.mat_layout.setContentsMargins(4, 4, 4, 4)
        self.mat_layout.setSpacing(6)
        self.mat_layout.addStretch(1)
        mat_scroll.setWidget(self.mat_container)
        right_tabs.addTab(mat_scroll, "Submaterials")

        right_lay.addWidget(right_tabs, 1)
        splitter.addWidget(right_panel)

        splitter.setSizes([270, 770, 340])

        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        gimp_cmd = find_gimp_command(self._custom_gimp_path())
        gimp_status = f"GIMP: {gimp_cmd[0]}" if gimp_cmd else "GIMP: not found (click 'Set GIMP Path...')"
        self.status_bar.showMessage(f"Ready  •  {gimp_status}")

    def _apply_dark_theme(self) -> None:
        self.setStyleSheet(
            """
            QMainWindow, QWidget { background-color: #1e2128; color: #e2e8f0; font-size: 12px; }
            QToolBar { background: #171920; border-bottom: 1px solid #2d313d; spacing: 6px; padding: 4px; }
            QToolButton { padding: 4px 8px; border-radius: 4px; }
            QToolButton:hover { background: #2c313f; }
            QToolButton:checked { background: #2563eb; color: white; }
            QLineEdit, QComboBox, QListWidget {
                background: #15171d; border: 1px solid #303542; border-radius: 4px; padding: 4px 6px;
            }
            QListWidget::item { padding: 4px 6px; border-radius: 3px; }
            QListWidget::item:selected { background: #2563eb; color: white; }
            QPushButton {
                background: #2b303c; border: 1px solid #3c4252; border-radius: 4px; padding: 5px 10px;
            }
            QPushButton:hover { background: #363d4d; }
            QPushButton:disabled { color: #64748b; background: #222630; }
            QPushButton#PrimaryButton {
                background: #2563eb; border: 1px solid #3b82f6; color: white; font-weight: 600;
            }
            QPushButton#PrimaryButton:hover { background: #1d4ed8; }
            QFrame#TextureCard {
                background: #232731; border: 1px solid #323746; border-radius: 6px;
            }
            QTabWidget::pane { border: 1px solid #2d313d; border-radius: 4px; }
            QTabBar::tab { background: #191b22; padding: 6px 12px; border-top-left-radius: 4px; border-top-right-radius: 4px; }
            QTabBar::tab:selected { background: #262b36; color: white; font-weight: 600; }
            QStatusBar { background: #171920; color: #a0aec0; border-top: 1px solid #2d313d; }
            """
        )

    # --- Model Browsing ----------------------------------------------------------------------------------

    def _populate_local_models(self) -> None:
        self._local_models = discover_local_models()
        self._filter_local_models(self.local_filter.text())

    def _filter_local_models(self, text: str) -> None:
        q = text.strip().lower()
        self.local_list.clear()
        for label, path in self._local_models:
            if q and q not in label.lower() and q not in path.name.lower():
                continue
            item = QListWidgetItem(path.stem)
            item.setToolTip(str(path))
            item.setData(Qt.ItemDataRole.UserRole, str(path))
            self.local_list.addItem(item)

    def _on_local_item_activated(self, item: QListWidgetItem) -> None:
        p = item.data(Qt.ItemDataRole.UserRole)
        if p:
            self.open_model_file(Path(p))

    def _populate_donors(self) -> None:
        self._donor_records = []
        try:
            cat = donors.catalog_path("aac35")
            if cat.is_file():
                data = json.loads(cat.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    self._donor_records = data
                elif isinstance(data, dict):
                    self._donor_records = data.get("donors", [])
        except Exception:
            self._donor_records = []
        self._filter_donors("")
        if self.donor_list.count() > 0:
            self.donor_list.setCurrentRow(0)

    def _filter_donors(self, text: str) -> None:
        q = text.strip().lower()
        self.donor_list.clear()
        for rec in self._donor_records:
            code = str(rec.get("code", ""))
            name = str(rec.get("display_name", "")) or code
            if q and q not in code.lower() and q not in name.lower():
                continue
            label = f"{name}  ({code})" if name != code else code
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, rec)
            self.donor_list.addItem(item)

    def _donor_chr_path(self, code: str, variant: str, target: str = "aac35") -> Path | None:
        if not code or not variant or "_" not in variant:
            return None
        race, gender = variant.split("_", 1)
        if race not in _RACE_FOLDERS or gender not in _GENDER_FOLDERS:
            return None
        return (
            config.refs_dir()
            / target
            / "game"
            / "objects"
            / "characters"
            / _RACE_FOLDERS[race]
            / _GENDER_FOLDERS[gender]
            / "costume"
            / f"{variant}_{code}"
            / f"{variant}_{code}.chr"
        )

    def _update_donor_button_label(self) -> None:
        item = self.donor_list.currentItem()
        if item is None:
            self.btn_extract_donor.setText("Preview Costume")
            return
        rec = item.data(Qt.ItemDataRole.UserRole) or {}
        chr_p = self._donor_chr_path(rec.get("code", ""), self.variant_combo.currentText())
        if chr_p is not None and chr_p.is_file():
            self.btn_extract_donor.setText("Preview Costume")
        else:
            self.btn_extract_donor.setText("Extract && Preview")

    def _on_donor_selected(self, current: QListWidgetItem | None, _prev) -> None:
        self.variant_combo.clear()
        if current is None:
            return
        rec = current.data(Qt.ItemDataRole.UserRole) or {}
        variants = rec.get("variants") or ["nu_f", "nu_m"]
        self.variant_combo.addItems(variants)
        if "nu_f" in variants:
            self.variant_combo.setCurrentText("nu_f")
        elif "nu_m" in variants:
            self.variant_combo.setCurrentText("nu_m")
        self._update_donor_button_label()

    def _extract_selected_donor(self) -> None:
        item = self.donor_list.currentItem()
        if item is None:
            return
        rec = item.data(Qt.ItemDataRole.UserRole) or {}
        code = rec.get("code")
        variant = self.variant_combo.currentText()
        if not code or not variant:
            return

        # Fast path: already pre-extracted on disk — open immediately with zero paktool needed
        chr_p = self._donor_chr_path(code, variant)
        if chr_p is not None and chr_p.is_file():
            self.open_model_file(chr_p)
            return

        self.btn_extract_donor.setEnabled(False)
        self.btn_extract_donor.setText("Extracting...")
        self.status_bar.showMessage(f"Extracting {variant}_{code} from game_pak...")

        self._extract_worker = DonorExtractWorker(code, variant, "aac35", self)
        self._extract_worker.finished.connect(self._on_donor_extracted)
        self._extract_worker.start()

    def _on_donor_extracted(self, ok: bool, chr_path: str, message: str) -> None:
        self.btn_extract_donor.setEnabled(True)
        self._update_donor_button_label()
        if ok and chr_path:
            self._populate_local_models()
            self.open_model_file(Path(chr_path))
        else:
            self.status_bar.showMessage(message)
            QMessageBox.warning(self, "Donor Extract", message)

    def _prompt_open_chr(self) -> None:
        start_dir = str(self._model.chr_path.parent) if self._model else str(Path.home())
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Open ArcheAge Model", start_dir, "CryEngine Models (*.chr *.cgf *.skin);;All Files (*)"
        )
        if file_path:
            self.open_model_file(Path(file_path))

    # --- Model Loading & Inspector -----------------------------------------------------------------------

    def open_model_file(self, path: Path) -> None:
        try:
            model = load_model(path)
        except Exception as exc:
            QMessageBox.critical(self, "Failed to Load Model", f"Could not load {path.name}:\n{exc}")
            return

        self._watcher.clear()
        self._model = model
        self.viewport.set_model(model)
        self._rebuild_inspector()
        self.setWindowTitle(f"{model.name} — AA Costume Viewer & Live GIMP Retexture Studio")
        self.status_bar.showMessage(
            f"Loaded {model.name}  •  {model.num_verts:,} verts, {model.num_tris:,} tris, "
            f"{len(model.materials)} materials, {len(model.textures)} textures"
        )

    def _rebuild_inspector(self) -> None:
        # Clear texture cards
        self._tex_cards.clear()
        while self.tex_layout.count() > 1:
            item = self.tex_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        # Clear material checkboxes
        while self.mat_layout.count() > 1:
            item = self.mat_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        m = self._model
        if m is None:
            return

        for key, asset in m.textures.items():
            card = TextureCard(asset)
            card.exportRequested.connect(self._export_single_texture)
            card.editGimpRequested.connect(self._edit_texture_in_gimp)
            card.loadOverrideRequested.connect(self._load_texture_override)
            card.saveDdsRequested.connect(self._save_texture_as_dds)
            card.resetRequested.connect(self._reset_texture)
            self.tex_layout.insertWidget(self.tex_layout.count() - 1, card)
            self._tex_cards[key] = card

        for mat in m.materials:
            cb = QCheckBox(f"[{mat.index}] {mat.name}  ({mat.shader})")
            cb.setChecked(mat.visible)
            cb.toggled.connect(lambda checked, rm=mat: self._toggle_material(rm, checked))
            self.mat_layout.insertWidget(self.mat_layout.count() - 1, cb)

    def _toggle_material(self, mat, visible: bool) -> None:
        mat.visible = visible
        self.viewport.update()

    # --- Export & Live GIMP Workflow ---------------------------------------------------------------------

    def _resolved_export_dir(self) -> Path:
        raw = self.export_dir_edit.text().strip()
        p: Path | None = None
        if raw:
            cand = Path(raw).expanduser()
            if cand.is_file():
                # User pasted/selected a file path instead of a folder; use its parent folder safely
                cand = cand.parent / "retexture_work"
                self.export_dir_edit.setText("")
                self._settings.remove("export_dir")
            p = cand
        if p is None:
            if self._model is not None:
                p = self._model.chr_path.parent / "retexture_work"
            else:
                p = Path.cwd() / "retexture_work"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def _choose_export_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Choose Export / Retexture Work Folder", str(self._resolved_export_dir()))
        if d:
            self.export_dir_edit.setText(d)
            self._settings.setValue("export_dir", d)

    def _open_export_dir(self) -> None:
        d = self._resolved_export_dir()
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

    def _default_png_path(self, asset: TextureAsset) -> Path:
        stem = Path(asset.display_name).stem
        return self._resolved_export_dir() / f"{stem}.png"

    def _export_single_texture(self, tex_key: str) -> Path | None:
        if not self._model or tex_key not in self._model.textures:
            return None
        asset = self._model.textures[tex_key]
        if asset.rgba is None:
            return None
        out_path = self._default_png_path(asset)
        try:
            export_texture_to_file(asset.rgba, out_path, asset.map_kind)
            self.status_bar.showMessage(f"Exported {out_path.name} -> {out_path}")
            return out_path
        except Exception as exc:
            QMessageBox.critical(self, "Export Failed", f"Could not export {asset.display_name}:\n{exc}")
            return None

    def _export_all_textures(self) -> None:
        if not self._model:
            return
        count = 0
        out_dir = self._resolved_export_dir()
        for key, asset in self._model.textures.items():
            if asset.rgba is None:
                continue
            out_path = out_dir / f"{Path(asset.display_name).stem}.png"
            try:
                export_texture_to_file(asset.rgba, out_path, asset.map_kind)
                count += 1
            except Exception:
                continue
        self.status_bar.showMessage(f"Exported {count} texture(s) to {out_dir}")

    def _edit_texture_in_gimp(self, tex_key: str) -> None:
        if not self._model or tex_key not in self._model.textures:
            return
        asset = self._model.textures[tex_key]
        if asset.rgba is None:
            return

        # Reuse active override if already exported, otherwise export immediately to PNG
        target_path = asset.override_path
        if target_path is None or not target_path.is_file():
            target_path = self._default_png_path(asset)
            if not target_path.is_file():
                try:
                    export_texture_to_file(asset.rgba, target_path, asset.map_kind)
                except Exception as exc:
                    QMessageBox.critical(self, "Export Failed", f"Could not export texture:\n{exc}")
                    return

        # Bind live watcher BEFORE launching GIMP so every save updates the viewport
        asset.override_path = target_path
        self._watcher.watch(tex_key, target_path)
        if tex_key in self._tex_cards:
            self._tex_cards[tex_key].refresh(asset)

        ok, msg = launch_in_gimp(target_path, self._custom_gimp_path())
        if ok:
            self.status_bar.showMessage(f"{msg}  •  Press Ctrl+E (Overwrite) in GIMP to see live retextures!")
        else:
            self.status_bar.showMessage(msg)
            choice = QMessageBox.question(
                self,
                "GIMP Not Found",
                f"{msg}\n\nTexture was exported to:\n{target_path}\n\n"
                "Would you like to locate your GIMP executable now?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if choice == QMessageBox.StandardButton.Yes:
                if self._configure_gimp_path():
                    ok2, msg2 = launch_in_gimp(target_path, self._custom_gimp_path())
                    self.status_bar.showMessage(msg2)

    def _load_texture_override(self, tex_key: str) -> None:
        if not self._model or tex_key not in self._model.textures:
            return
        start_dir = str(self._resolved_export_dir())
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Select Texture Override (Live Watched)", start_dir, "Images (*.png *.dds *.tga *.jpg *.bmp);;All Files (*)"
        )
        if not file_path:
            return
        p = Path(file_path)
        asset = self._model.textures[tex_key]
        asset.override_path = p
        self._watcher.watch(tex_key, p)
        self._reload_texture_from_disk(tex_key, p)

    def _save_texture_as_dds(self, tex_key: str) -> None:
        if not self._model or tex_key not in self._model.textures:
            return
        asset = self._model.textures[tex_key]
        if asset.rgba is None:
            return
        default_name = f"{Path(asset.display_name).stem}.dds"
        out_path, _ = QFileDialog.getSaveFileName(
            self, "Save CryEngine DDS", str(self._resolved_export_dir() / default_name), "DDS Texture (*.dds)"
        )
        if not out_path:
            return
        try:
            export_texture_to_file(asset.rgba, Path(out_path), asset.map_kind)
            self.status_bar.showMessage(f"Saved CryEngine DDS -> {out_path}")
        except Exception as exc:
            QMessageBox.critical(self, "DDS Export Failed", f"Could not write DDS:\n{exc}")

    def _reset_texture(self, tex_key: str) -> None:
        if not self._model or tex_key not in self._model.textures:
            return
        asset = self._model.textures[tex_key]
        self._watcher.unwatch_key(tex_key)
        asset.override_path = None
        if asset.source_path and asset.source_path.is_file():
            self._reload_texture_from_disk(tex_key, asset.source_path)
            self.status_bar.showMessage(f"Reset {asset.display_name} to original game texture")

    def _on_watched_texture_saved(self, tex_key: str, file_path: str) -> None:
        self._reload_texture_from_disk(tex_key, Path(file_path))

    def _reload_texture_from_disk(self, tex_key: str, file_path: Path) -> None:
        if not self._model or tex_key not in self._model.textures:
            return
        asset = self._model.textures[tex_key]
        try:
            rgba = decode_image_file(file_path)
        except Exception as exc:
            self.status_bar.showMessage(f"Waiting for valid image on {file_path.name}: {exc}")
            return

        asset.rgba = rgba
        asset.height, asset.width = rgba.shape[:2]
        self.viewport.update_texture(tex_key, rgba)
        if tex_key in self._tex_cards:
            self._tex_cards[tex_key].refresh(asset)

        ts = datetime.datetime.now().strftime("%H:%M:%S")
        self.status_bar.showMessage(
            f"[{ts}] Live-reloaded {file_path.name} ({asset.width}×{asset.height})  •  "
            f"{self._watcher.watched_count()} watched"
        )

    # --- Settings & Misc ---------------------------------------------------------------------------------

    def _custom_gimp_path(self) -> str | None:
        val = str(self._settings.value("gimp_path", "") or "").strip()
        return val or None

    def _configure_gimp_path(self) -> bool:
        filt = "Executables (*.exe);;All Files (*)" if sys.platform.startswith("win") else "All Files (*)"
        cur = self._custom_gimp_path() or ""
        path, _ = QFileDialog.getOpenFileName(self, "Select GIMP Executable", cur, filt)
        if path:
            self._settings.setValue("gimp_path", path)
            self.status_bar.showMessage(f"GIMP path set to: {path}")
            return True
        return False

    def _on_shading_changed(self, idx: int) -> None:
        modes = ["lit", "diffuse", "normal", "specular"]
        self.viewport.set_shading_mode(modes[idx])

    # --- Drag & Drop -------------------------------------------------------------------------------------

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.toLocalFile().lower().endswith((".chr", ".cgf", ".skin")):
                    event.acceptProposedAction()
                    return

    def dropEvent(self, event: QDropEvent) -> None:
        for url in event.mimeData().urls():
            p = Path(url.toLocalFile())
            if p.suffix.lower() in (".chr", ".cgf", ".skin") and p.is_file():
                self.open_model_file(p)
                return
