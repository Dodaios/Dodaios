#!/usr/bin/env python3
"""Record byte-level evidence from the Linux installer's existing unpacked payload."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import tarfile
from hashlib import file_digest
from pathlib import Path, PurePosixPath
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
INTERNAL = "usr/bin/_internal/"
DEB_PREFIX = "opt/Dodaios/"
PROJECT_NOTICES = ("LICENSE", "NOTICE", "docs/legal/LICENSE-MIT-5.7.0.txt")
COMPONENTS = INTERNAL + "licenses/components.json"
NOTICE_NAME = re.compile(r"licen[cs]|notic|copying|attribution", re.I)
ESPEAK_SYMBOLS = {"espeak_Initialize", "espeak_SetVoiceByName", "espeak_TextToPhonemes"}
FFMPEG_FLAGS = (
    b"enable-gpl", b"enable-nonfree", b"enable-version3", b"enable-libx264", b"enable-libx265",
)


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def app_files(root: Path) -> dict[str, tuple[str, str]]:
    if not (root / "AppRun").is_file():
        raise ValueError("the freshly extracted AppImage AppRun is missing")
    files = {}
    for path in root.rglob("*"):
        name = path.relative_to(root).as_posix()
        if path.is_symlink():
            files[name] = ("symlink", os.readlink(path))
        elif path.is_file():
            files[name] = ("file", digest(path))
        elif not path.is_dir():
            raise ValueError(f"unsupported AppImage entry: {name}")
    return files


def deb_files(path: Path) -> dict[str, tuple[str, str]]:
    files: dict[str, tuple[str, str]] = {}
    hardlinks: dict[str, str] = {}
    # Read the payload stream without installing the package or running maintainer scripts.
    with subprocess.Popen(  # noqa: S603 - host tool with a controlled package path
        ["dpkg-deb", "--fsys-tarfile", str(path)], stdout=subprocess.PIPE
    ) as process:
        assert process.stdout is not None
        with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
            for entry in archive:
                name = PurePosixPath(entry.name).as_posix()
                if entry.isdir() or not name.startswith(DEB_PREFIX):
                    continue
                name = name.removeprefix(DEB_PREFIX)
                if ".." in PurePosixPath(name).parts or name in files or name in hardlinks:
                    raise ValueError(f"unexpected Debian entry: {name}")
                if entry.issym():
                    files[name] = ("symlink", entry.linkname)
                elif entry.islnk():
                    target = PurePosixPath(entry.linkname).as_posix()
                    if not target.startswith(DEB_PREFIX):
                        raise ValueError(f"Debian hard link leaves AppDir: {name}")
                    hardlinks[name] = target.removeprefix(DEB_PREFIX)
                elif entry.isfile():
                    stream = archive.extractfile(entry)
                    assert stream is not None
                    with stream:
                        files[name] = ("file", file_digest(stream, "sha256").hexdigest())
                else:
                    raise ValueError(f"unsupported Debian entry: {name}")
        while process.stdout.read(1024 * 1024):
            pass
        if process.wait():
            raise ValueError("dpkg-deb failed reading the payload")
    for name, target in hardlinks.items():
        seen = {name}
        while target in hardlinks and target not in seen:
            seen.add(target)
            target = hardlinks[target]
        if files.get(target, (None,))[0] != "file":
            raise ValueError(f"unresolved Debian hard link: {name}")
        files[name] = files[target]
    if "AppRun" not in files:
        raise ValueError("the Debian package lacks /opt/Dodaios/AppRun")
    return files


def elf_inventory(root: Path, files: dict[str, tuple[str, str]]) -> dict[str, Any]:
    inventory = {}
    for name, (kind, checksum) in files.items():
        if kind != "file":
            continue
        path = root / name
        with path.open("rb") as stream:
            if stream.read(4) != b"\x7fELF":
                continue
        # Do not use ldd or load bundled libraries. Emit the build ID,
        # dependency basenames and numeric symbol versions, never raw output.
        info = subprocess.check_output(  # noqa: S603 - controlled host tool and payload filename
            ["readelf", "-d", "-n", "-V", "-W", str(path)], text=True, errors="replace",
            env={**os.environ, "LC_ALL": "C"},
        )
        needs = info.partition("Version needs section")[2].partition("Displaying notes")[0]
        versions = {}
        for family in ("GLIBC", "GLIBCXX", "CXXABI"):
            candidates = re.findall(rf"\b{family}_(\d+(?:\.\d+)+)\b", needs)
            versions[family] = max(
                candidates, key=lambda value: tuple(map(int, value.split("."))), default=None
            )
        search_paths = [
            item for field in re.findall(r"\((?:RPATH|RUNPATH)\).*?\[([^\]]+)\]", info)
            for item in field.split(":")
        ]
        entry = {
            "sha256": checksum,
            "build_id": next(iter(re.findall(r"Build ID: ([0-9a-f]+)", info)), None),
            "needed": [
                PurePosixPath(link).name
                for link in re.findall(r"\(NEEDED\).*?\[([^\]]+)\]", info)
            ],
            "max_required_versions": versions,
            "origin_relative_search_paths": [
                item for item in search_paths if item.startswith(("$ORIGIN", "${ORIGIN}"))
            ],
            "has_absolute_search_path": any(item.startswith("/") for item in search_paths),
        }
        if path.name.startswith("libavutil"):
            data = path.read_bytes()
            entry["ffmpeg_config_flags"] = [
                "--" + flag.decode("ascii") for flag in FFMPEG_FLAGS
                if re.search(rb"--" + flag + rb"(?=[\x00 \t])", data)
            ]
        if "sherpa" in path.name:
            symbols = subprocess.check_output(  # noqa: S603 - inspect without loading the library
                ["readelf", "-s", "-W", str(path)], text=True, errors="replace"
            )
            entry["defined_espeak_symbols"] = sorted({
                parts[-1] for line in symbols.splitlines() if len(parts := line.split()) == 8
                and parts[-2].isdigit() and parts[-1] in ESPEAK_SYMBOLS
            })
        inventory[name] = entry
    return inventory


def notice_evidence(root: Path, files: dict[str, tuple[str, str]]) -> dict[str, Any]:
    expected = {}
    for name in PROJECT_NOTICES:
        observed = files.get(INTERNAL + name)
        source = digest(ROOT / name)
        expected[name] = {
            "source_sha256": source,
            "matches": observed == ("file", source),
        }
    notices = {
        name: checksum for name, (kind, checksum) in files.items()
        if kind == "file" and ("/licenses/" in name or NOTICE_NAME.search(PurePosixPath(name).name))
    }
    components = None
    if files.get(COMPONENTS, (None,))[0] == "file":
        manifest = json.loads((root / COMPONENTS).read_bytes())
        components = {
            "sha256": files[COMPONENTS][1],
            "compliance_status": manifest.get("compliance_status"),
            "native_transitive_terms": manifest.get("native_transitive_terms"),
            "source_delivery_obligations": manifest.get("source_delivery_obligations"),
            "unmapped_native_files": manifest.get("unmapped_native_files", []),
            "entries": [
                {
                    "name": entry["name"], "version": entry["version"],
                    "declared_license": entry.get("declared_license"),
                    "notice_status": entry.get("notice_status"),
                    "native_files": entry.get("native_files", []),
                    "notice_file_hashes_match": all(
                        files.get(INTERNAL + item["file"]) == ("file", item["sha256"])
                        for item in entry.get("license_files", [])
                    ) if entry.get("license_files") else None,
                }
                for entry in manifest.get("components", [])
            ],
        }
    return {"project": expected, "notice_sha256": notices, "native_components": components}


def packages(appimage: Path) -> dict[str, Path]:
    if not appimage.is_file():
        raise ValueError("the Linux AppImage is missing")
    debs = sorted(appimage.parent.glob("*_amd64.deb"))
    if len(debs) > 1:
        raise ValueError("ambiguous amd64 Debian installer")
    result = {"appimage": appimage}
    if debs:
        result["debian"] = debs[0]
    return result


def package_digests(images: dict[str, Path]) -> dict[str, str]:
    return {path.name: digest(path) for path in images.values()}


def capture(appimage: Path, appdir: Path) -> dict[str, Any]:
    images = packages(appimage)
    app = app_files(appdir)
    deb = deb_files(images["debian"]) if "debian" in images else None
    compare = None
    if deb is not None:
        compare = {
            "payload_equal": app == deb,
            "appimage_only": sorted(app.keys() - deb.keys()),
            "debian_only": sorted(deb.keys() - app.keys()),
            "changed": sorted(name for name in app.keys() & deb.keys() if app[name] != deb[name]),
        }
    return {
        "schema_version": 1,
        "commit": subprocess.check_output(  # noqa: S603 - read-only checkout identity
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True
        ).strip(),
        "package_sha256": package_digests(images),
        "appimage_entries": len(app),
        "debian_comparison": compare,
        "elf": elf_inventory(appdir, app),
        "notices": notice_evidence(appdir, app),
    }


def bind(report: Path, appimage: Path, artifact_id: str, artifact_digest: str) -> dict[str, Any]:
    checksum = artifact_digest.removeprefix("sha256:")
    if not re.fullmatch(r"[0-9a-f]{64}", checksum) or not re.fullmatch(r"[1-9][0-9]*", artifact_id):
        raise ValueError("invalid installer artifact ID or SHA-256")
    evidence = json.loads(report.read_bytes())
    if evidence["package_sha256"] != package_digests(packages(appimage)):
        raise ValueError("installer payload bytes changed between inventory and artifact upload")
    evidence["actions_artifact"] = {"id": int(artifact_id), "zip_sha256": checksum}
    return evidence


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    record = modes.add_parser("capture")
    record.add_argument("appimage", type=Path)
    record.add_argument("appdir", type=Path)
    record.add_argument("report", type=Path)
    attach = modes.add_parser("bind")
    attach.add_argument("appimage", type=Path)
    attach.add_argument("report", type=Path)
    attach.add_argument("artifact_id")
    attach.add_argument("artifact_digest")
    args = parser.parse_args()
    if args.mode == "capture":
        evidence = capture(args.appimage, args.appdir)
    else:
        evidence = bind(args.report, args.appimage, args.artifact_id, args.artifact_digest)
    args.report.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
