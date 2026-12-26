"""What the thread list says about a coding thread beside ``running``.

The Agents board stands a thread under Waiting, Needs you or Ready by these
answers. They are read from events stored in a real ``AgentChatStore``.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.thread_state import (
    LONG_COMMAND_MS,
    ThreadState,
    ThreadStates,
    asks_in_words,
    command_label,
)
from dodaios.ui.web.agent_chat_routes import router, sessions

T0 = 1_000_000


class Thread:
    """One stored thread and a reader, with a clock the test moves."""

    def __init__(self) -> None:
        self.store = AgentChatStore(":memory:")
        self.session_id = self.store.create_session(
            provider="claude", model="m", effort="", cwd="/code/app"
        ).session_id
        self.states = ThreadStates()
        self.now = T0

    def add(self, kind: str, **payload: Any) -> Thread:
        payload.setdefault("turn_id", "t1")
        event = {**make_event(kind, payload), "ts_ms": self.now}
        self.store.append_event(self.session_id, event)
        return self

    def call(self, call_id: str, command: str = "npm run build", **fields: Any) -> Thread:
        fields.setdefault("name", "Bash")
        fields.setdefault("input", {"command": command})
        return self.add("tool_call", call_id=call_id, **fields)

    def read(self, *, running: bool = True, after_ms: int = 0) -> ThreadState:
        session = self.store.get_session(self.session_id)
        assert session is not None
        return self.states.read(
            self.store, session, running=running, now=self.now + after_ms
        )


@pytest.fixture()
def thread() -> Thread:
    return Thread().add("turn_started")


# ------------------------------------------------------------------ waiting


def test_an_agent_waits_for_the_background_tasks_it_left_running(thread: Thread) -> None:
    thread.add("assistant_text", text="I continue when the tests are done.")
    thread.add("background_wait", tasks=["Run the full test suite", "git push"])
    assert thread.read().waiting_on == ["Run the full test suite", "git push"]
    thread.add("background_wait", tasks=[])
    assert thread.read().waiting_on == []


def test_an_agent_waits_once_one_command_takes_long(thread: Thread) -> None:
    thread.call("c1")
    assert thread.read(after_ms=LONG_COMMAND_MS - 1).waiting_on == []
    assert thread.read(after_ms=LONG_COMMAND_MS).waiting_on == ["npm run build"]
    thread.add("tool_result", call_id="c1", output="built")
    assert thread.read(after_ms=LONG_COMMAND_MS).waiting_on == []


def test_the_time_starts_again_when_another_call_returns(thread: Thread) -> None:
    thread.call("c1").call("c2", "git push")
    thread.now += LONG_COMMAND_MS
    thread.add("tool_result", call_id="c1", output="")
    assert thread.read().waiting_on == []
    assert thread.read(after_ms=LONG_COMMAND_MS).waiting_on == ["git push"]


@pytest.mark.parametrize(
    "other",
    [
        {"name": "Task", "input": {"description": "Review the change", "prompt": "x"}},
        {"name": "WebSearch", "input": {"query": "x"}},
        {"name": "str_replace_based_edit_tool", "input": {"command": "str_replace", "path": "a"}},
    ],
)
def test_a_call_that_is_no_command_is_work(thread: Thread, other: dict[str, Any]) -> None:
    thread.call("c1").call("c2", **other)
    assert thread.read(after_ms=10 * LONG_COMMAND_MS).waiting_on == []


@pytest.mark.parametrize("kind", ["assistant_text", "reasoning"])
def test_an_agent_that_writes_does_not_sit_out_an_older_command(thread: Thread, kind: str) -> None:
    thread.call("server", "npm run dev").add(kind, text="The server runs, I go on.")
    assert thread.read(after_ms=10 * LONG_COMMAND_MS).waiting_on == []


def test_a_sub_agents_events_say_nothing_about_the_main_agent(thread: Thread) -> None:
    thread.call("c1", agent_id="a1")
    assert thread.read(after_ms=LONG_COMMAND_MS).waiting_on == []
    thread.call("c2")
    thread.now += LONG_COMMAND_MS
    thread.add("assistant_text", text="Found it.", agent_id="a1")
    assert thread.read().waiting_on == ["npm run build"]


def test_a_wait_older_than_the_tail_is_found_after_a_restart(thread: Thread) -> None:
    thread.add("background_wait", tasks=["Four agents review the change"])
    for index in range(200):
        thread.call(f"s{index}", agent_id="a1")
    thread.states = ThreadStates()
    assert thread.read().waiting_on == ["Four agents review the change"]


def test_a_new_turn_and_the_end_of_one_wait_for_nothing(thread: Thread) -> None:
    thread.add("background_wait", tasks=["git push"]).call("c1")
    thread.add("turn_finished", status="done")
    assert thread.read(running=False, after_ms=LONG_COMMAND_MS).waiting_on == []
    thread.add("turn_started", turn_id="t2")
    assert thread.read(after_ms=LONG_COMMAND_MS).waiting_on == []


def test_a_command_goes_by_its_description_or_without_the_shell_around_it() -> None:
    described = {"command": "gh pr checks 7 --watch", "description": "Watch the checks"}
    assert command_label("Bash", described) == "Watch the checks"
    windows = "\"C:\\\\windows\\\\System32\\\\powershell.exe\" -Command 'npm run build'"
    assert command_label("RunCommand", {"command": windows}) == "npm run build"
    assert command_label("shell", {"command": ["bash", "-lc", "make all"]}) == "make all"
    assert command_label("Bash", {"command": "python  run.py\n--all"}) == "python run.py --all"
    assert command_label("TaskOutput", {"task_id": "b1", "block": True}) == "TaskOutput"
    assert command_label("Read", {"file_path": "a.py"}) == ""


# --------------------------------------------------------------- needs you


def test_a_finished_turn_needs_nothing(thread: Thread) -> None:
    thread.add("assistant_text", text="Why it failed? A stale cache. It is fixed.")
    thread.add("turn_finished", status="done")
    assert thread.read(running=False) == ThreadState(outcome="done")


def test_a_question_card_that_outlives_its_turn_waits_for_the_person(thread: Thread) -> None:
    thread.add("turn_finished", status="done")
    thread.add("question_required", question_id="q1", deferred=True)
    assert thread.read(running=False).needs == "question"
    thread.add("question_resolved", question_id="q1")
    assert thread.read(running=False).needs == ""


def test_a_live_question_card_is_left_to_the_service(thread: Thread) -> None:
    # After a restart the log can leave one open that nothing waits on.
    thread.add("question_required", question_id="q1").add("turn_finished", status="cancelled")
    assert thread.read(running=False) == ThreadState(outcome="cancelled")


def test_a_plan_waits_until_it_is_decided_or_the_person_writes_on(thread: Thread) -> None:
    thread.add("turn_finished", status="done").add("plan_ready")
    assert thread.read(running=False).needs == "plan"
    thread.add("plan_resolved", decision="keep")
    assert thread.read(running=False).needs == ""
    thread.add("plan_ready").add("turn_started", turn_id="t2")
    assert thread.read() == ThreadState()


def test_a_failed_turn_needs_the_person_and_its_first_end_stands(thread: Thread) -> None:
    thread.add("turn_finished", status="error").add("turn_finished", status="done")
    assert thread.read(running=False) == ThreadState(needs="failed", outcome="error")


def test_an_answer_that_ends_in_a_question_needs_a_reply(thread: Thread) -> None:
    thread.add("assistant_text", text="Both work.\n\n**Should I take the first one?**")
    thread.add("turn_finished", status="done")
    assert thread.read(running=False).needs == "reply"


def test_a_secret_the_agent_asks_for_needs_the_person_until_it_expires(thread: Thread) -> None:
    thread.call("c1")
    thread.add("credential_required", request_id="r1", expires_ms=T0 + 60_000)
    assert thread.read(after_ms=LONG_COMMAND_MS).needs == "credential"
    assert thread.read(after_ms=60_000).needs == ""
    thread.add("credential_required", request_id="r2", expires_ms=T0 + 90_000)
    thread.add("credential_resolved", request_id="r2")
    assert thread.read(after_ms=60_000).needs == ""


def test_only_a_question_at_the_very_end_asks() -> None:
    assert asks_in_words("Soll ich das so übernehmen?")  # i18n-allow: any language
    assert asks_in_words("要合并吗？")
    assert not asks_in_words("Is it slow? No. It is done.")
    assert not asks_in_words("")


# --------------------------------------------------------------- the reader


def test_a_cleared_conversation_starts_over(thread: Thread) -> None:
    thread.add("turn_finished", status="error")
    assert thread.read(running=False).needs == "failed"
    thread.add("conversation_cleared")
    assert thread.read(running=False) == ThreadState()


def test_an_unchanged_thread_is_not_read_again(
    thread: Thread, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread.add("context_usage", used=1).add("turn_finished", status="done")
    thread.add("context_usage", used=2)
    first = thread.read(running=False)

    def unread(*_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:
        raise AssertionError("nothing new to read")

    monkeypatch.setattr(thread.store, "list_events_of", unread)
    assert thread.read(running=False) == first


def test_the_reader_leaves_out_what_the_tools_returned(thread: Thread) -> None:
    thread.call("c1").add("tool_result", call_id="c1", output="x" * 10_000)
    (result,) = thread.store.list_events_of(thread.session_id, ["tool_result"])
    assert result["payload"] == {"call_id": "c1", "agent_id": None}


def test_sidebar_skips_tool_bodies_but_recovers_live_waits_on_reattach(
    thread: Thread, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread.call("done").add("tool_result", call_id="done", output="x" * 10_000)
    thread.call("pending").add("question_required", question_id="q", deferred=True)
    session = thread.store.get_session(thread.session_id)
    assert session is not None
    reads = []
    read = thread.store.list_events_of

    def record(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        rows = read(*args, **kwargs)
        reads.extend(event["kind"] for event in rows)
        return rows

    monkeypatch.setattr(thread.store, "list_events_of", record)
    states = thread.states.read_many(thread.store, [session], set())
    assert states[thread.session_id].needs == "question"
    assert reads == ["turn_started", "question_required"]
    assert thread.read(after_ms=LONG_COMMAND_MS).waiting_on == ["npm run build"]
    thread.add("tool_result", call_id="pending").add("question_resolved", question_id="q")
    assert thread.read(running=False) == ThreadState()
    assert thread.read(after_ms=LONG_COMMAND_MS) == ThreadState()


def test_restart_seeks_the_newest_boundary_and_keeps_real_orphan_timestamps(thread: Thread) -> None:
    thread.add("turn_finished", status="done").add("notice", text="later")
    thread.store.create_session(provider="test", model="m", effort="", cwd="/other")
    assert thread.store.open_turns() == []
    thread.now += 1
    thread.add("turn_started", turn_id="second")
    thread.now += 20
    thread.add("assistant_text", text="still working")
    thread.now -= 10
    thread.add("notice", text="out of order")
    assert thread.store.open_turns() == [(thread.session_id, "second", T0 + 1, T0 + 21)]
    thread.add("turn_finished", turn_id="second", status="cancelled").add("plan_ready")
    assert thread.store.open_turns() == []


def test_the_thread_list_carries_the_state(
    thread: Thread, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sessions, "_STATES", ThreadStates())
    # Before the service starts: it closes a turn a restart left open.
    thread.add("turn_finished", status="done").add("plan_ready")
    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = AgentChatService(thread.store)
    with TestClient(app) as client:
        (row,) = client.get("/api/agent-chat/sessions", params={"surface": "agent"}).json()[
            "sessions"
        ]
    assert row["running"] is False
    assert {key: row[key] for key in ("waiting_on", "needs", "outcome")} == {
        "waiting_on": [],
        "needs": "plan",
        "outcome": "done",
    }


def test_question_preview_follows_the_sidebar_status(thread: Thread) -> None:
    thread.add("assistant_text", text="Ready for review").add("turn_finished", status="done")
    thread.add("question_required", question_id="q", deferred=True, question="Continue?")
    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = AgentChatService(thread.store)
    with TestClient(app) as client:
        url = "/api/agent-chat/sessions?surface=agent"
        row = client.get(url).json()["sessions"][0]
        message, card = row["question_preview"]
        assert message["payload"]["text"] == "Ready for review"
        assert card["payload"]["question_id"] == "q"
        thread.add("question_resolved", question_id="q")
        assert "question_preview" not in client.get(url).json()["sessions"][0]


def test_live_preview_tracks_progress_and_never_crosses_turns(thread: Thread) -> None:
    thread.add("assistant_text", text="Previous turn")
    thread.add("turn_started", turn_id="next")
    thread.add("question_required", turn_id="next", question_id="q")
    thread.add("question_progress", turn_id="next", question_id="q", answers=[None])
    assert [event["kind"] for event in thread.read().preview] == [
        "question_required", "question_progress",
    ]
    thread.add("question_resolved", turn_id="next", question_id="q")
    assert thread.read().preview == ()
