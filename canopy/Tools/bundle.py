"""Build an offline per-user Canopy release from explicit cooked inputs.

Pass one of --windows, --linux or --mac with a cooked platform directory,
--scene <Scene> and --out <fresh dir>. Use --portable for a source station
or --archive-only to prepare only Canopy.zip and its inventory.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

PROJECT = Path(__file__).resolve().parents[1]
SETUP = PROJECT / "Tools" / "Setup"
if __name__ == "__main__":
    sys.path.insert(0, str(PROJECT))

from station import PAGES  # noqa: E402
from station.installer import (  # noqa: E402
    APP,
    CHUNK,
    EXECUTABLES,
    _rename,
    app_info,
    check_aliases,
    check_app_info,
    check_inventory,
    check_member,
    entrypoint,
    native_cpus,
    read_manifest,
)

NO_WINDOW_CREATIONFLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def sha256(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def cooked_root(folder: Path, target: str) -> Path:
    """Unreal may omit the extra platform directory for a single target."""
    relative = [Path(name).relative_to(target) for name in EXECUTABLES[target]]
    matches = [
        root
        for root in (folder, folder / target)
        if any((root / entry).is_file() for entry in relative)
    ]
    if len(matches) != 1 or folder.is_symlink() or matches[0].is_symlink():
        raise ValueError(f"Expected one native {target} cook under {folder}")
    return matches[0]


def sources(
    directory: Path, *, runtime: str | None = None, aliases: dict[str, str] | None = None
) -> Iterator[Path]:
    """Use regular files only, plus bounded aliases required by native runtimes."""
    if not directory.is_dir():
        raise ValueError(f"Missing directory: {directory}")
    for path in [directory, *sorted(directory.rglob("*"))]:
        info = path.lstat()
        if path != directory and path.is_symlink() and runtime == "Mac" and aliases is not None:
            # These are validated as framework aliases before publication.
            # The ZIP itself contains only regular files.
            aliases["Mac/" + path.relative_to(directory).as_posix()] = os.readlink(path)
            continue
        if path != directory and path.is_symlink() and runtime == "Linux":
            # Materialize versioned shared-library aliases in this directory.
            # Never follow a link to a different directory or to a script.
            shared = re.compile(r"[\w.+-]+\.so(?:\.[\w.-]+)?")
            if (
                shared.fullmatch(path.name)
                and shared.fullmatch(os.readlink(path))
                and path.resolve(strict=True).parent == path.parent.resolve()
                and path.is_file()
            ):
                yield path
                continue
        if path.is_symlink() or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"Linked build input: {path}")
        parts = path.relative_to(directory).parts
        if any(part.startswith(".") or part == "__pycache__" for part in parts):
            continue
        if stat.S_ISREG(info.st_mode):
            yield path
        elif not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"Unsupported build input: {path}")


def build_package(
    windows: Path, scene: Path, station: Path, version: str, *, target: str = "Windows"
) -> dict[str, Any]:
    """Stream cooked inputs to ZIP64 and hash exactly the bytes being packed."""
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.+_-]{0,63}", version):
        raise ValueError("Invalid version")
    if target not in EXECUTABLES:
        raise ValueError("Unsupported runtime target")
    station.mkdir(parents=True, exist_ok=True)
    package = station / "Canopy.zip"
    inventory: dict[str, Any] = {}
    aliases: dict[str, str] = {}
    with zipfile.ZipFile(package, "x", zipfile.ZIP_DEFLATED, compresslevel=2) as archive:
        for directory, prefix in ((windows, target), (scene, "Scene")):
            for path in sources(directory, runtime=prefix, aliases=aliases):
                if prefix == "Scene" and path.suffix.lower() != ".cny":
                    continue
                relative = path.relative_to(directory).as_posix()
                if prefix == target:
                    part = relative.lower()
                    # A cooked directory may have hosted local play tests.
                    # Never carry player settings, logs, dumps or sample scripts.
                    if (
                        "saved" in part.split("/")[:-1]
                        or part.startswith(("canopy/samples/", "manifest_"))
                        or path.suffix.casefold() in {".log", ".dmp", ".pdb", ".nv-gpudmp", ".bak"}
                    ):
                        continue
                name = f"{prefix}/{relative}"
                check_member(name, target)
                executable = False
                member: str | zipfile.ZipInfo = name
                if target != "Windows":
                    executable = prefix == target and (
                        name in EXECUTABLES[target]
                        or path.name == "EpicWebHelper"
                        or bool(path.stat().st_mode & 0o111)
                    )
                    member = zipfile.ZipInfo(name)
                    member.compress_type = zipfile.ZIP_DEFLATED
                    member.create_system = 3
                    mode = 0o755 if executable else 0o644
                    member.external_attr = (stat.S_IFREG | mode) << 16
                digest = hashlib.sha256()
                size = 0
                with (
                    path.open("rb") as source,
                    archive.open(member, "w", force_zip64=True) as output_file,
                ):
                    while block := source.read(CHUNK):
                        output_file.write(block)
                        digest.update(block)
                        size += len(block)
                inventory[name] = {"size": size, "sha256": digest.hexdigest()}
                if executable:
                    inventory[name]["executable"] = True
    check_inventory(inventory, target)
    check_aliases(inventory, aliases, target)
    metadata = {
        "app": APP,
        "format": 1,
        "version": version,
        "sha256": sha256(package),
        "bytes": package.stat().st_size,
        "files": inventory,
    }
    if target != "Windows":
        exe = entrypoint(inventory, target)
        with zipfile.ZipFile(package) as archive:
            with archive.open(exe) as binary:
                cpus = native_cpus(target, binary.read(1024), inventory[exe]["size"])
            if target == "Mac":
                check_app_info(archive.read(app_info(exe)))
        metadata.update(format=2, platform=target, architectures=cpus)
        if aliases:
            metadata["aliases"] = aliases
    with (station / "package.json").open("x", encoding="utf-8", newline="\n") as output:
        json.dump(metadata, output, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        output.write("\n")
    return metadata


def _copy_station(project: Path, station: Path) -> None:
    for folder in ("station", "Portal"):
        for path in sources(project / folder):
            if folder == "station" and path.suffix != ".py":
                continue
            if folder == "Portal" and path.relative_to(project / folder).as_posix() not in PAGES:
                raise ValueError(f"Unexpected player resource: {path.name}")
            target = station / path.relative_to(project)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
    required = ("station/server.py", "station/installer.py", *("Portal/" + page for page in PAGES))
    for name in required:
        if not (station / name).is_file():
            raise ValueError(f"Incomplete station: {name}")


def bound_installer(source: bytes, package_hash: str, manifest_hash: str) -> bytes:
    """Bind the Unix source launcher to its own independently distributed release."""
    marker = b"# Portable build inserts a call to pin_release here."
    if source.count(marker) != 1 or not all(
        re.fullmatch(r"[a-f0-9]{64}", digest) for digest in (package_hash, manifest_hash)
    ):
        raise ValueError("Invalid portable release binding")
    statement = f"pin_release({package_hash!r}, {manifest_hash!r})".encode("ascii")
    return source.replace(marker, statement)


def _command(command: list[str], work: Path) -> None:
    subprocess.run(
        command,
        check=True,
        cwd=work,
        encoding="utf-8",
        creationflags=NO_WINDOW_CREATIONFLAGS,
        env={
            **os.environ,
            "PYINSTALLER_CONFIG_DIR": str(work / "cache"),
            "PYTHONDONTWRITEBYTECODE": "1",
        },
    )


def _icon(work: Path) -> Path | None:
    """Optional build-time artwork, shared by the installer and the shortcut."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None  # The OS supplies its own executable icon without Pillow.
    icon = Image.new("RGBA", (256, 256))
    draw = ImageDraw.Draw(icon)
    draw.rounded_rectangle((4, 4, 252, 252), radius=60, fill="#103830")
    draw.polygon([(76, 158), (128, 45), (180, 158)], fill="#78e4ad")
    draw.polygon([(36, 180), (85, 95), (134, 180)], fill="#d5efbc")
    draw.polygon([(122, 180), (171, 95), (220, 180)], fill="#53be92")
    draw.rounded_rectangle((121, 145, 135, 209), radius=7, fill="#d5efbc")
    output = work / "Canopy.ico"
    icon.save(output, sizes=[(i, i) for i in (16, 24, 32, 48, 64, 128, 256)])
    return output


def freeze_station(station: Path, work: Path, icon: Path | None) -> None:
    """Freeze code and Python dependencies. The huge package stays outside."""
    package_hash = json.loads((station / "package.json").read_bytes())["sha256"]
    manifest_hash = sha256(station / "package.json")
    messages = json.loads((SETUP / "messages.json").read_bytes())
    startup = {code: catalog["startup"] for code, catalog in messages.items()}
    script = work / "frozen_station.py"
    script.write_text(
        "from station.installer import pin_release\n"
        f"pin_release({package_hash!r}, {manifest_hash!r})\n"
        "from station_entry import run\n"
        f"run({startup!r})\n",
        encoding="utf-8",
    )
    shutil.copyfile(SETUP / "station_entry.py", work / "station_entry.py")
    _command(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--onefile",
            "--windowed",
            "--noupx",
            "--log-level",
            "WARN",
            "--name",
            "Canopy-Station",
            "--paths",
            str(station),
            "--distpath",
            str(station),
            "--workpath",
            str(work / "build"),
            "--specpath",
            str(work),
            "--icon",
            str(icon) if icon else "NONE",
            "--exclude-module",
            "tkinter",
            "--exclude-module",
            "numpy",
            "--exclude-module",
            "matplotlib",
            "--exclude-module",
            "dodaios",  # as in freeze_unix.py
            "--hidden-import",
            "PIL.PngImagePlugin",
            "--hidden-import",
            "PIL.JpegImagePlugin",
            "--hidden-import",
            "PIL.WebPImagePlugin",
            str(script),
        ],
        work,
    )


def compile_setup(
    station: Path,
    work: Path,
    output: Path,
    icon: Path | None = None,
    *,
    test_only: bool = False,
) -> None:
    """Attach the release as two pinned, length-delimited streams.

    The native launcher copies the compressed game verbatim. It does not open
    that archive or extract game files when setting up the small station.
    """
    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    small = work / "Station.zip"
    package = station / "Canopy.zip"
    with zipfile.ZipFile(small, "x", zipfile.ZIP_DEFLATED, compresslevel=2) as archive:
        for path in sources(station):
            if path != package:
                archive.write(path, path.relative_to(station).as_posix())
    metadata = json.loads((station / "package.json").read_bytes())
    if sha256(package) != metadata["sha256"]:
        raise ValueError("Package changed during build")
    pins = work / "Release.cs"
    pins.write_text(
        "internal static class Release {\n"
        f' internal const string StationHash = "{sha256(small)}";\n'
        f' internal const string PackageHash = "{metadata["sha256"]}";\n'
        f" internal const int StationSize = {small.stat().st_size};\n"
        f" internal const long PackageSize = {package.stat().st_size}L;\n"
        "}\n",
        encoding="utf-8",
    )
    stub = work / "Bootstrap.exe"
    _command(
        [
            str(compiler),
            "/nologo",
            "/target:winexe",
            "/platform:x64",
            "/optimize+",
            "/codepage:65001",
            "/reference:System.IO.Compression.dll",
            "/reference:System.Windows.Forms.dll",
            "/reference:System.Drawing.dll",
            "/reference:Microsoft.CSharp.dll",
            "/reference:System.Web.Extensions.dll",
            f"/resource:{SETUP / 'messages.json'},messages.json",
            f"/win32manifest:{SETUP / 'setup.manifest'}",
            f"/out:{stub}",
            *([f"/win32icon:{icon}"] if icon else []),
            *(["/define:CANOPY_TEST"] if test_only else []),
            str(pins),
            str(SETUP / "Setup.cs"),
        ],
        work,
    )
    with output.open("xb") as dest:
        for part in (stub, small, package):
            with part.open("rb") as source:
                shutil.copyfileobj(source, dest, length=CHUNK)
    output.with_suffix(".exe.sha256").write_text(
        f"{sha256(output)}  {output.name}\n", encoding="ascii"
    )


def build(
    *,
    windows: Path | None = None,
    linux: Path | None = None,
    mac: Path | None = None,
    scene: Path | None = None,
    out: Path,
    version: str | None = None,
    reuse_package: Path | None = None,
    portable: bool = False,
    archive_only: bool = False,
    project: Path = PROJECT,
) -> Path:
    out = out.absolute()
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise ValueError("Choose a fresh output directory")
    targets = {"Windows": windows, "Linux": linux, "Mac": mac}
    selections = [(name, folder) for name, folder in targets.items() if folder is not None]
    for folder in (windows, linux, mac, scene, project / "station", project / "Portal"):
        if folder is not None and out.resolve().is_relative_to(folder.resolve()):
            raise ValueError("Output directory overlaps build inputs")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".canopy-build-", dir=out.parent) as temp:
        work = Path(temp)
        station = work / "release" / "Station"
        if reuse_package is not None:
            if selections or scene is not None or version is not None:
                raise ValueError("A reused package already specifies its contents and version")
            source_meta = reuse_package.with_name("package.json")
            metadata = read_manifest(source_meta)
            station.mkdir(parents=True)
            shutil.copyfile(reuse_package, station / "Canopy.zip")
            shutil.copyfile(source_meta, station / "package.json")
            if sha256(station / "Canopy.zip") != metadata["sha256"]:
                raise ValueError("Reused package does not match the manifest")
        else:
            if len(selections) != 1 or scene is None:
                raise ValueError("Specify one cooked platform and --scene, or --reuse-package")
            target, cooked = selections[0]
            cooked = cooked_root(cooked, target)
            metadata = build_package(cooked, scene, station, version or "1.0.0", target=target)
        if metadata.get("platform", "Windows") != "Windows" and not (portable or archive_only):
            raise ValueError("A native Unix release requires --portable or --archive-only")
        print(
            f"Packed {len(metadata['files'])} files in {metadata['bytes']} bytes",
            flush=True,
        )
        if not archive_only:
            _copy_station(project, station)
            if metadata.get("platform", "Windows") != "Windows":
                source = station / "station" / "installer.py"
                source.write_bytes(
                    bound_installer(
                        source.read_bytes(), metadata["sha256"], sha256(station / "package.json")
                    )
                )
            if not portable:
                icon = _icon(work)
                freeze_station(station, work, icon)
                compile_setup(station, work, station.parent / "Canopy-Setup.exe", icon)
        if out.exists():
            out.rmdir()  # Only the requested empty output directory may be replaced.
        # A scanner may still have the newly created payload open on Windows.
        # Preserve the installer's bounded retry and fail on unrelated errors.
        _rename(station.parent, out)
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    platform_input = parser.add_mutually_exclusive_group()
    platform_input.add_argument("--windows", type=Path)
    platform_input.add_argument("--linux", type=Path)
    platform_input.add_argument("--mac", type=Path)
    parser.add_argument("--scene", type=Path)
    parser.add_argument(
        "--reuse-package",
        type=Path,
        help="Reuse a prior Canopy.zip and adjacent package.json",
    )
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--version")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--portable", action="store_true")
    mode.add_argument("--archive-only", action="store_true")
    print(build(**vars(parser.parse_args())))
