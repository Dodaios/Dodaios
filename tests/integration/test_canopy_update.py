"""An installed campus older than the app is replaced before it opens."""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.platform import user_dirs
from dodaios.ui.web import canopy_download, canopy_start, canopy_update

_SETUP = b"Pinned offline installer for isolated tests"
_PIN = hashlib.sha256(_SETUP).hexdigest()


class Campus:
    """A profile with an older station, the staged package and a fake port 7820."""

    def __init__(self, local: Path) -> None:
        self.root = local / "Dodaios"
        self.station = self.root / "Canopy" / "Station"
        self.package = self.root / "Packages" / "Canopy" / _PIN / "Canopy-Setup.exe"
        self.station.mkdir(parents=True)
        (self.station / ".canopy-station").write_bytes(b"dodaios-canopy")
        self.receipt("a" * 64)
        self.package.parent.mkdir(parents=True)
        self.package.write_bytes(_SETUP)
        self.events: list[str] = []
        self.running = True
        self.installed = False
        self.setup_code = 0

    def receipt(self, digest: str) -> None:
        (self.station / ".canopy-setup").write_text(digest + "\n" + "b" * 64, encoding="ascii")

    def played(self) -> None:
        runtime = self.root / "Canopy" / "Runtime"
        runtime.mkdir()
        (runtime / ".canopy-release.json").write_text("{}", encoding="utf-8")

    def call(self, method: str, path: str, token: str | None = None) -> tuple[int, dict]:
        if not self.running:
            raise ConnectionRefusedError
        if path == "/session":
            return 200, {"app": "dodaios-canopy", "token": "t", "installed": self.installed}
        assert (method, token) == ("POST", "t")
        self.events.append(path)
        if path == "/manage/exit":
            self.running = False
        if path == "/manage/install":
            self.installed = True
        return 200, {}

    def setup(self, args: list[str], **kwargs: object) -> SimpleNamespace:
        assert args == [str(self.package), "--prepare-only"]
        assert kwargs["creationflags"] == canopy_update.NO_WINDOW_CREATIONFLAGS
        assert not self.running, "The station must be closed before its files move"
        self.events.append("setup")
        if not self.setup_code:
            self.receipt(_PIN)
        return SimpleNamespace(returncode=self.setup_code)

    def start(self, platform: str) -> None:
        assert platform == "win32"
        self.events.append("start")
        self.running = True


@pytest.fixture
def campus(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Campus:
    local = tmp_path / "Local"
    campus = Campus(local)
    monkeypatch.setattr(user_dirs, "real_local_app_data", lambda: str(local))
    monkeypatch.setattr(canopy_download, "CANOPY_SETUP_SIZE", len(_SETUP))
    monkeypatch.setattr(canopy_download, "CANOPY_SETUP_SHA256", _PIN)
    monkeypatch.setattr(canopy_update, "_call", campus.call)
    monkeypatch.setattr(canopy_update.time, "sleep", lambda _: None)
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


def test_a_station_without_a_receipt_counts_as_older(campus: Campus) -> None:
    (campus.station / ".canopy-setup").unlink()
    assert canopy_update.update_installed_studio() == "updated"


def test_the_game_stays_uninstalled_when_the_person_never_installed_it(campus: Campus) -> None:
    assert canopy_update.update_installed_studio() == "updated"
    assert "/manage/install" not in campus.events


def test_the_current_campus_opens_without_reading_the_large_package(
    campus: Campus, monkeypatch: pytest.MonkeyPatch
) -> None:
    campus.receipt(_PIN)
    monkeypatch.setattr(
        canopy_download, "_verified", lambda *a, **k: pytest.fail("Hashed on a normal start")
    )
    assert canopy_update.update_installed_studio() == "current"
    assert not campus.events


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


def test_another_program_on_the_port_is_left_alone(
    campus: Campus, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(canopy_update, "_call", lambda *a, **k: (200, {"app": "other"}))
    with pytest.raises(ValueError, match="Another program"):
        canopy_update.update_installed_studio()
    assert not campus.events


def test_a_failed_setup_is_an_error_and_keeps_the_old_station(campus: Campus) -> None:
    campus.setup_code = 4
    with pytest.raises(ValueError, match="code 4"):
        canopy_update.update_installed_studio()
    assert "start" not in campus.events
