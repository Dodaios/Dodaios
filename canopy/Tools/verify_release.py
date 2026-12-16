"""Verify the offline game and print the independent desktop release pins.

Run from a Canopy checkout after Tools/Build.ps1. The output excludes local
data, account names and absolute paths. This verifies build consistency.
A trusted channel is still needed to distribute an unsigned installer.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import stat
import sys
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).absolute().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from station.installer import (  # noqa: E402
    app_info,
    check_app_info,
    entrypoint,
    native_cpus,
    read_manifest,
    valid_mode,
)
from Tools.bundle import bound_installer  # noqa: E402

LIBRARIES = set(
    """
    campus garden stations robots robots_far forest redwood cedars cedars_mid trail circuit
    loft harbor mesa pitlane sandstone tug apex cage frame resin instruments archive review
""".split()
)
PAGES = (
    "audio.js",
    "canopy.css",
    "canopy.js",
    "index.html",
    "interface.js",
    "locale.js",
    "panels.js",
    "video.js",
    "words.json",
)
BLOCKED = {
    ".db",
    ".sqlite",
    ".sqlite3",
    ".log",
    ".pdb",
    ".blend",
    ".png",
    ".jpg",
    ".gif",
    ".webp",
    ".jpeg",
    ".mp4",
    ".mkv",
    ".psd",
    ".exr",
    ".pfx",
    ".pem",
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def sha(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def program_digest(station: Path, *, portable: bool = False) -> str:
    """The host compares the active files against a release-time pin."""
    launcher = (
        sorted("station/" + path.name for path in (station / "station").glob("*.py"))
        if portable
        else ["Canopy-Station.exe"]
    )
    paths = (
        *launcher,
        "package.json",
        *("Portal/" + page for page in PAGES),
    )
    rows = (name + " " + sha(station / name) for name in paths)
    return hashlib.sha256("\n".join(rows).encode("ascii")).hexdigest()


def native_displays(catalog: dict, target: str) -> list[str]:
    """Validate the cooked WebBrowser runtime for the native monitor surfaces."""
    helpers = [
        name
        for name, item in catalog.items()
        if name.endswith("/EpicWebHelper") and item["size"] and item.get("executable")
    ]
    require(bool(helpers), "Missing native display helper")
    if target == "Linux":
        engines = [
            name
            for name in catalog
            if name.startswith("Linux/Engine/Binaries/ThirdParty/CEF3/")
            and name.endswith("/libcef.so")
        ]
        require(len(engines) == 1, "Missing or ambiguous display runtime")
    else:
        engines = [
            name
            for name in catalog
            if ".framework/" in name
            and PurePosixPath(name).name
            in {
                "Chromium Embedded Framework",
                "Chromium Embedded Framework arm64",
                "Chromium Embedded Framework x86",
            }
        ]
        require(bool(engines), "Missing browser framework")
    components = helpers.copy()
    for engine in engines:
        require(catalog[engine]["size"] > 0, "Empty display runtime")
        components.append(engine)
        root = str(PurePosixPath(engine).parent)
        for resource in ("icudtl.dat", "resources.pak"):
            matches = [
                f"{root}/{part}{resource}"
                for part in ("", "Resources/")
                if catalog.get(f"{root}/{part}{resource}", {}).get("size", 0) > 0
            ]
            require(bool(matches), "Incomplete native display resources")
            components.append(matches[0])
    return components


def verify(target: Path, source: Path = ROOT, *, portable: bool = False) -> dict:
    station = target / "Station"
    schema = station / "package.json"
    pack = station / "Canopy.zip"
    meta = read_manifest(schema)
    platform = meta.get("platform", "Windows")
    binary = entrypoint(meta["files"], platform)
    setup = target / "Canopy-Setup.exe"
    setup_fields = {}
    if portable:
        require(
            not setup.exists() and not (station / "Canopy-Station.exe").exists(),
            "Unexpected Windows bootstrapper",
        )
    else:
        require(platform == "Windows", "Verify a Unix source station with --portable")
        installer_digest = sha(setup)
        expected = setup.with_suffix(".exe.sha256").read_text(encoding="ascii").split()[0].lower()
        require(installer_digest == expected, "Installer hash mismatch")
        for exe in (setup, station / "Canopy-Station.exe"):
            with exe.open("rb") as stream:
                require(stream.read(2) == b"MZ", "Missing executable header")
        setup_fields = {
            "setup": setup.name,
            "setup_bytes": setup.stat().st_size,
            "setup_sha256": installer_digest,
        }
    require(
        pack.stat().st_size == meta["bytes"] and sha(pack) == meta["sha256"],
        "Game package mismatch",
    )
    for folder in ("Portal", "station"):
        originals = {
            p.name
            for p in (source / folder).iterdir()
            if p.is_file() and p.suffix in (".py", ".js", ".css", ".html", ".json")
        }
        if folder == "Portal":
            require(originals == set(PAGES), "Update the desktop resource list")
        require(
            originals == {p.name for p in (station / folder).iterdir() if p.is_file()},
            "Missing or unexpected station resource",
        )
        for name in originals:
            original = (source / folder / name).read_bytes()
            if folder == "station" and name == "installer.py" and platform != "Windows":
                original = bound_installer(original, meta["sha256"], sha(schema))
            require(
                original == (station / folder / name).read_bytes(),
                "Station source changed: " + name,
            )
    names = []
    unpacked = 0
    with zipfile.ZipFile(pack) as package:
        members = package.infolist()
        require(
            len(members) == len(meta["files"]) and set(package.namelist()) == set(meta["files"]),
            "Inventory differs from archive",
        )
        for member in members:
            name = member.filename
            expected_file = meta["files"][name]
            parts = Path(name.lower())
            require(
                member.orig_filename == name
                and not member.is_dir()
                and not member.flag_bits & 1
                and stat.S_IFMT(member.external_attr >> 16) in (0, stat.S_IFREG)
                and (platform == "Windows" or valid_mode(member, expected_file)),
                "Invalid archive attributes",
            )
            require(
                parts.suffix not in BLOCKED and "saved" not in parts.parts,
                "Local or unapproved data in game",
            )
            require(member.file_size == expected_file["size"], "Member size mismatch")
            with package.open(member) as f:
                require(
                    hashlib.file_digest(f, "sha256").hexdigest() == expected_file["sha256"],
                    "Member digest mismatch",
                )
            if name == binary and platform != "Windows":
                with package.open(member) as f:
                    require(
                        native_cpus(platform, f.read(1024), member.file_size)
                        == meta["architectures"],
                        "Runtime architecture mismatch",
                    )
            if platform == "Mac" and name == app_info(binary):
                check_app_info(package.read(member))
            unpacked += member.file_size
            if name.startswith("Scene/"):
                require(
                    sha(source / "Saved" / name) == expected_file["sha256"],
                    "Scene export changed: " + name,
                )
                names.append(name.removeprefix("Scene/"))
    require(set(names) == {s + ".cny" for s in LIBRARIES}, "Incomplete scene library")
    # A working player and geometry pack can still leave all desks dark
    # when a separate Chromium binary is missing from the offline installer.
    catalog = meta["files"]
    companions = (
        windows_displays(catalog) if platform == "Windows" else native_displays(catalog, platform)
    )
    return {
        **setup_fields,
        "active_sha256": program_digest(station, portable=portable),
        "runtime_bytes": unpacked,
        "package_bytes": pack.stat().st_size,
        "package_sha256": meta["sha256"],
        "version": meta["version"],
        "inventory": len(meta["files"]),
        "scene": sorted(names),
        "display_runtime": [Path(name).name for name in companions],
        **(
            {"platform": platform, "architectures": meta["architectures"]}
            if platform != "Windows"
            else {}
        ),
    }


def windows_displays(catalog: dict) -> list[str]:
    roots = [
        key.removesuffix("libcef.dll")
        for key in catalog
        if key.startswith("Windows/Engine/Binaries/ThirdParty/CEF3/Win64/")
        and key.endswith("/libcef.dll")
    ]
    require(len(roots) == 1, "Missing or ambiguous display runtime")
    companions = ["Windows/Engine/Binaries/Win64/EpicWebHelper.exe"]
    companions.extend(
        roots[0] + name
        for name in (
            "libcef.dll",
            "icudtl.dat",
            "resources.pak",
            "Resources/locales/en-US.pak",
        )
    )
    require(
        all(catalog.get(name, {}).get("size", 0) > 0 for name in companions),
        "Incomplete display runtime",
    )
    return companions


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--portable", action="store_true")
    options = parser.parse_args()
    result = json.dumps(verify(options.release, portable=options.portable), indent=2)
    if options.out:
        with options.out.open("x", encoding="utf-8") as file:
            file.write(result + "\n")
    print(result)
