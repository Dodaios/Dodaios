"""``packaging/macos/build.sh`` — the rehearsed (``DRY_RUN=1``) signing flow.

A GitHub runner starts with an empty keychain, so ``codesign --sign "Developer
ID Application: ..."`` can only work once the certificate secrets have been
imported. The workflow passed ``APPLE_CERTIFICATE_P12_BASE64`` to a script that
never read it, which is why every public .dmg was ad-hoc signed and
unnotarized: macOS then refuses the first launch and forgets every privacy
grant on every update. These tests rehearse the script on any host (DRY_RUN
prints each command instead of running it) in a throw-away copy of the layout,
and pin the three things that must stay true:

* without secrets the script behaves exactly as before (ad-hoc, no keychain);
* with the certificate secrets it imports them and signs, and no secret ever
  reaches the output;
* a certificate without its password is refused before the long freeze;
* the REAL import branch (not just its DRY_RUN printout) runs the right
  ``security`` calls in the right order, reads the identity back from the
  certificate, and always restores the keychain search list and deletes the
  temporary keychain. That branch is cut out of the script and run against a
  stand-in ``security`` command, because a runner's keychain cannot be used on
  every host these tests run on. On a Mac runner the same test runs under the
  shell macOS ships (bash 3.2).
"""

from __future__ import annotations

import base64
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
BUILD_SH = REPO_ROOT / "packaging" / "macos" / "build.sh"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None,
    reason="a POSIX shell is needed to rehearse the macOS build script",
)

# Strings that must never appear in the rehearsal output.
_SECRETS = {
    "APPLE_CERTIFICATE_P12_BASE64": "TOPSECRET-P12-PAYLOAD",
    "APPLE_CERTIFICATE_PASSWORD": "TOPSECRET-P12-PASSWORD",
    "APPLE_APP_SPECIFIC_PASSWORD": "TOPSECRET-APP-PASSWORD",
}


@pytest.fixture
def layout(tmp_path: Path) -> Path:
    """A minimal copy of the repo layout the script resolves its paths from."""
    root = tmp_path / "repo"
    (root / "packaging" / "macos").mkdir(parents=True)
    shutil.copy2(BUILD_SH, root / "packaging" / "macos" / "build.sh")
    shutil.copy2(
        REPO_ROOT / "packaging" / "macos" / "entitlements.plist",
        root / "packaging" / "macos" / "entitlements.plist",
    )
    (root / "dodaios" / "ui" / "web" / "dist").mkdir(parents=True)
    (root / "dodaios" / "ui" / "web" / "dist" / "index.html").write_text("<html></html>")
    (root / "docs" / "examples").mkdir(parents=True)
    (root / "docs/examples/dodaios.toml.example").write_text("# defaults\n", encoding="utf-8")
    (root / "jarvis.toml").write_text("# defaults\n", encoding="utf-8")
    (root / "assets" / "icons").mkdir(parents=True)
    (root / "assets" / "icons" / "dodaios.icns").write_bytes(b"icns")
    return root


def _rehearse(layout: Path, **env: str) -> subprocess.CompletedProcess[str]:
    clean = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(layout),
        "DRY_RUN": "1",
        "SKIP_FRONTEND": "1",
        "PYTHON": sys.executable,
    }
    clean.update(env)
    return subprocess.run(
        ["bash", str(layout / "packaging" / "macos" / "build.sh")],
        capture_output=True,
        text=True,
        timeout=120,
        env=clean,
        check=False,
    )


def test_without_secrets_the_build_is_ad_hoc_and_touches_no_keychain(layout: Path) -> None:
    result = _rehearse(layout)

    assert result.returncode == 0, result.stderr
    assert "ad-hoc signing this build" in result.stdout
    assert "codesign --force --deep -s -" in result.stdout
    assert "keychain" not in result.stdout.lower()
    assert "notarytool" not in result.stdout


def test_ad_hoc_notice_uses_sequoia_system_settings_guidance(layout: Path) -> None:
    result = _rehearse(layout)

    assert result.returncode == 0, result.stderr
    assert "macOS 15 Sequoia" in result.stdout
    assert "System Settings > Privacy & Security > Open Anyway" in result.stdout
    assert "right-click" not in result.stdout.lower()


def test_the_certificate_secrets_are_imported_and_the_app_is_signed_with_it(
    layout: Path,
) -> None:
    result = _rehearse(
        layout,
        APPLE_ID="maintainer@example.com",
        APPLE_TEAM_ID="ABCDE12345",
        **_SECRETS,
    )

    assert result.returncode == 0, result.stderr
    out = result.stdout
    # The identity does not have to be given: it comes out of the certificate.
    assert "signing with Developer ID identity" in out
    assert "--options runtime" in out
    # Import, key access for codesign, and the search list — in that order.
    markers = [
        "security create-keychain",
        "security import",
        "security set-key-partition-list",
        "security list-keychains -d user -s",
        "codesign --force --deep --timestamp --options runtime",
    ]
    positions = [out.index(marker) for marker in markers]
    assert positions == sorted(positions)
    assert "notarytool submit" in out
    assert "ad-hoc" not in out


def test_the_localised_permission_text_is_written_before_anything_is_signed(
    layout: Path,
) -> None:
    """The .lproj files are part of the code seal: written after codesign they break it."""
    ad_hoc = _rehearse(layout)
    signed = _rehearse(
        layout,
        APPLE_ID="maintainer@example.com",
        APPLE_TEAM_ID="ABCDE12345",
        **_SECRETS,
    )

    for result, first_signing in (
        (ad_hoc, "codesign --force --deep -s -"),
        (signed, "codesign --force --deep --timestamp --options runtime"),
    ):
        assert result.returncode == 0, result.stderr
        out = result.stdout
        assert "add_localizations.py --app" in out
        assert out.index("add_localizations.py") < out.index(first_signing)
        if "notarytool submit" in out:
            assert out.index("add_localizations.py") < out.index("notarytool submit")


def test_no_secret_ever_reaches_the_output(layout: Path) -> None:
    result = _rehearse(
        layout,
        APPLE_ID="maintainer@example.com",
        APPLE_TEAM_ID="ABCDE12345",
        **_SECRETS,
    )

    assert result.returncode == 0, result.stderr
    combined = result.stdout + result.stderr
    for secret in _SECRETS.values():
        assert secret not in combined
    assert "<redacted>" in combined


def test_an_identity_that_is_given_wins_over_reading_one_from_the_certificate(
    layout: Path,
) -> None:
    result = _rehearse(
        layout,
        APPLE_SIGNING_IDENTITY="Developer ID Application: Example (ABCDE12345)",
        **_SECRETS,
    )

    assert result.returncode == 0, result.stderr
    assert "Developer ID Application: Example (ABCDE12345)" in result.stdout


def test_a_certificate_without_its_password_is_refused_before_the_freeze(layout: Path) -> None:
    result = _rehearse(layout, APPLE_CERTIFICATE_P12_BASE64="TOPSECRET-P12-PAYLOAD")

    assert result.returncode != 0
    assert "APPLE_CERTIFICATE_PASSWORD" in result.stderr
    assert "TOPSECRET-P12-PAYLOAD" not in result.stdout + result.stderr
    # Refused up front: the long PyInstaller step never started.
    assert "running PyInstaller" not in result.stdout


def test_an_identity_alone_keeps_working_on_a_mac_that_already_holds_it(layout: Path) -> None:
    """A maintainer's own Mac has the identity in its login keychain: no import."""
    result = _rehearse(
        layout,
        APPLE_SIGNING_IDENTITY="Developer ID Application: Example (ABCDE12345)",
    )

    assert result.returncode == 0, result.stderr
    assert "security create-keychain" not in result.stdout
    assert "signing with Developer ID identity" in result.stdout


# --- The real import branch, against a stand-in `security` command -----------

_FAKE_SECURITY = """#!/usr/bin/env bash
# Stand-in for macOS `security`: log every call, answer the two queries.
printf '%s\\n' "$*" >> "${FAKE_SECURITY_LOG}"
case "$1" in
  list-keychains)
    case " $* " in
      *" -s "*) ;;
      *) printf '    "/Users/runner/Library/Keychains/login.keychain-db"\\n'
         printf '    "/Library/Keychains/System.keychain"\\n' ;;
    esac ;;
  find-identity) cat "${FAKE_IDENTITIES_FILE}" ;;
  import) [ -z "${FAKE_IMPORT_FAILS:-}" ] || exit 1 ;;
esac
exit 0
"""

_FAKE_UUIDGEN = """#!/usr/bin/env bash
echo "11111111-2222-3333-4444-555555555555"
"""

_DEVELOPER_ID_IDENTITIES = (
    "  1) 0123456789ABCDEF0123456789ABCDEF01234567 "
    '"Developer ID Application: Example GmbH (ABCDE12345)"\n'
    "     1 valid identities found\n"
)
_APPLE_DEVELOPMENT_IDENTITIES = (
    '  1) 0123456789ABCDEF0123456789ABCDEF01234567 "Apple Development: Someone (ZZZZZ99999)"\n'
    "     1 valid identities found\n"
)


def _import_section() -> str:
    """The certificate-import part of build.sh, cut out by its own markers."""
    script = BUILD_SH.read_text(encoding="utf-8")
    start_marker = 'SIGNING_KEYCHAIN=""'
    end_marker = "import_signing_certificate\n\n# --- 1. Web bundle"
    assert start_marker in script and end_marker in script, (
        "build.sh was restructured: update the markers that cut out the certificate import"
    )
    return script[script.index(start_marker) : script.index(end_marker)]


@pytest.fixture
def stand_in(tmp_path: Path):
    """A PATH whose `security` and `uuidgen` are logging stand-ins."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("security", _FAKE_SECURITY), ("uuidgen", _FAKE_UUIDGEN)):
        tool = bin_dir / name
        tool.write_text(body, encoding="utf-8")
        tool.chmod(0o755)
    harness = tmp_path / "harness.sh"
    harness.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "DRY_RUN=0\n"
        "log() { printf '[macos-build] %s\\n' \"$*\"; }\n"
        "die() { printf '[macos-build] ERROR: %s\\n' \"$*\" >&2; exit 1; }\n"
        + _import_section()
        + '\nimport_signing_certificate\necho "IDENTITY=${APPLE_SIGNING_IDENTITY:-}"\n',
        encoding="utf-8",
    )
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    return bin_dir, harness, scratch


def _run_import(stand_in, tmp_path: Path, identities: str, **env: str):
    bin_dir, harness, scratch = stand_in
    log_file = tmp_path / "security.log"
    log_file.write_text("", encoding="utf-8")
    identities_file = tmp_path / "identities.txt"
    identities_file.write_text(identities, encoding="utf-8")
    clean = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "HOME": str(tmp_path),
        "RUNNER_TEMP": str(scratch),
        "FAKE_SECURITY_LOG": str(log_file),
        "FAKE_IDENTITIES_FILE": str(identities_file),
        "APPLE_CERTIFICATE_P12_BASE64": "VE9QU0VDUkVULVAxMi1QQVlMT0FE",  # TOPSECRET-P12-PAYLOAD
        "APPLE_CERTIFICATE_PASSWORD": "TOPSECRET-P12-PASSWORD",
    }
    clean.update(env)
    result = subprocess.run(
        ["bash", str(harness)],
        capture_output=True,
        text=True,
        timeout=60,
        env=clean,
        check=False,
    )
    calls = [line for line in log_file.read_text(encoding="utf-8").splitlines() if line]
    return result, calls


def test_the_real_import_runs_the_right_calls_in_order_and_cleans_up(
    stand_in, tmp_path: Path
) -> None:
    result, calls = _run_import(stand_in, tmp_path, _DEVELOPER_ID_IDENTITIES)

    assert result.returncode == 0, result.stderr
    assert [call.split()[0] for call in calls] == [
        "list-keychains",  # remember the search list BEFORE creating anything
        "delete-keychain",  # a leftover of an interrupted earlier run
        "create-keychain",
        "set-keychain-settings",
        "unlock-keychain",
        "import",
        "set-key-partition-list",
        "list-keychains",  # put ours first
        "find-identity",
        "list-keychains",  # on exit: restore the search list ...
        "delete-keychain",  # ... and drop the temporary keychain
    ]
    keychain = str(tmp_path / "scratch" / "jarvis-signing.keychain-db")
    originals = [
        "/Users/runner/Library/Keychains/login.keychain-db",
        "/Library/Keychains/System.keychain",
    ]
    assert calls[7] == f"list-keychains -d user -s {keychain} {' '.join(originals)}"
    assert calls[9] == f"list-keychains -d user -s {' '.join(originals)}"
    assert calls[-1] == f"delete-keychain {keychain}"
    assert "-T /usr/bin/codesign" in calls[5]


def test_the_real_import_reads_the_identity_back_from_the_certificate(
    stand_in, tmp_path: Path
) -> None:
    result, _calls = _run_import(stand_in, tmp_path, _DEVELOPER_ID_IDENTITIES)

    assert result.returncode == 0, result.stderr
    assert "IDENTITY=Developer ID Application: Example GmbH (ABCDE12345)" in result.stdout


def test_a_given_identity_is_not_looked_up_again(stand_in, tmp_path: Path) -> None:
    result, calls = _run_import(
        stand_in,
        tmp_path,
        _APPLE_DEVELOPMENT_IDENTITIES,
        APPLE_SIGNING_IDENTITY="Developer ID Application: Given (QQQQQ11111)",
    )

    assert result.returncode == 0, result.stderr
    assert "IDENTITY=Developer ID Application: Given (QQQQQ11111)" in result.stdout
    assert "find-identity" not in [call.split()[0] for call in calls]


def test_a_certificate_without_a_developer_id_identity_fails_and_still_cleans_up(
    stand_in, tmp_path: Path
) -> None:
    result, calls = _run_import(stand_in, tmp_path, _APPLE_DEVELOPMENT_IDENTITIES)

    assert result.returncode != 0
    assert "Developer ID Application" in result.stderr
    # The trap still ran: search list restored, temporary keychain dropped.
    assert calls[-2].startswith("list-keychains -d user -s /Users/runner/")
    assert calls[-1].startswith("delete-keychain ")


def test_the_real_import_never_prints_a_secret_and_leaves_no_certificate_behind(
    stand_in, tmp_path: Path
) -> None:
    result, _calls = _run_import(stand_in, tmp_path, _DEVELOPER_ID_IDENTITIES)

    assert result.returncode == 0, result.stderr
    for secret in ("TOPSECRET-P12-PAYLOAD", "TOPSECRET-P12-PASSWORD"):
        assert secret not in result.stdout + result.stderr
    assert list((tmp_path / "scratch").iterdir()) == []


def test_a_failed_import_leaves_neither_the_certificate_nor_the_keychain_behind(
    stand_in, tmp_path: Path
) -> None:
    """A wrong password aborts at `security import`; the trap must still clean up.

    On a runner the machine is thrown away; on a maintainer's Mac it is not, and
    the decoded certificate is the private key.
    """
    result, calls = _run_import(stand_in, tmp_path, _DEVELOPER_ID_IDENTITIES, FAKE_IMPORT_FAILS="1")

    assert result.returncode != 0
    assert list((tmp_path / "scratch").iterdir()) == []
    assert calls[-2].startswith("list-keychains -d user -s /Users/runner/")
    assert calls[-1].startswith("delete-keychain ")
    assert "find-identity" not in [call.split()[0] for call in calls]


# --- entitlements: validated and normalised before codesign embeds them -------

_FAKE_PLUTIL = """#!/usr/bin/env bash
# Stand-in for macOS `plutil`: log every call; `-convert xml1 -o OUT IN` copies.
printf '%s\\n' "$*" >> "${FAKE_PLUTIL_LOG}"
case "$1" in
  -lint) [ -z "${FAKE_PLUTIL_LINT_FAILS:-}" ] || { echo "not a property list" >&2; exit 1; } ;;
  -convert) cp "$5" "$4" ;;
esac
exit 0
"""


def _with_fake_plutil(tmp_path: Path) -> dict[str, str]:
    bin_dir = tmp_path / "plutil-bin"
    bin_dir.mkdir()
    tool = bin_dir / "plutil"
    tool.write_text(_FAKE_PLUTIL, encoding="utf-8")
    tool.chmod(0o755)
    log_file = tmp_path / "plutil.log"
    log_file.write_text("", encoding="utf-8")
    return {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "FAKE_PLUTIL_LOG": str(log_file),
    }


def test_with_plutil_the_entitlements_are_linted_and_normalised_before_signing(
    layout: Path, tmp_path: Path
) -> None:
    env = _with_fake_plutil(tmp_path)

    result = _rehearse(
        layout,
        APPLE_SIGNING_IDENTITY="Developer ID Application: Example (ABCDE12345)",
        **env,
    )

    assert result.returncode == 0, result.stderr
    out = result.stdout
    source = str(layout / "packaging" / "macos" / "entitlements.plist")
    normalized = str(layout / "dist" / "entitlements.normalized.plist")
    lint = f"plutil -lint {source}"
    convert = f"plutil -convert xml1 -o {normalized} {source}"
    sign = "codesign --force --deep --timestamp --options runtime"
    assert lint in out and convert in out
    assert out.index(lint) < out.index(convert) < out.index(sign)
    # codesign embeds the normalised copy, never the tracked file directly.
    signing_line = next(line for line in out.splitlines() if line.startswith(f"+ {sign}"))
    assert f"--entitlements {normalized}" in out[out.index(sign) :]
    assert source not in signing_line


def test_an_ad_hoc_build_embeds_no_entitlements_so_plutil_is_never_asked(
    layout: Path, tmp_path: Path
) -> None:
    result = _rehearse(layout, **_with_fake_plutil(tmp_path))

    assert result.returncode == 0, result.stderr
    assert "entitlements" not in result.stdout.lower()
    assert "plutil" not in result.stdout


@pytest.mark.skipif(shutil.which("plutil") is not None, reason="this host has a real plutil")
def test_without_plutil_the_entitlements_file_is_used_as_it_is(layout: Path) -> None:
    result = _rehearse(
        layout,
        APPLE_SIGNING_IDENTITY="Developer ID Application: Example (ABCDE12345)",
    )

    assert result.returncode == 0, result.stderr
    source = str(layout / "packaging" / "macos" / "entitlements.plist")
    assert "plutil not found" in result.stdout
    assert f"--entitlements {source}" in result.stdout
    assert "entitlements.normalized.plist" not in result.stdout


def _function_text(name: str) -> str:
    """One function of build.sh, cut out by its own opening line and closing brace."""
    script = BUILD_SH.read_text(encoding="utf-8")
    start = script.index(f"\n{name}() {{\n") + 1
    end = script.index("\n}\n", start) + 3
    return script[start:end]


def _run_prepare(tmp_path: Path, **env: str) -> tuple[subprocess.CompletedProcess[str], Path, Path]:
    """Run build.sh's own prepare_entitlements() for real against a stand-in plutil."""
    source = tmp_path / "entitlements.plist"
    source.write_text("<plist><dict/></plist>\n", encoding="utf-8")
    normalized = tmp_path / "dist" / "entitlements.normalized.plist"
    harness = tmp_path / "prepare.sh"
    harness.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "DRY_RUN=0\n"
        f"DIST_DIR={tmp_path / 'dist'}\n"
        f"ENTITLEMENTS={source}\n"
        f"NORMALIZED_ENTITLEMENTS={normalized}\n"
        'SIGNING_ENTITLEMENTS="${ENTITLEMENTS}"\n'
        "log() { printf '[macos-build] %s\\n' \"$*\"; }\n"
        + _function_text("run")
        + _function_text("prepare_entitlements")
        + 'prepare_entitlements\necho "SIGNING_ENTITLEMENTS=${SIGNING_ENTITLEMENTS}"\n',
        encoding="utf-8",
    )
    clean = {"HOME": str(tmp_path), **_with_fake_plutil(tmp_path), **env}
    result = subprocess.run(
        ["bash", str(harness)],
        capture_output=True,
        text=True,
        timeout=60,
        env=clean,
        check=False,
    )
    return result, source, normalized


def test_the_real_prepare_step_signs_with_a_normalised_copy_and_leaves_the_source_alone(
    tmp_path: Path,
) -> None:
    result, source, normalized = _run_prepare(tmp_path)

    assert result.returncode == 0, result.stderr
    assert f"SIGNING_ENTITLEMENTS={normalized}" in result.stdout
    assert normalized.is_file()
    assert source.read_text(encoding="utf-8") == "<plist><dict/></plist>\n"
    calls = (tmp_path / "plutil.log").read_text(encoding="utf-8").splitlines()
    assert calls == [f"-lint {source}", f"-convert xml1 -o {normalized} {source}"]


def test_a_malformed_entitlements_file_fails_before_any_signing(tmp_path: Path) -> None:
    result, _source, normalized = _run_prepare(tmp_path, FAKE_PLUTIL_LINT_FAILS="1")

    assert result.returncode != 0
    assert "SIGNING_ENTITLEMENTS=" not in result.stdout
    assert not normalized.exists()
    calls = (tmp_path / "plutil.log").read_text(encoding="utf-8").splitlines()
    assert [call.split()[0] for call in calls] == ["-lint"]  # never reached -convert


# --------------------------------------------------------------------- disk image

_FAKE_HDIUTIL = """#!/usr/bin/env bash
# Fails "Resource busy" (or with FAKE_HDIUTIL_ERROR) until the call count
# reaches FAKE_HDIUTIL_OK_AT, then writes the image.
count_file="${FAKE_HDIUTIL_COUNT}"
n=$(( $(cat "$count_file" 2>/dev/null || echo 0) + 1 ))
echo "$n" > "$count_file"
if [ "$n" -lt "${FAKE_HDIUTIL_OK_AT}" ]; then
  echo "hdiutil: create failed - ${FAKE_HDIUTIL_ERROR:-Resource busy}" >&2
  exit 1
fi
for last; do :; done
echo "created: $last"
touch "$last"
"""


def _create_dmg_section() -> str:
    """The create_dmg function of build.sh, cut out by its own markers."""
    script = BUILD_SH.read_text(encoding="utf-8")
    start_marker = "# --- create_dmg (begin) ---"
    end_marker = "# --- create_dmg (end) ---"
    assert start_marker in script and end_marker in script, (
        "build.sh was restructured: update the markers that cut out create_dmg"
    )
    return script[script.index(start_marker) : script.index(end_marker)]


def _run_create_dmg(tmp_path: Path, ok_at: int, error: str = "Resource busy"):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    tool = bin_dir / "hdiutil"
    tool.write_text(_FAKE_HDIUTIL, encoding="utf-8")
    tool.chmod(0o755)
    harness = tmp_path / "harness.sh"
    harness.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "DRY_RUN=0\n"
        "VOLUME_NAME=Dodaios\n"
        "log() { printf '[macos-build] %s\n' \"$*\"; }\n"
        + _create_dmg_section()
        + '\ncreate_dmg "$1" "$2"\necho BUILT\n',
        encoding="utf-8",
    )
    stage = tmp_path / "stage"
    stage.mkdir()
    dmg = tmp_path / "out.dmg"
    count = tmp_path / "count"
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "HOME": str(tmp_path),
        "FAKE_HDIUTIL_COUNT": str(count),
        "FAKE_HDIUTIL_OK_AT": str(ok_at),
        "FAKE_HDIUTIL_ERROR": error,
        "DMG_RETRY_PAUSE_S": "0",
    }
    result = subprocess.run(
        ["bash", str(harness), str(stage), str(dmg)],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        check=False,
    )
    calls = int(count.read_text(encoding="utf-8")) if count.exists() else 0
    return result, calls, dmg


def test_a_busy_hdiutil_is_tried_again_until_the_image_is_built(tmp_path: Path) -> None:
    # The nightly installer build failed once on "hdiutil: create failed - Resource busy".
    result, calls, dmg = _run_create_dmg(tmp_path, ok_at=3)
    assert result.returncode == 0, result.stdout + result.stderr
    assert calls == 3
    assert dmg.exists()
    assert "BUILT" in result.stdout
    assert result.stdout.count("hdiutil is busy") == 2


def test_a_busy_hdiutil_gives_up_after_five_attempts(tmp_path: Path) -> None:
    result, calls, dmg = _run_create_dmg(tmp_path, ok_at=99)
    assert result.returncode != 0
    assert calls == 5
    assert "BUILT" not in result.stdout


def test_any_other_hdiutil_error_stops_the_build_at_once(tmp_path: Path) -> None:
    result, calls, _ = _run_create_dmg(tmp_path, ok_at=99, error="No space left on device")
    assert result.returncode != 0
    assert calls == 1
    assert "No space left on device" in result.stdout
    assert "BUILT" not in result.stdout


def test_the_rehearsal_prints_the_image_command_once(layout: Path) -> None:
    result = _rehearse(layout)
    assert result.returncode == 0, result.stderr
    assert result.stdout.count("+ hdiutil create") == 1


# Stand-in for macOS `security`: the keychain is a file, and the cleanup's
# first call (the search list is put back) says so and takes a moment.
SLOW_SECURITY = """#!/bin/bash
for last in "$@"; do :; done
case "$1" in
  create-keychain) echo keychain > "$last" ;;
  delete-keychain) rm -f "$last" ;;
  find-identity) echo '  1) ABC "Developer ID Application: Test (T1)"' ;;
  list-keychains)
    if [ "$4" != "-s" ]; then echo '    "/login.keychain-db"'
    elif [ -e "$MARKS/freeze" ]; then touch "$MARKS/cleanup"; sleep 0.5; fi ;;
esac
"""

SLOW_PYTHON = """#!/bin/sh
case "$*" in *"-m PyInstaller"*) touch "$MARKS/freeze"; sleep 20 ;; esac
"""


def _wait_for(path: Path, process: subprocess.Popen) -> None:
    deadline = time.monotonic() + 20
    while not path.exists():
        assert process.poll() is None and time.monotonic() < deadline, f"no {path.name}"
        time.sleep(0.01)


def test_a_second_interrupt_still_removes_the_signing_keychain(tmp_path: Path) -> None:
    repo, tools = tmp_path / "repo", tmp_path / "bin"
    scratch, marks = tmp_path / "scratch", tmp_path / "marks"
    for folder in (tools, scratch, marks, repo / "dodaios/ui/web/dist", repo / "docs/examples",
                   repo / "assets/icons"):
        folder.mkdir(parents=True)
    shutil.copytree(REPO_ROOT / "packaging/macos", repo / "packaging/macos")
    (repo / "dodaios/ui/web/dist/index.html").write_text("<html></html>", encoding="utf-8")
    for file in ("jarvis.toml", "docs/examples/dodaios.toml.example"):
        (repo / file).write_text("# defaults\n", encoding="utf-8")
    (repo / "assets/icons/dodaios.icns").write_bytes(b"icns")
    for name, text in (
        ("security", SLOW_SECURITY),
        ("python", SLOW_PYTHON),
        ("uname", '#!/bin/sh\n[ "$1" = -m ] && echo arm64 || echo Darwin\n'),
        ("uuidgen", "#!/bin/sh\necho 1-2-3\n"),
    ):
        (tools / name).write_text(text, encoding="utf-8")
        (tools / name).chmod(0o755)
    build = subprocess.Popen(
        ["bash", str(repo / "packaging/macos/build.sh")],
        env={
            "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(tmp_path),
            "RUNNER_TEMP": str(scratch),
            "MARKS": str(marks),
            "PYTHON": str(tools / "python"),
            "SKIP_FRONTEND": "1",
            "APPLE_CERTIFICATE_P12_BASE64": base64.b64encode(b"dummy").decode(),
            "APPLE_CERTIFICATE_PASSWORD": "dummy",
        },
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_for(marks / "freeze", build)
        assert (scratch / "jarvis-signing.keychain-db").exists()
        os.killpg(build.pid, signal.SIGINT)
        _wait_for(marks / "cleanup", build)
        os.killpg(build.pid, signal.SIGINT)
        build.wait(timeout=20)
    finally:
        if build.poll() is None:
            os.killpg(build.pid, signal.SIGKILL)
            build.wait()
    assert list(scratch.iterdir()) == []
