"""The first screen's attention read must not import on the serving loop.

It arrives while the chat routes are still being imported on another thread.
An import statement in the handler then waited on the loop for that import's
lock, 0.6 to 0.95 s of standstill in every measured start.
"""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any

from dodaios.ui.web import attention_routes


async def test_the_modules_are_imported_on_a_worker_and_only_once(monkeypatch) -> None:
    loads: list[int] = []

    def load() -> tuple[Any, Any, Any]:
        loads.append(threading.get_ident())

        async def service(_request: Any) -> str:
            return "service"

        return (lambda svc: f"attention of {svc}"), (lambda *_a, **_k: "installed"), service

    monkeypatch.setattr(attention_routes, "_loaded", None)
    monkeypatch.setattr(attention_routes, "_load", load)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))

    first = await attention_routes._attention(request)
    second = await attention_routes._attention(request)

    assert first == second == "attention of service"
    assert len(loads) == 1
    assert loads[0] != threading.get_ident(), "the import ran on the serving loop"


async def test_a_service_without_an_installed_list_gets_one(monkeypatch) -> None:
    installed: list[Any] = []

    def load() -> tuple[Any, Any, Any]:
        async def service(_request: Any) -> str:
            return "service"

        def install(svc: Any, *, society: Any) -> str:
            installed.append((svc, society()))
            return "new list"

        return (lambda _svc: None), install, service

    monkeypatch.setattr(attention_routes, "_loaded", None)
    monkeypatch.setattr(attention_routes, "_load", load)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(society="the society")))

    assert await attention_routes._attention(request) == "new list"
    assert installed == [("service", "the society")]


def test_the_real_loader_returns_the_three_names_the_handler_uses() -> None:
    attention_of, install, async_service = attention_routes._load()

    assert callable(attention_of) and callable(install) and callable(async_service)
