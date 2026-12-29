#!/usr/bin/env python3
"""Render the dual-arch Homebrew Cask for Dodaios macOS DMG releases.

Reads the package version from ``dodaios/__init__.py`` (unless ``--version`` is
passed), bundle identity from ``packaging/dodaios.spec``, and both macOS DMG
SHA-256 digests from ``installers-SHA256SUMS.txt``.

Pass ``--notarized`` once Apple Developer ID notarized releases ship to omit
the ad-hoc Gatekeeper caveats block for ``Homebrew/homebrew-cask``.

Usage::

    python scripts/ci/render_homebrew_cask.py \\
        --checksums installers-SHA256SUMS.txt \\
        --out dist/homebrew/Casks/dodaios.rb
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dodaios.core.branding import (  # noqa: E402
    DEFAULT_OFFICIAL_REPO_SLUG,
    MACOS_AUTOSTART_LABEL,
)
from scripts.ci.release_assets import (  # noqa: E402
    CURRENT_INSTALLERS,
    PLATFORM_INSTALLERS,
    parse_manifest,
)

TEMPLATE_PATH = ROOT / "packaging" / "macos" / "homebrew" / "dodaios.rb.tmpl"
SPEC_PATH = ROOT / "packaging" / "dodaios.spec"
INIT_PATH = ROOT / "dodaios" / "__init__.py"

ARM64_DMG_NAME = "Dodaios-macOS-arm64.dmg"
X64_DMG_NAME = "Dodaios-macOS-x64.dmg"

MACOS_CODENAMES: dict[str, str] = {
    "12.0": "monterey",
    "13.0": "ventura",
    "14.0": "sonoma",
    "15.0": "sequoia",
    "16.0": "tahoe",
    "26.0": "tahoe",
}

_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_PLACEHOLDER_RE = re.compile(r"\{\{[A-Z0-9_]+\}\}")


@dataclass(frozen=True)
class SpecMetadata:
    """macOS bundle metadata extracted from ``packaging/dodaios.spec``."""

    macos_app_name: str
    cli_exe_name: str
    bundle_identifier: str
    min_system_version: str

    @property
    def min_macos_codename(self) -> str:
        codename = MACOS_CODENAMES.get(self.min_system_version)
        if codename is None:
            raise ValueError(
                f"Unsupported MACOS_MIN_SYSTEM_VERSION in dodaios.spec: {self.min_system_version!r}"
            )
        return codename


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


def _extract_spec_string(text: str, name: str) -> str:
    match = re.search(rf'^{re.escape(name)}\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if match is None:
        raise ValueError(f"packaging/dodaios.spec is missing {name}")
    return match.group(1)


def read_spec_metadata(spec_path: Path = SPEC_PATH) -> SpecMetadata:
    """Extract macOS bundle fields from ``packaging/dodaios.spec`` and check release assets."""
    text = spec_path.read_text(encoding="utf-8")
    meta = SpecMetadata(
        macos_app_name=_extract_spec_string(text, "MACOS_APP_NAME"),
        cli_exe_name=_extract_spec_string(text, "CLI_EXE_NAME"),
        bundle_identifier=_extract_spec_string(text, "MACOS_BUNDLE_IDENTIFIER"),
        min_system_version=_extract_spec_string(text, "MACOS_MIN_SYSTEM_VERSION"),
    )
    for asset_name in (ARM64_DMG_NAME, X64_DMG_NAME):
        if asset_name not in PLATFORM_INSTALLERS["macos"]:
            raise ValueError(
                f"macOS installer {asset_name!r} is not in "
                "scripts/ci/release_assets.py::PLATFORM_INSTALLERS['macos']"
            )
        if asset_name not in CURRENT_INSTALLERS:
            raise ValueError(
                f"macOS installer {asset_name!r} is not in "
                "scripts/ci/release_assets.py::CURRENT_INSTALLERS"
            )
    return meta


def normalize_sha256(digest: str) -> str:
    """Validate a 64-hex SHA-256 digest and return Homebrew's lowercase canonical form."""
    cleaned = digest.strip()
    if not _SHA256_RE.fullmatch(cleaned):
        raise ValueError(f"Expected a 64-character hexadecimal SHA-256 digest, got {digest!r}")
    return cleaned.lower()


def read_dmg_sha256s(checksums_path: Path) -> tuple[str, str]:
    """Read ``(arm64, x64)`` DMG SHA-256 digests from ``installers-SHA256SUMS.txt``."""
    digests, errors = parse_manifest(checksums_path.read_text(encoding="utf-8"))
    if errors:
        raise ValueError(f"Invalid checksum manifest {checksums_path}: {'; '.join(errors)}")
    missing = [name for name in (ARM64_DMG_NAME, X64_DMG_NAME) if name not in digests]
    if missing:
        raise ValueError(f"{checksums_path} is missing {', '.join(missing)}")
    return normalize_sha256(digests[ARM64_DMG_NAME]), normalize_sha256(digests[X64_DMG_NAME])


def _caveats_block(app_name: str, *, notarized: bool) -> str:
    if notarized:
        return ""
    return (
        "\n"
        "  caveats <<~EOS\n"
        "    This release is ad-hoc signed and not notarized by Apple.\n"
        "    On macOS 15 Sequoia and newer, double-click Dodaios once and dismiss the warning,\n"
        "    then open System Settings > Privacy & Security and choose Open Anyway.\n"
        "    On macOS 14 Sonoma and earlier, right-click the app in Finder and choose Open.\n"
        "    Or clear the quarantine attribute in Terminal:\n"
        f'      xattr -dr com.apple.quarantine "/Applications/{app_name}"\n'
        "  EOS\n"
    )


def _render_template(template_text: str, values: dict[str, str]) -> str:
    rendered = template_text
    for key, value in values.items():
        rendered = rendered.replace(f"{{{{{key}}}}}", value)
    leftover = _PLACEHOLDER_RE.findall(rendered)
    if leftover:
        raise ValueError(f"Unreplaced template placeholder(s): {', '.join(sorted(set(leftover)))}")
    return rendered


def render_cask(
    *,
    version: str | None = None,
    checksums_path: Path | None = None,
    sha256_arm64: str | None = None,
    sha256_x64: str | None = None,
    notarized: bool = False,
    repo: str = DEFAULT_OFFICIAL_REPO_SLUG,
    template_path: Path = TEMPLATE_PATH,
    spec_path: Path = SPEC_PATH,
    init_path: Path = INIT_PATH,
) -> str:
    """Render the dual-arch ``dodaios.rb`` Homebrew Cask."""
    if not _REPO_RE.fullmatch(repo):
        raise ValueError(f"Expected an owner/repo slug, got {repo!r}")

    has_checksums = checksums_path is not None
    has_explicit = sha256_arm64 is not None or sha256_x64 is not None
    if has_checksums == has_explicit:
        raise ValueError("Provide either checksums_path or both sha256_arm64 and sha256_x64")
    if has_explicit and (sha256_arm64 is None or sha256_x64 is None):
        raise ValueError(
            "Both sha256_arm64 and sha256_x64 are required when checksums_path is omitted"
        )

    clean_version = (
        read_package_version(init_path) if version is None else normalize_version(version)
    )
    meta = read_spec_metadata(spec_path)
    if checksums_path is not None:
        arm_digest, x64_digest = read_dmg_sha256s(checksums_path)
    else:
        arm_digest = normalize_sha256(sha256_arm64 or "")
        x64_digest = normalize_sha256(sha256_x64 or "")

    values = {
        "VERSION": clean_version,
        "SHA256_ARM64": arm_digest,
        "SHA256_X64": x64_digest,
        "REPO": repo,
        "MIN_MACOS_CODENAME": meta.min_macos_codename,
        "MACOS_APP_NAME": meta.macos_app_name,
        "CLI_EXE_NAME": meta.cli_exe_name,
        "BUNDLE_IDENTIFIER": meta.bundle_identifier,
        "AUTOSTART_LABEL": MACOS_AUTOSTART_LABEL,
        "CAVEATS_BLOCK": _caveats_block(meta.macos_app_name, notarized=notarized),
    }

    template_text = template_path.read_text(encoding="utf-8")
    rendered = _render_template(template_text, values)
    if "/releases/latest/" in rendered:
        raise ValueError("Homebrew Cask must not use a /releases/latest/ download URL")
    return rendered


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--checksums",
        type=Path,
        help="Path to installers-SHA256SUMS.txt from the GitHub Release",
    )
    parser.add_argument(
        "--sha256-arm64",
        help="Explicit SHA-256 hex digest of Dodaios-macOS-arm64.dmg",
    )
    parser.add_argument(
        "--sha256-x64",
        help="Explicit SHA-256 hex digest of Dodaios-macOS-x64.dmg",
    )
    parser.add_argument(
        "--out",
        type=Path,
        help="Output path for the rendered dodaios.rb cask (prints to stdout when omitted)",
    )
    parser.add_argument(
        "--version",
        help="Release version (X.Y.Z or vX.Y.Z); defaults to dodaios/__init__.py",
    )
    parser.add_argument(
        "--notarized",
        action="store_true",
        help="Omit ad-hoc Gatekeeper caveats (use only for Apple-notarized releases)",
    )
    parser.add_argument(
        "--repo",
        default=DEFAULT_OFFICIAL_REPO_SLUG,
        help=f"GitHub owner/repo slug (default: {DEFAULT_OFFICIAL_REPO_SLUG})",
    )
    args = parser.parse_args(argv)
    try:
        content = render_cask(
            version=args.version,
            checksums_path=args.checksums,
            sha256_arm64=args.sha256_arm64,
            sha256_x64=args.sha256_x64,
            notarized=args.notarized,
            repo=args.repo,
        )
        if args.out is not None:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(content, encoding="utf-8", newline="\n")
            print(f"[homebrew] wrote {args.out}")
        else:
            sys.stdout.write(content)
    except (OSError, ValueError) as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
