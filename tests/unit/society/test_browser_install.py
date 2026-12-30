"""Managed installation failures must preserve the previously verified runtime."""

import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from dodaios.society.browser import install


@pytest.fixture
def installer(monkeypatch, tmp_path):
    root = install.install_root(tmp_path)
    launches = []
    failure = {"stage": ""}

    def run(cmd, **kwargs):
        if "venv" in cmd:
            runtime = Path(cmd[-1])
            executable = runtime / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            executable.parent.mkdir(parents=True)
            executable.write_bytes(b"test runtime")
            launches.append(runtime)
        if failure["stage"] and failure["stage"] in cmd:
            raise RuntimeError("Interrupted test download")
        if "--probe" in cmd:
            binary = root / "browsers" / "chrome"
            binary.parent.mkdir(exist_ok=True)
            binary.write_bytes(b"test browser")
            return json.dumps(
                {
                    "kind": "probe",
                    "ok": True,
                    "executable": str(binary),
                    "version": "test",
                    "packages": [{"name": "test", "license": "MIT"}],
                }
            )
        return ""

    from dodaios.society.browser import bootstrap

    monkeypatch.setattr(install, "_run", run)
    # A host that is not 3.12 builds the runtime through uv; never download it.
    monkeypatch.setattr(bootstrap, "ensure_uv", lambda _root: "uv")
    monkeypatch.setattr(install, "managed_python_request", lambda *_: "3.12")
    monkeypatch.setattr(install.sys, "frozen", False, raising=False)
    yield tmp_path, root, launches, failure
    install._reset_for_tests()


@pytest.mark.parametrize(
    ("request_", "version", "frozen", "reuse"),
    [
        ("3.12", (3, 12), False, True),
        ("3.12", (3, 11), False, False),
        ("3.12", (3, 13), False, False),
        ("3.12", (3, 12), True, False),
        ("3.13", (3, 13), False, True),
        ("cpython-3.12-windows-x86_64-none", (3, 12), False, False),
        ("", (3, 12), False, False),
    ],
)
def test_host_python_is_reused_only_for_the_exact_requested_minor(request_, version, frozen, reuse):
    assert install.host_matches_managed_python(request_, version, frozen=frozen) is reuse


def _host_minor(offset: int = 0) -> str:
    return f"{sys.version_info[0]}.{sys.version_info[1] + offset}"


@pytest.mark.parametrize(("offset", "via_uv"), [(0, False), (1, True), (-1, True)])
def test_installer_builds_from_host_only_when_its_minor_matches(
    installer, monkeypatch, offset, via_uv
):
    data, _, _, _ = installer
    request = _host_minor(offset)
    monkeypatch.setattr(install, "managed_python_request", lambda *_: request)
    seen = []
    original = install._run

    def run(cmd, **kwargs):
        seen.append(cmd)
        return original(cmd, **kwargs)

    monkeypatch.setattr(install, "_run", run)
    install.ensure_installed(data)
    venv = next(cmd for cmd in seen if "venv" in cmd)
    if via_uv:
        assert venv[:4] == ["uv", "venv", "--python", request]
    else:
        assert venv[:3] == [sys.executable, "-m", "venv"]


@pytest.mark.parametrize("stage", ["ensurepip", "pip", "playwright", "--probe"])
def test_failed_repair_keeps_the_verified_environment(installer, stage):
    data, root, launches, failure = installer
    install.ensure_installed(data)
    original = (root / "installed.json").read_bytes()
    previous_python = install.venv_python(data)
    failure["stage"] = stage
    with pytest.raises(RuntimeError, match="Interrupted"):
        install.ensure_installed(data, repair=True)
    assert (root / "installed.json").read_bytes() == original
    assert install.venv_python(data) == previous_python
    assert install.is_installed(data)
    assert install.snapshot(data)["retry_at"] > 0
    failure["stage"] = ""
    install.ensure_installed(data, repair=True)
    assert install.venv_python(data) != previous_python
    assert previous_python.is_file()
    assert install.is_installed(data)


def test_simultaneous_installers_promote_only_one_runtime(installer):
    data, root, launches, _ = installer
    with ThreadPoolExecutor(max_workers=2) as workers:
        outcomes = list(workers.map(install.ensure_installed, [data, data]))
    assert all(row["installed"] for row in outcomes)
    assert len(launches) == 1


def test_missing_binary_and_corrupt_marker_trigger_repair(installer):
    data, root, launches, _ = installer
    install.ensure_installed(data)
    install.browser_executable(data).unlink()
    assert not install.is_installed(data)
    install.ensure_installed(data)
    assert install.is_installed(data)
    (root / "installed.json").write_text("{partial", encoding="utf-8")
    assert not install.is_installed(data)
    install.ensure_installed(data)
    assert install.is_installed(data)
    assert len(launches) == 3


def _calls(monkeypatch):
    """Pretend to be Linux and record every command the installer runs."""
    from dodaios.society.browser import bootstrap

    monkeypatch.setattr(install.sys, "platform", "linux")
    monkeypatch.setattr(bootstrap, "ensure_uv", lambda _root: Path("uv"))
    seen = []
    original = install._run

    def run(cmd, **kwargs):
        seen.append(cmd)
        return original(cmd, **kwargs)

    monkeypatch.setattr(install, "_run", run)
    return seen


def test_system_deps_install_when_root_or_passwordless_sudo(installer, monkeypatch):
    data, _, _, _ = installer
    monkeypatch.setattr(install, "_system_deps_installable", lambda: True)
    seen = _calls(monkeypatch)
    install.ensure_installed(data, system_dependencies=True)
    assert any("install-deps" in cmd for cmd in seen)


def test_system_deps_skipped_without_passwordless_sudo(installer, monkeypatch):
    data, _, _, _ = installer
    monkeypatch.setattr(install, "_system_deps_installable", lambda: False)
    seen = _calls(monkeypatch)
    install.ensure_installed(data, system_dependencies=True)
    assert not any("install-deps" in cmd for cmd in seen)
    assert install.is_installed(data)


def test_skipped_system_deps_explain_the_fix_when_the_browser_fails(installer, monkeypatch):
    data, _, _, failure = installer
    monkeypatch.setattr(install, "_system_deps_installable", lambda: False)
    _calls(monkeypatch)
    failure["stage"] = "--probe"
    with pytest.raises(RuntimeError, match="sudo .* -m playwright install-deps chromium"):
        install.ensure_installed(data, system_dependencies=True)


def test_lock_identity_survives_platform_line_endings(installer, monkeypatch, tmp_path):
    data, root, _, _ = installer
    install.ensure_installed(data)
    original = install.requirements_path().read_bytes().replace(b"\r\n", b"\n")
    copy = tmp_path / "requirements.lock"
    copy.write_bytes(original.replace(b"\n", b"\r\n"))
    monkeypatch.setattr(install, "requirements_path", lambda: copy)
    assert install.is_installed(data)
    copy.write_bytes(original + b"# changed dependency manifest\n")
    assert not install.is_installed(data)


@pytest.mark.skipif(os.name == "nt", reason="the made-up wheel is a POSIX one")
@pytest.mark.parametrize("system", ["linux", "darwin"])
def test_uv_is_checked_against_a_shipped_hash_not_the_index_answer(tmp_path, monkeypatch, system):
    import hashlib
    import io
    import zipfile

    from dodaios.society.browser import bootstrap

    blob = io.BytesIO()
    with zipfile.ZipFile(blob, "w") as wheel:
        wheel.writestr(f"uv-{bootstrap.UV_VERSION}.data/scripts/uv", "#!/bin/sh\nexit 1\n")
    data = blob.getvalue()
    vouched = {"sha256": hashlib.sha256(data).hexdigest()}
    names = ("manylinux_2_17_x86_64.manylinux2014_x86_64", "macosx_10_12_x86_64")
    answer = {"urls": [
        {"filename": f"uv-{bootstrap.UV_VERSION}-py3-none-{name}.whl", "digests": vouched,
         "url": "https://files.pythonhosted.org/packages/uv.whl"} for name in names
    ]}
    monkeypatch.setattr(bootstrap.sys, "platform", system)
    monkeypatch.setattr(bootstrap.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(bootstrap.shutil, "which", lambda _name: None)
    monkeypatch.setattr(
        bootstrap.urllib.request, "urlopen",
        lambda url, timeout=0: io.BytesIO(
            json.dumps(answer).encode() if str(url).endswith("/json") else data),
    )
    with pytest.raises(RuntimeError):
        bootstrap.ensure_uv(tmp_path / "bootstrap")
    assert not (tmp_path / "bootstrap" / "uv").exists()
    # The same download, once the app was built with its hash.
    monkeypatch.setattr(
        bootstrap, "UV_WHEELS", dict.fromkeys(bootstrap.UV_WHEELS, vouched["sha256"])
    )
    assert Path(bootstrap.ensure_uv(tmp_path / "bootstrap")).is_file()


def test_every_pip_step_takes_only_wheels_with_a_shipped_hash(installer, monkeypatch):
    data_dir, *_ = installer
    fake_run, steps = install._run, []

    def run(cmd, **kwargs):
        steps.append([str(part) for part in cmd])
        return fake_run(cmd, **kwargs)

    monkeypatch.setattr(install, "_run", run)
    install.ensure_installed(data_dir)
    pips = [cmd for cmd in steps if cmd[1:4] == ["-m", "pip", "install"]]
    assert len(pips) == 2
    for cmd in pips:
        assert "--require-hashes" in cmd and "--only-binary=:all:" in cmd
