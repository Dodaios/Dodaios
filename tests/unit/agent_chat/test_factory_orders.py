"""The Factory reducer: a thread's event log folded into its current order.

Every stage of an order has to be backed by an event. These tests feed the
replayable logs of ``tests/fakes/factory_orders.py`` to ``OrderTracker`` and
check what it reports, and that it reports the same however the log arrives.
"""

from __future__ import annotations

import hashlib
from typing import Any

import pytest

from dodaios.agent_chat.factory_orders import (
    MAX_CHANGED,
    MAX_INPUT_LIST,
    MAX_INPUT_STRING,
    MAX_LINEAGE,
    MAX_MENTIONS,
    OrderTracker,
    cap_input,
    check_kind,
    check_summary,
    diff_path,
    is_diff_tool,
    mentioned_files,
    summary_reports_failure,
)
from tests.fakes.factory_orders import (
    START_MS,
    OrderLog,
    artifact_run,
    normal_run,
    question_run,
    reconnect_log,
    reconnect_run,
    retry_run,
)

SID = "session-1"


def _fold(events: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
    tracker = OrderTracker(SID, **kwargs)
    tracker.feed(events)
    return tracker.snapshot()


def _open_turn(text: str = "Do the thing") -> OrderLog:
    log = OrderLog()
    log.say(text)
    log.start_turn("turn-1")
    return log


# ------------------------------------------------------------------ scenarios


def test_a_normal_run_is_one_delivered_order_with_its_revisions_and_check() -> None:
    events = normal_run()
    snap = _fold(events)

    assert snap["order"] == {
        "turn_id": "turn-1",
        "number": 1,
        "text": "Add a retry to the uploader",
        "started_ms": START_MS + 1_000,
    }
    assert (snap["revisions"], snap["files"]) == (3, 2)
    latest = snap["revision"]
    assert latest["id"] == "r-" + hashlib.sha256(f"{SID}:call-3".encode()).hexdigest()[:6]
    assert (latest["number"], latest["call_id"], latest["tool"]) == (3, "call-3", "Write")
    assert latest["path"] == "tests/test_uploader.py"
    assert latest["input"]["content"].startswith("def test_retry")
    assert latest["by_subagent"] is False
    # The latest revision of each file, newest first: the second edit stands for the uploader.
    assert [(r["path"], r["number"]) for r in snap["changed"]] == [
        ("tests/test_uploader.py", 3),
        ("src/uploader.py", 2),
    ]
    assert [(entry["number"], entry["path"]) for entry in snap["lineage"]] == [
        (1, "src/uploader.py"),
        (2, "src/uploader.py"),
        (3, "tests/test_uploader.py"),
    ]
    assert set(snap["lineage"][0]) == {"number", "id", "path", "at_ms"}
    check = snap["check"]
    assert check["id"] == "c-" + hashlib.sha256(f"{SID}:call-4".encode()).hexdigest()[:6]
    assert check["command"] == "pytest tests/test_uploader.py -q"
    assert (check["kind"], check["passed"], check["summary"]) == ("test", True, "3 passed")
    assert (check["revision"], snap["checks"]) == (3, 1)
    assert snap["finished"] == {"status": "done", "at_ms": events[-1]["ts_ms"], "error": ""}
    assert snap["question"] is None and snap["waiting_on"] == []
    assert snap["seq"] == events[-1]["seq"]


def test_a_question_opens_mid_turn_closes_and_the_work_goes_on() -> None:
    events = question_run()
    asked = next(i for i, event in enumerate(events) if event["kind"] == "question_required")
    tracker = OrderTracker(SID)

    tracker.feed(events[: asked + 1])
    question = tracker.snapshot()["question"]
    assert question["id"] == "question-1"
    assert (question["kind"], question["deferred"]) == ("question", False)
    assert question["asked_ms"] == events[asked]["ts_ms"]
    assert (question["tool"], question["summary"]) == ("", "")
    first, second = question["prompts"]
    assert first == {
        "text": "Which format should the new file have?",
        "options": [
            {"label": "TOML", "description": "Matches pyproject"},
            {"label": "YAML", "description": "Matches the CI files"},
        ],
        "multi": False,
        "recommended": 0,
    }
    assert (second["multi"], second["recommended"], len(second["options"])) == (True, None, 3)
    assert tracker.snapshot()["revisions"] == 1

    tracker.feed(events)
    done = tracker.snapshot()
    assert done["question"] is None
    assert (done["revisions"], done["files"]) == (2, 2)
    assert done["finished"]["status"] == "done"


def test_a_retry_keeps_both_revisions_and_ends_on_the_passing_check() -> None:
    events = retry_run()
    failed_at = next(
        i for i, event in enumerate(events) if event["payload"].get("is_error") is True
    )
    tracker = OrderTracker(SID)

    tracker.feed(events[: failed_at + 1])
    red = tracker.snapshot()["check"]
    assert (red["passed"], red["summary"], red["revision"]) == (False, "1 failed, 2 passed", 1)

    tracker.feed(events)
    snap = tracker.snapshot()
    assert (snap["revisions"], snap["files"], snap["checks"]) == (2, 1, 2)
    assert [(e["number"], e["path"]) for e in snap["lineage"]] == [
        (1, "lib/dates.py"),
        (2, "lib/dates.py"),
    ]
    assert len({entry["id"] for entry in snap["lineage"]}) == 2
    assert [r["number"] for r in snap["changed"]] == [2]
    green = snap["check"]
    assert (green["passed"], green["summary"], green["revision"]) == (True, "3 passed", 2)
    assert green["command"] == "python -m pytest tests/test_dates.py"


def test_a_dropped_connection_gives_the_same_order_as_the_whole_log() -> None:
    whole = _fold(reconnect_log())
    tracker = OrderTracker(SID)
    for batch in reconnect_run():
        tracker.feed(batch)
    assert tracker.snapshot() == whole
    # The second turn is the order now; nothing of the first one is left on it.
    assert whole["order"]["number"] == 2
    assert whole["order"]["text"] == "Now document the retry"
    assert whole["order"]["turn_id"] == "turn-2"
    assert (whole["revisions"], whole["files"]) == (1, 1)
    assert [r["path"] for r in whole["changed"]] == ["README.md"]
    assert whole["check"] is None and whole["checks"] == 0
    assert whole["finished"]["status"] == "done"


# ---------------------------------------------------------- batch invariance


@pytest.mark.parametrize(
    "scenario", [normal_run, question_run, retry_run, reconnect_log, artifact_run]
)
def test_one_batch_and_many_overlapping_batches_give_the_same_snapshot(scenario: Any) -> None:
    events = scenario()
    whole = _fold(events)

    one_by_one = OrderTracker(SID)
    for event in events:
        one_by_one.feed([event])
    assert one_by_one.snapshot() == whole

    overlapping = OrderTracker(SID)
    for start in range(0, len(events), 2):
        # Each batch repeats two events of the one before it, newest first.
        overlapping.feed(list(reversed(events[max(0, start - 2) : start + 2])))
    assert overlapping.snapshot() == whole

    # Every prefix read step by step is the prefix read at once.
    stepwise = OrderTracker(SID)
    for end in range(1, len(events) + 1):
        stepwise.feed(events[end - 1 : end])
        assert stepwise.snapshot() == _fold(events[:end])


def test_a_repeated_or_late_batch_changes_nothing_and_starts_no_second_order() -> None:
    events = normal_run()
    tracker = OrderTracker(SID)
    tracker.feed(events)
    once = tracker.snapshot()

    tracker.feed(events)
    tracker.feed(events[:5])
    tracker.feed([])
    assert tracker.snapshot() == once
    assert once["order"]["number"] == 1 and once["revisions"] == 3


def test_an_event_that_was_never_stored_is_skipped() -> None:
    log = _open_turn()
    unsaved = dict(log.events[-1], seq=0, payload={"turn_id": "turn-9"})
    tracker = OrderTracker(SID)
    tracker.feed([*log.events, unsaved])
    assert tracker.snapshot()["order"]["turn_id"] == "turn-1"


def test_a_tracker_that_starts_at_the_latest_turn_numbers_it_like_a_full_replay() -> None:
    events = reconnect_log()
    first_len = len(normal_run())
    floor = events[first_len]["seq"] - 1  # one before the second order's message

    windowed = OrderTracker(SID, turns_before=1, after_seq=floor)
    windowed.feed(events)  # the events at or below the floor are skipped
    assert windowed.snapshot() == _fold(events)


# ------------------------------------------------------------------- orders


def test_a_new_turn_resets_the_order_and_counts_up() -> None:
    log = _open_turn("First")
    log.edit("c1", "a.py", "x", "y")
    log.run("c2", "pytest", "1 passed in 0.01s")
    log.add("question_required", turn_id="turn-1", question_id="q1", questions=[], deferred=True)
    log.text("See out.png")
    log.finish()
    before = _fold(log.events)
    assert before["revisions"] == 1 and before["check"] and before["question"]
    assert before["mentions"] and before["finished"]

    log.say("Second")
    waiting = _fold(log.events)
    # The message alone starts nothing: the order changes when its turn starts.
    assert waiting["order"]["number"] == 1 and waiting["order"]["text"] == "First"

    log.start_turn("turn-2")
    after = _fold(log.events)
    assert after["order"]["number"] == 2 and after["order"]["text"] == "Second"
    assert (after["revisions"], after["files"], after["checks"]) == (0, 0, 0)
    assert after["revision"] is None and after["lineage"] == [] and after["changed"] == []
    assert after["check"] is None and after["question"] is None
    assert after["finished"] is None and after["mentions"] == []


def test_a_message_sent_while_the_turn_runs_starts_no_order() -> None:
    log = _open_turn("Build the page")
    log.edit("c1", "page.html", "a", "b")
    log.say("Use the dark colours")
    snap = _fold(log.events)
    assert snap["order"]["number"] == 1
    assert snap["order"]["text"] == "Build the page"
    assert snap["revisions"] == 1


def test_the_order_text_is_what_the_person_typed_and_is_cut() -> None:
    log = OrderLog()
    log.say("the composed prompt with <attachment> blocks", typed="  Look at this  ")
    log.start_turn("turn-1")
    assert _fold(log.events)["order"]["text"] == "Look at this"

    long = OrderLog()
    long.say("x" * 5_000)
    long.start_turn("turn-1")
    assert len(_fold(long.events)["order"]["text"]) == 600


def test_no_turn_is_no_order() -> None:
    log = OrderLog()
    log.say("hello")
    snap = _fold(log.events)
    assert snap["order"] is None
    assert snap["revisions"] == 0 and snap["finished"] is None


def test_a_late_event_of_an_older_turn_does_not_touch_the_order() -> None:
    log = _open_turn("First")
    log.call("old", "Edit", {"file_path": "a.py", "old_string": "x", "new_string": "y"})
    log.finish()
    log.say("Second")
    log.start_turn("turn-2")
    # The first turn's edit reports back after the second one began.
    log.add("tool_result", turn_id="turn-1", call_id="old", output="ok", is_error=False)
    log.add("turn_finished", turn_id="turn-1", status="error", error="late")
    snap = _fold(log.events)
    assert snap["order"]["number"] == 2
    assert snap["revisions"] == 0 and snap["finished"] is None


def test_a_cleared_conversation_starts_the_count_over() -> None:
    log = _open_turn("Before")
    log.edit("c1", "a.py", "x", "y")
    log.finish()
    log.add("conversation_cleared")
    cleared = _fold(log.events)
    assert cleared["order"] is None and cleared["revisions"] == 0

    log.say("After")
    log.start_turn("turn-2")
    assert _fold(log.events)["order"] == {
        "turn_id": "turn-2",
        "number": 1,
        "text": "After",
        "started_ms": log.events[-1]["ts_ms"],
    }


# ---------------------------------------------------------------- revisions


def test_an_edit_that_failed_is_not_a_revision() -> None:
    log = _open_turn()
    log.call("c1", "Edit", {"file_path": "a.py", "old_string": "x", "new_string": "y"})
    log.result("c1", "String to replace not found", is_error=True)
    snap = _fold(log.events)
    assert snap["revisions"] == 0 and snap["revision"] is None and snap["changed"] == []


def test_an_edit_counts_only_once_its_result_is_there() -> None:
    log = _open_turn()
    log.call("c1", "Edit", {"file_path": "a.py", "old_string": "x", "new_string": "y"})
    assert _fold(log.events)["revisions"] == 0
    result = log.result("c1")
    snap = _fold(log.events)
    assert snap["revisions"] == 1
    assert snap["revision"]["at_ms"] == result["ts_ms"]


def test_a_result_without_its_call_and_a_tool_that_edits_nothing_are_no_revision() -> None:
    log = _open_turn()
    log.result("unknown-call")
    log.call("c1", "Read", {"file_path": "a.py"})
    log.result("c1", "contents")
    log.call("c2", "Bash", {"command": "ls"})
    log.result("c2", "a.py")
    snap = _fold(log.events)
    assert snap["revisions"] == 0 and snap["checks"] == 0


@pytest.mark.parametrize(
    ("name", "tool_input", "path"),
    [
        ("Edit", {"file_path": "src/a.py", "old_string": "a", "new_string": "b"}, "src/a.py"),
        ("MultiEdit", {"file_path": "src/b.py", "edits": []}, "src/b.py"),
        ("Write", {"path": "c.txt", "content": "x"}, "c.txt"),
        ("NotebookEdit", {"notebook_path": "n.ipynb", "new_source": "1"}, "n.ipynb"),
        ("str_replace_based_edit_tool", {"command": "create", "path": "d.py"}, "d.py"),
        ("create_file", {"filename": "e.py", "content": ""}, "e.py"),
        (
            "apply_patch",
            {"input": "*** Begin Patch\n*** Update File: lib/f.py\n@@\n-a\n+b\n*** End Patch"},
            "lib/f.py",
        ),
        ("apply_patch", "--- a/g.py\n+++ b/g.py\n@@\n-a\n+b\n", "g.py"),
        ("update_file", {"content": "no path named"}, ""),
    ],
)
def test_the_path_of_an_edit_is_read_like_the_thread_reads_it(
    name: str, tool_input: Any, path: str
) -> None:
    assert is_diff_tool(name)
    assert diff_path(name, tool_input) == path
    log = _open_turn()
    log.call("c1", name, tool_input)
    log.result("c1")
    snap = _fold(log.events)
    assert snap["revisions"] == 1 and snap["revision"]["path"] == path
    # The editor tool's own ``command`` field is never taken for a shell command.
    assert snap["checks"] == 0


def test_a_memory_write_names_its_file_in_the_result() -> None:
    log = _open_turn()
    log.call("c1", "society_wiki_note", {"text": "likes tea"})
    log.result("c1", '{"path": "memory/notes.md", "before": "", "after": "likes tea"}')
    assert _fold(log.events)["revision"]["path"] == "memory/notes.md"


@pytest.mark.parametrize(
    "name",
    [
        "Edit", "edit", "MultiEdit", "multi_edit", "Write", "create_file", "CreateFile",
        "write_file", "apply_patch", "ApplyPatch", "str_replace", "str_replace_based_edit_tool",
        "NotebookEdit", "notebook_edit", "update_file", "patch_file", " Edit ",
        "society_wiki_note", "society_memory", "society_memory_recall", "remember",
    ],
)  # fmt: skip
def test_the_editing_tools_are_the_ones_a_thread_draws_a_diff_for(name: str) -> None:
    """The names ``isDiffTool`` in ``toolDiff.ts`` takes, in both spellings."""
    assert is_diff_tool(name)


@pytest.mark.parametrize(
    "name",
    ["Read", "Bash", "Grep", "TodoWrite", "update_plan", "edit_image", "writer", "", None],
)
def test_a_tool_that_only_sounds_like_an_edit_is_none(name: Any) -> None:
    assert not is_diff_tool(name)


def test_memory_is_bounded_to_the_latest_files_and_a_short_lineage() -> None:
    log = _open_turn()
    for index in range(30):
        log.edit(f"c{index}", f"src/file_{index}.py", "a", "b")
    tracker = OrderTracker(SID)
    tracker.feed(log.events)
    snap = tracker.snapshot()
    assert (snap["revisions"], snap["files"]) == (30, 30)
    assert len(snap["changed"]) == MAX_CHANGED
    assert snap["changed"][0]["path"] == "src/file_29.py"
    assert [entry["number"] for entry in snap["lineage"]] == list(range(25, 31))
    assert len(snap["lineage"]) == MAX_LINEAGE
    # The table keeps 24 files; the oldest six are gone from the changed paths.
    paths = tracker.changed_paths()
    assert len(paths) == 24 and "src/file_5.py" not in paths and "src/file_6.py" in paths

    # A file that left the table and is changed again is still the same file.
    log.edit("again", "src/file_0.py", "b", "c")
    log.edit("slashes", "src\\file_1.py", "b", "c")
    tracker.feed(log.events)
    again = tracker.snapshot()
    assert (again["revisions"], again["files"]) == (32, 30)
    assert tracker.changed_paths()[:2] == ["src\\file_1.py", "src/file_0.py"]


def test_a_kept_tool_input_is_capped_at_every_depth() -> None:
    capped = cap_input(
        {
            "content": "x" * 20_000,
            "edits": [{"new_string": "y" * 20_000, "lines": list(range(100))}] * 100,
            "count": 7,
            "flag": True,
            "none": None,
        }
    )
    assert len(capped["content"]) == MAX_INPUT_STRING
    assert len(capped["edits"]) == MAX_INPUT_LIST
    assert len(capped["edits"][0]["new_string"]) == MAX_INPUT_STRING
    assert len(capped["edits"][0]["lines"]) == MAX_INPUT_LIST
    assert (capped["count"], capped["flag"], capped["none"]) == (7, True, None)

    log = _open_turn()
    log.call("c1", "Write", {"file_path": "big.txt", "content": "z" * 50_000})
    log.result("c1")
    kept = _fold(log.events)["revision"]["input"]
    assert len(kept["content"]) == MAX_INPUT_STRING and kept["file_path"] == "big.txt"


# -------------------------------------------------------------------- checks


def test_a_check_exists_only_once_its_command_came_back() -> None:
    log = _open_turn()
    log.call("c1", "Bash", {"command": "pytest -q"})
    running = _fold(log.events)
    assert running["check"] is None and running["checks"] == 0

    log.result("c1", "5 passed in 0.40s")
    done = _fold(log.events)
    assert done["checks"] == 1
    assert (done["check"]["kind"], done["check"]["passed"]) == ("test", True)
    assert done["check"]["at_ms"] == log.events[-1]["ts_ms"]


@pytest.mark.parametrize(
    ("command", "kind"),
    [
        ("pytest -q", "test"),
        ("py -3.11 -X utf8 -m pytest tests/unit -q 2>&1 | tail -5", "test"),
        ('& "C:\\Program Files\\Python311\\python.exe" -m pytest', "test"),
        ("cd app && npm test", "test"),
        ("npm run test:unit", "test"),
        ("pnpm test", "test"),
        ("yarn test", "test"),
        ("npx vitest run", "test"),
        ("pnpm vitest run", "test"),
        ("npx jest --ci", "test"),
        ("npx playwright test", "test"),
        ("cargo test --all", "test"),
        ("go test ./...", "test"),
        ("python -m unittest discover", "test"),
        ("uv run pytest", "test"),
        ("CI=1 pytest", "test"),
        ('bash -lc "cd x && cargo test"', "test"),
        ("python scripts/ci/run_tests_parallel.py --files-from sel.txt", "test"),
        ("ruff check . && pytest", "test"),
        ("python scripts/ci/run_gates.py --only layers", "gate"),
        ("python scripts/agent_done_gate.py", "gate"),
        ("npx tsc --noEmit", "types"),
        ("mypy dodaios", "types"),
        ("pyright", "types"),
        ("ruff check .", "lint"),
        ("npx eslint src", "lint"),
        ("flake8", "lint"),
        ("npm run build", "build"),
        ("cd dodaios/ui/web/frontend && npm ci && npm run build", "build"),
        ("vite build", "build"),
        ("cargo build --release", "build"),
        ("go build ./...", "build"),
        # A word in a line is not the program the line runs.
        ("grep pytest setup.cfg", ""),
        ('grep "a|pytest" notes.txt', ""),
        ("cat pytest.ini", ""),
        ("pip install ruff", ""),
        ("git commit -m 'run pytest; done'", ""),
        ("ruff format .", ""),
        ("npm install", ""),
        ("ls -la", ""),
        ("", ""),
    ],
)
def test_a_verification_command_is_known_by_the_program_it_runs(command: str, kind: str) -> None:
    assert check_kind(command) == kind


@pytest.mark.parametrize(
    ("name", "tool_input"),
    [
        ("Bash", {"command": "pytest -q"}),
        ("PowerShell", {"command": "pytest -q"}),
        ("RunCommand", {"cmd": "pytest -q"}),
        ("shell", {"command": ["bash", "-lc", "pytest -q"]}),
        ("exec_command", {"cmd": "pytest -q", "workdir": "."}),
        ("run_terminal_cmd", {"command": "pytest -q", "is_background": False}),
    ],
)
def test_every_clis_shell_tool_is_read_by_its_command_field(name: str, tool_input: Any) -> None:
    log = _open_turn()
    log.call("c1", name, tool_input)
    log.result("c1", "2 passed in 0.10s")
    check = _fold(log.events)["check"]
    assert check is not None and (check["kind"], check["summary"]) == ("test", "2 passed")


@pytest.mark.parametrize(
    ("output", "summary", "fails"),
    [
        ("===== 3 failed, 9 passed in 1.20s =====", "3 failed, 9 passed", True),
        ("12 passed in 0.31s", "12 passed", False),
        ("\x1b[32m12 passed\x1b[0m in 0.31s", "12 passed", False),
        ("2 passed, 1 error in 0.5s", "2 passed, 1 error", True),
        (" Test Files  1 passed (1)\n      Tests  4 passed (4)\n", "Tests 4 passed", False),
        (" Tests  1 failed | 3 passed (4)", "Tests 1 failed | 3 passed", True),
        ("Tests:       1 failed, 2 passed, 3 total", "Tests 1 failed, 2 passed, 3 total", True),
        ("test result: ok. 5 passed; 0 failed; 0 ignored", "5 passed; 0 failed", False),
        ("Ran 12 tests in 0.300s\n\nOK", "Ran 12 tests, OK", False),
        (
            "Ran 12 tests in 0.300s\n\nFAILED (failures=1)",
            "Ran 12 tests, FAILED (failures=1)",
            True,
        ),
        (
            "Success: no issues found in 12 source files",
            "Success: no issues found in 12 source files",
            False,
        ),
        ("Found 3 errors in 2 files (checked 12 source files)", "Found 3 errors in 2 files", True),
        ("All checks passed!", "All checks passed", False),
        ("3 problems (0 errors, 3 warnings)", "3 problems (0 errors, 3 warnings)", False),
        ([{"type": "text", "text": "9 passed, 1 warning in 2.0s"}], "9 passed, 1 warning", False),
        ("built in 4.2s", "", False),
        (None, "", False),
    ],
)
def test_the_summary_is_the_outputs_own_result_line(
    output: Any, summary: str, fails: bool
) -> None:
    assert check_summary(output) == summary
    assert summary_reports_failure(summary) is fails


def test_a_check_fails_on_an_error_or_on_a_failure_count() -> None:
    log = _open_turn()
    log.run("c1", "pytest", "no result line", is_error=True)
    assert _fold(log.events)["check"]["passed"] is False
    assert _fold(log.events)["check"]["summary"] == ""

    # Piped through ``tail`` the exit code is lost; the count still says it failed.
    log.run("c2", "pytest | tail -3", "2 failed, 1 passed in 0.3s")
    assert _fold(log.events)["check"]["passed"] is False

    # No error and no result line: it ran, and nothing more is known.
    log.run("c3", "pytest", "no result line")
    assert _fold(log.events)["check"]["passed"] is None


def test_a_check_passed_only_when_a_result_line_says_so() -> None:
    # A real case: the interpreter could not start, the shell still ended without an error.
    log = _open_turn()
    log.run("c1", "python -m pytest -q", "python.exe: access denied")
    unread = _fold(log.events)["check"]
    assert (unread["kind"], unread["passed"], unread["summary"]) == ("test", None, "")

    log.run("c2", "python -m pytest -q", ".............\n13 passed in 0.21s")
    read = _fold(log.events)["check"]
    assert (read["passed"], read["summary"]) == (True, "13 passed")


def test_the_files_a_command_names_are_kept_as_names_only() -> None:
    log = _open_turn()
    command = (
        "cat > textutil.py <<'EOF'\nimport re\nEOF\n"
        "cat > tests\\unit\\test_textutil.py <<'EOF'\nx = 1\nEOF\n"
        "sed -i 's/a/b/' ./src/app.ts && curl https://example.org/logo.png"
    )
    log.run("c1", command, "done")
    tracker = OrderTracker(SID)
    tracker.feed(log.events)
    named = tracker.named()
    assert [entry["name"] for entry in named] == [
        "textutil.py", "tests/unit/test_textutil.py", "src/app.ts",
    ]  # fmt: skip
    assert {entry["call_id"] for entry in named} == {"c1"}
    # A command is no editing tool: naming a file is not yet a change.
    snap = tracker.snapshot()
    assert (snap["revisions"], snap["files"], snap["revision"]) == (0, 0, None)
    assert tracker.last_change_ms() == 0


def test_a_new_order_forgets_the_names_of_the_one_before() -> None:
    log = _open_turn()
    log.run("c1", "echo x > notes.txt", "")
    log.finish()
    log.say("Next")
    log.start_turn("turn-2")
    tracker = OrderTracker(SID)
    tracker.feed(log.events)
    assert tracker.named() == []


def test_the_command_of_a_check_is_cut() -> None:
    log = _open_turn()
    log.run("c1", "pytest " + "tests/unit/very_long_name.py " * 40, "1 passed in 0.1s")
    assert len(_fold(log.events)["check"]["command"]) == 240


def test_the_test_run_after_the_latest_revision_is_shown_before_a_later_lint_run() -> None:
    log = _open_turn()
    log.edit("c1", "a.py", "x", "y")
    log.run("c2", "pytest", "4 passed in 0.2s")
    log.run("c3", "ruff check .", "Found 2 errors.", is_error=True)
    snap = _fold(log.events)
    # Both ran after revision 1: the tests stand for it.
    assert (snap["check"]["kind"], snap["check"]["passed"], snap["checks"]) == ("test", True, 2)

    # A new revision: the test run is older than it, so the latest check of any kind shows.
    log.edit("c4", "a.py", "y", "z")
    stale = _fold(log.events)
    assert (stale["check"]["kind"], stale["check"]["revision"], stale["revisions"]) == (
        "lint",
        1,
        2,
    )

    log.run("c5", "npm run build", "built in 2s")
    assert _fold(log.events)["check"]["kind"] == "build"

    log.run("c6", "pytest", "4 passed in 0.2s")
    fresh = _fold(log.events)
    assert (fresh["check"]["kind"], fresh["check"]["revision"], fresh["checks"]) == ("test", 2, 4)


# ----------------------------------------------------------------- questions


def test_an_approval_card_opens_and_closes() -> None:
    log = _open_turn()
    asked = log.add(
        "approval_required",
        turn_id="turn-1",
        approval_id="approval-1",
        call_id="c1",
        name="Bash",
        input={"command": "git push"},
        summary="git push origin main " * 30,
        brief="",
        why="Publish the fix",
    )
    question = _fold(log.events)["question"]
    assert question == {
        "id": "approval-1",
        "kind": "approval",
        "deferred": False,
        "asked_ms": asked["ts_ms"],
        "prompts": [],
        "tool": "Bash",
        # ``brief`` is empty, so the summary is next; it is cut at 300 characters.
        "summary": ("git push origin main " * 30).strip()[:300],
    }

    log.add("approval_resolved", turn_id="turn-1", approval_id="approval-1", decision="allow")
    assert _fold(log.events)["question"] is None


def test_the_approval_line_is_the_brief_then_the_summary_then_the_reason() -> None:
    def summary_of(**fields: str) -> str:
        log = _open_turn()
        log.add("approval_required", turn_id="turn-1", approval_id="a", name="Bash", **fields)
        return _fold(log.events)["question"]["summary"]

    assert summary_of(brief="Push main", summary="git push", why="Publish") == "Push main"
    assert summary_of(brief=" ", summary="git push", why="Publish") == "git push"
    assert summary_of(summary="", why="Publish") == "Publish"
    assert summary_of() == ""


def test_a_plan_card_is_a_question_named_by_its_turn() -> None:
    log = _open_turn()
    log.text("Here is my plan.")
    log.finish()
    log.add("plan_ready", turn_id="turn-1", build_mode="default")
    question = _fold(log.events)["question"]
    assert (question["id"], question["kind"], question["prompts"]) == ("turn-1", "plan", [])

    log.add("plan_resolved", turn_id="turn-1", decision="build")
    assert _fold(log.events)["question"] is None


def test_an_end_of_turn_question_stays_open_after_the_turn_ended() -> None:
    log = _open_turn()
    log.finish()
    log.add(
        "question_required",
        turn_id="turn-1",
        question_id="q-end",
        asker="",
        questions=[{"question": "Ship it?", "options": [{"label": "Yes"}, {"label": "No"}]}],
        deferred=True,
    )
    snap = _fold(log.events)
    assert snap["finished"]["status"] == "done"
    assert (snap["question"]["id"], snap["question"]["deferred"]) == ("q-end", True)
    # A card stored before ``recommended`` existed recommends its first option.
    assert snap["question"]["prompts"][0]["recommended"] == 0
    assert snap["question"]["prompts"][0]["options"][1] == {"label": "No", "description": ""}


def test_only_the_newest_open_card_is_reported() -> None:
    log = _open_turn()
    log.add("approval_required", turn_id="turn-1", approval_id="a1", name="Bash")
    log.add("question_required", turn_id="turn-1", question_id="q1", questions=[])
    tracker = OrderTracker(SID)
    tracker.feed(log.events)
    assert tracker.snapshot()["question"]["id"] == "q1"
    assert [card["id"] for card in tracker.open_cards()] == ["a1", "q1"]

    log.add("question_resolved", turn_id="turn-1", question_id="q1", answers=[])
    tracker.feed(log.events)
    assert tracker.snapshot()["question"]["id"] == "a1"


# ---------------------------------------------------------------- sub-agents


def test_a_sub_agents_edits_and_checks_count_but_its_words_and_its_end_do_not() -> None:
    log = _open_turn()
    log.edit("c1", "worker.py", "a", "b", agent_id="agent-7")
    log.call("c2", "Bash", {"command": "pytest -q"}, agent_id="agent-7")
    log.result("c2", "1 passed in 0.1s", agent_id="agent-7")
    log.call("c3", "Bash", {"command": "python draw.py --out sub.png"}, agent_id="agent-7")
    log.text("I saved notes.html for you", agent_id="agent-7")
    log.add("question_required", turn_id="turn-1", question_id="q-sub", questions=[],
            agent_id="agent-7")
    log.add("approval_required", turn_id="turn-1", approval_id="a-sub", name="Bash",
            agent_id="agent-7")
    log.add("background_wait", turn_id="turn-1", tasks=["sub task"], agent_id="agent-7")
    log.add("turn_finished", turn_id="turn-1", status="done", agent_id="agent-7")
    snap = _fold(log.events)

    assert snap["revisions"] == 1 and snap["revision"]["by_subagent"] is True
    assert snap["check"]["passed"] is True and snap["checks"] == 1
    # The file its command named counts; the file its text named does not.
    assert [mention["path"] for mention in snap["mentions"]] == ["sub.png"]
    assert snap["question"] is None
    assert snap["waiting_on"] == []
    assert snap["finished"] is None


# ------------------------------------------------------------ waiting, ending


def test_a_background_wait_names_what_the_turn_waits_for_and_an_empty_one_clears_it() -> None:
    log = _open_turn()
    log.add("background_wait", turn_id="turn-1", tasks=["npm run dev", "  reviewer  agent "])
    assert _fold(log.events)["waiting_on"] == ["npm run dev", "reviewer agent"]
    log.add("background_wait", turn_id="turn-1", tasks=[])
    assert _fold(log.events)["waiting_on"] == []


def test_the_end_of_a_turn_carries_its_status_and_error_and_the_first_end_stands() -> None:
    log = _open_turn()
    log.add("background_wait", turn_id="turn-1", tasks=["build"])
    ended = log.finish("error", "boom " * 200)
    log.finish("done")
    snap = _fold(log.events)
    assert snap["finished"] == {
        "status": "error",
        "at_ms": ended["ts_ms"],
        "error": ("boom " * 200)[:300],
    }
    assert snap["waiting_on"] == []

    cancelled = _open_turn()
    cancelled.finish("cancelled")
    assert _fold(cancelled.events)["finished"]["status"] == "cancelled"

    unknown = _open_turn()
    unknown.finish("exploded")
    assert _fold(unknown.events)["finished"] is None


# ------------------------------------------------------------------ mentions


def test_files_are_collected_from_tool_inputs_and_the_main_agents_text() -> None:
    events = artifact_run()
    snap = _fold(events)
    text_ms = next(e["ts_ms"] for e in events if e["kind"] == "assistant_text")
    assert snap["mentions"] == [
        {"path": "report.html", "at_ms": events[2]["ts_ms"]},
        # Named by the command first, then again by the answer: newest last.
        {"path": "out/chart.png", "at_ms": text_ms},
        {"path": "model.glb", "at_ms": text_ms},
        {"path": "old.png", "at_ms": text_ms},
        {"path": "../outside/secret.png", "at_ms": text_ms},
    ]
    # ``docs/logo.svg`` was only read, and the web address is no file.
    named = {mention["path"] for mention in snap["mentions"]}
    assert "docs/logo.svg" not in named
    assert not any(path.startswith("http") for path in named)


@pytest.mark.parametrize(
    ("text", "files"),
    [
        ("Saved the chart to out/chart.png and report.html.", ["out/chart.png", "report.html"]),
        ("![chart](out/chart.png)", ["out/chart.png"]),
        ("see https://example.com/a/b.png and http://x.io/y.html", []),
        (
            "model at C:\\tmp\\render.glb, mesh.STL and scan.ply",
            ["C:\\tmp\\render.glb", "mesh.STL", "scan.ply"],
        ),
        ("file:///C:/tmp/x.html", ["C:/tmp/x.html"]),
        ("--output=out.webp", ["out.webp"]),
        ('<img src="logo.svg">', ["logo.svg"]),
        ("backup.png.bak and notes.txt", []),
        ("no files here", []),
        ("photo.jpeg, anim.gif; scene.gltf", ["photo.jpeg", "anim.gif", "scene.gltf"]),
        (
            "part.obj print.stl index.htm shot.jpg",
            ["part.obj", "print.stl", "index.htm", "shot.jpg"],
        ),
    ],
)
def test_file_names_are_found_in_a_text(text: str, files: list[str]) -> None:
    assert mentioned_files(text) == files


def test_a_field_that_is_one_path_keeps_its_blanks() -> None:
    assert mentioned_files("C:\\My Files\\shot.png")[0] == "C:\\My Files\\shot.png"
    assert mentioned_files("a file named 'my chart.svg' here")[0] == "my chart.svg"


def test_at_most_forty_files_are_kept_and_a_file_named_again_moves_to_the_end() -> None:
    log = _open_turn()
    for index in range(50):
        log.text(f"made img_{index}.png")
    log.text("img_20.png again")
    mentions = _fold(log.events)["mentions"]
    assert len(mentions) == MAX_MENTIONS
    assert mentions[-1] == {"path": "img_20.png", "at_ms": log.events[-1]["ts_ms"]}
    assert mentions[0]["path"] == "img_10.png"
    assert "img_9.png" not in {mention["path"] for mention in mentions}


# ------------------------------------------------- every runner's editing tools

# The shapes are those of real calls in thread logs (2026-12-07), one per runner.
RUNNER_EDITS = [
    ("antigravity", "edit_file", {"Path": "src/app.py"}, ["src/app.py"], False),
    ("antigravity", "write_to_file", {"TargetFile": "notes/plan.md"}, ["notes/plan.md"], False),
    ("antigravity", "replace_file_content", {"TargetFile": "src/a.py"}, ["src/a.py"], False),
    (
        "grok-build",
        "search_replace",
        {"file_path": "run.bat", "old_string": "a", "new_string": "b"},
        ["run.bat"],
        True,
    ),
    (
        "opencode",
        "edit",
        {"filePath": "tests/test_x.py", "oldString": "1", "newString": "2"},
        ["tests/test_x.py"],
        True,
    ),
    (
        "codex",
        "Edit",
        {"changes": [{"path": "a.py", "kind": "update"}, {"path": "b.py", "kind": "add"}]},
        ["a.py", "b.py"],
        False,
    ),
    ("claude", "Write", {"file_path": "new.txt", "content": "hi"}, ["new.txt"], True),
]


@pytest.mark.parametrize(("runner", "name", "tool_input", "paths", "carried"), RUNNER_EDITS)
def test_every_runners_file_edit_is_a_revision_of_each_file_it_names(
    runner: str, name: str, tool_input: dict[str, Any], paths: list[str], carried: bool
) -> None:
    assert is_diff_tool(name), runner
    log = _open_turn()
    log.call("call-1", name, tool_input)
    log.result("call-1", "done")
    snap = _fold(log.events)
    assert snap["revisions"] == len(paths)
    assert [revision["path"] for revision in reversed(snap["changed"])] == paths
    # A call that names only the file says so: its lines must come from Git.
    assert {revision["named_only"] for revision in snap["changed"]} == {not carried}
    # The first file keeps the call's own id.
    first_id = "r-" + hashlib.sha256(f"{SID}:call-1".encode()).hexdigest()[:6]
    assert snap["changed"][-1]["id"] == first_id
    assert len({revision["id"] for revision in snap["changed"]}) == len(paths)


def test_a_patch_names_all_of_its_files() -> None:
    patch = (
        "*** Begin Patch\n*** Update File: a.py\n@@\n-x\n+y\n"
        "*** Add File: b.py\n+z\n*** End Patch"
    )
    log = _open_turn()
    log.call("call-1", "apply_patch", {"input": patch})
    log.result("call-1", "done")
    snap = _fold(log.events)
    assert [revision["path"] for revision in reversed(snap["changed"])] == ["a.py", "b.py"]
    assert diff_path("apply_patch", {"input": patch}) == "a.py"


@pytest.mark.parametrize(
    "name", ["read_file", "view_file", "grep_search", "run_command", "list_dir"]
)
def test_reading_tools_of_those_runners_change_nothing(name: str) -> None:
    assert not is_diff_tool(name)
