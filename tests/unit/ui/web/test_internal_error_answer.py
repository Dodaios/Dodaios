"""An error no route handled answers with its type and the log file (issue #1734)."""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import dodaios.ui.web.internal_error as internal_error
from dodaios.ui.web import agent_chat_routes, telephony_routes, trust_routes
from dodaios.ui.web.surface_security import default_security_headers

CANARY = "canary-SECRET-9f31"


def _client(monkeypatch, log_file: str = "C:/Users/x/AppData/Local/Dodaios/data/app.log"):
    monkeypatch.setattr(internal_error, "_log_file", lambda: log_file)
    app = FastAPI()
    internal_error.install_internal_error_answer(app)

    @app.put("/api/boom")
    def boom() -> None:
        raise KeyError("sk-secret-value")

    return TestClient(app, raise_server_exceptions=False)


def test_the_answer_names_the_error_type_and_the_log_file(monkeypatch) -> None:
    res = _client(monkeypatch).put("/api/boom")
    assert res.status_code == 500
    body = res.json()
    assert body["code"] == "internal_error"
    assert "KeyError" in body["detail"]
    assert "C:/Users/x/AppData/Local/Dodaios/data/app.log" in body["detail"]


def test_the_exception_message_stays_in_the_log(monkeypatch) -> None:
    res = _client(monkeypatch).put("/api/boom")
    assert "sk-secret-value" not in res.text


def test_without_a_known_log_file_the_answer_still_says_what_failed(monkeypatch) -> None:
    res = _client(monkeypatch, log_file="").put("/api/boom")
    assert res.json()["detail"] == "Something went wrong inside Dodaios (KeyError)."


def test_it_carries_the_headers_every_other_answer_has(monkeypatch) -> None:
    # Starlette sends it outside the guard that adds them (``surface_security``).
    headers = _client(monkeypatch).put("/api/boom").headers
    expected = default_security_headers()
    assert "x-frame-options" in expected
    assert {name: headers.get(name) for name in expected} == expected


@pytest.mark.parametrize(
    ("method", "path", "body", "content_type"),
    [
        ("PUT", "/api/trust/vault/logins", {"label": "x", "password": CANARY}, "application/json"),
        ("PUT", "/api/trust/vault/secrets/KEY", {"value": {"a": CANARY}}, "application/json"),
        ("PUT", "/api/trust/vault/secrets/KEY", {"value": CANARY * 1000}, "application/json"),
        ("PUT", "/api/trust/credentials/session", {"key": CANARY}, "application/json"),
        ("POST", "/api/telephony/credentials", {"auth_token": CANARY}, "text/plain"),
        ("POST", "/api/telephony/credentials", {"auth_token": [CANARY]}, "application/json"),
        ("POST", "/api/agent-chat/sessions/s/credentials/c", CANARY, "application/json"),
        ("POST", "/api/agent-chat/sessions/s/credentials/c", {"value": CANARY}, "text/plain"),
    ],
)
def test_a_refused_request_names_the_field_and_never_the_value(
    method: str, path: str, body: object, content_type: str
) -> None:
    app = FastAPI()
    for module in (trust_routes, telephony_routes, agent_chat_routes):
        app.include_router(module.router)
    internal_error.install_internal_error_answer(app)
    answer = TestClient(app).request(
        method, path, content=json.dumps(body), headers={"content-type": content_type}
    )
    assert answer.status_code == 422
    assert CANARY not in answer.text
    detail = answer.json()["detail"]
    # A page that shows the text gets one sentence, every other caller the list.
    assert "body" in (detail if isinstance(detail, str) else detail[0]["loc"])
