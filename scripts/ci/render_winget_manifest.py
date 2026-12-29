#!/usr/bin/env python3
"""Render schema 1.12.0 WinGet manifests for Dodaios from repository metadata.

Reads the package version from ``dodaios/__init__.py`` (unless ``--version`` is
passed), installer metadata from ``packaging/windows/Dodaios.iss``, and the
Windows installer SHA-256 digest from ``installers-SHA256SUMS.txt``.

Usage::

    python scripts/ci/render_winget_manifest.py \\
        --checksums installers-SHA256SUMS.txt \\
        --out dist/winget/manifests/d/Dodaios/Dodaios/7.4.0
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dodaios.core.branding import DEFAULT_OFFICIAL_REPO_SLUG  # noqa: E402
from scripts.ci.release_assets import (  # noqa: E402
    CURRENT_INSTALLERS,
    PLATFORM_INSTALLERS,
    parse_manifest,
)

TEMPLATE_DIR = ROOT / "packaging" / "windows" / "winget"
ISS_PATH = ROOT / "packaging" / "windows" / "Dodaios.iss"
INIT_PATH = ROOT / "dodaios" / "__init__.py"
MANIFEST_SCHEMA_VERSION = "1.12.0"

TEMPLATE_FILES: tuple[tuple[str, str], ...] = (
    ("Dodaios.Dodaios.yaml.tmpl", "Dodaios.Dodaios.yaml"),
    ("Dodaios.Dodaios.locale.en-US.yaml.tmpl", "Dodaios.Dodaios.locale.en-US.yaml"),
    ("Dodaios.Dodaios.installer.yaml.tmpl", "Dodaios.Dodaios.installer.yaml"),
)

_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_GUID_RE = re.compile(
    r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$"
)
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_PLACEHOLDER_RE = re.compile(r"\{\{[A-Z0-9_]+\}\}")


@dataclass(frozen=True)
class IssMetadata:
    """Installer identity fields extracted from ``packaging/windows/Dodaios.iss``."""

    app_guid: str
    app_name: str
    app_publisher: str
    app_url: str
    signed_setup_base_name: str
    cli_exe_name: str
    min_version: str
    privileges_required: str

    @property
    def package_identifier(self) -> str:
        return f"{self.app_publisher}.{self.app_name}"

    @property
    def product_code(self) -> str:
        return f"{{{self.app_guid}}}_is1"

    @property
    def installer_filename(self) -> str:
        return f"{self.signed_setup_base_name}.exe"

    @property
    def cli_command(self) -> str:
        return self.cli_exe_name.removesuffix(".exe")

    @property
    def minimum_os_version(self) -> str:
        parts = [part for part in self.min_version.split(".") if part]
        if not parts or len(parts) > 4 or not all(part.isdigit() for part in parts):
            raise ValueError(f"Unsupported MinVersion in Dodaios.iss: {self.min_version!r}")
        return ".".join([*parts, *(["0"] * (4 - len(parts)))])

    @property
    def scope(self) -> str:
        level = self.privileges_required.strip().lower()
        if level == "lowest":
            return "user"
        if level == "admin":
            return "machine"
        raise ValueError(
            f"Unsupported PrivilegesRequired in Dodaios.iss: {self.privileges_required!r}"
        )


def read_package_version(init_path: Path = INIT_PATH) -> str:
    """Read ``__version__`` from ``dodaios/__init__.py`` without importing the package."""
    text = init_path.read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    if match is None:
        raise ValueError(f"{init_path} does not define __version__")
    return normalize_version(match.group(1))


def normalize_version(raw: str) -> str:
    """Normalize an optional leading ``v`` and enforce a stable ``X.Y.Z`` version."""
    version = raw.strip().removeprefix("v")
    if not _VERSION_RE.fullmatch(version):
        raise ValueError(f"Expected a stable X.Y.Z version, got {raw!r}")
    return version


def _extract_iss_define(text: str, name: str) -> str:
    match = re.search(rf'^\s*#define\s+{re.escape(name)}\s+"([^"]+)"', text, re.MULTILINE)
    if match is None:
        raise ValueError(f"Dodaios.iss is missing #define {name}")
    return match.group(1)


def _extract_iss_setup_key(text: str, key: str) -> str:
    match = re.search(rf"^\s*{re.escape(key)}\s*=\s*([^\r\n;]+)", text, re.MULTILINE)
    if match is None:
        raise ValueError(f"Dodaios.iss [Setup] is missing {key}")
    return match.group(1).strip()


def read_iss_metadata(iss_path: Path = ISS_PATH) -> IssMetadata:
    """Extract and validate WinGet-relevant fields from ``packaging/windows/Dodaios.iss``."""
    text = iss_path.read_text(encoding="utf-8")
    meta = IssMetadata(
        app_guid=_extract_iss_define(text, "AppGuid"),
        app_name=_extract_iss_define(text, "AppName"),
        app_publisher=_extract_iss_define(text, "AppPublisher"),
        app_url=_extract_iss_define(text, "AppUrl"),
        signed_setup_base_name=_extract_iss_define(text, "SignedSetupBaseName"),
        cli_exe_name=_extract_iss_define(text, "CliExeName"),
        min_version=_extract_iss_setup_key(text, "MinVersion"),
        privileges_required=_extract_iss_setup_key(text, "PrivilegesRequired"),
    )
    if not _GUID_RE.fullmatch(meta.app_guid):
        raise ValueError(f"Invalid AppGuid in {iss_path}: {meta.app_guid!r}")
    if meta.installer_filename not in PLATFORM_INSTALLERS["windows"]:
        raise ValueError(
            f"Windows installer {meta.installer_filename!r} is not in "
            "scripts/ci/release_assets.py::PLATFORM_INSTALLERS['windows']"
        )
    if meta.installer_filename not in CURRENT_INSTALLERS:
        raise ValueError(
            f"Windows installer {meta.installer_filename!r} is not in "
            "scripts/ci/release_assets.py::CURRENT_INSTALLERS"
        )
    return meta


def normalize_sha256(digest: str) -> str:
    """Validate a 64-hex SHA-256 digest and return WinGet's uppercase canonical form."""
    cleaned = digest.strip()
    if not _SHA256_RE.fullmatch(cleaned):
        raise ValueError(f"Expected a 64-character hexadecimal SHA-256 digest, got {digest!r}")
    return cleaned.upper()


def read_installer_sha256(checksums_path: Path, asset_name: str) -> str:
    """Read the SHA-256 digest of *asset_name* from ``installers-SHA256SUMS.txt``."""
    digests, errors = parse_manifest(checksums_path.read_text(encoding="utf-8"))
    if errors:
        raise ValueError(f"Invalid checksum manifest {checksums_path}: {'; '.join(errors)}")
    if asset_name not in digests:
        raise ValueError(f"{checksums_path} does not list {asset_name}")
    return normalize_sha256(digests[asset_name])


def build_installer_url(repo: str, version: str, asset_name: str) -> str:
    """Build the immutable, versioned GitHub Release URL for the Windows installer."""
    if not _REPO_RE.fullmatch(repo):
        raise ValueError(f"Expected an owner/repo slug, got {repo!r}")
    clean_version = normalize_version(version)
    url = f"https://github.com/{repo}/releases/download/v{clean_version}/{asset_name}"
    if "/releases/latest/" in url:
        raise ValueError("WinGet manifests must never use a /releases/latest/ URL")
    return url


def _validate_release_date(release_date: str) -> str:
    cleaned = release_date.strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", cleaned):
        raise ValueError(f"Expected YYYY-MM-DD release date, got {release_date!r}")
    dt.date.fromisoformat(cleaned)
    return cleaned


def _render_template(template_text: str, values: dict[str, str]) -> str:
    rendered = template_text
    for key, value in values.items():
        rendered = rendered.replace(f"{{{{{key}}}}}", value)
    leftover = _PLACEHOLDER_RE.findall(rendered)
    if leftover:
        raise ValueError(f"Unreplaced template placeholder(s): {', '.join(sorted(set(leftover)))}")
    return rendered


def render_manifests(
    *,
    version: str | None = None,
    checksums_path: Path | None = None,
    sha256: str | None = None,
    repo: str = DEFAULT_OFFICIAL_REPO_SLUG,
    release_date: str | None = None,
    template_dir: Path = TEMPLATE_DIR,
    iss_path: Path = ISS_PATH,
    init_path: Path = INIT_PATH,
) -> dict[str, str]:
    """Render all three schema 1.12.0 WinGet manifests and verify YAML validity."""
    if (checksums_path is None) == (sha256 is None):
        raise ValueError("Provide exactly one of checksums_path or sha256")

    clean_version = (
        read_package_version(init_path) if version is None else normalize_version(version)
    )
    meta = read_iss_metadata(iss_path)
    installer_sha256 = (
        read_installer_sha256(checksums_path, meta.installer_filename)
        if checksums_path is not None
        else normalize_sha256(sha256 or "")
    )
    installer_url = build_installer_url(repo, clean_version, meta.installer_filename)
    release_date_line = (
        f"ReleaseDate: {_validate_release_date(release_date)}\n"
        if release_date is not None
        else ""
    )

    repo_url = f"https://github.com/{repo}"
    values = {
        "PACKAGE_IDENTIFIER": meta.package_identifier,
        "VERSION": clean_version,
        "PUBLISHER": meta.app_publisher,
        "PUBLISHER_URL": meta.app_url if repo == DEFAULT_OFFICIAL_REPO_SLUG else repo_url,
        "SUPPORT_URL": f"{repo_url}/issues",
        "PACKAGE_NAME": meta.app_name,
        "PACKAGE_URL": meta.app_url if repo == DEFAULT_OFFICIAL_REPO_SLUG else repo_url,
        "LICENSE_URL": f"{repo_url}/blob/main/LICENSE",
        "RELEASE_NOTES_URL": f"{repo_url}/releases/tag/v{clean_version}",
        "MINIMUM_OS_VERSION": meta.minimum_os_version,
        "SCOPE": meta.scope,
        "CLI_COMMAND": meta.cli_command,
        "PRODUCT_CODE": meta.product_code,
        "RELEASE_DATE_LINE": release_date_line,
        "INSTALLER_URL": installer_url,
        "INSTALLER_SHA256": installer_sha256,
    }

    rendered: dict[str, str] = {}
    for template_name, output_name in TEMPLATE_FILES:
        template_text = (template_dir / template_name).read_text(encoding="utf-8")
        content = _render_template(template_text, values)
        if "/releases/latest/" in content:
            raise ValueError(f"{output_name} must not contain a /releases/latest/ URL")
        parsed = yaml.safe_load(content)
        if not isinstance(parsed, dict):
            raise ValueError(f"Rendered {output_name} is not a YAML mapping")
        if parsed.get("ManifestVersion") != MANIFEST_SCHEMA_VERSION:
            raise ValueError(f"{output_name} has unexpected ManifestVersion")
        rendered[output_name] = content
    return rendered


def write_manifests(rendered: dict[str, str], out_dir: Path) -> list[Path]:
    """Write rendered WinGet YAML manifests into *out_dir* with UTF-8 LF line endings."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for filename, content in rendered.items():
        target = out_dir / filename
        target.write_text(content, encoding="utf-8", newline="\n")
        written.append(target)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--checksums",
        type=Path,
        help="Path to installers-SHA256SUMS.txt from the GitHub Release",
    )
    source.add_argument(
        "--sha256",
        help="Explicit 64-character SHA-256 hex digest of Dodaios-Setup-x64.exe",
    )
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Output directory for the three rendered WinGet YAML manifests",
    )
    parser.add_argument(
        "--version",
        help="Release version (X.Y.Z or vX.Y.Z); defaults to dodaios/__init__.py",
    )
    parser.add_argument(
        "--release-date",
        help="Optional release date (YYYY-MM-DD) for the installer manifest",
    )
    parser.add_argument(
        "--repo",
        default=DEFAULT_OFFICIAL_REPO_SLUG,
        help=f"GitHub owner/repo slug (default: {DEFAULT_OFFICIAL_REPO_SLUG})",
    )
    args = parser.parse_args(argv)
    try:
        rendered = render_manifests(
            version=args.version,
            checksums_path=args.checksums,
            sha256=args.sha256,
            repo=args.repo,
            release_date=args.release_date,
        )
        written = write_manifests(rendered, args.out)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 1
    for path in written:
        print(f"[winget] wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
