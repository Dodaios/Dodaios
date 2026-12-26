"""Frozen launcher entry point, isolated from the editable data marker."""

from __future__ import annotations

import argparse
import ctypes
import os
import sys
from pathlib import Path


def data_path(base: Path) -> Path | None:
    marker = base / "data-path.txt"
    if not marker.is_file() or marker.is_symlink() or marker.stat().st_size > 8192:
        return None
    text = marker.read_text(encoding="utf-8-sig").strip()
    if (
        not text
        or any(c in text for c in "\x00\r\n")
        or text.startswith(("\\\\", "//"))
    ):
        return None
    value = Path(text)
    return value if value.is_absolute() and value.is_dir() else None


def run(messages: dict[str, str]) -> None:
    try:
        # Never put the selected data directory on the module search path.
        from station.server import main
        from station.setup_copy import launcher_lease

        parser = argparse.ArgumentParser(add_help=False)
        parser.add_argument(
            "--base", type=Path, default=Path(sys.executable).parent.parent
        )
        parser.add_argument("--data")
        options, _ = parser.parse_known_args()
        if "--base" not in sys.argv and not any(
            arg.startswith("--base=") for arg in sys.argv
        ):
            sys.argv.extend(("--base", str(options.base)))
        if options.data is None:
            marker = data_path(options.base)
            if marker is not None:
                sys.argv.extend(("--data", str(marker)))
        with launcher_lease():
            main()
    except Exception:
        if os.name == "nt" and "--no-open" not in sys.argv:
            import locale

            lang = locale.windows_locale.get(
                ctypes.windll.kernel32.GetUserDefaultUILanguage(), "en"
            )[:2]
            ctypes.windll.user32.MessageBoxW(
                None, messages.get(lang, messages["en"]), "Canopy", 0x10
            )
        raise
