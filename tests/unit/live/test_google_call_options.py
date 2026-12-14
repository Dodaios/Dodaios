"""The person's choices for calls on a Google subscription: saved, listed, served."""

from __future__ import annotations

import asyncio
import tomllib
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.core import google_access as core_google_access
from dodaios.core.config import GoogleAuthConfig
from dodaios.core.google_access import (
    ACCOUNT_DEFAULT,
    FAST_THINKING_MODEL,
    VOICES,
    CallOptions,
    call_options,
    clean_call_options,
    set_call_options,
)
from dodaios.live import google_access
from dodaios.ui.web import voice_call_routes as routes

LISTING = (
    "gemini-4-neon-high\tGemini 4 Neon (High)\n"
    "gemini-4-neon-low\tGemini 4 Neon (Low)\n"
    "gemini-4-orchestrator\tGemini 4 Orchestrator\n"
    "\n"
    "Run with --help for more.\n"
    "--model\tAn option, not a model\n"
    "two words\tNot an id\n"
)
NEON_HIGH = {
    "id": "gemini-4-neon-high", "label": "Gemini 4 Neon (High)",
    "family": "Gemini 4 Neon", "effort": "high",
}


def test_only_values_the_client_accepts_are_kept():
    chosen = clean_call_options("Cleo", True, 1.25, "gemini-4-neon-high", "  Sag du.  ")
    assert chosen == CallOptions("Cleo", True, 1.25, "gemini-4-neon-high", "Sag du.")
    assert chosen.model == "gemini-4-neon-high"
    # Nothing chosen: Google's own voice, and the quickest model for the call.
    assert clean_call_options() == CallOptions()
    assert CallOptions().model == FAST_THINKING_MODEL
    assert clean_call_options("Robot").voice == ""
    for speed in (0.2, 9, "fast", None, float("nan")):
        assert clean_call_options(speed=speed).speed == 1.0
    assert clean_call_options(speed="1.5").speed == 1.5
    # Only a real yes lets the person talk over the answer.
    assert clean_call_options(interruptions="yes").interruptions is False
    assert len(clean_call_options(instructions="x" * 5000).instructions) == 4000


@pytest.mark.parametrize("model", ["--sandbox=false", "-m", "a b", "a;b", "é", "x" * 121, "a\tb"])
def test_a_model_id_that_reads_as_an_option_never_reaches_the_command_line(model):
    assert clean_call_options(thinking_model=model).thinking_model == ""


def test_real_model_ids_are_kept():
    for model in ("gemini-4-hydrogen-low", "claude-opus-5.5_fast", "X1"):
        assert clean_call_options(thinking_model=model).thinking_model == model


def test_the_persons_rules_carry_no_keys_into_the_clients_terminal():
    rules = clean_call_options(instructions="Kurz.\x1b[201~\r\nImmer du.\x00\x07").instructions
    assert rules == "Kurz.[201~\nImmer du."


def test_choices_are_read_from_the_settings_and_older_settings_still_work():
    assert call_options(SimpleNamespace()) == CallOptions()
    assert call_options(SimpleNamespace(google=SimpleNamespace(live_access="api_key"))) == (
        CallOptions()
    )
    saved = GoogleAuthConfig(
        live_voice="Arlo", live_interruptions=True, live_speed=1.5,
        live_thinking_model="gemini-4-neon-low", live_instructions="Kurz.",
    )
    assert call_options(SimpleNamespace(google=saved)) == CallOptions(
        "Arlo", True, 1.5, "gemini-4-neon-low", "Kurz."
    )
    # A value edited by hand into the file cannot start the client with nonsense.
    broken = SimpleNamespace(live_voice="Nobody", live_speed=40, live_thinking_model="--x")
    assert call_options(SimpleNamespace(google=broken)) == CallOptions()


def test_saving_keeps_the_rest_of_the_settings_file(tmp_path):
    path = tmp_path / "settings.toml"
    path.write_text(
        '[brain.realtime]\nprovider="gemini-live"\n'
        '[google]\nlive_access="subscription"\nvertex_location="eu"\n',
        encoding="utf-8-sig",
    )
    set_call_options(CallOptions("Cleo", True, 1.25, "gemini-4-neon-high", "Sag du."), path=path)
    saved = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    assert saved["brain"]["realtime"] == {"provider": "gemini-live"}
    assert saved["google"] == {
        "live_access": "subscription",
        "vertex_location": "eu",
        "live_voice": "Cleo",
        "live_interruptions": True,
        "live_speed": 1.25,
        "live_thinking_model": "gemini-4-neon-high",
        "live_instructions": "Sag du.",
    }
    # What was saved is what the next start of the app reads.
    assert call_options(SimpleNamespace(google=GoogleAuthConfig(**saved["google"]))) == (
        CallOptions("Cleo", True, 1.25, "gemini-4-neon-high", "Sag du.")
    )
    set_call_options(CallOptions(), path=path)
    assert tomllib.loads(path.read_text(encoding="utf-8-sig"))["google"]["live_voice"] == ""


def test_the_clients_listing_becomes_models_with_their_effort():
    models = google_access.parse_models(LISTING)
    assert models == (
        NEON_HIGH,
        {"id": "gemini-4-neon-low", "label": "Gemini 4 Neon (Low)",
         "family": "Gemini 4 Neon", "effort": "low"},
        {"id": "gemini-4-orchestrator", "label": "Gemini 4 Orchestrator",
         "family": "Gemini 4 Orchestrator", "effort": ""},
    )
    assert google_access.parse_models("") == ()
    assert google_access.parse_models("Error: not signed in\n") == ()


class _Process:
    def __init__(self, output: bytes = b"", hang: bool = False, returncode: int = 0) -> None:
        self.returncode = returncode
        self.output = output
        self.hang = hang
        self.killed = False

    async def communicate(self) -> tuple[bytes, bytes]:
        if self.hang:
            await asyncio.Event().wait()
        return self.output, b""

    def kill(self) -> None:
        self.killed = True

    async def wait(self) -> int:
        return 0


@pytest.fixture
def client_runs(monkeypatch):
    """Stand in for the official client's ``models`` command."""
    runs: list[dict[str, Any]] = []
    answers: list[Any] = []

    async def spawn(*argv: str, **options: Any) -> _Process:
        runs.append({"argv": argv, **options})
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(google_access, "client_path", lambda: "/opt/client")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    return runs, answers


async def test_the_accounts_models_never_come_from_a_previous_login(client_runs, monkeypatch):
    runs, answers = client_runs
    monkeypatch.setenv("GEMINI_API_KEY", "excluded-test-value")
    answers.append(_Process(LISTING.encode("utf-8")))
    models = await google_access.client_models()
    assert models[0] == NEON_HIGH
    assert len(models) == 3
    assert runs[0]["argv"] == ("/opt/client", "models")
    # The account's own login decides, never a key from the environment.
    assert "GEMINI_API_KEY" not in runs[0]["env"]
    assert "creationflags" in runs[0]
    # A new login can expose different models through the same executable.
    answers.append(_Process(b"gemini-4-hydrogen-low\tGemini 4 Hydrogen (Low)\n"))
    assert [row["id"] for row in await google_access.client_models()] == ["gemini-4-hydrogen-low"]
    # A failed command may still have written partial output.
    answers.append(_Process(LISTING.encode("utf-8"), returncode=1))
    assert await google_access.client_models() == ()
    assert len(runs) == 3


async def test_an_answer_without_models_is_asked_again(client_runs):
    runs, answers = client_runs
    answers.extend([_Process(b"Error: not signed in\n"), _Process(LISTING.encode("utf-8"))])
    assert await google_access.client_models() == ()
    assert len(await google_access.client_models()) == 3
    assert len(runs) == 2


async def test_a_client_that_hangs_or_cannot_start_lists_nothing(client_runs, monkeypatch):
    runs, answers = client_runs
    monkeypatch.setattr(google_access, "_MODELS_TIMEOUT_S", 0.05)
    stuck = _Process(hang=True)
    answers.extend([stuck, OSError("no such file")])
    assert await google_access.client_models() == ()
    assert stuck.killed
    assert await google_access.client_models() == ()
    assert len(runs) == 2


async def test_without_the_client_nothing_is_started(client_runs, monkeypatch):
    runs, _ = client_runs
    monkeypatch.setattr(google_access, "client_path", lambda: None)
    assert await google_access.client_models() == ()
    assert runs == []


@pytest.fixture
def app(tmp_path, monkeypatch):
    application = FastAPI()
    application.include_router(routes.router)
    application.state.config = SimpleNamespace(google=GoogleAuthConfig(live_access="subscription"))
    settings = tmp_path / "settings.toml"
    settings.write_text('[google]\nlive_access="subscription"\n', encoding="utf-8")
    application.state.settings_file = settings
    monkeypatch.setattr(
        core_google_access, "set_call_options",
        lambda options: set_call_options(options, path=settings),
    )
    return application


def _saved(app: FastAPI) -> dict[str, Any]:
    return tomllib.loads(app.state.settings_file.read_text(encoding="utf-8"))["google"]


def test_the_card_gets_the_choices_and_what_is_saved(app):
    with TestClient(app) as client:
        answer = client.get("/api/voice/gemini/options").json()
    assert answer == {
        "options": {
            "voice": "", "interruptions": False, "speed": 1.0,
            "thinking_model": "", "instructions": "",
        },
        "voices": list(VOICES),
        "speed_range": [0.5, 3.0],
        "default_thinking_model": FAST_THINKING_MODEL,
    }


def test_a_saved_choice_is_used_by_the_next_call_without_a_restart(app):
    chosen = {
        "voice": "Cleo", "interruptions": True, "speed": 1.25,
        "thinking_model": "gemini-4-neon-high", "instructions": "Sag du.\x1b[201~",
    }
    with TestClient(app) as client:
        answer = client.put("/api/voice/gemini/options", json=chosen)
        assert answer.status_code == 200
        expected = {**chosen, "instructions": "Sag du.[201~"}
        assert answer.json()["options"] == expected
        assert client.get("/api/voice/gemini/options").json()["options"] == expected
    # The running app's own settings changed, and so did the file.
    assert call_options(app.state.config) == CallOptions(
        "Cleo", True, 1.25, "gemini-4-neon-high", "Sag du.[201~"
    )
    assert _saved(app)["live_voice"] == "Cleo"
    assert _saved(app)["live_thinking_model"] == "gemini-4-neon-high"
    assert _saved(app)["live_access"] == "subscription"


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"voice": "Nobody"}, 400),
        ({"thinking_model": "--sandbox=false"}, 400),
        ({"speed": 9}, 422),
        ({"speed": 1, "volume": 3}, 422),
        ({"instructions": "x" * 4001}, 422),
    ],
)
def test_a_choice_the_client_would_not_take_is_refused_and_nothing_is_saved(app, body, status):
    with TestClient(app) as client:
        answer = client.put("/api/voice/gemini/options", json=body)
    assert answer.status_code == status
    assert _saved(app) == {"live_access": "subscription"}
    assert call_options(app.state.config) == CallOptions()


def test_the_model_picker_lists_what_the_account_offers(app, monkeypatch):
    async def listed() -> tuple[dict[str, str], ...]:
        return (NEON_HIGH,)

    monkeypatch.setattr(google_access, "client_models", listed)
    from dodaios.i18n.catalog import t

    app.state.config.ui = SimpleNamespace(language="de")
    label = t("live_model.account_default", "de")
    with TestClient(app) as client:
        assert client.get("/api/voice/gemini/models").json() == {"models": [
            {"id": ACCOUNT_DEFAULT, "label": label, "family": label, "effort": ""},
            NEON_HIGH,
        ]}
        saved = client.put("/api/voice/gemini/options", json={"thinking_model": ACCOUNT_DEFAULT})
        assert saved.json()["options"]["thinking_model"] == ACCOUNT_DEFAULT
    assert not core_google_access.model_id_ok(ACCOUNT_DEFAULT)
    assert call_options(app.state.config).model == ""
    assert _saved(app)["live_thinking_model"] == ACCOUNT_DEFAULT


def test_an_unavailable_catalog_leaves_the_saved_model_alone(app, monkeypatch):
    async def unavailable():
        return ()

    monkeypatch.setattr(google_access, "client_models", unavailable)
    with TestClient(app) as client:
        pin = NEON_HIGH["id"]
        assert client.put("/api/voice/gemini/options", json={"thinking_model": pin}).is_success
        assert client.get("/api/voice/gemini/models").status_code == 503
    assert call_options(app.state.config).model == pin
    assert _saved(app)["live_thinking_model"] == pin
