"""Unit tests for Electron shell runtime discovery, direct ZIP install, and auto-provisioning."""

from __future__ import annotations

import hashlib
import http.server
import os
import socketserver
import stat
import threading
import zipfile
from pathlib import Path

import pytest

from dodaios.ui import electron_runtime as rt


def _make_fake_binary(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\necho v45.6.1\n", encoding="utf-8")
    if os.name != "nt":
        path.chmod(0o755)
    return path


def _build_fake_electron_zip(zip_path: Path, platform_name: str) -> str:
    """Create a realistic Electron ZIP with executable bits and return its SHA-256."""
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if platform_name == "win32":
            rel = "electron.exe"
        elif platform_name == "darwin":
            rel = "Electron.app/Contents/MacOS/Electron"
        else:
            rel = "electron"
        info = zipfile.ZipInfo(rel)
        info.external_attr = (stat.S_IFREG | 0o755) << 16
        zf.writestr(info, b"#!/bin/sh\necho fake-electron\n")
        if os.name != "nt" and platform_name != "win32":
            link_info = zipfile.ZipInfo("electron-link")
            link_info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(link_info, rel.encode("utf-8"))
    return hashlib.sha256(zip_path.read_bytes()).hexdigest()


def _serve_directory(directory: Path):
    class QuietHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(directory), **kwargs)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            del format, args

    httpd = socketserver.TCPServer(("127.0.0.1", 0), QuietHandler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, f"http://127.0.0.1:{port}"


def test_env_var_executable_wins_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    custom = _make_fake_binary(tmp_path / "custom-electron")
    monkeypatch.setenv(rt.BIN_ENV_VAR, str(custom))
    assert rt.find_electron_executable(tmp_path) == custom.resolve()

    # After dodaios.__init__ adopts DODAIOS_* -> JARVIS_*, JARVIS_ELECTRON_BIN must also win.
    monkeypatch.delenv(rt.BIN_ENV_VAR, raising=False)
    monkeypatch.setenv("JARVIS_ELECTRON_BIN", str(custom))
    assert rt.find_electron_executable(tmp_path) == custom.resolve()


def test_managed_data_dir_binary_discovered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(rt.BIN_ENV_VAR, raising=False)
    monkeypatch.delenv("JARVIS_ELECTRON_BIN", raising=False)
    monkeypatch.setattr(rt, "shell_source_dir", lambda: tmp_path / "no-source-shell")
    monkeypatch.setattr(rt.shutil, "which", lambda _name, **_kw: None)

    managed_root = rt.managed_electron_root(tmp_path)
    binary = _make_fake_binary(rt._platform_electron_candidates(managed_root)[0])
    assert rt.find_electron_executable(tmp_path) == binary.resolve()


def test_resolve_desktop_shell_respects_override_and_auto(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(rt.SHELL_ENV_VAR, raising=False)
    monkeypatch.delenv("JARVIS_DESKTOP_SHELL", raising=False)
    monkeypatch.setattr(rt, "find_electron_executable", lambda _d=None, **_kw: None)
    assert rt.resolve_desktop_shell(tmp_path) == "pywebview"

    fake_bin = tmp_path / "electron"
    monkeypatch.setattr(rt, "find_electron_executable", lambda _d=None, **_kw: fake_bin)
    assert rt.resolve_desktop_shell(tmp_path) == "electron"

    monkeypatch.setenv(rt.SHELL_ENV_VAR, "pywebview")
    assert rt.resolve_desktop_shell(tmp_path) == "pywebview"

    monkeypatch.delenv(rt.SHELL_ENV_VAR, raising=False)
    monkeypatch.setenv("JARVIS_DESKTOP_SHELL", "pywebview")
    assert rt.resolve_desktop_shell(tmp_path) == "pywebview"

    monkeypatch.setenv(rt.SHELL_ENV_VAR, "electron")
    assert rt.resolve_desktop_shell(tmp_path) == "electron"


def test_install_snapshot_reports_runtime_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(rt.SHELL_ENV_VAR, raising=False)
    monkeypatch.setattr(rt, "find_electron_executable", lambda _d=None, **_kw: None)
    snap = rt.install_snapshot(tmp_path)
    assert snap["electron_available"] is False
    assert snap["electron_path"] == ""
    assert snap["engine"] == "pywebview"
    assert snap["running"] is False


@pytest.mark.parametrize(
    ("plat", "machine", "expected"),
    [
        ("win32", "AMD64", f"electron-v{rt.ELECTRON_VERSION}-win32-x64.zip"),
        ("win32", "ARM64", f"electron-v{rt.ELECTRON_VERSION}-win32-arm64.zip"),
        ("darwin", "arm64", f"electron-v{rt.ELECTRON_VERSION}-darwin-arm64.zip"),
        ("darwin", "x86_64", f"electron-v{rt.ELECTRON_VERSION}-darwin-x64.zip"),
        ("linux", "x86_64", f"electron-v{rt.ELECTRON_VERSION}-linux-x64.zip"),
        ("linux", "aarch64", f"electron-v{rt.ELECTRON_VERSION}-linux-arm64.zip"),
    ],
)
def test_electron_asset_name_maps_platforms(plat: str, machine: str, expected: str) -> None:
    assert rt._electron_asset_name(plat, machine) == expected


def test_release_url_validation_and_shasums_parsing() -> None:
    assert rt._validated_release_url("https://example.com/v1", "a.zip") == "https://example.com/v1/a.zip"
    assert rt._validated_release_url("http://127.0.0.1:9999", "a.zip") == "http://127.0.0.1:9999/a.zip"
    with pytest.raises(RuntimeError, match="insecure"):
        rt._validated_release_url("http://untrusted.example.com/v1", "a.zip")

    digest = "a" * 64
    shasums = f"{digest} *electron-v45.6.1-win32-x64.zip\n"
    assert rt._parse_shasums256(shasums, "electron-v45.6.1-win32-x64.zip") == digest
    with pytest.raises(RuntimeError, match="SHASUMS256"):
        rt._parse_shasums256(shasums, "electron-v45.6.1-linux-x64.zip")


def test_direct_zip_provisioning_works_without_npm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mirror_dir = tmp_path / "mirror"
    mirror_dir.mkdir()
    data_dir = tmp_path / "data"
    asset_name = rt._electron_asset_name("linux", "x86_64")
    digest = _build_fake_electron_zip(mirror_dir / asset_name, "linux")
    (mirror_dir / "SHASUMS256.txt").write_text(f"{digest} *{asset_name}\n", encoding="utf-8")

    monkeypatch.delenv(rt.BIN_ENV_VAR, raising=False)
    monkeypatch.setattr(rt, "shell_source_dir", lambda: tmp_path / "no-source-shell")
    monkeypatch.setattr(rt.shutil, "which", lambda _name, **_kw: None)
    monkeypatch.setattr(rt, "_npm_executable", lambda: None)

    httpd, base_url = _serve_directory(mirror_dir)
    try:
        exe = rt.ensure_electron_runtime(
            data_dir,
            env={rt.MIRROR_ENV_VAR: base_url},
            platform_name="linux",
            machine="x86_64",
        )
    finally:
        httpd.shutdown()
        httpd.server_close()

    assert exe.is_file()
    assert exe.parent.name == "runtime"
    if os.name != "nt":
        assert bool(exe.stat().st_mode & stat.S_IXUSR)
        assert (exe.parent / "electron-link").is_symlink()
    manifest = (rt.managed_electron_root(data_dir) / "installed.json").read_text(encoding="utf-8")
    assert '"direct-zip"' in manifest


def test_direct_zip_provisioning_rejects_sha256_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mirror_dir = tmp_path / "mirror"
    mirror_dir.mkdir()
    data_dir = tmp_path / "data"
    asset_name = rt._electron_asset_name("linux", "x86_64")
    _build_fake_electron_zip(mirror_dir / asset_name, "linux")
    (mirror_dir / "SHASUMS256.txt").write_text(f"{'0' * 64} *{asset_name}\n", encoding="utf-8")

    monkeypatch.delenv(rt.BIN_ENV_VAR, raising=False)
    monkeypatch.setattr(rt, "shell_source_dir", lambda: tmp_path / "no-source-shell")
    monkeypatch.setattr(rt.shutil, "which", lambda _name, **_kw: None)
    monkeypatch.setattr(rt, "_npm_executable", lambda: None)

    httpd, base_url = _serve_directory(mirror_dir)
    try:
        with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
            rt.ensure_electron_runtime(
                data_dir,
                env={rt.MIRROR_ENV_VAR: base_url},
                platform_name="linux",
                machine="x86_64",
            )
    finally:
        httpd.shutdown()
        httpd.server_close()

    assert not (rt.managed_electron_root(data_dir) / "runtime").exists()


def test_safe_extract_zip_blocks_path_traversal(tmp_path: Path) -> None:
    bad_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../../escaped.txt", b"boom")
    dest = tmp_path / "dest"
    with pytest.raises(RuntimeError, match="path traversal"):
        rt._safe_extract_zip(bad_zip, dest)
    assert not (tmp_path / "escaped.txt").exists()


def test_maybe_auto_provision_guards_and_triggers_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[Path | None] = []
    done = threading.Event()

    def fake_start(d: Path | None = None) -> dict:
        started.append(d)
        done.set()
        return {}

    monkeypatch.setattr(rt, "find_electron_executable", lambda _d=None, **_kw: None)
    monkeypatch.setattr(rt, "start_electron_install", fake_start)
    rt._AUTO_SCHEDULED.clear()

    # Blocked under pytest or opt-out env vars
    assert (
        rt.maybe_auto_provision_electron(tmp_path, delay_s=0.0, env={"PYTEST_CURRENT_TEST": "x"})
        is False
    )
    assert (
        rt.maybe_auto_provision_electron(tmp_path, delay_s=0.0, env={rt.NO_AUTO_ENV_VAR: "1"})
        is False
    )
    assert (
        rt.maybe_auto_provision_electron(
            tmp_path, delay_s=0.0, env={rt.SHELL_ENV_VAR: "pywebview"}
        )
        is False
    )
    assert started == []

    # Schedules cleanly when unblocked, and is idempotent per data_dir
    assert rt.maybe_auto_provision_electron(tmp_path, delay_s=0.0, env={}) is True
    assert rt.maybe_auto_provision_electron(tmp_path, delay_s=0.0, env={}) is False
    assert done.wait(timeout=2.0)
    assert started == [tmp_path]
