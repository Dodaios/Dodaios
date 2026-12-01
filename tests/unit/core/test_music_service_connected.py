"""``connected_music_services``: what it reads, what it remembers, how it fails.

No real credential store is reached. The token store class is replaced by a fake
that counts how often it is built, and the user data folder is a temporary one so
that even a missed replacement could not touch the person's own lock folder.
"""

from __future__ import annotations

import importlib
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import dodaios.core.music_service as ms
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

# The module whose ``TokenStore`` name ``connected_music_services`` looks up.
STORE_MODULE = "dodaios.marketplace.token_store"
_REPO = Path(__file__).resolve().parents[3]


class _Store:
    built = 0
    tokens: dict[str, object] = {}
    broken: set[str] = set()

    def __init__(self) -> None:
        type(self).built += 1

    def load(self, plugin_id: str):
        if plugin_id in self.broken:
            raise RuntimeError("fake unreadable credential")
        return self.tokens.get(plugin_id)


def _good(access: str = "fake-token", needs_reauth: bool = False) -> SimpleNamespace:
    return SimpleNamespace(access=access, needs_reauth=needs_reauth)


@pytest.fixture
def fake_store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setattr("dodaios.core.paths.user_data_dir", lambda: tmp_path / "data")

    class Store(_Store):
        built = 0
        tokens: dict[str, object] = {}
        broken: set[str] = set()

    module = importlib.import_module(STORE_MODULE)
    monkeypatch.setattr(module, "TokenStore", Store)
    monkeypatch.setattr(ms, "_connected_cache", None)
    monkeypatch.setattr(ms, "_preferred_cache", None)
    return Store


def test_a_connected_service_is_listed_in_plugin_order(fake_store) -> None:
    fake_store.tokens = {"youtube_music": _good(), "spotify": _good()}
    assert ms.connected_music_services() == ("spotify", "youtube_music")
    assert fake_store.built == 1


@pytest.mark.parametrize(
    "token",
    [None, _good(needs_reauth=True), _good(access=""), SimpleNamespace(needs_reauth=False)],
    ids=["missing", "needs_reauth", "empty_access", "no_access_field"],
)
def test_a_service_without_a_usable_credential_is_left_out(fake_store, token) -> None:
    fake_store.tokens = {"spotify": token, "youtube_music": _good()}
    assert ms.connected_music_services() == ("youtube_music",)


def test_one_broken_credential_is_isolated_and_logged_without_the_value(
    fake_store, caplog: pytest.LogCaptureFixture
) -> None:
    fake_store.tokens = {"spotify": _good(), "youtube_music": _good()}
    fake_store.broken = {"spotify"}
    with caplog.at_level(logging.DEBUG, logger="dodaios.core.music_service"):
        assert ms.connected_music_services() == ("youtube_music",)
    messages = [r.getMessage() for r in caplog.records]
    assert any("music connection probe: spotify unreadable" in m for m in messages)
    assert all("fake-token" not in m for m in messages)


def test_a_store_that_cannot_be_built_answers_nothing_and_does_not_raise(
    monkeypatch: pytest.MonkeyPatch, fake_store, caplog: pytest.LogCaptureFixture
) -> None:
    def broken() -> None:
        raise RuntimeError("fake store failure")

    monkeypatch.setattr(importlib.import_module(STORE_MODULE), "TokenStore", broken)
    with caplog.at_level(logging.DEBUG, logger="dodaios.core.music_service"):
        assert ms.connected_music_services() == ()
    assert any(
        "music connection probe failed: fake store failure" in r.getMessage()
        for r in caplog.records
    )


def test_a_store_fault_answers_the_last_cached_value_even_when_it_is_stale(
    monkeypatch: pytest.MonkeyPatch, fake_store
) -> None:
    def broken() -> None:
        raise RuntimeError("fake store failure")

    monkeypatch.setattr(ms, "_connected_cache", (time.monotonic() - 100, ("spotify",)))
    monkeypatch.setattr(importlib.import_module(STORE_MODULE), "TokenStore", broken)
    assert ms.connected_music_services() == ("spotify",)


def test_a_fresh_cached_answer_is_returned_without_building_a_store(
    monkeypatch: pytest.MonkeyPatch, fake_store
) -> None:
    monkeypatch.setattr(ms, "_connected_cache", (time.monotonic() + 100, ("youtube_music",)))
    assert ms.connected_music_services() == ("youtube_music",)
    assert fake_store.built == 0


def test_a_stale_cached_answer_is_read_again(monkeypatch: pytest.MonkeyPatch, fake_store) -> None:
    monkeypatch.setattr(ms, "_connected_cache", (time.monotonic() - 1, ("youtube_music",)))
    fake_store.tokens = {"spotify": _good()}
    assert ms.connected_music_services() == ("spotify",)
    assert fake_store.built == 1


def test_an_injected_store_skips_the_cache_and_never_builds_the_default(
    monkeypatch: pytest.MonkeyPatch, fake_store
) -> None:
    monkeypatch.setattr(ms, "_connected_cache", (time.monotonic() + 100, ("youtube_music",)))
    injected = SimpleNamespace(load=lambda plugin_id: _good() if plugin_id == "spotify" else None)
    assert ms.connected_music_services(store=injected) == ("spotify",)
    assert fake_store.built == 0
    assert ms._connected_cache[1] == ("youtube_music",)  # noqa: SLF001 - untouched


def test_an_injected_broken_store_answers_the_cache_or_nothing(
    monkeypatch: pytest.MonkeyPatch, fake_store
) -> None:
    class Hostile:
        def load(self, plugin_id: str) -> None:
            raise RuntimeError("fake")

    assert ms.connected_music_services(store=Hostile()) == ()
    monkeypatch.setattr(ms, "_connected_cache", (time.monotonic() - 5, ("spotify",)))
    assert ms.connected_music_services(store=Hostile()) == ()  # one bad load is isolated


def test_the_answer_of_the_default_store_is_not_remembered(fake_store) -> None:
    # Today the cache is never filled by a default-store read: ``store`` is rebound
    # to the new store before the "was it injected" test. Pinned, not endorsed.
    fake_store.tokens = {"spotify": _good()}
    assert ms.connected_music_services() == ("spotify",)
    assert ms._connected_cache is None  # noqa: SLF001
    assert ms.connected_music_services() == ("spotify",)
    assert fake_store.built == 2


def test_forgetting_clears_both_caches(monkeypatch: pytest.MonkeyPatch, fake_store) -> None:
    monkeypatch.setattr(ms, "_connected_cache", (time.monotonic() + 100, ("spotify",)))
    monkeypatch.setattr(ms, "_preferred_cache", (time.monotonic() + 100, "spotify"))
    ms.forget_connected_music_services()
    assert ms._connected_cache is None and ms._preferred_cache is None  # noqa: SLF001
    assert ms._CONNECTED_TTL_S == 15.0  # noqa: SLF001


def test_importing_the_module_loads_no_token_store() -> None:
    code = (
        "import sys, dodaios.core.music_service\n"
        "names = ('dodaios.marketplace.token_store', 'dodaios.core.plugin_token_store',\n"
        "         'dodaios.marketplace.credential_lock', 'dodaios.core.credential_lock')\n"
        "print(','.join(m for m in names if m in sys.modules))\n"
    )
    env = {"PYTHONPATH": str(_REPO), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
    for name in ("SYSTEMROOT", "PATH", "TEMP", "TMP"):
        if name in os.environ:
            env[name] = os.environ[name]
    out = subprocess.run(  # noqa: S603 - our own interpreter and code
        [sys.executable, "-B", "-c", code],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
        creationflags=NO_WINDOW_CREATIONFLAGS,
        check=True,
    )
    assert out.stdout.strip() == ""
