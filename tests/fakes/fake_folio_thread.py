"""A coding thread for Folio's tests: an agent that follows a script, one step per message.

Folio talks to a coding agent through a thread (``dodaios.folio.supervisor.Thread``):
it opens one in a worktree, sends it orders, reads the events a turn leaves and
stops it. ``FakeThread`` is that thread without a CLI: each message it is sent
runs the next step of ``script``, which may write files into the worktree and
appends the events a real turn would leave. It records every message it was
sent (``sent``), so a test can read the prompt Folio composed. No process is
started, nothing reaches the network and no model is asked.

Used by ``tests/unit/folio/`` (on real git repositories) and by the simulated
world of ``tests/folio_world/`` (where nothing touches the disk).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

Step = Callable[["FakeThread", str, str], None]


class FakeThread:
    """A coding thread whose agent follows ``script``, one step per message."""

    def __init__(self) -> None:
        self.script: list[Step] = []
        self.sent: list[str] = []
        self.answers: list[str] = []
        self.folders: dict[str, str] = {}
        self.log: dict[str, list[dict[str, Any]]] = {}
        self.stopped: list[str] = []
        self._turn = 0

    # ---- what the script uses

    def say(self, sid: str, turn: str, text: str, *, status: str = "done", error: str = "") -> None:
        self.log[sid].append({"kind": "assistant_text", "payload": {"turn_id": turn, "text": text}})
        self.log[sid].append(
            {
                "kind": "turn_finished",
                "payload": {"turn_id": turn, "status": status, "error": error},
            }
        )

    def ask(self, sid: str, turn: str, question_id: str = "q1") -> None:
        self.log[sid].append(
            {"kind": "question_required", "payload": {"turn_id": turn, "question_id": question_id}}
        )

    def todo(self, sid: str, turn: str, steps: list[tuple[str, str]]) -> None:
        plan = [{"step": step, "status": status} for step, status in steps]
        self.log[sid].append(
            {
                "kind": "tool_call",
                "payload": {"turn_id": turn, "name": "update_plan", "input": {"plan": plan}},
            }
        )

    def write(self, sid: str, rel: str, text: str) -> None:
        path = Path(self.folders[sid]) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    # ---- the thread interface

    def open(self, *, provider: str, folder: str, title: str, drop_env: tuple[str, ...]) -> str:
        sid = f"s{len(self.folders) + 1}"
        self.folders[sid] = folder
        self.log[sid] = []
        return sid

    def keep_env(self, session_id: str, drop_env: tuple[str, ...]) -> None:
        return None

    def release(self, session_id: str) -> None:
        return None

    def known(self, session_id: str) -> bool:
        return session_id in self.folders

    def _step(self, sid: str, turn: str) -> None:
        if self.script:
            self.script.pop(0)(self, sid, turn)
        else:
            self.say(sid, turn, "Everything is done and checked.")

    async def send(self, session_id: str, text: str) -> str:
        self.sent.append(text)
        self._turn += 1
        turn = f"t{self._turn}"
        self.log[session_id].append({"kind": "turn_started", "payload": {"turn_id": turn}})
        self._step(session_id, turn)
        return turn

    async def answer(self, session_id: str, text: str) -> bool:
        self.answers.append(text)
        card = next(
            e["payload"] for e in reversed(self.log[session_id]) if e["kind"] == "question_required"
        )
        self.log[session_id].append(
            {"kind": "question_resolved", "payload": {"question_id": card["question_id"]}}
        )
        self._step(session_id, str(card["turn_id"]))
        return True

    def events(self, session_id: str) -> list[dict[str, Any]]:
        return list(self.log[session_id])

    def running(self, session_id: str) -> bool:
        return False

    async def stop(self, session_id: str) -> None:
        self.stopped.append(session_id)
