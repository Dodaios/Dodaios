"""Produce a self-contained station beside the verified Linux or macOS archive."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

from station import PAGES  # noqa: E402
from station.installer import InstallError, host_target, machine_type  # noqa: E402
from Tools.bundle import _icon  # noqa: E402
from Tools.verify_release import program_digest, sha, verify  # noqa: E402

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS  # noqa: E402

LAUNCHERS = {
    "Linux": Path("Canopy/Canopy"),
    "Mac": Path("Canopy.app/Contents/MacOS/Canopy"),
}
ENTRY = """from station.installer import release_is_bound

if not release_is_bound():
    raise RuntimeError("The station has no release binding")

from station.server import main

main()
"""


def command(target: str) -> list[str]:
    """PyInstaller resolves these relative paths inside a private staging directory."""
    if target not in LAUNCHERS:
        raise ValueError("A Linux or Mac target is required")
    apple = (
        ["--windowed", "--osx-bundle-identifier", "com.dodaios.canopy", "--icon", "Canopy.ico"]
        if target == "Mac"
        else []
    )
    return [
        sys.executable,
        "-B",
        "-m",
        "PyInstaller",
        "--onedir",
        *apple,
        "--name",
        "Canopy",
        "--noupx",
        "--log-level",
        "WARN",
        "--add-data",
        "Portal:Portal",
        "--exclude-module",
        "tkinter",
        "--exclude-module",
        "numpy",
        "--exclude-module",
        "matplotlib",
        "--hidden-import",
        "PIL.PngImagePlugin",
        "--hidden-import",
        "PIL.JpegImagePlugin",
        "--hidden-import",
        "PIL.WebPImagePlugin",
        "launch.py",
    ]


def _snapshot(station: Path, work: Path, expected: str) -> None:
    # Freeze the verified, already bound station. Limit the data directory to
    # the explicit portal inventory and keep the game outside the application.
    (work / "station").mkdir()
    (work / "Portal").mkdir()
    for module in (station / "station").glob("*.py"):
        shutil.copyfile(module, work / "station" / module.name)
    for name in PAGES:
        shutil.copyfile(station / "Portal" / name, work / "Portal" / name)
    shutil.copyfile(station / "package.json", work / "package.json")
    if program_digest(work, portable=True) != expected:
        raise ValueError("Station changed during launcher preparation")
    (work / "launch.py").write_text(ENTRY, encoding="utf-8")


def freeze(release: Path, *, source: Path = ROOT) -> dict:
    """Verify all bytes again so direct invocation is as strict as the build driver."""
    target = host_target()
    if target not in LAUNCHERS:
        raise ValueError("Build the standalone Unix launcher on Linux or macOS")
    launcher = LAUNCHERS[target]
    destination = release / launcher.parts[0]
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("Choose a fresh release without a prior launcher")
    info = verify(release, source, portable=True)
    if info.get("platform") != target or machine_type() not in info.get("architectures", []):
        raise ValueError("The verified game is incompatible with this build host")
    station = release / "Station"
    with tempfile.TemporaryDirectory(dir=release.parent, prefix=".canopy-freeze-") as scratch:
        work = Path(scratch)
        _snapshot(station, work, info["active_sha256"])
        if target == "Mac" and _icon(work) is None:
            raise ValueError("Install Pillow to generate the Canopy application icon")
        env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
        env["PYINSTALLER_CONFIG_DIR"] = str(work / "cache")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        # PyInstaller reports the build environment and absolute paths even
        # at WARN level. Keep those diagnostics off shared build logs.
        subprocess.run(
            command(target),
            cwd=work,
            env=env,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            check=True,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
        binary = work / "dist" / launcher
        if binary.is_symlink() or not binary.is_file() or not os.access(binary, os.X_OK):
            raise ValueError("PyInstaller did not produce the expected native launcher")
        # Linux onedir and Mac app bundles expose the same Portal assets via
        # sys._MEIPASS. Mac stores data in Resources behind Frameworks aliases.
        resources = (
            binary.parent / "_internal" if target == "Linux" else binary.parents[1] / "Resources"
        )
        for name in PAGES:
            if sha(resources / "Portal" / name) != sha(work / "Portal" / name):
                raise ValueError("Unexpected embedded portal contents")
        if program_digest(station, portable=True) != info["active_sha256"]:
            raise ValueError("Station changed while the launcher was being built")
        result = {
            "platform": target,
            "architecture": machine_type(),
            "launcher": launcher.as_posix(),
            "launcher_sha256": sha(binary),
            "station_sha256": info["active_sha256"],
            "package_sha256": info["package_sha256"],
            "version": info["version"],
        }
        (work / "dist" / launcher.parts[0]).rename(destination)
        return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path)
    parser.add_argument("--out", type=Path, help="New launcher verification report")
    args = parser.parse_args()
    try:
        if args.out and (args.out.exists() or args.out.is_symlink()):
            raise FileExistsError("Choose a fresh launcher report path")
        result = json.dumps(freeze(args.release.resolve(strict=True)), indent=2)
        if args.out:
            with args.out.open("x", encoding="utf-8") as file:
                file.write(result + "\n")
        print(result)
    except (OSError, ValueError, InstallError, subprocess.CalledProcessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
