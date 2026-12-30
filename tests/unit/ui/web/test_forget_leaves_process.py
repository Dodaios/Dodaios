"""Forgotten text is gone from the process once the undo window closed."""

from __future__ import annotations

import gc
import threading
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.memory.vault import runtime
from dodaios.memory.vault.models import Memory
from dodaios.memory.vault.store import MemoryVault
from dodaios.ui.web import personal_memory_routes as routes


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(routes, "UNDO_WINDOW_SECONDS", 0.1)
    vault = MemoryVault(tmp_path / "vault.db")
    runtime.set_active(vault)
    app = FastAPI()
    app.include_router(routes.router)
    yield TestClient(app)
    runtime.set_active(None)
    vault.close()
    routes._undo.clear()


def _held() -> int:
    gc.collect()
    return sum(1 for o in gc.get_objects() if isinstance(o, Memory) and "CANARYKAYAK" in o.text)


def test_forgotten_text_leaves_the_process_after_the_window(client, monkeypatch) -> None:
    # The window closes only after the look below, however slow this machine is.
    close, looked = routes._drop_undo, threading.Event()
    monkeypatch.setattr(routes, "_drop_undo", lambda token: looked.wait(60) and close(token))
    item = client.post(
        "/api/memory/vault/items", json={"text": "CANARYKAYAK my locker number is 7731."}
    ).json()["item"]
    token = client.delete(f"/api/memory/vault/items/{item['id']}").json()["undo_token"]
    assert token and _held() >= 1  # control: held while undo is still possible
    looked.set()
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and routes._undo:
        time.sleep(0.05)
    assert not routes._undo
    assert _held() == 0
