"""Recreate missing editable scenes in an existing Dodaios checkout."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS  # noqa: E402

SITES = ("Redwood", "Circuit", "Harbor", "Mesa")


def default_blender() -> str:
    if sys.platform == "win32":
        return str(
            Path(os.environ.get("ProgramFiles", "C:/Program Files"))
            / "Blender Foundation/Blender 5.0/blender.exe"
        )
    if sys.platform == "darwin":
        return "/Applications/Blender.app/Contents/MacOS/Blender"
    return "blender"


def restore(blender: str, folder: Path, names: list[str]) -> None:
    if not names or not set(names).issubset(SITES):
        raise ValueError("Choose a known campus")
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        target = folder / f"{name}.blend"
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise ValueError(f"Unexpected destination for {name}")
        if target.exists():
            print(f"Keeping the existing {name} workspace")
            continue
        with tempfile.TemporaryDirectory(dir=folder, prefix=".assembly-") as work:
            subprocess.run(
                [
                    blender,
                    "--background",
                    "--threads",
                    "2",
                    "--factory-startup",
                    "--disable-autoexec",
                    "--python-exit-code",
                    "1",
                    "--python",
                    str(ROOT / "Art/master.py"),
                    "--",
                    "--variant",
                    name.lower(),
                    "--out",
                    work,
                    "--save",
                ],
                check=True,
                creationflags=NO_WINDOW_CREATIONFLAGS,
                encoding="utf-8",
            )
            built = Path(work) / "Canopy.blend"
            if built.is_symlink() or not built.is_file() or not built.stat().st_size:
                raise ValueError(f"Missing generated scene for {name}")
            # Never replace an artist's existing workspace, including a concurrent save.
            if os.name == "nt":
                built.rename(target)
            else:
                os.link(built, target)
            print(f"Restored {name}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--blender", default=default_blender())
    cli.add_argument("--out", type=Path, default=ROOT / "Art/Masters")
    cli.add_argument("--site", choices=SITES, action="append")
    options = cli.parse_args()
    restore(options.blender, options.out, options.site or list(SITES))
