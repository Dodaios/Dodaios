"""A stand-in for ``codex exec --json``, for the replay tests. No model.

    python fake_codex.py <mode> <out-dir> [codex's own arguments...]

It writes its arguments, environment, folder and stdin to ``run.json``, then
plays a turn with the lines codex-cli 0.172 writes:

* ``tool``: a line of text, then a call of the app's ``delegate`` tool;
* ``kit``: asks for the brief kit, waits for its answer as the replay's tool
  server would (``kit.txt``), then hands the work over;
* ``own``: runs a command of its own, named like one of the app's folder tools;
* ``text``: a text answer and the end of the turn;
* ``failed``: a turn that fails;
* ``gone``: ends before a first move and says why on its error output;
* ``refused``: reports an error in its stream and ends;
* ``noisy``: like ``text``, after more error output than a pipe holds.
* ``benchmark``: streams no-op output at 10 Hz for <out-dir> seconds. It
  treats that argument as a duration and records no environment or prompt.

After a call it waits and, if nobody stopped it, writes ``ran-on.txt``.
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path

KIT = {"target": "coding_agent", "task": "Fix the flicker", "options": {"prepare": True}}
WORK = {"target": "coding_agent", "task": "Stop the flicker. Start in dodaios/x.py."}


def emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def item(phase: str, number: int, body: dict) -> None:
    emit({"type": f"item.{phase}", "item": {"id": f"item_{number}", **body}})


def call(number: int, args: dict, server: str = "dodaios") -> None:
    body = {"type": "mcp_tool_call", "server": server, "tool": "delegate", "arguments": args}
    item("started", number, {**body, "result": None, "error": None, "status": "in_progress"})


def benchmark(seconds: float) -> None:
    sys.stdin.buffer.read()
    emit({"type": "thread.started", "thread_id": str(uuid.uuid4())})
    emit({"type": "turn.started"})
    deadline = time.monotonic() + seconds
    number = 0
    while True:
        item("completed", number, {"type": "agent_message", "text": f"No-op update {number}."})
        number += 1
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(0.1, remaining))
    emit({"type": "turn.completed", "usage": {"input_tokens": 0, "output_tokens": 0}})


def main() -> int:
    if sys.argv[1] == "benchmark":
        benchmark(float(sys.argv[2]))
        return 0
    mode, out = sys.argv[1], Path(sys.argv[2])
    args = sys.argv[3:]
    run = {
        "argv": args,
        "env": dict(os.environ),
        "cwd": str(Path.cwd()),
        "stdin": sys.stdin.buffer.read().decode("utf-8"),
    }
    (out / "run.json").write_text(json.dumps(run), encoding="utf-8")
    emit({"type": "thread.started", "thread_id": "t1"})
    item("completed", 0, {"type": "error", "message": "a feature is deprecated"})
    emit({"type": "turn.started"})
    if mode == "gone":
        print("a first line", file=sys.stderr)
        print("Error: the tool server did not start", file=sys.stderr)
        return 3
    if mode == "refused":
        emit({"type": "error", "message": "unexpected status 400"})
        return 1
    if mode == "noisy":
        for _ in range(6000):
            print("a warning that says nothing about the turn, over and over", file=sys.stderr)
        sys.stderr.flush()
    if mode == "failed":
        emit({"type": "turn.failed", "error": {"message": "the plan's limit is reached"}})
        return 1
    item("completed", 1, {"type": "agent_message", "text": "On it."})
    if mode in ("text", "noisy"):
        emit({"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}})
        return 0
    if mode == "own":
        item("started", 2, {"type": "command_execution", "command": "Grep flicker"})
    elif mode == "kit":
        call(2, KIT)
        setting = next(a for a in args if a.startswith("mcp_servers.dodaios.args="))
        answers = Path(json.loads(setting.partition("=")[2])[3])
        deadline = time.monotonic() + 10
        found: list[Path] = []
        while not found and time.monotonic() < deadline:
            found = sorted(answers.glob("*.json"))
            time.sleep(0.05)
        text = json.loads(found[0].read_text(encoding="utf-8"))["text"] if found else ""
        (out / "kit.txt").write_text(text, encoding="utf-8")
        call(3, WORK)
    else:
        call(2, {"target": "agent:Scout", "task": "compare note apps"})
    time.sleep(60)
    (out / "ran-on.txt").write_text("the turn went on past its move", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
