"""Tests for the WinGet schema 1.12.0 manifest templates and generator."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from dodaios import __version__ as PACKAGE_VERSION
from scripts.ci import release_assets, render_winget_manifest

WIN_SHA_LOWER = "a" * 64
WIN_SHA_UPPER = WIN_SHA_LOWER.upper()
OTHER_SHA = "b" * 64


def _write_checksums(tmp_path: Path, *, include_windows: bool = True) -> Path:
    lines = [
        f"{OTHER_SHA}  Dodaios-macOS-arm64.dmg",
        f"{OTHER_SHA}  Dodaios-macOS-x64.dmg",
        f"{OTHER_SHA}  Dodaios-Linux-x86_64.AppImage",
    ]
    if include_windows:
        lines.insert(0, f"{WIN_SHA_LOWER}  Dodaios-Setup-x64.exe")
    path = tmp_path / "installers-SHA256SUMS.txt"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_iss_metadata_matches_inno_setup_and_release_assets() -> None:
    meta = render_winget_manifest.read_iss_metadata()

    assert meta.app_name == "Dodaios"
    assert meta.app_publisher == "Dodaios"
    assert meta.package_identifier == "Dodaios.Dodaios"
    assert meta.app_guid == "7F1C4E42-2E5B-4F0A-9E1B-1A7B6C0D5E88"
    assert meta.product_code == "{7F1C4E42-2E5B-4F0A-9E1B-1A7B6C0D5E88}_is1"
    assert meta.scope == "user"
    assert meta.minimum_os_version == "10.0.0.0"
    assert meta.cli_command == "dodaios"
    assert meta.installer_filename == "Dodaios-Setup-x64.exe"
    assert meta.installer_filename in release_assets.PLATFORM_INSTALLERS["windows"]
    assert meta.installer_filename in release_assets.CURRENT_INSTALLERS


def test_render_manifests_from_checksums_produces_valid_schema_1_12(tmp_path: Path) -> None:
    checksums = _write_checksums(tmp_path)

    rendered = render_winget_manifest.render_manifests(checksums_path=checksums)

    assert set(rendered) == {
        "Dodaios.Dodaios.yaml",
        "Dodaios.Dodaios.locale.en-US.yaml",
        "Dodaios.Dodaios.installer.yaml",
    }

    version_doc = yaml.safe_load(rendered["Dodaios.Dodaios.yaml"])
    locale_doc = yaml.safe_load(rendered["Dodaios.Dodaios.locale.en-US.yaml"])
    installer_doc = yaml.safe_load(rendered["Dodaios.Dodaios.installer.yaml"])

    assert version_doc == {
        "PackageIdentifier": "Dodaios.Dodaios",
        "PackageVersion": PACKAGE_VERSION,
        "DefaultLocale": "en-US",
        "ManifestType": "version",
        "ManifestVersion": "1.12.0",
    }

    assert locale_doc["PackageIdentifier"] == "Dodaios.Dodaios"
    assert locale_doc["PackageVersion"] == PACKAGE_VERSION
    assert locale_doc["PackageLocale"] == "en-US"
    assert locale_doc["Publisher"] == "Dodaios"
    assert locale_doc["PackageName"] == "Dodaios"
    assert locale_doc["License"] == "Apache-2.0"
    assert locale_doc["ReleaseNotesUrl"] == (
        f"https://github.com/Dodaios/Dodaios/releases/tag/v{PACKAGE_VERSION}"
    )
    assert locale_doc["ManifestType"] == "defaultLocale"
    assert locale_doc["ManifestVersion"] == "1.12.0"

    assert installer_doc["PackageIdentifier"] == "Dodaios.Dodaios"
    assert installer_doc["PackageVersion"] == PACKAGE_VERSION
    assert installer_doc["Platform"] == ["Windows.Desktop"]
    assert installer_doc["MinimumOSVersion"] == "10.0.0.0"
    assert installer_doc["InstallerType"] == "inno"
    assert installer_doc["Scope"] == "user"
    assert installer_doc["UpgradeBehavior"] == "install"
    assert installer_doc["Commands"] == ["dodaios"]
    assert installer_doc["ProductCode"] == "{7F1C4E42-2E5B-4F0A-9E1B-1A7B6C0D5E88}_is1"
    assert "ReleaseDate" not in installer_doc
    assert installer_doc["ManifestType"] == "installer"
    assert installer_doc["ManifestVersion"] == "1.12.0"

    installers = installer_doc["Installers"]
    assert len(installers) == 1
    entry = installers[0]
    assert entry["Architecture"] == "x64"
    assert entry["InstallerUrl"] == (
        f"https://github.com/Dodaios/Dodaios/releases/download/"
        f"v{PACKAGE_VERSION}/Dodaios-Setup-x64.exe"
    )
    assert entry["InstallerSha256"] == WIN_SHA_UPPER
    assert entry["AppsAndFeaturesEntries"] == [
        {
            "DisplayName": "Dodaios",
            "Publisher": "Dodaios",
            "DisplayVersion": PACKAGE_VERSION,
            "ProductCode": "{7F1C4E42-2E5B-4F0A-9E1B-1A7B6C0D5E88}_is1",
            "InstallerType": "inno",
        }
    ]

    for filename, text in rendered.items():
        assert "$schema=https://aka.ms/winget-manifest." in text, filename
        assert ".1.12.0.schema.json" in text, filename
        assert "releases/latest" not in text.lower(), filename
        assert "{{" not in text, filename


def test_render_manifests_supports_explicit_version_tag_and_release_date(tmp_path: Path) -> None:
    checksums = _write_checksums(tmp_path)

    rendered = render_winget_manifest.render_manifests(
        version="v8.1.2",
        checksums_path=checksums,
        release_date="2026-12-28",
    )

    installer_doc = yaml.safe_load(rendered["Dodaios.Dodaios.installer.yaml"])
    assert installer_doc["PackageVersion"] == "8.1.2"
    assert str(installer_doc["ReleaseDate"]) == "2026-12-28"
    assert installer_doc["Installers"][0]["InstallerUrl"] == (
        "https://github.com/Dodaios/Dodaios/releases/download/v8.1.2/Dodaios-Setup-x64.exe"
    )


def test_build_installer_url_rejects_latest_or_non_semver() -> None:
    with pytest.raises(ValueError, match="stable X.Y.Z"):
        render_winget_manifest.build_installer_url(
            "Dodaios/Dodaios", "latest", "Dodaios-Setup-x64.exe"
        )
    with pytest.raises(ValueError, match="owner/repo"):
        render_winget_manifest.build_installer_url(
            "Dodaios/Dodaios/releases/latest", "7.4.0", "Dodaios-Setup-x64.exe"
        )


def test_render_manifests_fails_when_windows_asset_missing(tmp_path: Path) -> None:
    checksums = _write_checksums(tmp_path, include_windows=False)

    with pytest.raises(ValueError, match="Dodaios-Setup-x64.exe"):
        render_winget_manifest.render_manifests(checksums_path=checksums)


def test_render_manifests_rejects_bad_sha256_and_bad_release_date() -> None:
    with pytest.raises(ValueError, match="64-character"):
        render_winget_manifest.render_manifests(sha256="not-a-hash")
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        render_winget_manifest.render_manifests(sha256=WIN_SHA_LOWER, release_date="12/28/2026")


def test_cli_writes_all_three_manifests_and_returns_zero(tmp_path: Path) -> None:
    checksums = _write_checksums(tmp_path)
    out_dir = tmp_path / "manifests" / "d" / "Dodaios" / "Dodaios" / PACKAGE_VERSION

    rc = render_winget_manifest.main(
        ["--checksums", str(checksums), "--out", str(out_dir)]
    )

    assert rc == 0
    for expected in (
        "Dodaios.Dodaios.yaml",
        "Dodaios.Dodaios.locale.en-US.yaml",
        "Dodaios.Dodaios.installer.yaml",
    ):
        written = out_dir / expected
        assert written.is_file()
        assert "releases/latest" not in written.read_text(encoding="utf-8").lower()


def test_cli_returns_nonzero_when_checksum_file_missing(tmp_path: Path) -> None:
    rc = render_winget_manifest.main(
        [
            "--checksums",
            str(tmp_path / "missing.txt"),
            "--out",
            str(tmp_path / "out"),
        ]
    )

    assert rc == 1
