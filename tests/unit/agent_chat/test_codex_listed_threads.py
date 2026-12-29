"""A coding thread on Codex is opened where Codex's own apps list it."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from dodaios.agent_chat import runner_cli
from dodaios.agent_chat.runner_cli import codex_threads, plan_codex
from dodaios.agent_chat.store import AgentChatStore

#: A ``codex app-server`` in twenty lines: it writes every call to a log and
#: keeps the names it is given.
SERVER = """
import json, os, pathlib, sys
home = pathlib.Path(os.environ["FAKE_HOME"])
names = home / "names.json"
known = json.loads(names.read_text()) if names.exists() else {}
for line in sys.stdin:
    call = json.loads(line)
    with (home / "calls.jsonl").open("a") as log:
        log.write(line)
    if "id" not in call:
        continue
    method, params = call["method"], call.get("params") or {}
    result = {}
    if method == "thread/start":
        if (home / "refuse").exists():
            refusal = {"id": call["id"], "error": {"message": "unknown method"}}
            print(json.dumps(refusal), flush=True)
            continue
        result = {"thread": {"id": "t-1"}, "reasoningEffort": "medium"}
    elif method == "thread/read":
        result = {"thread": {"id": params["threadId"], "name": known.get(params["threadId"])}}
    elif method == "thread/name/set":
        known[params["threadId"]] = params["name"]
        names.write_text(json.dumps(known))
    print(json.dumps({"method": "noise", "params": {}}), flush=True)
    print(json.dumps({"id": call["id"], "result": result}), flush=True)
"""


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    script = tmp_path / "server.py"
    script.write_text(SERVER, encoding="utf-8")
    monkeypatch.setattr(runner_cli, "codex_argv_prefix", lambda: [sys.executable, str(script)])
    monkeypatch.setattr(
        runner_cli, "_account_env", lambda _platform: {"FAKE_HOME": str(tmp_path)}
    )
    return tmp_path


def _calls(home: Path) -> list[dict[str, Any]]:
    lines = (home / "calls.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def _names(home: Path) -> dict[str, str]:
    return json.loads((home / "names.json").read_text(encoding="utf-8"))


async def test_a_new_thread_is_opened_in_its_folder_and_named(home: Path) -> None:
    opened = await codex_threads.open_thread(home, "Fix the login page", model="gpt-x")
    assert opened == codex_threads.OpenedThread("t-1", "Fix the login page", "medium")
    start = next(c for c in _calls(home) if c["method"] == "thread/start")
    assert start["params"] == {"cwd": str(home), "threadSource": "user", "model": "gpt-x"}
    # Named before the server ends: an unnamed one is never written to disk.
    assert _names(home) == {"t-1": "Fix the login page"}


async def test_the_first_turn_resumes_it_on_the_persons_own_effort(home: Path) -> None:
    opened = await codex_threads.open_thread(home, "Fix the login page")
    assert opened is not None
    picks: dict[str, Any] = {"cwd": home, "model": "", "permission_mode": "auto"}
    plan = plan_codex(prompt="hi", effort="", resume=opened.id, **picks)
    codex_threads.use_opened(plan, opened)
    at = plan.argv.index("exec")
    assert plan.argv[at : at + 3] == ["exec", "resume", "t-1"]
    assert "model_reasoning_effort=medium" in plan.argv
    assert plan.vendor_session == "t-1"
    picked = plan_codex(prompt="hi", effort="high", resume=opened.id, **picks)
    codex_threads.use_opened(picked, opened)
    assert [a for a in picked.argv if "model_reasoning_effort" in a] == [
        "model_reasoning_effort=high"
    ]


async def test_a_codex_that_cannot_open_one_runs_the_thread_as_before(home: Path) -> None:
    (home / "refuse").touch()
    assert await codex_threads.open_thread(home, "Fix the login page") is None


async def test_the_real_title_replaces_only_the_provisional_one(home: Path) -> None:
    env = {"FAKE_HOME": str(home)}
    await codex_threads.open_thread(home, "First words")
    assert await codex_threads.rename(env, "t-1", "Login page fix", replaces="First words")
    assert _names(home) == {"t-1": "Login page fix"}
    # Named by the person in the vendor's app meanwhile: theirs stays.
    assert not await codex_threads.rename(env, "t-1", "Another", replaces="First words")
    assert _names(home) == {"t-1": "Login page fix"}


def test_the_provisional_name_read_back_is_not_the_clis_title(tmp_path: Path) -> None:
    from dodaios.agent_chat.events import make_event

    store = AgentChatStore(tmp_path / "chat.db")
    sid = store.create_session(
        provider="openai-codex", model="", effort="", cwd=str(tmp_path), surface="agent"
    ).session_id
    store.append_event(sid, make_event("user_message", {"text": "Fix the login page"}))
    assert not store.set_cli_title(sid, "Fix the login page")
    assert store.set_cli_title(sid, "Login page fix")
