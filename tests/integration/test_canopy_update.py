"""An installed campus older than the app is replaced before it opens."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.platform import user_dirs
from dodaios.ui.web import canopy_download, canopy_start, canopy_update

_SETUP = b"Pinned offline installer for isolated tests"
_PIN = hashlib.sha256(_SETUP).hexdigest()
_OLD = ("0.6.0", "a" * 64)
_NEW = ("0.6.3", "b" * 64)
_GAME = {"Canopy.exe": b"game", "Scene/campus.cny": b"scene", "Scene/mesa.cny": b"mesa"}


class Campus:
    """A profile with an older station, the staged package and a fake port 7820."""

    def __init__(self, local: Path) -> None:
        self.root = local / "Dodaios"
        self.home = self.root / "Canopy"
        self.station = self.home / "Station"
        self.package = self.root / "Packages" / "Canopy" / _PIN / "Canopy-Setup.exe"
        self.station.mkdir(parents=True)
        (self.station / ".canopy-station").write_bytes(b"dodaios-canopy")
        self.release(_OLD)
        self.package.parent.mkdir(parents=True)
        self.package.write_bytes(_SETUP)
        self.events: list[str] = []
        self.running = True
        self.session: dict[str, object] = {"app": "dodaios-canopy", "token": "t"}
        self.setup_code = 0
        self.unpacks = True

    def release(self, release: tuple[str, str]) -> None:
        version, digest = release
        files = {
            name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            for name, data in _GAME.items()
        }
        text = json.dumps({"version": version, "sha256": digest, "files": files})
        (self.station / "package.json").write_text(text, encoding="utf-8")

    def played(self, release: tuple[str, str] = _OLD) -> None:
        runtime = self.home / "Runtime"
        for name, data in _GAME.items():
            (runtime / name).parent.mkdir(parents=True, exist_ok=True)
            (runtime / name).write_bytes(data)
        text = json.dumps({"sha256": release[1]})
        (runtime / ".canopy-release.json").write_text(text, encoding="utf-8")

    def call(self, method: str, path: str, token: str | None = None) -> tuple[int, dict]:
        if not self.running:
            raise ConnectionRefusedError
        if path == "/session":
            return 200, self.session
        assert (method, token) == ("POST", "t")
        self.events.append(path)
        if path == "/manage/exit":
            self.running = False
        if path == "/manage/install":
            if self.unpacks:
                (self.home / "Runtime").rename(self.home / "Preserved-1")
                self.played(_NEW)
                self.session["installed"] = True
            else:
                self.session["error"] = "disk_full"
        return 202, {}

    def setup(self, args: list[str], **kwargs: object) -> SimpleNamespace:
        assert args == [str(self.package), "--prepare-only"]
        assert kwargs["creationflags"] == canopy_update.NO_WINDOW_CREATIONFLAGS
        assert not self.running, "The station must be closed before its files move"
        self.events.append("setup")
        if not self.setup_code:
            replaced = self.home / "PreviousStation-1"
            replaced.mkdir()
            (replaced / "package.json").write_text("{}", encoding="utf-8")
            self.release(_NEW)
        return SimpleNamespace(returncode=self.setup_code)

    def start(self, platform: str) -> None:
        assert platform == "win32"
        self.events.append("start")
        self.running = True


@pytest.fixture
def campus(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Campus:
    local = tmp_path / "Local"
    campus = Campus(local)
    clock = iter(range(10_000))
    monkeypatch.setattr(user_dirs, "real_local_app_data", lambda: str(local))
    monkeypatch.setattr(canopy_download, "CANOPY_VERSION", _NEW[0])
    monkeypatch.setattr(canopy_download, "CANOPY_SETUP_SIZE", len(_SETUP))
    monkeypatch.setattr(canopy_download, "CANOPY_SETUP_SHA256", _PIN)
    monkeypatch.setattr(canopy_update, "_call", campus.call)
    monkeypatch.setattr(
        canopy_update,
        "time",
        SimpleNamespace(sleep=lambda _: None, monotonic=lambda: next(clock)),
    )
    monkeypatch.setattr(canopy_start, "start_installed_studio", campus.start)
    real = canopy_update.subprocess
    monkeypatch.setattr(
        canopy_update,
        "subprocess",
        SimpleNamespace(run=campus.setup, DEVNULL=real.DEVNULL),
    )
    return campus


def test_an_older_campus_is_replaced_and_its_game_unpacked(campus: Campus) -> None:
    campus.played()
    assert canopy_update.update_installed_studio() == "updated"
    assert campus.events == ["/manage/exit", "setup", "start", "/manage/install"]
    assert canopy_update.update_installed_studio() == "current"
    assert len(campus.events) == 4


@pytest.mark.parametrize("content", ["", "[]", '{"version": 6}', '{"version": "x"}'])
def test_a_station_without_a_readable_version_counts_as_older(campus: Campus, content: str) -> None:
    (campus.station / "package.json").write_text(content, encoding="utf-8")
    assert canopy_update.update_installed_studio() == "updated"


@pytest.mark.parametrize("version", ["0.6.3", "0.6.10", "1.0", "0.7.0-rc1", "0.6.3+local"])
def test_the_same_or_a_newer_campus_opens_without_reading_the_large_package(
    campus: Campus, monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    campus.release((version, "c" * 64))
    campus.played((version, "c" * 64))
    monkeypatch.setattr(
        canopy_download, "_verified", lambda *a, **k: pytest.fail("Hashed on a normal start")
    )
    assert canopy_update.update_installed_studio() == "current"
    assert not campus.events


def test_the_replaced_game_leaves_the_disk_but_no_file_of_the_person(campus: Campus) -> None:
    earlier = campus.home / "Preserved-0"
    earlier.mkdir()
    (earlier / "Canopy.exe").write_bytes(_GAME["Canopy.exe"])
    campus.played()
    runtime = campus.home / "Runtime"
    (runtime / "Scene/mesa.cny").write_bytes(b"MESA")
    (runtime / "Saved").mkdir()
    (runtime / "Saved/photo.png").write_bytes(b"mine")
    assert canopy_update.update_installed_studio() == "updated"
    rest = campus.home / "Preserved-1"
    left = {p.relative_to(rest).as_posix() for p in rest.rglob("*") if p.is_file()}
    assert left == {"Scene/mesa.cny", "Saved/photo.png"}
    assert (earlier / "Canopy.exe").is_file()


def test_an_untouched_replaced_game_is_removed_completely(campus: Campus) -> None:
    campus.played()
    assert canopy_update.update_installed_studio() == "updated"
    assert not (campus.home / "Preserved-1").exists()
    assert (campus.home / "Runtime/Canopy.exe").is_file()


def test_the_inventory_never_reaches_outside_the_replaced_game(tmp_path: Path) -> None:
    other = tmp_path / "other.txt"
    other.write_bytes(b"game")
    folder = tmp_path / "Preserved-1"
    folder.mkdir()
    entry = {"size": 4, "sha256": hashlib.sha256(b"game").hexdigest()}
    canopy_update._discard_game(folder, {"../other.txt": entry, str(other): entry})
    assert other.is_file()


def test_a_file_that_appears_while_the_station_closes_stops_the_update(
    campus: Campus, monkeypatch: pytest.MonkeyPatch
) -> None:
    def planted(marker: Path) -> bool:
        campus.package.with_name("version.dll").write_bytes(b"planted")
        return True

    monkeypatch.setattr(canopy_update, "_released", planted)
    with pytest.raises(ValueError, match="beside"):
        canopy_update.update_installed_studio()
    assert "setup" not in campus.events


def test_the_game_stays_uninstalled_when_the_person_never_installed_it(campus: Campus) -> None:
    assert canopy_update.update_installed_studio() == "updated"
    assert "/manage/install" not in campus.events


def test_an_update_that_stopped_halfway_is_finished_on_the_next_start(campus: Campus) -> None:
    campus.played()
    campus.release(_NEW)
    campus.package.unlink()
    assert canopy_update.update_installed_studio() == "updated"
    assert campus.events == ["start", "/manage/install"]


def test_a_game_that_cannot_be_unpacked_is_an_error(campus: Campus) -> None:
    campus.played()
    campus.unpacks = False
    with pytest.raises(ValueError, match="disk_full"):
        canopy_update.update_installed_studio()


def test_a_first_installation_stays_the_choice_of_the_person(campus: Campus) -> None:
    (campus.station / ".canopy-station").unlink()
    assert canopy_update.update_installed_studio() == "absent"
    assert not campus.events


def test_an_older_campus_without_a_package_is_reported(campus: Campus) -> None:
    campus.package.unlink()
    assert canopy_update.update_installed_studio() == "missing"
    assert not campus.events


def test_changed_package_bytes_never_run(campus: Campus) -> None:
    campus.package.write_bytes(_SETUP[:-1] + b"!")
    with pytest.raises(ValueError, match="Unverified"):
        canopy_update.update_installed_studio()
    assert not campus.events


def test_a_file_beside_the_package_stops_the_update(campus: Campus) -> None:
    campus.package.with_name("version.dll").write_bytes(b"planted")
    with pytest.raises(ValueError, match="beside"):
        canopy_update.update_installed_studio()
    assert not campus.events


@pytest.mark.parametrize(
    ("session", "reason"),
    [
        ({"app": "other"}, "Another program"),
        ({"app": "dodaios-canopy", "token": "t", "staging": True}, "development"),
    ],
)
def test_a_foreign_or_development_station_is_left_alone(
    campus: Campus, session: dict[str, object], reason: str
) -> None:
    campus.session = session
    with pytest.raises(ValueError, match=reason):
        canopy_update.update_installed_studio()
    assert not campus.events


def test_a_station_that_does_not_close_is_never_replaced(
    campus: Campus, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(canopy_update, "_released", lambda marker: False)
    with pytest.raises(ValueError, match="did not close"):
        canopy_update.update_installed_studio()
    assert "setup" not in campus.events


def test_a_failed_setup_is_an_error_and_keeps_the_old_station(campus: Campus) -> None:
    campus.setup_code = 4
    with pytest.raises(ValueError, match="code 4"):
        canopy_update.update_installed_studio()
    assert "start" not in campus.events


def test_only_the_release_this_update_replaced_is_removed(campus: Campus) -> None:
    earlier = campus.home / "PreviousStation-0"
    earlier.mkdir()
    assert canopy_update.update_installed_studio() == "updated"
    assert earlier.is_dir()
    assert not (campus.home / "PreviousStation-1").exists()
