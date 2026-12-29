"""Tests for the dual-arch Homebrew Cask template and generator."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from dodaios import __version__ as PACKAGE_VERSION
from dodaios.core.branding import MACOS_AUTOSTART_LABEL
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from scripts.ci import release_assets, render_homebrew_cask

ARM64_SHA = "1" * 64
X64_SHA = "2" * 64
OTHER_SHA = "3" * 64


def _write_checksums(
    tmp_path: Path,
    *,
    include_arm64: bool = True,
    include_x64: bool = True,
) -> Path:
    lines = [
        f"{OTHER_SHA}  Dodaios-Setup-x64.exe",
        f"{OTHER_SHA}  Dodaios-Linux-x86_64.AppImage",
    ]
    if include_arm64:
        lines.append(f"{ARM64_SHA}  Dodaios-macOS-arm64.dmg")
    if include_x64:
        lines.append(f"{X64_SHA}  Dodaios-macOS-x64.dmg")
    path = tmp_path / "installers-SHA256SUMS.txt"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _assert_valid_cask_structure(cask_text: str) -> None:
    assert cask_text.rstrip().endswith("end")
    assert "{{" not in cask_text
    assert "releases/latest" not in cask_text.lower()
    do_count = len(re.findall(r"\bdo\b", cask_text))
    end_count = len(re.findall(r"^\s*end\s*$", cask_text, re.MULTILINE))
    assert do_count == end_count >= 2
    assert cask_text.count("[") == cask_text.count("]")
    if "caveats <<~EOS" in cask_text:
        assert re.search(r"^\s+EOS\s*$", cask_text, re.MULTILINE)


def _check_ruby_syntax(cask_path: Path) -> None:
    ruby = shutil.which("ruby")
    if ruby is None:
        return
    proc = subprocess.run(
        [ruby, "-c", str(cask_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_spec_metadata_matches_dodaios_spec_and_release_assets() -> None:
    meta = render_homebrew_cask.read_spec_metadata()

    assert meta.macos_app_name == "Dodaios.app"
    assert meta.cli_exe_name == "dodaios"
    assert meta.bundle_identifier == "ai.personaljarvis.desktop"
    assert meta.min_system_version == "12.0"
    assert meta.min_macos_codename == "monterey"
    assert {
        render_homebrew_cask.ARM64_DMG_NAME,
        render_homebrew_cask.X64_DMG_NAME,
    } <= release_assets.PLATFORM_INSTALLERS["macos"]
    assert {
        render_homebrew_cask.ARM64_DMG_NAME,
        render_homebrew_cask.X64_DMG_NAME,
    } <= release_assets.CURRENT_INSTALLERS


def test_render_cask_default_unnotarized_from_checksums(tmp_path: Path) -> None:
    checksums = _write_checksums(tmp_path)

    cask = render_homebrew_cask.render_cask(checksums_path=checksums)
    _assert_valid_cask_structure(cask)

    assert 'cask "dodaios" do' in cask
    assert 'arch arm: "arm64", intel: "x64"' in cask
    assert f'version "{PACKAGE_VERSION}"' in cask
    assert f'sha256 arm:   "{ARM64_SHA}",' in cask
    assert f'       intel: "{X64_SHA}"' in cask
    assert (
        'url "https://github.com/Dodaios/Dodaios/releases/download/'
        'v#{version}/Dodaios-macOS-#{arch}.dmg"'
    ) in cask
    assert 'depends_on macos: ">= :monterey"' in cask
    assert 'app "Dodaios.app"' in cask
    assert 'binary "#{appdir}/Dodaios.app/Contents/MacOS/dodaios"' in cask
    assert '"~/.dodaios-data",' in cask
    assert '"~/Library/Caches/ai.personaljarvis.desktop",' in cask
    assert f'"~/Library/LaunchAgents/{MACOS_AUTOSTART_LABEL}.plist",' in cask
    assert "caveats <<~EOS" in cask
    assert "System Settings > Privacy & Security" in cask
    assert "Open Anyway" in cask
    assert 'xattr -dr com.apple.quarantine "/Applications/Dodaios.app"' in cask
    assert "--no-quarantine" not in cask

    # Resolved per-arch URLs match the exact published macOS release asset names.
    url_match = re.search(r'^\s*url "([^"]+)"', cask, re.MULTILINE)
    assert url_match is not None
    template_url = url_match.group(1)
    for arch_tag in ("arm64", "x64"):
        resolved = template_url.replace("#{version}", PACKAGE_VERSION).replace("#{arch}", arch_tag)
        asset_name = resolved.rsplit("/", 1)[-1]
        assert asset_name in release_assets.PLATFORM_INSTALLERS["macos"]
        assert asset_name in release_assets.CURRENT_INSTALLERS

    cask_file = tmp_path / "dodaios.rb"
    cask_file.write_text(cask, encoding="utf-8")
    _check_ruby_syntax(cask_file)


def test_render_cask_notarized_omits_gatekeeper_caveats(tmp_path: Path) -> None:
    checksums = _write_checksums(tmp_path)

    cask = render_homebrew_cask.render_cask(
        version="v8.0.0",
        checksums_path=checksums,
        notarized=True,
    )
    _assert_valid_cask_structure(cask)

    assert 'version "8.0.0"' in cask
    assert "caveats" not in cask
    assert "xattr" not in cask

    cask_file = tmp_path / "dodaios-notarized.rb"
    cask_file.write_text(cask, encoding="utf-8")
    _check_ruby_syntax(cask_file)


def test_render_cask_rejects_missing_arch_or_invalid_inputs(tmp_path: Path) -> None:
    arm_dir = tmp_path / "no_arm"
    arm_dir.mkdir()
    missing_arm = _write_checksums(arm_dir, include_arm64=False)
    with pytest.raises(ValueError, match="Dodaios-macOS-arm64.dmg"):
        render_homebrew_cask.render_cask(checksums_path=missing_arm)

    x64_dir = tmp_path / "no_x64"
    x64_dir.mkdir()
    missing_x64 = _write_checksums(x64_dir, include_x64=False)
    with pytest.raises(ValueError, match="Dodaios-macOS-x64.dmg"):
        render_homebrew_cask.render_cask(checksums_path=missing_x64)

    with pytest.raises(ValueError, match="Both sha256_arm64 and sha256_x64"):
        render_homebrew_cask.render_cask(sha256_arm64=ARM64_SHA)

    with pytest.raises(ValueError, match="64-character"):
        render_homebrew_cask.render_cask(sha256_arm64="short", sha256_x64=X64_SHA)

    with pytest.raises(ValueError, match="stable X.Y.Z"):
        render_homebrew_cask.render_cask(
            version="latest",
            sha256_arm64=ARM64_SHA,
            sha256_x64=X64_SHA,
        )


def test_cli_writes_file_and_supports_stdout(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    checksums = _write_checksums(tmp_path)
    out_file = tmp_path / "Casks" / "dodaios.rb"

    assert render_homebrew_cask.main(["--checksums", str(checksums), "--out", str(out_file)]) == 0
    assert out_file.is_file()
    _check_ruby_syntax(out_file)

    capsys.readouterr()
    assert (
        render_homebrew_cask.main(
            [
                "--sha256-arm64",
                ARM64_SHA.upper(),
                "--sha256-x64",
                X64_SHA.upper(),
                "--notarized",
            ]
        )
        == 0
    )
    stdout = capsys.readouterr().out
    assert f'sha256 arm:   "{ARM64_SHA}",' in stdout
    assert f'       intel: "{X64_SHA}"' in stdout
    assert "caveats" not in stdout


def test_cli_returns_nonzero_on_error(tmp_path: Path) -> None:
    rc = render_homebrew_cask.main(["--checksums", str(tmp_path / "missing.txt")])
    assert rc == 1
