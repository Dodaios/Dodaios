"""Launch a private studio with one explicitly selected transport experiment.

Run after rehearsal.py --init with a new station below the OS temp directory.
The production station never imports this module. No custom UE flags, agent
requests or real accounts are accepted.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
import re
import sys
import tempfile

ROOT = Path(__file__).absolute().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from station import server  # noqa: E402

MODES = {"quality", "balanced", "no_drop", "balanced_no_drop"}


def tune(arguments, mode):
    if mode not in MODES:
        raise ValueError("Unknown encoder comparison")
    result = []
    for option in arguments:
        if option.startswith("-PixelStreamingEncoderQualityPreset="):
            option = "-PixelStreamingEncoderQualityPreset=" + (
                "Default" if mode.startswith("balanced") else "HighQuality"
            )
        if option.startswith("-PixelStreamingWebRTCDisableFrameDropper="):
            continue
        result.append(option)
    if mode.endswith("no_drop"):
        result.append("-PixelStreamingWebRTCDisableFrameDropper=true")
    return result


def launch(mode, options):
    args = server.options(options)
    root = Path(tempfile.gettempdir()).resolve(strict=True)
    if (
        mode not in MODES
        or args.port not in range(7835, 7839)
        or not args.no_open
        or not args.game
        or args.quality != "4k"
        or args.base.exists()
        or any(
            item.resolve() == root or not item.resolve().is_relative_to(root)
            for item in (args.data, args.game, args.base)
        )
        or not re.fullmatch(
            "[0-9a-f]{32}", (args.data / "studio-qa").read_text(encoding="ascii")
        )
        or args.game.name != "Canopy.exe"
        or not args.game.is_file()
    ):
        raise ValueError(
            "A fresh station, staged game and isolated QA profile are required"
        )
    logging.basicConfig(level=logging.INFO)

    class Trial(server.Game):
        def arguments(self):
            if self.software_profile:
                raise ValueError("Expected a hardware receiver")
            return tune(super().arguments(), mode)

    original = server.Game
    try:
        server.Game = Trial
        asyncio.run(server.serve(args))
    finally:
        server.Game = original


if __name__ == "__main__":
    launch(sys.argv[1], sys.argv[2:])
