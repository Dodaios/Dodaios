"""Background import prefetch for conversations."""

from __future__ import annotations

import threading

from dodaios.speech.warmup_prefetch import (
    prefetch_anthropic_imports,
    start_anthropic_import_prefetch,
)


def test_anthropic_prefetch_returns_true_on_successful_import() -> None:
    called: list[int] = []
    assert prefetch_anthropic_imports(lambda: called.append(1)) is True
    assert called == [1]


def test_anthropic_prefetch_swallows_import_error() -> None:
    def _boom() -> None:
        raise ImportError("no anthropic on this host")

    assert prefetch_anthropic_imports(_boom) is False


def test_anthropic_prefetch_is_not_gated_on_voice(monkeypatch) -> None:
    monkeypatch.setenv("JARVIS_VOICE", "0")
    done = threading.Event()
    thread = start_anthropic_import_prefetch(importer=done.set)
    assert thread is not None
    assert thread.daemon is True
    thread.join(timeout=2)
    assert done.is_set()
