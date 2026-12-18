"""Exercise the evidence command with a real dpkg-deb payload and Linux ELF."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.packaging import linux_installer_evidence as evidence

pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or not shutil.which("dpkg-deb") or not shutil.which("readelf"),
    reason="Linux packaging tools are required",
)


def _appdir(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "app-root"
    internal = root / evidence.INTERNAL
    (internal / "docs/legal").mkdir(parents=True)
    (internal / "licenses/vendor").mkdir(parents=True)
    (root / "AppRun").write_text("#!/bin/sh\nexit 99\n")
    (root / "AppRun").chmod(0o755)
    (root / "usr/bin/Jarvis").symlink_to("_internal/test.so")
    shutil.copyfile(Path(sys.executable).resolve(), internal / "test.so")
    (internal / "alias.so").hardlink_to(internal / "test.so")
    for notice in evidence.PROJECT_NOTICES:
        shutil.copyfile(evidence.ROOT / notice, internal / notice)
    license_file = internal / "licenses/vendor/COPYING"
    license_file.write_text("test license text")
    (internal / "licenses/components.json").write_text(json.dumps({
        "compliance_status": "not_assessed",
        "components": [{
            "name": "vendor", "version": "1", "license_files": [
                {"file": "licenses/vendor/COPYING", "sha256": evidence.digest(license_file)},
            ],
        }],
    }))
    # The independent full installer build exercises actual AppImage extraction.
    # Here the function receives the already extracted files.
    image = tmp_path / "Dodaios-Linux-x86_64.AppImage"
    image.write_bytes(b"archive digest fixture")
    return root, image


def _build_deb(tmp_path: Path, root: Path, *, change_notice: bool = False) -> Path:
    stage = tmp_path / "deb"
    (stage / "DEBIAN").mkdir(parents=True)
    (stage / "DEBIAN/control").write_text(
        "Package: dodaios\nVersion: 1.0\nArchitecture: amd64\n"
        "Maintainer: Installer tests <tests@example.com>\nDescription: test payload\n"
    )
    debroot = stage / evidence.DEB_PREFIX
    shutil.copytree(root, debroot, symlinks=True)
    (debroot / evidence.INTERNAL / "alias.so").unlink()
    (debroot / evidence.INTERNAL / "alias.so").hardlink_to(
        debroot / evidence.INTERNAL / "test.so"
    )
    if change_notice:
        (debroot / evidence.INTERNAL / "NOTICE").write_text("different bytes")
    result = tmp_path / "dodaios_1.0_amd64.deb"
    subprocess.run(
        ["dpkg-deb", "--build", "--root-owner-group", str(stage), str(result)],
        check=True, capture_output=True,
    )
    return result


def test_same_payload_and_binding(tmp_path: Path) -> None:
    root, image = _appdir(tmp_path)
    deb = _build_deb(tmp_path, root)
    data = evidence.capture(image, root)
    assert data["debian_comparison"] == {
        "payload_equal": True, "appimage_only": [], "debian_only": [], "changed": [],
    }
    assert data["package_sha256"][deb.name] == evidence.digest(deb)
    assert data["elf"][evidence.INTERNAL + "test.so"]["sha256"] == evidence.digest(
        root / evidence.INTERNAL / "test.so"
    )
    assert all(row["matches"] for row in data["notices"]["project"].values())
    native = data["notices"]["native_components"]
    assert native["compliance_status"] == "not_assessed"
    assert native["entries"][0]["notice_file_hashes_match"] is True
    output = tmp_path / "evidence.json"
    output.write_text(json.dumps(data))
    assert evidence.bind(output, image, "1234", "a" * 64)["actions_artifact"] == {
        "id": 1234, "zip_sha256": "a" * 64,
    }
    image.write_bytes(b"archive changed after capture")
    with pytest.raises(ValueError, match="changed between inventory"):
        evidence.bind(output, image, "1234", "a" * 64)


def test_reports_missing_deb_and_a_real_payload_difference(tmp_path: Path) -> None:
    root, image = _appdir(tmp_path)
    assert evidence.capture(image, root)["debian_comparison"] is None
    _build_deb(tmp_path, root, change_notice=True)
    comparison = evidence.capture(image, root)["debian_comparison"]
    assert comparison["payload_equal"] is False
    assert comparison["changed"] == [evidence.INTERNAL + "NOTICE"]
