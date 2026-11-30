"""Replayable event logs of a coding thread, for Factory.

Each scenario is a plain function that returns the stored events of one
thread in the real shape (``dodaios.agent_chat.events``): ``seq`` counts from
1 and ``ts_ms`` rises by one second per event, so a scenario is the same list
on every call. Feed one to ``OrderTracker`` as it is, or store it with
:func:`replay` and read it back through the routes.

:class:`OrderLog` is the small builder the scenarios are written with; a test
that needs a case of its own builds it the same way.
"""

from __future__ import annotations

from typing import Any

from dodaios.agent_chat.events import make_event

#: When a scenario's first event happened, unless the caller says otherwise.
START_MS = 1_800_000_000_000
STEP_MS = 1_000


class OrderLog:
    """Builds one thread's event list: ``seq`` and ``ts_ms`` assigned in order."""

    def __init__(self, *, start_ms: int = START_MS, after: list[dict[str, Any]] | None = None):
        self.events: list[dict[str, Any]] = []
        self._seq = after[-1]["seq"] if after else 0
        self._ts_ms = after[-1]["ts_ms"] + STEP_MS if after else start_ms
        self.turn_id = ""

    def add(self, kind: str, **payload: Any) -> dict[str, Any]:
        self._seq += 1
        event = make_event(kind, payload, seq=self._seq)
        event["ts_ms"] = self._ts_ms
        self._ts_ms += STEP_MS
        self.events.append(event)
        return event

    def say(self, text: str, **payload: Any) -> dict[str, Any]:
        return self.add("user_message", text=text, **payload)

    def start_turn(self, turn_id: str) -> dict[str, Any]:
        self.turn_id = turn_id
        return self.add(
            "turn_started", turn_id=turn_id, provider="claude", model="m", effort="", runner="cli"
        )

    def call(self, call_id: str, name: str, tool_input: Any, **payload: Any) -> dict[str, Any]:
        return self.add(
            "tool_call", turn_id=self.turn_id, call_id=call_id, name=name, input=tool_input,
            **payload,
        )

    def result(
        self, call_id: str, output: Any = "ok", *, is_error: bool = False, **payload: Any
    ) -> dict[str, Any]:
        return self.add(
            "tool_result", turn_id=self.turn_id, call_id=call_id, output=output,
            is_error=is_error, duration_ms=5, **payload,
        )

    def edit(self, call_id: str, path: str, old: str, new: str, **payload: Any) -> None:
        """A successful ``Edit`` of ``path``: the call and its result."""
        self.call(
            call_id, "Edit", {"file_path": path, "old_string": old, "new_string": new}, **payload
        )
        self.result(call_id, "The file has been updated.", **payload)

    def run(self, call_id: str, command: str, output: str, *, is_error: bool = False) -> None:
        """A shell command and its result."""
        self.call(call_id, "Bash", {"command": command, "description": "Run it"})
        self.result(call_id, output, is_error=is_error)

    def text(self, text: str, **payload: Any) -> dict[str, Any]:
        return self.add(
            "assistant_text", turn_id=self.turn_id, message_id=f"m{self._seq}", text=text,
            **payload,
        )

    def finish(self, status: str = "done", error: str = "") -> dict[str, Any]:
        return self.add(
            "turn_finished", turn_id=self.turn_id, status=status, duration_ms=9_000, usage={},
            error=error, cost_usd=0.0,
        )


def normal_run(start_ms: int = START_MS) -> list[dict[str, Any]]:
    """One order from the message to a clean end.

    Two edits of ``src/uploader.py``, a new ``tests/test_uploader.py``, a
    passing pytest run, an answer, ``done``.
    """
    log = OrderLog(start_ms=start_ms)
    log.say("Add a retry to the uploader")
    log.start_turn("turn-1")
    log.edit("call-1", "src/uploader.py", "send(data)", "send_with_retry(data)")
    log.edit("call-2", "src/uploader.py", "RETRIES = 0", "RETRIES = 3")
    log.call(
        "call-3",
        "Write",
        {"file_path": "tests/test_uploader.py", "content": "def test_retry():\n    assert True\n"},
    )
    log.result("call-3", "File created.")
    log.run(
        "call-4",
        "pytest tests/test_uploader.py -q",
        "...                                                  [100%]\n3 passed in 0.12s\n",
    )
    log.text("The uploader retries three times now, and the tests pass.")
    log.finish()
    return log.events


def question_run(start_ms: int = START_MS) -> list[dict[str, Any]]:
    """A question card opens in the middle of the turn, is answered, and work goes on."""
    log = OrderLog(start_ms=start_ms)
    log.say("Move the settings to a new file")
    log.start_turn("turn-1")
    log.edit("call-1", "app/settings.py", "DEBUG = True", "DEBUG = False")
    log.add(
        "question_required",
        turn_id="turn-1",
        question_id="question-1",
        asker="",
        questions=[
            {
                "question": "Which format should the new file have?",
                "options": [
                    {"label": "TOML", "description": "Matches pyproject"},
                    {"label": "YAML", "description": "Matches the CI files"},
                ],
                "recommended": 0,
                "recommendation_reason": "The project already reads TOML.",
            },
            {
                "question": "Which sections move?",
                "options": [
                    {"label": "Logging", "description": ""},
                    {"label": "Storage", "description": ""},
                    {"label": "Network", "description": ""},
                ],
                "recommended": None,
                "recommendation_reason": "",
                "kind": "multi",
            },
        ],
    )
    log.add(
        "question_resolved",
        turn_id="turn-1",
        question_id="question-1",
        answers=[{"text": "TOML"}, {"text": "Logging\nStorage"}],
    )
    log.call("call-2", "Write", {"file_path": "app/settings.toml", "content": "[logging]\n"})
    log.result("call-2", "File created.")
    log.text("The settings live in app/settings.toml now.")
    log.finish()
    return log.events


def retry_run(start_ms: int = START_MS) -> list[dict[str, Any]]:
    """An edit, a failing test run, a second edit of the same file, a passing run."""
    log = OrderLog(start_ms=start_ms)
    log.say("Fix the date parser")
    log.start_turn("turn-1")
    log.edit("call-1", "lib/dates.py", "int(day)", "int(day.strip())")
    log.run(
        "call-2",
        "python -m pytest tests/test_dates.py",
        "FAILED tests/test_dates.py::test_empty - ValueError\n"
        "========================= 1 failed, 2 passed in 0.20s =========================\n",
        is_error=True,
    )
    log.edit("call-3", "lib/dates.py", "int(day.strip())", "int(day.strip() or 0)")
    log.run(
        "call-4",
        "python -m pytest tests/test_dates.py",
        "============================== 3 passed in 0.18s ==============================\n",
    )
    log.text("The parser accepts an empty day now.")
    log.finish()
    return log.events


def second_turn(first: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A second order in the same thread, after the events of ``first``."""
    log = OrderLog(after=first)
    log.say("Now document the retry")
    log.start_turn("turn-2")
    log.edit("call-5", "README.md", "## Upload", "## Upload\n\nUploads retry three times.")
    log.text("The README says so now.")
    log.finish()
    return log.events


def reconnect_log(start_ms: int = START_MS) -> list[dict[str, Any]]:
    """The whole log behind :func:`reconnect_run`, in order: two orders."""
    first = normal_run(start_ms)
    return first + second_turn(first)


def reconnect_run(start_ms: int = START_MS) -> list[list[dict[str, Any]]]:
    """:func:`reconnect_log` as a reader gets it over a connection that drops.

    The batches overlap, one arrives twice, some arrive newest first, and old
    ones arrive again late. Together they hold every event, and no batch
    starts beyond the event after the newest one already delivered.
    """
    first = normal_run(start_ms)
    second = second_turn(first)
    log = first + second
    return [
        log[0:4],
        list(reversed(log[2:7])),
        log[2:7],
        log[7 : len(first)],
        log[0:3],
        list(reversed(second[:3])),
        first[-2:] + second[1:],
        log,
    ]


def artifact_run(start_ms: int = START_MS) -> list[dict[str, Any]]:
    """An order that makes a page, a picture and a 3D model, and names two more files.

    ``report.html`` is written with a tool, ``out/chart.png`` by a command,
    ``model.glb`` is named in the answer. ``old.png`` and
    ``../outside/secret.png`` are named too; whether any of the five is shown
    is for the reader to check on disk.
    """
    log = OrderLog(start_ms=start_ms)
    log.say("Draw the sales chart")
    log.start_turn("turn-1")
    page = "<h1>Sales</h1><script></script>"
    log.call("call-1", "Write", {"file_path": "report.html", "content": page})
    log.result("call-1", "File created.")
    log.run("call-2", "python render.py --out out/chart.png", "wrote the chart")
    log.call("call-3", "Read", {"file_path": "docs/logo.svg"})
    log.result("call-3", "<svg/>")
    log.text(
        "Here is the chart: ![chart](out/chart.png). The 3D view is in `model.glb`. "
        "I left old.png alone and did not touch ../outside/secret.png. "
        "See https://example.com/banner.png for the style."
    )
    log.finish()
    return log.events


def replay(store: Any, session_id: str, events: list[dict[str, Any]]) -> None:
    """Store a scenario in an ``AgentChatStore`` session, in order.

    The store numbers the events itself; in a session with no events yet the
    numbers are the scenario's own.
    """
    for event in sorted(events, key=lambda item: item["seq"]):
        store.append_event(session_id, {**event, "payload": dict(event["payload"])})


__all__ = [
    "START_MS",
    "STEP_MS",
    "OrderLog",
    "artifact_run",
    "normal_run",
    "question_run",
    "reconnect_log",
    "reconnect_run",
    "replay",
    "retry_run",
    "second_turn",
]
