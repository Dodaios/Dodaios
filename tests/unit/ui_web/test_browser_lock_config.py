"""The browser lock counts as on whenever a config file is there but not usable."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from dodaios.core.config import load_config
from dodaios.ui.web import surface_security

LOCKED = "[ui]\nrequire_browser_login = true\n"


@pytest.fixture(autouse=True)
def _fresh_flag(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("JARVIS_CONFIG", raising=False)
    monkeypatch.delenv("DODAIOS_CONFIG", raising=False)
    surface_security.reset_browser_login_required()
    yield
    surface_security.reset_browser_login_required()


@pytest.mark.parametrize("name", ["dodaios.toml", "jarvis.toml"])
@pytest.mark.parametrize("text", [LOCKED, "not [valid toml =="])
def test_the_early_read_uses_the_file_the_app_loads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, text: str
) -> None:
    module = tmp_path / "dodaios" / "ui" / "web" / "surface_security.py"
    monkeypatch.setattr(surface_security, "__file__", str(module))
    (tmp_path / name).write_text(text, encoding="utf-8")

    assert surface_security.browser_login_required() is True


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX symlink loop")
def test_a_config_that_cannot_be_statted_is_not_a_missing_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "config.toml"
    config.symlink_to(config)  # stat and open both fail, and not with "no such file"
    monkeypatch.setenv("JARVIS_CONFIG", str(config))

    assert surface_security.browser_login_required() is True
    try:
        locked = load_config().ui.require_browser_login
    except OSError:
        locked = True
    assert locked is True


@pytest.mark.parametrize("value", ['"true"', "1"])
def test_a_value_the_app_reads_as_on_is_on_in_the_early_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    config = tmp_path / "config.toml"
    config.write_text(f"[ui]\nrequire_browser_login = {value}\n", encoding="utf-8")
    monkeypatch.setenv("JARVIS_CONFIG", str(config))

    assert load_config().ui.require_browser_login is True
    assert surface_security.browser_login_required() is True


def test_the_environment_overrides_the_file_as_in_the_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "config.toml"
    config.write_text(LOCKED.replace("true", "false"), encoding="utf-8")
    monkeypatch.setenv("JARVIS_CONFIG", str(config))
    monkeypatch.setenv("JARVIS__UI__REQUIRE_BROWSER_LOGIN", "true")

    assert load_config().ui.require_browser_login is True
    assert surface_security.browser_login_required() is True
