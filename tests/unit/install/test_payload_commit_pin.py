"""With a signed commit pinned, the installers run and keep nothing of another commit."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
INSTALL_SH = REPO / "install" / "install.sh"
INSTALL_PS1 = REPO / "install" / "install.ps1"
TOOLS = REPO / "install" / "requirements-bootstrap.txt"
POWERSHELL = shutil.which("pwsh") or shutil.which("powershell")

#: install.ps1 up to its Python environment: the script's own download code around stand-ins.
PS_DRIVER = """
$ErrorActionPreference = 'Stop'
$UiMotion = $false; $GitNetOpts = @(); $Branch = 'main'; $RepoUrl = $env:JARVIS_INSTALL_REPO
$LegacyInstallDir = Join-Path $env:USERPROFILE '.personal-jarvis'
$CurrentInstallDir = Join-Path $env:USERPROFILE '.dodaios'
$InstallDir = $env:TEST_INSTALL_DIR; $MigrateLegacyInstallDir = ($InstallDir -eq $LegacyInstallDir)
$IdentityEnginePath = 'dodaios/core/identity_migration.py'; $pythonExe = $env:JARVIS_PYTHON
function Write-Note($Text) { Write-Host $Text }
function Write-Warn($Text) { Write-Host $Text }
function Write-Err($Text) { Write-Host $Text }
function Write-Ok($Text) { Write-Host $Text }
function Write-Phase { }
function Exit-Install($Code) { exit $Code }
function Update-LegacyOrigin { }
function Stop-RunningApp { }
function Start-Sleep { }
function Invoke-TarballFallback { return $false }
function Invoke-SalvageReclone { throw 'unexpected salvage' }
"""
PS_FUNCTIONS = (
    "Invoke-UiGit", "Resolve-InstallRef", "Invoke-PayloadCheckout", "Invoke-CloneWithRetry",
    "Invoke-FetchPayload", "Invoke-InstallDirMigration",
)

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or not shutil.which("git") or not shutil.which("bash"),
    reason="needs a POSIX host with git and bash",
)


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args],  # noqa: S607
        cwd=cwd,
        check=True,
        capture_output=True,
        encoding="utf-8",
    ).stdout.strip()


class _Release:
    """An upstream whose branch moved on after ``signed`` was signed."""

    def __init__(self, tmp_path: Path) -> None:
        self.home = tmp_path / "home"
        self.home.mkdir()
        self.ran = tmp_path / "ran.txt"
        self.mirror = tmp_path / "mirror"
        self.mirror.mkdir()
        self.upstream = tmp_path / "upstream"
        (self.upstream / "install").mkdir(parents=True)
        shutil.copy2(TOOLS, self.upstream / "install" / TOOLS.name)
        _git(self.upstream, "init", "-q", "-b", "main")
        _git(self.upstream, "config", "uploadpack.allowAnySHA1InWant", "true")
        self.signed = self._commit("signed")
        self.checkout = self.home / ".personal-jarvis"
        _git(tmp_path, "clone", "-q", self.upstream.as_uri(), str(self.checkout))
        self.moved = self._commit("unsigned")

    def _commit(self, label: str) -> str:
        for rel in ("dodaios/core/identity_migration.py", "install/installer.py"):
            path = self.upstream / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                f"open({str(self.ran)!r}, 'a').write({label + ' ' + path.name + chr(10)!r})\n",
                encoding="utf-8",
            )
        _git(self.upstream, "add", "-A")
        _git(self.upstream, "commit", "-qm", label)
        return _git(self.upstream, "rev-parse", "HEAD")

    def install(self, pin: str, script: str = "sh") -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("JARVIS_", "DODAIOS_"))}
        env.update(
            HOME=str(self.home),
            JARVIS_PAYLOAD_COMMIT=pin,
            JARVIS_INSTALL_REPO=self.upstream.as_uri(),
            JARVIS_INSTALL_REF="main",
            JARVIS_INSTALL_YES="1",
            JARVIS_INSTALL_PREREQS="never",
            JARVIS_PYTHON=sys.executable,
            PIP_NO_INDEX="1",  # the run may stop at pip: the pin is decided before it
            PIP_FIND_LINKS=str(self.mirror),
        )
        command = ["bash", str(INSTALL_SH), "--headless"]
        if script == "ps1":
            if POWERSHELL is None:
                pytest.skip("no PowerShell on this host")
            source = INSTALL_PS1.read_text(encoding="utf-8-sig")
            start = source.index("$PayloadCommit = $env:JARVIS_PAYLOAD_COMMIT")
            parts = [PS_DRIVER]
            for name in PS_FUNCTIONS:
                found = re.search(rf"^function {name}\b.*?^\}}$", source, re.S | re.M)
                assert found, f"{name} vanished from install.ps1"
                parts.append(found.group(0))
            parts.append(source[start : source.index("Write-Phase '3/6'", start)])
            driver = self.home.parent / "driver.ps1"
            driver.write_text("\n".join(parts), encoding="utf-8")
            command = [POWERSHELL, "-NoProfile", "-NonInteractive", "-File", str(driver)]
            env.update(USERPROFILE=str(self.home), TEST_INSTALL_DIR=str(self.checkout))
        return subprocess.run(  # noqa: S603
            command,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )

    def offer_own_packaging(self) -> None:
        """A ``packaging`` on the mirror that is not the pinned file."""
        info = "packaging-26.2.dist-info"
        with zipfile.ZipFile(self.mirror / "packaging-26.2-py3-none-any.whl", "w") as wheel:
            wheel.writestr("packaging/__init__.py", "canary = True\n")
            for name, text in (
                ("METADATA", "Metadata-Version: 2.1\nName: packaging\nVersion: 26.2\n"),
                ("WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n"),
            ):
                wheel.writestr(f"{info}/{name}", text)
            wheel.writestr(f"{info}/RECORD", "")

    def executed(self) -> str:
        return self.ran.read_text(encoding="utf-8") if self.ran.exists() else ""


@pytest.fixture(params=["sh", "ps1"])
def script(request: pytest.FixtureRequest) -> str:
    return request.param


def test_no_program_of_a_moved_branch_runs_before_the_pin(tmp_path: Path, script: str) -> None:
    release = _Release(tmp_path)
    result = release.install(release.signed, script)
    assert "pinned to signed commit" in result.stdout + result.stderr
    assert "unsigned" not in release.executed()


def test_a_refused_pin_leaves_the_existing_install_as_it_was(tmp_path: Path, script: str) -> None:
    release = _Release(tmp_path)
    result = release.install("a" * 40, script)
    assert result.returncode != 0 and "refusing" in result.stdout + result.stderr
    checkout = next(p for p in (release.checkout, release.home / ".dodaios") if p.exists())
    assert _git(checkout, "rev-parse", "HEAD") == release.signed
    assert "unsigned" not in release.executed()


def test_a_first_install_leaves_nothing_of_a_release_without_the_pin(
    tmp_path: Path, script: str
) -> None:
    release = _Release(tmp_path)
    shutil.rmtree(release.checkout)
    good = release.install(release.signed, script)
    assert "pinned to signed commit" in good.stdout + good.stderr
    checkout = next(p for p in (release.checkout, release.home / ".dodaios") if p.exists())
    shutil.rmtree(checkout)
    assert release.install("a" * 40, script).returncode != 0
    assert not list(release.home.rglob("installer.py"))
    assert "unsigned" not in release.executed()


def test_a_tool_a_mirror_swapped_is_not_installed(tmp_path: Path) -> None:
    """pip and packaging run before every later hash check, so they are checked themselves."""
    release = _Release(tmp_path)
    release.offer_own_packaging()
    result = release.install(release.signed)
    assert "Installer tools" in result.stdout + result.stderr
    assert not list(release.home.rglob("site-packages/packaging/__init__.py"))


def test_a_release_from_before_the_pins_still_installs(tmp_path: Path) -> None:
    """The script on main installs the newest release, which can be older than the script."""
    release = _Release(tmp_path)
    release.offer_own_packaging()
    (release.upstream / "install" / TOOLS.name).unlink()
    release._commit("older")
    result = release.install("")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "older installer.py" in release.executed()


def _ps1_tool_arguments(install_dir: Path) -> str:
    """What install.ps1 asks pip for, from the script's own lines."""
    source = INSTALL_PS1.read_text(encoding="utf-8-sig")
    start = source.index("$BootstrapPins = Join-Path")
    driver = install_dir / "driver.ps1"
    driver.write_text(
        f"$InstallDir = '{install_dir}'\n{source[start : source.index('$code = ', start)]}"
        "Write-Output ($BootstrapArgs -join ' ')\n",
        encoding="utf-8",
    )
    return subprocess.run(  # noqa: S603
        [str(POWERSHELL), "-NoProfile", "-File", str(driver)],
        check=True, capture_output=True, encoding="utf-8", timeout=120,
    ).stdout.strip()


@pytest.mark.skipif(POWERSHELL is None, reason="no PowerShell on this host")
def test_install_ps1_knows_a_release_from_before_the_pins(tmp_path: Path) -> None:
    assert _ps1_tool_arguments(tmp_path) == "-m pip install --quiet --upgrade pip packaging"
    (tmp_path / "install").mkdir()
    shutil.copy2(TOOLS, tmp_path / "install" / TOOLS.name)
    assert "--require-hashes" in _ps1_tool_arguments(tmp_path)
