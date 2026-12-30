"""OpenCode brain provider: event parsing, argv, model pick and catalog wiring."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
from contextlib import closing
from types import SimpleNamespace

import pytest

from dodaios.agent_chat.dodaios_harness import OPENCODE_READ_ONLY_AGENT
from dodaios.core.protocols import BrainMessage, BrainRequest
from dodaios.plugins.brain import opencode as oc

_TEXT = (
    '{"type":"step_start","part":{"type":"step-start"}}\n'
    '{"type":"text","part":{"type":"text","text":"Hello there."}}\n'
    '{"type":"step_finish","part":{"type":"step-finish","reason":"stop"}}\n'
)
_ERROR = (
    '{"type":"error","error":{"name":"UnknownError",'
    '"data":{"message":"Unexpected server error."}}}\n'
)


def test_parse_events_collects_text() -> None:
    assert oc.parse_events(_TEXT) == ("Hello there.", None)


def test_parse_events_joins_several_text_parts_and_skips_noise() -> None:
    out = 'log line\n{"type":"text","part":{"text":"A"}}\nnot json {\n' + (
        '{"type":"text","part":{"text":"B"}}\n'
    )
    assert oc.parse_events(out) == ("A\n\nB", None)


def test_parse_events_reports_error() -> None:
    assert oc.parse_events(_ERROR) == ("", "Unexpected server error.")


def test_parse_events_empty() -> None:
    assert oc.parse_events("") == ("", None)


def test_argv_is_read_only_json_and_gates_optional_flags() -> None:
    argv = oc._build_argv(["opencode"], "opencode/big-pickle", frozenset({"--pure"}))
    assert argv[:6] == ["opencode", "run", "--format", "json", "--agent", OPENCODE_READ_ONLY_AGENT]
    assert "--pure" in argv
    assert argv[-2:] == ["--model", "opencode/big-pickle"]
    old_cli = oc._build_argv(["opencode"], "x/y", frozenset())
    assert "--pure" not in old_cli


async def test_a_turn_starts_with_every_tool_denied(monkeypatch) -> None:
    """OpenCode's plan agent refuses edits only, and the person's rules for it can win."""
    seen: dict[str, str] = {}

    async def spawn(*_argv, env, **_kwargs):
        seen.update(env)
        raise OSError("not started in a test")

    monkeypatch.setattr(oc, "_argv_prefix", lambda: ["opencode"])
    monkeypatch.setattr(oc, "_probe_flags", lambda _prefix: frozenset())
    monkeypatch.setattr(oc.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setenv("OPENCODE_CONFIG_CONTENT", '{"provider": {"mine": {}}}')
    req = SimpleNamespace(messages=(), system="Write.")
    with pytest.raises(RuntimeError, match="could not be launched"):
        async for _ in oc.OpenCodeBrain(model="x/y", structured_prompts=True).complete(req):
            pass
    config = json.loads(seen["OPENCODE_CONFIG_CONTENT"])
    assert config["agent"][OPENCODE_READ_ONLY_AGENT]["permission"] == {"*": "deny"}
    assert config["provider"] == {"mine": {}}, "the person's own settings stay"
    assert "dodaios-opencode-brain-" in seen["PWD"], "not the folder the app runs in"


@pytest.mark.parametrize(
    ("model", "connected"),
    [
        ("", True),
        ("opencode/big-pickle", True),
        ("lmstudio/qwen", True),
        ("github-copilot/gpt-5", True),  # signed in with an account
        ("openrouter/anthropic/claude", False),  # a key stored in OpenCode
        ("openai/gpt-5.5", False),  # a key OpenCode would find in the environment
        ("opencode/claude-opus", False),
        ("my-vllm/qwen", True),  # the person's own server on this computer
        ("my-proxy/gpt", False),
        ("commented/qwen", True),  # OpenCode reads opencode.jsonc and comments too
        ("moved/qwen", False),  # and there the second file wins
        ("zai-coding-plan/glm-4.7", True),  # a flat fee, although a key opens it
        ("kimi-for-coding/k2", True),
    ],
)
def test_a_model_billed_by_key_is_no_seat_for_background_work(
    monkeypatch, tmp_path, model: str, connected: bool
) -> None:
    from dodaios.core.config import JarvisConfig

    login = tmp_path / "opencode" / "auth.json"
    login.parent.mkdir()
    login.write_text('{"github-copilot": {"type": "oauth"}, "openrouter": {"type": "api"}}')
    local, away = "http://127.0.0.1:8000/v1", "https://llm.example/v1"
    files = {
        "opencode.json": {"my-vllm": local, "my-proxy": away, "moved": local},
        "opencode.jsonc": {"commented": local, "moved": away},
    }
    for name, urls in files.items():
        rows = {provider: {"options": {"baseURL": url}} for provider, url in urls.items()}
        text = json.dumps({"provider": rows}).removesuffix("}") + ', /* a "note" */ }'
        (login.parent / name).write_text("// mine\n" + text)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr("dodaios.agent_chat.runner_cli.cli_installed", lambda _runner: True)
    cfg = JarvisConfig.model_validate({"brain": {"providers": {"opencode": {"model": model}}}})
    monkeypatch.setattr("dodaios.core.config.load_config", lambda *a, **k: cfg)
    assert oc.OpenCodeBrain.subscription_connected() is connected


def test_pick_free_model_prefers_big_pickle_then_first_free() -> None:
    ids = ["google/gemini-3", "opencode/glm-free", "opencode/big-pickle"]
    assert oc.pick_free_model(ids) == "opencode/big-pickle"
    assert oc.pick_free_model(["opencode/a-free", "opencode/b-free"]) == "opencode/a-free"
    # A keyed model is never picked on its own.
    assert oc.pick_free_model(["google/gemini-3", "opencode/paid-model"]) is None


def test_conversational_prompt_carries_recent_turns() -> None:
    req = SimpleNamespace(
        system="",
        messages=[SimpleNamespace(role="user", content="What time is it?")],
    )
    prompt = oc._build_cli_prompt(req)  # type: ignore[arg-type]
    assert "User: What time is it?" in prompt
    assert prompt.endswith("Assistant:")


def test_complete_without_any_model_fails_honestly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(oc, "_argv_prefix", lambda: ["opencode"])
    monkeypatch.setattr(oc, "_probe_flags", lambda prefix: frozenset())
    monkeypatch.setattr(oc, "_installed_free_model", lambda: None)
    brain = oc.OpenCodeBrain()
    req = SimpleNamespace(system="", messages=[])

    async def run() -> None:
        async for _ in brain.complete(req):  # type: ignore[arg-type]
            pass

    with pytest.raises(RuntimeError, match="no model"):
        asyncio.run(run())


def test_brain_is_a_cli_brain() -> None:
    brain = oc.OpenCodeBrain(structured_prompts=True, cli_timeout_s=30)
    assert brain.name == "opencode"
    assert brain.can_call_tools() is False
    assert oc.OpenCodeBrain.native_system_prompt is False
    assert brain.estimate_cost(SimpleNamespace()) == 0.0  # type: ignore[arg-type]


def test_provider_card_is_a_subscription_cli_and_never_the_main_brain() -> None:
    from dodaios.ui.web.provider_spec import PROVIDERS, get_spec, provider_billing

    spec = get_spec("opencode")
    assert spec is not None
    assert spec.tier == "brain"
    assert spec.auth_mode == "opencode"
    assert spec.secret_keys == ()
    assert spec.brain_switchable is False
    assert provider_billing(spec) == "subscription"
    # Last of the CLI brains, so the subscription resolver only reaches it when
    # no signed-in sibling with a system channel exists.
    cli_ids = [
        s.id for s in PROVIDERS if s.tier == "brain" and provider_billing(s).startswith("sub")
    ]
    assert cli_ids[-1] == "opencode"


def test_credential_follows_the_installed_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    from dodaios.agent_chat import runner_cli
    from dodaios.brain.app_control import is_credential_present
    from dodaios.ui.web.provider_spec import get_spec

    spec = get_spec("opencode")
    monkeypatch.setattr(runner_cli, "cli_installed", lambda runner: runner == "opencode-cli")
    assert is_credential_present(spec) is True
    monkeypatch.setattr(runner_cli, "cli_installed", lambda runner: False)
    assert is_credential_present(spec) is False


def test_model_picker_lists_the_installed_cli_models(monkeypatch: pytest.MonkeyPatch) -> None:
    from dodaios.agent_chat import runner_cli
    from dodaios.brain import model_catalog

    monkeypatch.setattr(
        runner_cli,
        "read_opencode_models",
        lambda: [{"id": "google/gemini-3"}, {"id": "opencode/big-pickle"}],
    )
    spec = model_catalog.catalog_spec("opencode")
    assert spec is not None and spec.live is False
    result = asyncio.run(model_catalog.ModelCatalog().list_models("opencode"))
    ids = [m.id for m in result.models]
    assert ids[0] == "opencode/big-pickle"
    assert "google/gemini-3" in ids


_KEEPS_SESSIONS = """
import json, os, pathlib, sqlite3, sys
kept = os.environ.get("OPENCODE_DB") or "opencode.db"
if kept != ":memory:":
    db = sqlite3.connect(pathlib.Path(os.environ["XDG_DATA_HOME"]) / "opencode" / kept)
    if sys.argv[1:3] == ["session", "delete"]:
        db.execute("DELETE FROM session WHERE id = ?", sys.argv[3:])
    else:
        assert db.execute("SELECT id FROM account").fetchall(), "no login, no models"
        db.execute("INSERT INTO session VALUES ('s1', ?, ?)", (os.environ["PWD"], sys.stdin.read()))
    db.commit()
print(json.dumps({"type": "text", "sessionID": "ses_1", "part": {"text": "ok"}}))
"""


@pytest.mark.parametrize("login", [False, True])
def test_a_turn_leaves_no_session_with_the_prompt_behind(tmp_path, monkeypatch, login) -> None:
    """The CLI writes each session, prompt included, to its database unless told not to. The
    login to an OpenCode organisation is in there as well, and its models need it."""
    cli = tmp_path / "cli.py"
    cli.write_text(_KEEPS_SESSIONS, encoding="utf-8")
    kept = tmp_path / "share"
    (kept / "opencode").mkdir(parents=True)
    path = kept / "opencode" / "opencode.db"
    if login:
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE account (id TEXT)")
            db.execute("CREATE TABLE session (id TEXT, directory TEXT, prompt TEXT)")
            db.execute("INSERT INTO account VALUES ('org')")
            db.execute("INSERT INTO session VALUES ('mine', '/home/me/proj', 'their own')")
            db.commit()
    monkeypatch.setenv("XDG_DATA_HOME", str(kept))
    monkeypatch.delenv("OPENCODE_DB", raising=False)
    monkeypatch.setattr(oc, "_argv_prefix", lambda: [sys.executable, str(cli)])
    monkeypatch.setattr(oc, "_probe_flags", lambda prefix: frozenset())
    request = BrainRequest(messages=(BrainMessage(role="user", content="a private message"),))

    async def ask() -> str:
        turn = oc.OpenCodeBrain(model="x/y").complete(request)
        return "".join([delta.content or "" async for delta in turn])

    assert asyncio.run(ask()) == "ok"
    if not login:
        assert list((kept / "opencode").iterdir()) == []
        return
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT id FROM session").fetchall() == [("mine",)]
