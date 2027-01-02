"""The native Canopy action uses only pinned, local, non-executed bytes."""

from __future__ import annotations

import asyncio
import hashlib
import os
import socket
import stat
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.core import peer_owner
from dodaios.platform import open_path, user_dirs
from dodaios.ui.web import (
    canopy_download,
    canopy_start,
    canopy_unix,
    canopy_update,
    downloads_routes,
    missions_auth,
    surface_security,
)

pytestmark = pytest.mark.no_auto_web_auth

_PATH = "/api/downloads/canopy"
_ORIGIN = "http://127.0.0.1:47821"
_SETUP = "Canopy-Setup.exe"
_BYTES = b"Fake offline installer for isolated tests"


def test_desktop_and_station_pin_identical_resources_in_digest_order() -> None:
    from canopy.station import PAGES

    assert canopy_start._PAGES == PAGES


@pytest.fixture
def installed(source: Path, monkeypatch: pytest.MonkeyPatch) -> list[tuple]:
    root = source.parent
    (root / "Portal").mkdir()
    (root / ".canopy-station").write_bytes(b"dodaios-canopy")
    rows = []
    for name in canopy_start._FILES:
        body = b"Test release " + name.encode("ascii")
        (root / name).write_bytes(body)
        rows.append(name + " " + hashlib.sha256(body).hexdigest())
    pin = hashlib.sha256("\n".join(rows).encode("ascii")).hexdigest()
    monkeypatch.setattr(canopy_start, "CANOPY_ACTIVE_SHA256", pin)
    monkeypatch.setattr(canopy_start, "_process", None)
    monkeypatch.setattr(canopy_start, "_answers", lambda: False)
    calls = []

    def spawn(args: list[str], **kwargs: object) -> object:
        with pytest.raises(RuntimeError, match="no running event loop"):
            asyncio.get_running_loop()
        calls.append((args, kwargs))
        return SimpleNamespace(poll=lambda: None)

    monkeypatch.setattr(
        canopy_start,
        "subprocess",
        SimpleNamespace(Popen=spawn, DEVNULL=canopy_start.subprocess.DEVNULL),
    )
    return calls


def test_starts_only_the_current_installed_station(
    installed: list[tuple],
    source: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _client()
    start = _PATH + "/start"
    monkeypatch.setenv("CANOPY_TEST_PRIVATE", "excluded")
    assert client.get(start).status_code == 405
    assert _client(native=False).post(start).status_code == 404
    assert _client(peer="192.0.2.1").post(start).status_code == 403
    assert client.post(start, headers={"origin": "http://localhost:7820"}).status_code == 403
    assert client.post(start, headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert client.post(start, headers={"via": "1.1 tunnel"}).status_code == 403
    assert client.post(start, json={"argument": "untrusted"}).status_code == 400
    assert client.post(start + "?url=untrusted").status_code == 400
    with monkeypatch.context() as m:
        m.setattr(downloads_routes, "detect_platform", lambda: "unsupported")
        assert client.post(start).status_code == 404
    assert not installed
    response = client.post(start)
    assert response.status_code == 200 and response.json() == {"started": True}
    assert response.headers["cache-control"] == "no-store"
    assert client.post(start).status_code == 200
    assert len(installed) == 1
    args, kwargs = installed[0]
    assert args == [str(source.parent / "Canopy-Station.exe"), "--no-open"]
    assert kwargs["creationflags"] == canopy_start.NO_WINDOW_CREATIONFLAGS
    assert "CANOPY_TEST_PRIVATE" not in kwargs["env"]
    assert "PYTHONPATH" not in kwargs["env"]
    assert kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
    assert kwargs["env"]["CANOPY_ARRIVAL"] == "1"
    assert kwargs["cwd"] == source.parent
    assert "shell" not in kwargs
    assert not user_dirs.downloads_dir().exists()


def test_joins_a_station_that_outlived_the_app(
    installed: list[tuple], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.undo()
    monkeypatch.setattr(canopy_start, "_process", None)
    with socket.create_server(("127.0.0.1", 0)) as station:
        monkeypatch.setattr(canopy_start, "_PORT", station.getsockname()[1])
        canopy_start.start_installed_studio("win32")
    assert not installed
    assert not canopy_start._answers()


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_starts_only_the_system_package_on_unix(
    installed: list[tuple], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str,
) -> None:
    root = tmp_path / "system"
    launcher = canopy_unix.INSTALLATIONS[platform][1]
    program = root / launcher
    program.parent.mkdir(parents=True)
    program.write_bytes(b"native launcher")
    program.chmod(0o755)
    library = program.parent / "library"
    library.write_bytes(b"original")
    (root / "Station").mkdir()
    (root / "Station/package.json").write_bytes(b"inventory")
    pin = canopy_unix.station_digest(root, launcher, installed=False)
    (root / canopy_unix.RECEIPT).write_text(pin + "\n", encoding="ascii", newline="\n")
    monkeypatch.setattr(downloads_routes, "detect_platform", lambda: platform)
    monkeypatch.setitem(canopy_unix.INSTALLATIONS, platform, (root, launcher))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("DISPLAY", ":1")
    monkeypatch.setenv("LD_PRELOAD", "private")
    monkeypatch.setenv("CANOPY_TEST_PRIVATE", "excluded")
    client = _client()
    start = _PATH + "/start"
    assert _client(native=False).post(start).status_code == 404
    assert _client(peer="192.0.2.1").post(start).status_code == 403
    assert client.post(start, headers={"via": "1.1 tunnel"}).status_code == 403
    assert client.post(start + "?url=other").status_code == 400
    assert client.post(start, json={"argument": "untrusted"}).status_code == 400
    assert client.post(_PATH).status_code == 404
    checked = []
    monkeypatch.setattr(canopy_unix, "_managed", checked.append)
    library.write_bytes(b"changed")
    assert client.post(start).status_code == 409
    assert not installed
    library.write_bytes(b"original")
    assert client.post(start).json() == {"started": True}
    assert client.post(start).status_code == 200
    assert {root, root / canopy_unix.RECEIPT, program, library}.issubset(checked)
    assert len(installed) == 1
    args, kwargs = installed[0]
    assert args == [str(program), "--no-open"]
    assert kwargs["cwd"] == program.parent
    assert kwargs["env"]["HOME"] == str(tmp_path)
    assert kwargs["env"]["DISPLAY"] == ":1"
    assert not {"LD_PRELOAD", "PYTHONPATH", "CANOPY_TEST_PRIVATE"}.intersection(kwargs["env"])
    assert "shell" not in kwargs


@pytest.mark.parametrize("owner,mode", [(501, 0o755), (0, 0o775), (0, 0o777), (0, stat.S_IFLNK)])
def test_unix_rejects_unmanaged_components(owner: int, mode: int) -> None:
    path = SimpleNamespace(lstat=lambda: SimpleNamespace(st_uid=owner, st_mode=mode))
    with pytest.raises(ValueError):
        canopy_unix._managed(path)


@pytest.mark.parametrize(
    "relative",
    [
        ".canopy-station",
        "Canopy-Station.exe",
        "Portal/index.html",
        "Portal/redwood.jpg",
        "package.json",
        "Portal/extra.js",
        "Portal/extra.jpg",
        "extra.dll",
    ],
)
def test_refuses_unrecognized_installed_components(
    installed: list[tuple], source: Path, caplog: pytest.LogCaptureFixture, relative: str
) -> None:
    (source.parent / relative).write_bytes(b"Altered")
    result = _client().post(_PATH + "/start")
    assert result.status_code == 409
    assert not installed
    assert str(source.parent) not in caplog.text


def test_start_rejects_linked_station_even_if_bytes_match(
    installed: list[tuple], source: Path
) -> None:
    os.link(source.parent / "Canopy-Station.exe", source.parent.parent / "linked")
    assert _client().post(_PATH + "/start").status_code == 409
    assert not installed


@pytest.mark.parametrize(
    "release",
    [
        "_ARRIVAL_SHA256",
        "_SHADERS_SHA256",
        "_ESTUARY_SHA256",
        "_STUDIO_SHA256",
        "_KESTREL_SHA256",
        "_KESTREL_UHD_SHA256",
        "_QUALITY_SHA256",
        "_VISTA_SHA256",
        "_HORIZON_SHA256",
        "_KESTREL_FLIGHT_SHA256",
        "_KESTREL_INTERIOR_SHA256",
        "_KESTREL_060_SHA256",
        "_DESKS_SHA256",
    ],
)
def test_earlier_station_keeps_its_own_game_inventory(
    installed: list[tuple], source: Path, monkeypatch: pytest.MonkeyPatch, release: str,
) -> None:
    monkeypatch.setattr(canopy_start, release, canopy_start.CANOPY_ACTIVE_SHA256)
    monkeypatch.setattr(canopy_start, "CANOPY_ACTIVE_SHA256", "0" * 64)
    assert _client().post(_PATH + "/start").status_code == 200
    monkeypatch.setattr(canopy_start, "_process", None)
    (source.parent / "package.json").write_bytes(b"Inventory from another build")
    assert _client().post(_PATH + "/start").status_code == 409
    assert len(installed) == 1


def test_previous_pinned_release_still_opens_but_mixed_files_do_not(
    installed: list[tuple], source: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    artwork = source.parent / "Portal" / "redwood.jpg"
    saved = artwork.read_bytes()
    artwork.unlink()
    assert _client().post(_PATH + "/start").status_code == 409
    assert not installed
    rows = [
        name + " " + hashlib.sha256((source.parent / name).read_bytes()).hexdigest()
        for name in canopy_start._FILES
        if name != "Portal/redwood.jpg"
    ]
    old = hashlib.sha256("\n".join(rows).encode("ascii")).hexdigest()
    monkeypatch.setattr(canopy_start, "_PREVIOUS_STATIONS", {old})
    monkeypatch.setattr(canopy_start, "CANOPY_ACTIVE_SHA256", "0" * 64)
    assert _client().post(_PATH + "/start").status_code == 200
    assert len(installed) == 1
    monkeypatch.setattr(canopy_start, "_process", None)
    artwork.write_bytes(saved)
    assert _client().post(_PATH + "/start").status_code == 409
    assert len(installed) == 1
    artwork.unlink()
    (source.parent / "Portal" / "canopy.js").write_bytes(b"Files from another build")
    assert _client().post(_PATH + "/start").status_code == 409
    assert len(installed) == 1


def test_update_is_a_local_desktop_action_and_reports_its_outcome(
    source: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    update = _PATH + "/update"
    outcome: list[object] = ["updated", ValueError("Unverified campus package")]

    def run() -> str:
        result = outcome.pop(0)
        if isinstance(result, Exception):
            raise result
        return str(result)

    monkeypatch.setattr(canopy_update, "update_installed_studio", run)
    assert _client(native=False).post(update).status_code == 404
    assert _client(peer="192.0.2.1").post(update).status_code == 403
    assert _client().post(update, json={"path": "untrusted"}).status_code == 400
    assert len(outcome) == 2
    reply = _client().post(update)
    assert reply.status_code == 200 and reply.json() == {"state": "updated"}
    assert _client().post(update).status_code == 409


def test_missing_application_never_runs_setup(installed: list[tuple], source: Path) -> None:
    (source.parent / "Canopy-Station.exe").unlink()
    assert _client().post(_PATH + "/start").status_code == 409
    assert not installed


@pytest.fixture
def source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    local = tmp_path / "Local"
    setup = local / "Dodaios" / "Canopy" / "Station" / _SETUP
    setup.parent.mkdir(parents=True)
    setup.write_bytes(_BYTES)
    monkeypatch.setattr(canopy_download, "CANOPY_SETUP_SIZE", len(_BYTES))
    monkeypatch.setattr(canopy_download, "CANOPY_SETUP_SHA256", hashlib.sha256(_BYTES).hexdigest())
    monkeypatch.setattr(downloads_routes, "detect_platform", lambda: "win32")
    monkeypatch.setattr(user_dirs, "real_local_app_data", lambda: str(local))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "wrong-root"))
    monkeypatch.setattr(user_dirs, "downloads_dir", lambda: tmp_path / "Downloads")
    monkeypatch.setattr(surface_security, "browser_login_required", lambda: False)
    monkeypatch.setattr(open_path, "open_file", lambda path: pytest.fail("Installer launched"))
    monkeypatch.setattr(
        open_path, "reveal_in_folder", lambda path: pytest.fail("Unexpected reveal")
    )
    return setup


def _client(*, native: bool = True, peer: str = "127.0.0.1", secure: bool = False) -> TestClient:
    app = FastAPI()
    app.state.native_file_actions = native
    app.include_router(downloads_routes.router)
    if secure:
        app.add_middleware(surface_security.SurfaceSecurity)
    return TestClient(
        app,
        base_url=_ORIGIN,
        client=(peer, 45000),
        headers={"origin": _ORIGIN, "sec-fetch-site": "same-origin"},
    )


def test_offline_package_is_available_before_installation(source: Path) -> None:
    root = source.parents[2]
    cached = root / "Packages" / "Canopy" / canopy_download.CANOPY_SETUP_SHA256 / _SETUP
    cached.parent.mkdir(parents=True)
    source.rename(cached)
    source.parent.rmdir()
    result = _client().post(_PATH)
    assert result.status_code == 200 and not source.parent.exists()
    assert Path(result.json()["saved_path"]).read_bytes() == _BYTES
    assert cached.read_bytes() == _BYTES


def test_quality_update_is_bound_to_its_own_installer_bytes(
    source: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    update = b"Second test installer"
    pin = (len(update), hashlib.sha256(update).hexdigest())
    monkeypatch.setattr(canopy_download, "_QUALITY_SETUP", pin)
    source.write_bytes(b"X" * len(update))
    assert _client().post(_PATH).status_code == 409
    source.write_bytes(update)
    result = _client().post(_PATH)
    assert result.status_code == 200
    assert Path(result.json()["saved_path"]).read_bytes() == update


@pytest.mark.parametrize("cache", [False, True])
def test_current_graphics_package_wins_over_a_verified_older_download(
    source: Path, monkeypatch: pytest.MonkeyPatch, cache: bool
) -> None:
    older = b"Previous station"
    pin = (len(older), hashlib.sha256(older).hexdigest())
    monkeypatch.setattr(canopy_download, "_HORIZON_SETUP", pin)
    if cache:
        cached = source.parents[2] / "Packages" / "Canopy" / canopy_download.CANOPY_SETUP_SHA256
        cached.mkdir(parents=True)
        source.rename(cached / _SETUP)
    folder = user_dirs.downloads_dir()
    folder.mkdir()
    previous = folder / _SETUP
    previous.write_bytes(older)
    result = _client().post(_PATH)
    assert result.status_code == 200
    assert Path(result.json()["saved_path"]).read_bytes() == _BYTES
    assert previous.read_bytes() == older
    assert _client().post(_PATH).json() == result.json()


def test_previous_package_is_valid_offline_but_cannot_replace_the_current_cache(
    source: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    older = b"Previous station"
    pin = (len(older), hashlib.sha256(older).hexdigest())
    monkeypatch.setattr(canopy_download, "_HORIZON_SETUP", pin)
    source.write_bytes(older)
    result = _client().post(_PATH)
    assert result.status_code == 200
    source.unlink()
    assert _client().post(_PATH).json() == result.json()
    cached = source.parents[2] / "Packages" / "Canopy" / canopy_download.CANOPY_SETUP_SHA256
    cached.mkdir(parents=True)
    (cached / _SETUP).write_bytes(older)
    assert _client().post(_PATH).status_code == 409


def test_damaged_offline_package_is_never_published(source: Path) -> None:
    root = source.parents[2]
    cached = root / "Packages" / "Canopy" / canopy_download.CANOPY_SETUP_SHA256 / _SETUP
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b"X" * len(_BYTES))
    assert _client().post(_PATH).status_code == 409
    assert not list(user_dirs.downloads_dir().glob("*"))


def test_saves_off_event_loop_and_reuses_verified_copy(
    source: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    save = canopy_download.save_verified_installer

    def checked_save() -> Path:
        with pytest.raises(RuntimeError, match="no running event loop"):
            asyncio.get_running_loop()
        return save()

    monkeypatch.setattr(canopy_download, "save_verified_installer", checked_save)
    client = _client()
    target = user_dirs.downloads_dir() / _SETUP
    result = client.post(_PATH)
    assert result.status_code == 200, result.text
    assert result.headers["cache-control"] == "no-store"
    assert result.json() == {"saved_path": str(target)}
    assert target.read_bytes() == source.read_bytes() == _BYTES
    source.unlink()
    assert client.post(_PATH).json() == result.json()
    assert list(target.parent.iterdir()) == [target]
    assert str(target.parent) not in caplog.text


@pytest.mark.parametrize("platform,native", [("linux", True), ("darwin", True), ("win32", False)])
def test_requires_native_windows(
    source: Path, monkeypatch: pytest.MonkeyPatch, platform: str, native: bool
) -> None:
    monkeypatch.setattr(downloads_routes, "detect_platform", lambda: platform)
    assert _client(native=native).post(_PATH).status_code == 404
    assert not user_dirs.downloads_dir().exists()


@pytest.mark.parametrize(
    "headers",
    [
        {"host": "192.0.2.1:47821", "origin": "http://192.0.2.1:47821"},
        {"origin": "http://127.0.0.1:7820"},
        {"origin": "http://localhost:47821"},
        {"origin": "null"},
        {"authorization": "Bearer example"},
        {"sec-fetch-site": "same-site"},
        {"sec-fetch-site": "cross-site"},
        {"forwarded": "for=192.0.2.1"},
        {"x-forwarded-for": "192.0.2.1"},
        {"x-forwarded-proto": "https"},
        {"via": "1.1 tunnel"},
        {"cf-connecting-ip": "192.0.2.1"},
    ],
)
def test_rejects_foreign_or_relayed_clicks(source: Path, headers: dict[str, str]) -> None:
    assert _client().post(_PATH, headers=headers).status_code == 403
    assert not user_dirs.downloads_dir().exists()


def test_requires_local_peer_and_origin(source: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _client(peer="192.0.2.1").post(_PATH).status_code == 403
    for header in ("origin", "sec-fetch-site"):
        client = _client()
        del client.headers[header]
        assert client.post(_PATH).status_code == 403
    monkeypatch.setattr(peer_owner, "peer_is_local_user", lambda scope: False)
    assert _client().post(_PATH).status_code == 403
    assert not user_dirs.downloads_dir().exists()


def test_browser_lock_still_requires_a_session(
    source: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(surface_security, "browser_login_required", lambda: True)
    client = _client(secure=True)
    assert client.post(_PATH).status_code == 401
    assert not user_dirs.downloads_dir().exists()
    token = missions_auth.issue_token()
    try:
        client.cookies.set(surface_security.COOKIE_NAME, token)
        assert client.post(_PATH, headers={"x-real-ip": "127.0.0.1"}).status_code == 403
        assert client.post(_PATH).status_code == 200
    finally:
        missions_auth.revoke_token(token)


def test_takes_no_input_or_process_arguments(source: Path) -> None:
    client = _client()
    assert client.get(_PATH).status_code == 405
    for name in ("path", "filename", "url", "sha256", "args", "command"):
        assert client.post(_PATH, json={name: "untrusted"}).status_code == 400
        assert client.post(_PATH, params={name: "untrusted"}).status_code == 400
    assert client.post(_PATH, content=iter([b"raw", b"bytes"])).status_code == 400
    assert not user_dirs.downloads_dir().exists()


@pytest.mark.parametrize("payload", [None, b"", _BYTES + b"!", b"x" * len(_BYTES)])
def test_rejects_missing_or_tampered_setup_without_exposing_paths(
    source: Path, caplog: pytest.LogCaptureFixture, payload: bytes | None
) -> None:
    if payload is None:
        source.unlink()
    else:
        source.write_bytes(payload)
    result = _client().post(_PATH)
    assert result.status_code == 409
    assert result.json() == {"detail": "canopy-installer-unavailable"}
    assert str(source.parent) not in caplog.text
    assert not list(user_dirs.downloads_dir().glob("*"))


def test_never_reuses_a_fake_or_linked_installer(source: Path) -> None:
    folder = user_dirs.downloads_dir()
    folder.mkdir()
    wrong = folder / _SETUP
    wrong.write_bytes(b"X" * len(_BYTES))
    linked = folder / "Canopy-Setup-1.exe"
    os.link(source, linked)
    assert _client().post(_PATH).status_code == 409
    assert wrong.read_bytes() == b"X" * len(_BYTES)
    assert linked.read_bytes() == _BYTES
    source.unlink()
    source.write_bytes(_BYTES)
    os.link(linked, folder / "Canopy-Setup-2.exe")
    good = folder / "Canopy-Setup-3.exe"
    assert _client().post(_PATH).json() == {"saved_path": str(good)}
    assert good.read_bytes() == _BYTES
    wrong.unlink()
    assert _client().post(_PATH).json() == {"saved_path": str(good)}
    assert not wrong.exists()


@pytest.mark.parametrize("component", ["file", "station", "downloads"])
def test_rejects_reparse_points(
    source: Path, monkeypatch: pytest.MonkeyPatch, component: str
) -> None:
    downloads = user_dirs.downloads_dir()
    downloads.mkdir()
    marked = {"file": source, "station": source.parent, "downloads": downloads}[component]
    original = Path.lstat

    def lstat(path: Path) -> object:
        info = original(path)
        if path == marked:
            return SimpleNamespace(
                st_mode=info.st_mode, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT
            )
        return info

    monkeypatch.setattr(Path, "lstat", lstat)
    assert _client().post(_PATH).status_code == 409
    assert not list(downloads.iterdir())


def test_concurrent_clicks_publish_only_one_copy(source: Path) -> None:
    target = user_dirs.downloads_dir() / _SETUP
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(canopy_download.save_verified_installer) for _ in range(2)]
        assert [future.result() for future in futures] == [target, target]
    assert list(target.parent.iterdir()) == [target]
    assert target.read_bytes() == _BYTES


def test_file_created_during_copy_is_preserved(
    source: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = user_dirs.downloads_dir() / _SETUP

    def concurrent_write(fd: int) -> None:
        target.write_bytes(b"user file")

    monkeypatch.setattr(canopy_download.os, "fsync", concurrent_write)
    assert _client().post(_PATH).status_code == 409
    assert list(target.parent.iterdir()) == [target]
    assert target.read_bytes() == b"user file"


def test_same_size_edit_to_staged_bytes_never_becomes_an_executable(
    source: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def tamper(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, b"X" * len(_BYTES))

    monkeypatch.setattr(canopy_download.os, "fsync", tamper)
    assert _client().post(_PATH).status_code == 409
    assert not list(user_dirs.downloads_dir().iterdir())


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_interactive_canopy_install(
    source: Path, monkeypatch: pytest.MonkeyPatch, platform: str,
) -> None:
    from dodaios.ui.web import canopy_installer

    monkeypatch.setattr(downloads_routes, "detect_platform", lambda: platform)
    endpoint = _PATH + "/install"
    client = _client()
    mac = platform == "darwin"
    package = source.with_name("Canopy.pkg" if mac else "Canopy.deb")
    package.write_bytes(b"test")
    calls = []
    selection = ""
    metadata = "other"

    def run(*args: str, picker: bool = False) -> str:
        calls.append(args)
        if picker:
            return selection
        return metadata

    monkeypatch.setattr(canopy_installer, "_run", run)
    assert _client(native=False).post(endpoint).status_code == 404
    assert _client(peer="192.0.2.1").post(endpoint).status_code == 403
    assert client.post(endpoint, headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert client.post(endpoint, json={"path": str(package)}).status_code == 400
    assert client.post(endpoint + "?path=file").status_code == 400
    assert not calls
    assert client.post(endpoint).json() == {"opened": False}
    assert len(calls) == 1
    selection = str(source)
    assert client.post(endpoint).status_code == 409
    assert len(calls) == 2
    selection = str(package)
    assert client.post(endpoint).status_code == 409
    assert len(calls) == 4
    metadata = (
        '<pkg-info identifier="com.dodaios.canopy.station" '
        'install-location="/Library/Dodaios/Canopy"/>'
        if mac else "dodaios-canopy"
    )
    response = client.post(endpoint)
    assert response.json() == {"opened": True}
    assert response.headers["cache-control"] == "no-store"
    assert calls[-1] == (
        ("/usr/bin/open", "-b", "com.apple.installer", selection)
        if mac else ("/usr/bin/xdg-open", selection)
    )
