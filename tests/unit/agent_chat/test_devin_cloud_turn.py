"""One Devin Cloud session per thread, behind the send gates, never retried."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat import runner_cli as rc
from dodaios.agent_chat.devin_gates import check_devin_cloud_git
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_api import TurnHandle
from dodaios.agent_chat.runner_cli.devin import plan_devin_cloud
from dodaios.agent_chat.store import AgentChatStore
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.workspace import devin_cli

_FAKE = Path(__file__).resolve().parents[2] / "fakes" / "fake_acp_agent.py"
_LINK = "https://app.devin.ai/sessions/abc123"
_LOCAL_OUTPUT = "PRIVATE-LOCAL-OUTPUT"


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )


class _Cloud:
    """Real CLI turns of the Cloud runner against the scripted agent."""

    def __init__(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        *,
        offers: dict[str, Any] | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        self.work = tmp_path / "work"
        self.work.mkdir()
        self.store = AgentChatStore(":memory:")
        self.store.create_session(
            provider="devin-cloud",
            model="",
            effort="",
            cwd=str(self.work),
            permission_mode="ask",
            session_id="thread",
        )
        self.frames_file = tmp_path / "frames.jsonl"
        self.sessions_file = tmp_path / "sessions.json"
        self.events: list[dict[str, Any]] = []
        self.history: list[dict[str, Any]] = []
        extra = {
            "FAKE_ACP_LOG": str(self.frames_file),
            "FAKE_ACP_STORE": str(self.sessions_file),
            "FAKE_ACP_SESSION": json.dumps(offers if offers is not None else {}),
            **(env or {}),
        }

        def plan(**kwargs: Any) -> rc.CliPlan:
            described = plan_devin_cloud(**kwargs)
            described.argv = [sys.executable, str(_FAKE)]
            described.env.update(extra)
            return described

        monkeypatch.setattr(
            "dodaios.agent_chat.runner_cli.devin.resolve_devin_binary", lambda: "devin"
        )
        monkeypatch.setitem(rc._PLANNERS, "devin-cloud-cli", plan)
        # The scripted agent stands in for a signed-in Devin: without this the
        # turn outcome depends on whether the box happens to have a `devin`
        # login, which is exactly what these tests must not depend on.
        monkeypatch.setattr(
            devin_cli,
            "auth_status",
            lambda: devin_cli.DevinAccount(signed_in=True, name="Test", email="t@t.dev"),
        )

    def consent_to_the_folder(self) -> None:
        digest = check_devin_cloud_git(self.work).digest
        self.store.save_devin_thread_state("thread", cloud_git_consent_digest=digest)

    def had_local_turns(self) -> None:
        self.store.append_event("thread", make_event("turn_started", {"runner": "codex-cli"}))
        self.history = [
            {"seq": 1, "kind": "user_message", "payload": {"text": _LOCAL_OUTPUT}},
            {"seq": 2, "kind": "turn_started", "payload": {"runner": "codex-cli"}},
            {"seq": 3, "kind": "assistant_text", "payload": {"text": "done"}},
        ]

    async def run(self, message: str = "task", resume: str | None = None) -> Any:
        async def emit(event: dict[str, Any]) -> None:
            self.events.append(event)

        async def ask(*_args: Any) -> str:
            return "deny"

        handle = TurnHandle(
            session=self.store.get_session("thread"),
            turn_id="turn-1",
            emit=emit,
            request_approval=ask,
            cancel=asyncio.Event(),
            control_service=SimpleNamespace(store=self.store),
            history=self.history,
        )
        return await rc._run_cli_once(handle, message, "devin-cloud-cli", resume)

    def frames(self) -> list[dict[str, Any]]:
        if not self.frames_file.exists():
            return []
        lines = self.frames_file.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines]

    def sent(self) -> list[str]:
        return [frame["method"] for frame in self.frames() if "method" in frame]

    def prompt(self) -> str:
        frame = next(f for f in self.frames() if f.get("method") == "session/prompt")
        return "".join(block["text"] for block in frame["params"]["prompt"])

    def notices(self) -> list[dict[str, Any]]:
        return [event["payload"] for event in self.events if event["kind"] == "notice"]

    def state(self) -> Any:
        return self.store.devin_thread_state("thread")


def test_the_cloud_planner_describes_the_cloud_relay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("dodaios.agent_chat.runner_cli.devin.resolve_devin_binary", lambda: "devin")

    plan = plan_devin_cloud(
        prompt="task", cwd=tmp_path, resume="cloud-1", turn_id="t", thread=SimpleNamespace()
    )

    assert plan.argv == ["devin", "acp", "--cloud", "--process-model", "in-process"]
    assert plan.acp is not None and plan.acp.resume == "cloud-1"
    assert plan.acp.cloud is True


async def test_a_new_cloud_session_is_recorded_with_its_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cloud = _Cloud(tmp_path, monkeypatch, offers={"_meta": {"url": _LINK}})
    cloud.consent_to_the_folder()

    outcome = await cloud.run()

    assert outcome.status == "done"
    assert cloud.state().cloud_session_id == outcome.vendor_session
    assert cloud.state().cloud_url == _LINK
    assert cloud.state().cloud_end_confirmed_ms == 0
    assert cloud.state().cloud_git_consent_digest == ""
    assert {"kind": "devin_cloud_session", "cloud_url": _LINK} in [
        {"kind": n["kind"], "cloud_url": n.get("cloud_url")} for n in cloud.notices()
    ]


@pytest.mark.parametrize(
    "url",
    [
        "http://app.devin.ai/sessions/abc",
        "https://devin.ai.example.com/sessions/abc",
        "https://user:pw@app.devin.ai/sessions/abc",
        "https://app.devin.ai/sessions/abc?token=secret",
        "https://app.devin.ai:8443/sessions/abc",
        "https://api.devin.ai/v3/organizations/example/attachments",
        "https://api.devin.ai/sessions/abc",
        "https://app.devin.ai/attachments/abc",
        "https://app.devin.ai/sessions/",
    ],
)
async def test_an_unsafe_cloud_link_is_never_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    cloud = _Cloud(tmp_path, monkeypatch, offers={"_meta": {"url": url}})
    cloud.consent_to_the_folder()

    await cloud.run()

    assert cloud.state().cloud_url == ""


async def test_a_cloud_attachment_does_not_replace_the_session_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cloud = _Cloud(
        tmp_path,
        monkeypatch,
        offers={
            "_meta": {
                "attachmentUrl": "https://api.devin.ai/v3/organizations/example/attachments",
                "url": _LINK,
            }
        },
    )
    cloud.consent_to_the_folder()

    await cloud.run()

    assert cloud.state().cloud_url == _LINK
    cloud_links = [
        notice.get("cloud_url")
        for notice in cloud.notices()
        if notice["kind"] == "devin_cloud_session"
    ]
    assert cloud_links == [_LINK]


async def test_an_unpushed_folder_needs_the_persons_answer_before_anything_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cloud = _Cloud(tmp_path, monkeypatch)

    refused = await cloud.run()

    assert refused.status == "error" and refused.error
    assert cloud.frames() == []

    cloud.consent_to_the_folder()
    assert (await cloud.run()).status == "done"


async def test_local_history_leaves_the_computer_only_after_the_choice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cloud = _Cloud(tmp_path, monkeypatch)
    cloud.had_local_turns()
    cloud.consent_to_the_folder()

    assert (await cloud.run()).status == "error"
    assert cloud.frames() == []


@pytest.mark.parametrize(("choice", "included"), [("send", True), ("omit", False)])
async def test_the_history_choice_decides_what_the_cloud_is_told(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, choice: str, included: bool
) -> None:
    cloud = _Cloud(tmp_path, monkeypatch)
    cloud.had_local_turns()
    cloud.consent_to_the_folder()
    cloud.store.save_devin_thread_state(
        "thread", history_choice=choice, history_decided_through_seq=10
    )

    assert (await cloud.run()).status == "done"
    assert (_LOCAL_OUTPUT in cloud.prompt()) is included


async def test_the_next_message_goes_to_the_session_that_may_still_exist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cloud = _Cloud(tmp_path, monkeypatch, offers={"_meta": {}})
    cloud.sessions_file.write_text(json.dumps({"cloud-1": []}), encoding="utf-8")
    cloud.store.save_devin_thread_state("thread", cloud_session_id="cloud-1")

    # The thread's stored conversation may say something else; the live session wins.
    outcome = await cloud.run("my answer", resume=None)

    assert outcome.status == "done"
    assert "session/load" in cloud.sent() and "session/new" not in cloud.sent()
    assert cloud.state().cloud_session_id == "cloud-1"


async def test_a_confirmed_end_lets_the_next_message_start_a_new_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cloud = _Cloud(tmp_path, monkeypatch)
    cloud.consent_to_the_folder()
    cloud.store.save_devin_thread_state("thread", cloud_session_id="cloud-1")
    cloud.store.confirm_devin_cloud_end("thread")

    outcome = await cloud.run(resume="cloud-1")

    assert outcome.status == "done"
    assert "session/new" in cloud.sent() and "session/load" not in cloud.sent()
    assert cloud.state().cloud_session_id != "cloud-1"
    assert cloud.state().cloud_end_confirmed_ms == 0


async def test_a_new_session_names_the_repository_without_its_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cloud = _Cloud(tmp_path, monkeypatch)
    _git(cloud.work, "init", "-b", "feature")
    _git(cloud.work, "remote", "add", "origin", "https://me:tok3n@example.invalid/o/r.git")
    cloud.consent_to_the_folder()

    assert (await cloud.run("fix the bug")).status == "done"

    prompt = cloud.prompt()
    assert "https://example.invalid/o/r.git" in prompt and "tok3n" not in prompt
    assert "feature" in prompt
    assert "pushed" in prompt
    assert prompt.endswith("fix the bug")


@pytest.mark.parametrize(
    "reason",
    ["Insufficient credits", "Payment required", "Usage limit reached", "No cloud access"],
)
async def test_an_account_limit_is_shown_as_a_limit_and_sent_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    cloud = _Cloud(tmp_path, monkeypatch, env={"FAKE_ACP_PROMPT_ERROR": reason})
    cloud.consent_to_the_folder()

    outcome = await cloud.run()

    assert outcome.status == "done" and outcome.error is None, (
        f"{outcome.status}: {outcome.error}"
    )
    limit = next(n for n in cloud.notices() if n["kind"] == "devin_account_limit")
    assert reason in limit["text"]
    assert cloud.sent().count("session/prompt") == 1


@pytest.mark.parametrize(
    ("offers", "env"),
    [
        ({}, {}),
        (
            {"modes": {"currentModeId": "bypass", "availableModes": [{"id": "ask"}]}},
            {"FAKE_ACP_REFUSE_SETTINGS": "1"},
        ),
    ],
    ids=["offers-no-modes", "refuses-the-mode"],
)
async def test_a_cloud_that_takes_no_mode_says_the_account_settings_apply(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    offers: dict[str, Any],
    env: dict[str, str],
) -> None:
    cloud = _Cloud(tmp_path, monkeypatch, offers=offers, env=env)
    cloud.consent_to_the_folder()

    outcome = await cloud.run()

    assert outcome.status == "done"
    assert "devin_cloud_account_approvals" in [n["kind"] for n in cloud.notices()]
    assert cloud.sent().count("session/prompt") == 1


@pytest.mark.parametrize(
    "error",
    [
        "ACP session not found: unknown id",
        "tool not found",
        "The model usage limit was reached.",
        "Devin Cloud exited with status 1",
    ],
)
async def test_nothing_sends_a_cloud_message_a_second_time(
    monkeypatch: pytest.MonkeyPatch, error: str
) -> None:
    calls: list[str | None] = []

    async def failing(
        _handle: Any, _text: str, _runner: str, resume: str | None, **_: Any
    ) -> rc._Outcome:
        calls.append(resume)
        return rc._Outcome("error", error, {}, None, "cloud-1")

    monkeypatch.setattr(rc, "_run_cli_once", failing)
    store = AgentChatStore(":memory:")
    session = store.create_session(
        provider="devin-cloud",
        model="",
        effort="",
        cwd="",
        permission_mode="ask",
        session_id="thread",
    )
    session = store.update_session("thread", vendor_session="cloud-1")

    async def emit(_event: dict[str, Any]) -> None:
        return None

    async def ask(*_args: Any) -> str:
        return "deny"

    handle = TurnHandle(
        session=session,
        turn_id="turn-1",
        emit=emit,
        request_approval=ask,
        cancel=asyncio.Event(),
        control_service=SimpleNamespace(store=store),
    )

    await rc.run_cli_turn(handle, "task", "devin-cloud-cli")

    assert len(calls) == 1
