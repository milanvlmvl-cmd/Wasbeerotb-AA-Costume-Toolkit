"""Application entrypoint for the native Windows & Linux AA Costume Viewer."""

from __future__ import annotations

import sys

from PySide6.QtGui import QSurfaceFormat
from PySide6.QtWidgets import QApplication

from aacm.viewer.main_window import MainWindow


def configure_gl_surface_format() -> None:
    """Configure OpenGL 3.3 Core before QApplication starts (required for Wayland EGL & Windows)."""
    fmt = QSurfaceFormat()
    fmt.setRenderableType(QSurfaceFormat.RenderableType.OpenGL)
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setDepthBufferSize(24)
    fmt.setSamples(4)
    QSurfaceFormat.setDefaultFormat(fmt)


def main(argv: list[str] | None = None) -> int:
    configure_gl_surface_format()
    args = list(sys.argv[1:] if argv is None else argv)
    app = QApplication([sys.argv[0], *args])
    app.setApplicationName("AA Costume Viewer")
    app.setOrganizationName("AAEmu")

    initial = args[0] if args else None
    win = MainWindow(initial_path=initial)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
