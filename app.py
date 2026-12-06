"""LiteConvert application entrypoint."""

from __future__ import annotations

import sys
from pathlib import Path

from core.registry import EngineRegistry
from engines.image_engine import ImageEngine
from engines.media_engine import MediaEngine
from engines.office_engine import OfficeEngine
from engines.pdf_engine import PdfEngine
from ui.main_window import LiteConvertWindow


def build_default_registry() -> EngineRegistry:
    """Create the default EngineRegistry with all LiteConvert engines."""
    return EngineRegistry(
        engines=[
            ImageEngine(),
            PdfEngine(),
            MediaEngine(),
            OfficeEngine(),
        ]
    )


def main(argv: list[str] | None = None) -> int:
    """Launch LiteConvert desktop GUI."""
    args = sys.argv[1:] if argv is None else argv
    initial_files = [Path(arg) for arg in args if Path(arg).exists()]
    registry = build_default_registry()
    app = LiteConvertWindow(registry=registry, initial_files=initial_files)
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
