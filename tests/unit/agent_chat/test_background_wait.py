"""A Claude Code turn that ended its message but still runs background tasks.

The CLI stays alive and wakes the agent again once its background shells or
agents finish. Until then the answer reads finished while the turn is not, so
the translator says what the turn waits for (``background_wait``).
"""

from __future__ import annotations

from typing import Any

import pytest

from dodaios.agent_chat.runner_cli import _ClaudeState, translate_claude_line


def _stream(event: dict[str, Any]) -> dict[str, Any]:
    return {"type": "stream_event", "event": event, "session_id": "s1"}


def _start(mid: str) -> dict[str, Any]:
    return _stream({"type": "message_start", "message": {"id": mid}})


def _stop(reason: str) -> dict[str, Any]:
    return _stream({"type": "message_delta", "delta": {"stop_reason": reason}, "usage": {}})


def _task(subtype: str, task_id: str, **extra: Any) -> dict[str, Any]:
    return {"type": "system", "subtype": subtype, "task_id": task_id, **extra}


def _waits(lines: list[dict[str, Any]], st: _ClaudeState | None = None) -> list[list[str]]:
    st = st or _ClaudeState(turn_id="t1")
    return [
        ev["payload"]["tasks"]
        for line in lines
        for ev in translate_claude_line(line, st)
        if ev["kind"] == "background_wait"
    ]


def _beside(
    lines: list[dict[str, Any]], st: _ClaudeState | None = None
) -> list[list[tuple[str, str]]]:
    """What each ``background_tasks`` event lists, as (text, kind)."""
    st = st or _ClaudeState(turn_id="t1")
    return [
        [(task["text"], task["kind"]) for task in ev["payload"]["tasks"]]
        for line in lines
        for ev in translate_claude_line(line, st)
        if ev["kind"] == "background_tasks"
    ]


def test_work_beside_the_agent_is_named_while_it_still_writes() -> None:
    lines = [
        _start("m1"),
        _task("task_started", "b1", task_type="local_bash", description="Run the full test suite"),
        _stop("tool_use"),
        _start("m2"),
        _task("task_started", "m7", task_type="monitor", description="Watch the deploy"),
        _stop("tool_use"),
        _task("task_notification", "b1", status="completed"),
        _start("m3"),
        _task("task_updated", "m7", patch={"status": "completed"}),
    ]
    assert _beside(lines) == [
        [("Run the full test suite", "shell")],
        [("Run the full test suite", "shell"), ("Watch the deploy", "monitor")],
        [("Watch the deploy", "monitor")],
        [],
    ]
    # The agent never ended its message: nothing waits.
    assert _waits(lines) == []


def test_a_sub_agent_counts_as_beside_the_agent_only_in_the_background() -> None:
    lines = [
        _task("task_started", "a1", task_type="local_agent", subagent_type="Explore",
              description="Find the route"),
        _task("task_started", "a2", task_type="local_agent", subagent_type="Explore",
              description="Read the docs", is_backgrounded=True),
        _task("task_updated", "a1", patch={"is_backgrounded": True}),
        _task("task_updated", "a2", patch={"status": "completed"}),
    ]
    assert _beside(lines) == [
        [("Read the docs", "agent")],
        [("Find the route", "agent"), ("Read the docs", "agent")],
        [("Find the route", "agent")],
    ]


def test_a_command_the_agent_waits_for_does_not_run_beside_it() -> None:
    # Claude Code 2.x makes a task of every command that runs for more than a
    # moment, and says whether the agent waits for it (line shapes from a real run).
    lines = [
        _task("task_started", "f1", task_type="local_bash", description="Sleep then echo",
              is_backgrounded=False, tool_use_id="toolu_fg"),
        _task("task_started", "b1", task_type="local_bash", description="Run the suite",
              is_backgrounded=True, tool_use_id="toolu_bg"),
        _task("task_notification", "f1", status="completed"),
        _task("task_started", "f2", task_type="local_bash", description="Build the bundle",
              is_backgrounded=False, tool_use_id="toolu_fg2"),
        # The agent stops waiting for the build: it runs beside it from here on.
        _task("task_updated", "f2", patch={"is_backgrounded": True}),
        _task("task_updated", "b1", patch={"status": "completed"}),
    ]
    assert _beside(lines) == [
        [("Run the suite", "shell")],
        [("Run the suite", "shell"), ("Build the bundle", "shell")],
        [("Build the bundle", "shell")],
    ]


@pytest.mark.parametrize("status", ["completed", "failed", "cancelled"])
def test_overview_task_snapshots_follow_concurrent_shells(status: str) -> None:
    foreground = {"id": "fg", "text": "Build", "kind": "shell"}
    background = {"id": "bg", "text": "Test", "kind": "shell"}
    monitor = {"id": "watch", "text": "Watch", "kind": "monitor"}
    steps = [
        (_task("task_started", "fg", task_type="local_bash", description="Build",
               is_backgrounded=False), []),
        (_task("task_started", "bg", task_type="local_bash", description="Test",
               is_backgrounded=True), [background]),
        (_task("task_progress", "bg", description="Still running"), [background]),
        (
            _task("task_started", "watch", task_type="monitor", description="Watch"),
            [background, monitor],
        ),
        (_task("task_updated", "bg", patch={"is_backgrounded": False}), [monitor]),
        (_task("task_updated", "fg", patch={"is_backgrounded": True}), [foreground, monitor]),
        (_task("task_updated", "fg", patch={"status": status}), [monitor]),
        (_task("task_notification", "watch", status="completed"), []),
        (_task("task_notification", "bg", status="completed"), []),
    ]
    state = _ClaudeState(turn_id="t1")
    listed: list[dict[str, str]] = []
    for line, expected in steps:
        for event in translate_claude_line(line, state):
            if event["kind"] == "background_tasks":
                listed = event["payload"]["tasks"]
        assert listed == expected, line


def test_overview_wait_does_not_list_a_foreground_shell() -> None:
    assert _waits([
        _start("m1"),
        _task("task_started", "fg", task_type="local_bash", description="Build",
              is_backgrounded=False),
        _task("task_started", "bg", task_type="local_bash", description="Test",
              is_backgrounded=True),
        _stop("end_turn"),
        _task("task_updated", "bg", patch={"is_backgrounded": False}),
    ]) == [["Test"], []]


def test_a_background_agent_names_the_call_that_opens_its_conversation() -> None:
    st = _ClaudeState(turn_id="t1")
    lines = [
        _task("task_started", "a1", task_type="local_agent", subagent_type="Explore",
              description="Read the docs", is_backgrounded=True, tool_use_id="toolu_spawn"),
        _task("task_started", "b1", task_type="local_bash", description="pytest",
              is_backgrounded=True, tool_use_id="toolu_bash"),
    ]
    listed = [
        ev["payload"]["tasks"]
        for line in lines
        for ev in translate_claude_line(line, st)
        if ev["kind"] == "background_tasks"
    ]
    assert listed[-1] == [
        {"id": "a1", "text": "Read the docs", "kind": "agent", "agent_id": "toolu_spawn"},
        {"id": "b1", "text": "pytest", "kind": "shell", "call_id": "toolu_bash"},
    ]


def test_an_unchanged_list_is_not_said_twice() -> None:
    lines = [
        _task("task_started", "b1", task_type="local_bash", description="pytest"),
        _task("task_progress", "b1", description="still running"),
        _task("task_updated", "b1", patch={"status": "running"}),
        _start("m1"),
        _stop("end_turn"),
    ]
    assert _beside(lines) == [[("pytest", "shell")]]


def test_an_ended_message_with_open_shells_waits_on_them() -> None:
    lines = [
        _start("m1"),
        _task("task_started", "b1", task_type="local_bash", description="Run the full test suite"),
        _task("task_started", "b2", task_type="local_bash", description="git push\nmore"),
        _stop("tool_use"),
        _start("m2"),
        _stop("end_turn"),
        _task("task_notification", "b2", status="completed"),
        _task("task_notification", "b1", status="completed"),
        _start("m3"),
        _stop("end_turn"),
    ]
    assert _waits(lines) == [
        ["Run the full test suite", "git push"],
        ["Run the full test suite"],
        [],
    ]


def test_the_agent_waking_up_clears_the_wait() -> None:
    lines = [
        _start("m1"),
        _task("task_started", "b1", task_type="local_bash", description="sleep 600"),
        _stop("end_turn"),
        _start("m2"),
    ]
    assert _waits(lines) == [["sleep 600"], []]


def test_a_result_line_with_open_tasks_waits_too() -> None:
    lines = [
        _task("task_started", "b1", task_type="local_bash", description="pytest"),
        {"type": "result", "subtype": "success", "result": "Done.", "session_id": "s1"},
    ]
    assert _waits(lines) == [["pytest"]]


def test_no_wait_without_open_tasks_or_while_the_agent_works() -> None:
    lines = [
        _start("m1"),
        _task("task_started", "b1", task_type="local_bash", description="sleep 8"),
        _stop("tool_use"),
        _task("task_notification", "b1", status="completed"),
        _start("m2"),
        _stop("end_turn"),
        {"type": "result", "subtype": "success", "result": "Done.", "session_id": "s1"},
    ]
    assert _waits(lines) == []


def test_a_task_patched_to_a_final_status_is_no_longer_open() -> None:
    lines = [
        _task("task_started", "a1", task_type="local_agent", description="Review the diff",
              tool_use_id="toolu_a", subagent_type="general-purpose", is_backgrounded=True),
        _task("task_updated", "a1", patch={"status": "running"}),
        _stop("end_turn"),
        _task("task_updated", "a1", patch={"status": "completed"}),
    ]
    assert _waits(lines) == [["Review the diff"], []]


# ------------------------------------------------------------- Grok Build
#
# Grok's stream-json has no task lines: its background work shows only as the
# tool result that started it and the words of a later one (grok 1.0.77).


def _grok_call(call_id: str, name: str, **args: Any) -> dict[str, Any]:
    return {
        "type": "assistant",
        "message": {
            "id": f"m-{call_id}",
            "content": [{"type": "tool_use", "id": call_id, "name": name, "input": args}],
        },
        "session_id": "g1",
    }


def _grok_result(call_id: str, text: str) -> dict[str, Any]:
    return {
        "type": "user",
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": call_id, "content": text}],
        },
        "session_id": "g1",
    }


def _grok_state() -> _ClaudeState:
    return _ClaudeState(turn_id="t1", grok=True)


def test_grok_background_shell_monitor_and_subagent_are_open_tasks() -> None:
    st = _grok_state()
    lines = [
        _start("m1"),
        _grok_call("c1", "run_terminal_command", command="npm test", description="Run tests",
                   background=True),
        _grok_result("c1", "<task-id>01a0-b1</task-id>\n<task-type>bash</task-type>\n"),
        _grok_call("c2", "monitor", command="python watch.py", description="Watch CI"),
        _grok_result(
            "c2", "Monitor started (task 01a0-m1, timeout 36000000ms).\nYou will be notified."
        ),
        _grok_call("c3", "spawn_subagent", description="Review the diff", prompt="..."),
        _grok_result(
            "c3",
            "Subagent started in background.\nsubagent_id: 01a0-s1\ntype: code-reviewer\n"
            "description: Review the diff\n",
        ),
        _stop("end_turn"),
    ]
    assert _waits(lines, st) == [["Run tests", "Watch CI", "Review the diff"]]


def test_grok_background_work_is_named_as_it_starts_and_ends() -> None:
    lines = [
        _start("m1"),
        _grok_call("c1", "run_terminal_command", command="npm test", description="Run tests",
                   background=True),
        _grok_result("c1", "<task-id>01a0-b1</task-id>\n<task-type>bash</task-type>\n"),
        _grok_call("c2", "monitor", command="python watch.py", description="Watch CI"),
        _grok_result(
            "c2", "Monitor started (task 01a0-m1, timeout 36000000ms).\nYou will be notified."
        ),
        _grok_call("c3", "spawn_subagent", description="Review the diff", prompt="..."),
        _grok_result(
            "c3",
            "Subagent started in background.\nsubagent_id: 01a0-s1\ntype: code-reviewer\n"
            "description: Review the diff\n",
        ),
        _grok_call("c4", "read_file", path="a.txt"),
        _grok_result("c4", 'ok\nBackground task "01a0-b1" completed'),
        {"type": "result", "subtype": "success", "result": "Done.", "session_id": "g1"},
    ]
    assert _beside(lines, _grok_state()) == [
        [("Run tests", "shell")],
        [("Run tests", "shell"), ("Watch CI", "monitor")],
        [("Run tests", "shell"), ("Watch CI", "monitor"), ("Review the diff", "agent")],
        [("Watch CI", "monitor"), ("Review the diff", "agent")],
        [],
    ]


def test_grok_task_end_reminders_close_tasks() -> None:
    st = _grok_state()
    lines = [
        _start("m1"),
        _grok_call("c1", "run_terminal_command", command="sleep 5", background=True),
        _grok_result("c1", "<task-id>01a0-b1</task-id>\n<task-type>bash</task-type>\n"),
        _grok_call("c2", "spawn_subagent", description="Run tests"),
        _grok_result("c2", "Subagent started in background.\nsubagent_id: 01a0-s1\n"),
        _stop("end_turn"),
        _start("m2"),
        _grok_call("c3", "run_terminal_command", command="git status"),
        _grok_result(
            "c3",
            "clean\n<system-reminder>\nBackground task \"01a0-b1\" completed (exit code: 0).\n"
            "</system-reminder>",
        ),
        _grok_call("c4", "get_command_or_subagent_output", task_ids=["01a0-s1"]),
        _grok_result(
            "c4", "=== Task 01a0-s1 ===\nCommand: [subagent] Run tests\nStatus: completed\n"
        ),
        _stop("end_turn"),
    ]
    assert _waits(lines, st) == [["sleep 5", "Run tests"], []]
    assert st.open_tasks == {}


def test_a_live_status_block_keeps_the_task_open() -> None:
    st = _grok_state()
    lines = [
        _grok_call("c1", "run_terminal_command", command="sleep 9", background=True),
        _grok_result("c1", "<task-id>01a0-b1</task-id>"),
        _grok_result("c2", "=== Task 01a0-b1 ===\nStatus: running\n"),
    ]
    _waits(lines, st)
    assert list(st.open_tasks) == ["01a0-b1"]


def test_grok_result_clears_whatever_is_left() -> None:
    """Grok prints its result only after every background task ended."""
    st = _grok_state()
    lines = [
        _grok_call("c1", "run_terminal_command", background=True),
        _grok_result("c1", "<task-id>01a0-b1</task-id>"),
        _stop("end_turn"),
        {"type": "result", "subtype": "success", "result": "Done.", "session_id": "g1"},
    ]
    assert _waits(lines, st) == [["background task"], []]
    assert st.open_tasks == {}


def test_claude_output_that_looks_like_grok_tasks_is_ignored() -> None:
    st = _ClaudeState(turn_id="t1")
    _waits([_grok_result("c1", "<task-id>x1</task-id>"), _stop("end_turn")], st)
    assert st.open_tasks == {}


def test_an_idle_grok_turn_without_named_tasks_gets_a_generic_wait() -> None:
    from dodaios.agent_chat.runner_cli import GROK_BACKGROUND_WORK, grok_idle_wait

    st = _grok_state()
    _waits([_start("m1"), _stop("end_turn")], st)
    events = grok_idle_wait(st)
    assert [e["payload"]["tasks"] for e in events] == [[GROK_BACKGROUND_WORK]]
    assert grok_idle_wait(st) == []  # said once
    # The agent wakes: the wait is taken back.
    assert _waits([_start("m2")], st) == [[]]


def test_no_generic_wait_for_claude_or_after_the_result() -> None:
    from dodaios.agent_chat.runner_cli import grok_idle_wait

    claude = _ClaudeState(turn_id="t1")
    _waits([_start("m1"), _stop("end_turn")], claude)
    assert grok_idle_wait(claude) == []
    st = _grok_state()
    _waits([_stop("end_turn"), {"type": "result", "result": "ok", "session_id": "g1"}], st)
    assert grok_idle_wait(st) == []


def test_a_file_that_mentions_a_task_id_opens_no_task() -> None:
    st = _grok_state()
    lines = [
        _grok_call("c1", "read_file", path="notes.md"),
        _grok_result("c1", "Example output: <task-id>01a0-x</task-id>"),
        _stop("end_turn"),
    ]
    assert _waits(lines, st) == []
    assert st.open_tasks == {}


def test_an_unknown_task_status_keeps_the_task_open() -> None:
    st = _ClaudeState(turn_id="t1")
    lines = [
        _task("task_started", "b1", task_type="local_bash", description="deploy"),
        _task("task_updated", "b1", patch={"status": "paused_for_input"}),
        _stop("end_turn"),
        _task("task_updated", "b1", patch={"status": "killed"}),
    ]
    assert _waits(lines, st) == [["deploy"], []]


def test_a_task_ending_after_the_result_means_the_agent_answers_again() -> None:
    from dodaios.agent_chat.runner_cli import _answer_settled

    st = _ClaudeState(turn_id="t1")
    result = {"type": "result", "subtype": "success", "result": "Started.", "session_id": "s1"}
    _waits([_task("task_started", "b1", task_type="local_bash", description="pytest"), result], st)
    assert not _answer_settled(st)  # a task is open
    _waits([_task("task_notification", "b1", status="completed")], st)
    assert not _answer_settled(st)  # Claude Code wakes with the task's outcome
    _waits([_start("m2")], st)
    assert not _answer_settled(st)  # it works on the late answer
    _waits([_stop("end_turn"), {**result, "result": "Tests pass."}], st)
    assert _answer_settled(st)


def test_grok_is_settled_on_its_result() -> None:
    from dodaios.agent_chat.runner_cli import _answer_settled

    st = _grok_state()
    _waits(
        [
            _start("m1"),
            _grok_call("c1", "monitor", description="Watch CI"),
            _grok_result("c1", "Monitor started (task 01a0-m1, timeout 1ms)."),
            _stop("end_turn"),
        ],
        st,
    )
    assert not _answer_settled(st)
    _waits([{"type": "result", "subtype": "success", "result": "Done.", "session_id": "g1"}], st)
    assert _answer_settled(st)


def test_a_tool_use_summary_becomes_the_runs_title():
    st = _ClaudeState(turn_id="t1")
    out = translate_claude_line(
        {
            "type": "tool_use_summary",
            "summary": "Read  a.txt\nand listed files",
            "preceding_tool_use_ids": ["toolu_1", "toolu_2"],
            "session_id": "s",
        },
        st,
    )
    expected = {
        "turn_id": "t1",
        "summary": "Read a.txt and listed files",
        "call_ids": ["toolu_1", "toolu_2"],
    }
    assert [(e["kind"], e["payload"]) for e in out] == [("tool_summary", expected)]
    # Nothing to title, no event.
    empty = {"type": "tool_use_summary", "summary": "", "preceding_tool_use_ids": ["x"]}
    assert translate_claude_line(empty, st) == []


@pytest.mark.parametrize("runner", ["claude-cli", "glm-cli"])
def test_monitor_outcome_is_scoped_redacted_and_replay_safe(runner: str) -> None:
    st = _ClaudeState(turn_id="t1", runner=runner)
    start = _task(
        "task_started", "m", task_type="local_monitor", description="Watch password=examplevalue",
        tool_use_id="watch-call",
    )
    end = _task("task_updated", "m", patch={"status": "failed", "exit_code": 7})
    snapshots = [
        ev["payload"]
        for line in [start, start, end, end, start]
        for ev in translate_claude_line(line, st)
        if ev["kind"] == "background_tasks"
    ]
    assert len(snapshots) == 2
    assert snapshots[0]["tasks"] == [
        {
            "id": "m", "text": "Watch password=<redacted:labelled_secret>",
            "kind": "monitor", "call_id": "watch-call",
        }
    ]
    assert snapshots[1] == {
        "turn_id": "t1", "tasks": [],
        "ended": [{"id": "m", "status": "failed", "exit_code": 7}],
    }
    assert not st.open_tasks


def test_child_monitor_is_scoped_to_its_own_agent_even_when_task_ids_overlap() -> None:
    st = _ClaudeState(turn_id="t1")
    start = _task("task_started", "m", task_type="monitor")
    translate_claude_line(start, st)
    child = translate_claude_line({**start, "parent_tool_use_id": "child"}, st)
    assert child[0]["payload"]["agent_id"] == "child"
    end = _task("task_notification", "m", status="cancelled", parent_tool_use_id="child")
    result = translate_claude_line(end, st)
    assert result[0]["payload"] == {
        "turn_id": "t1", "agent_id": "child", "tasks": [],
        "ended": [{"id": "m", "status": "cancelled"}],
    }
    assert st.open_tasks == {"m": "monitor"}
    assert not st.agents["child"].open_tasks


def test_three_shells_and_a_monitor_keep_ids_across_mixed_outcomes() -> None:
    st = _grok_state()
    for call_id in ["a", "b", "c"]:
        _waits([
            _grok_call(call_id, "run_terminal_command", description="Test"),
            _grok_result(call_id, f"<task-id>task-{call_id}</task-id>"),
        ], st)
    _waits([_grok_call("watch", "monitor", description="Watch")], st)
    receipt = _grok_result("watch", "Monitor started (task m, timeout 1ms).")
    snapshots = [
        ev["payload"]
        for line in [
            receipt,
            _grok_result("poll", "=== Task task-b ===\nStatus: paused_for_input"),
            _grok_result("poll2", 'Background task "task-a" completed (exit code: 0).\n'
                         'Background task "task-b" failed (exit code: 5).\n'
                         'Background task "m" stopped'),
            receipt,
            {"type": "result", "subtype": "success", "result": "Done."},
        ]
        for ev in translate_claude_line(line, st)
        if ev["kind"] == "background_tasks"
    ]
    assert len(snapshots) == 3
    assert [row["call_id"] for row in snapshots[0]["tasks"]] == ["a", "b", "c", "watch"]
    assert snapshots[0]["tasks"][-1]["kind"] == "monitor"
    assert snapshots[1]["ended"] == [
        {"id": "task-a", "status": "finished", "exit_code": 0},
        {"id": "task-b", "status": "failed", "exit_code": 5},
        {"id": "m", "status": "cancelled"},
    ]
    assert snapshots[2]["ended"] == [{"id": "task-c", "status": "unknown"}]


def test_nested_agent_completion_does_not_finish_the_parent() -> None:
    st = _ClaudeState(turn_id="t1")
    start = _task(
        "task_started", "a", task_type="local_agent", is_backgrounded=True,
        tool_use_id="inner", parent_tool_use_id="outer",
    )
    end = _task("task_notification", "a", status="completed", parent_tool_use_id="outer")
    events = [ev for line in (start, end) for ev in translate_claude_line(line, st)]
    assert [ev["payload"]["agent_id"] for ev in events] == ["inner", "outer", "inner", "outer"]
    assert events[2]["payload"]["parent_agent_id"] == "outer"
    assert events[2]["kind"] == "subagent_finished"


def test_task_status_wait_and_timeout_preserve_reported_output() -> None:
    lines = [
        _task("task_started", "c", task_type="local_bash", description="Check", status="pending"),
        _task("task_updated", "c", patch={"status": "waiting", "waiting_for": "Build"}),
        _task("task_updated", "c", patch={"status": "running", "percent": 52}),
        _task("task_notification", "c", status="timed_out", stderr="deadline"),
    ]
    state = _ClaudeState(turn_id="t")
    updates = [
        event["payload"]
        for line in lines
        for event in translate_claude_line(line, state)
        if event["kind"] == "background_tasks"
    ]
    assert updates[0]["tasks"][0]["status"] == "queued"
    assert updates[1]["tasks"][0]["waiting_for"] == "Build"
    assert "waiting_for" not in updates[2]["tasks"][0]
    assert updates[2]["tasks"][0]["progress"] == 52
    assert updates[3]["ended"][0]["status"] == "timeout"
    assert updates[3]["ended"][0]["stderr"] == "deadline"
