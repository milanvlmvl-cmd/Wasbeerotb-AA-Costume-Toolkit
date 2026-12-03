"""Native Windows & Linux 3D model previewer and live GIMP retexture studio for ArcheAge costumes."""

from __future__ import annotations

__all__ = ["launch"]


def launch(initial_path: str | None = None) -> int:
    from aacm.viewer.app import main

    args = [initial_path] if initial_path else []
    return main(args)
