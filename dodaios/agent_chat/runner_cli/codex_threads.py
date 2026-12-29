"""Codex conversations through ``codex app-server``: open, name, compact.

``codex exec`` files the conversations it starts as automation runs, and
Codex's own thread list leaves those out. So a coding thread started here never
showed in the vendor's desktop app, although it is an ordinary conversation on
the person's own login. The app-server is Codex's interface for clients like
this one: a conversation it opens is listed, under the thread's folder. A new
coding thread is therefore opened and named there, which starts no model turn,
and its messages run through ``codex exec resume`` like every later one.

The app-server is closed before the turn starts, because Codex lets only one
process write a conversation.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from dodaios.agent_chat import dodaios_harness
from dodaios.agent_chat import runner_cli as _rc
from dodaios.agent_chat.runner_cli.base import CliPlan, CliUnavailable, log
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

Call = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]

#: The first message waits for this. Past it the turn starts the old way.
OPEN_TIMEOUT_S: Final[float] = 10.0


@dataclass(frozen=True, slots=True)
class OpenedThread:
    id: str
    #: The name it was given until Codex's own title for it is known.
    name: str
    #: The level the person's Codex settings give it. ``exec resume`` does not
    #: read them for an opened conversation, so the turn names it.
    effort: str = ""


def _existing_dir(cwd: Path | None) -> str | None:
    return str(cwd) if cwd is not None and cwd.is_dir() else None


@contextlib.asynccontextmanager
async def app_server(env: dict[str, str], cwd: Path | None = None) -> AsyncIterator[Call]:
    """An initialized ``codex app-server``, ended when the block ends.

    Raises ``CliUnavailable``, ``OSError`` or ``ValueError`` (a refused call).
    """
    proc = await asyncio.create_subprocess_exec(
        *_rc.codex_argv_prefix(),
        "app-server",
        env=env,
        cwd=_existing_dir(cwd),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=4 * 1024 * 1024,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    assert proc.stdin is not None and proc.stdout is not None
    stdin, stdout = proc.stdin, proc.stdout
    sent = 0

    async def send(payload: dict[str, Any]) -> None:
        stdin.write((json.dumps(payload) + "\n").encode("utf-8"))
        await stdin.drain()

    async def call(method: str, params: dict[str, Any]) -> dict[str, Any]:
        nonlocal sent
        sent += 1
        await send({"id": sent, "method": method, "params": params})
        while True:
            line = await stdout.readline()
            if not line:
                raise ValueError("Codex app-server ended before replying")
            reply = json.loads(line.decode("utf-8", errors="replace"))
            if not isinstance(reply, dict) or reply.get("id") != sent or "method" in reply:
                continue
            if "error" in reply:
                err = reply["error"]
                msg = err.get("message") if isinstance(err, dict) else str(err)
                raise ValueError(msg or "Codex app-server rejected the request")
            result = reply.get("result")
            return result if isinstance(result, dict) else {}

    try:
        await call("initialize", {"clientInfo": {"name": "dodaios", "version": "1.0.0"}})
        await send({"method": "initialized"})
        yield call
    finally:
        # End of input is its graceful exit; it lets go of the conversation then.
        stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), timeout=2.0)
        except TimeoutError:
            log.debug("agent chat: codex app-server did not exit on its own; killing")
            with contextlib.suppress(ProcessLookupError):  # It exited just now.
                proc.kill()
            await proc.wait()


async def open_thread(cwd: Path, title: str, *, model: str = "") -> OpenedThread | None:
    """A new, listed conversation in ``cwd``, or None when Codex cannot open one."""
    if not title:
        return None
    env = dodaios_harness.apply_env(_rc._account_env("codex"))
    params = {"cwd": str(cwd), "threadSource": "user", **({"model": model} if model else {})}
    try:
        async with asyncio.timeout(OPEN_TIMEOUT_S), app_server(env, cwd) as call:
            started = await call("thread/start", params)
            thread = started.get("thread")
            thread_id = str(thread.get("id") or "") if isinstance(thread, dict) else ""
            if not thread_id:
                return None
            # Naming it is also what writes it to disk, where resume finds it.
            await call("thread/name/set", {"threadId": thread_id, "name": title})
    except (TimeoutError, ValueError, OSError, CliUnavailable) as exc:
        # An older Codex, or one that is busy: the thread runs, only unlisted.
        log.info("agent chat: codex opened no listed conversation (%s)", exc)
        return None
    return OpenedThread(thread_id, title, str(started.get("reasoningEffort") or ""))


def use_opened(plan: CliPlan, opened: OpenedThread) -> None:
    """Finish the plan of the first turn on a conversation opened here."""
    if opened.effort and not any("model_reasoning_effort=" in arg for arg in plan.argv):
        at = plan.argv.index("--skip-git-repo-check")
        plan.argv[at:at] = ["-c", f"model_reasoning_effort={opened.effort}"]
    env = dict(plan.env)

    def record(thread_id: str, title: str) -> bool:
        return asyncio.run(rename(env, thread_id, title, replaces=opened.name))

    if plan.record_title is not None:
        plan.record_title = record


async def rename(env: dict[str, str], thread_id: str, title: str, *, replaces: str) -> bool:
    """Give the conversation its title, unless someone named it meanwhile."""
    try:
        async with asyncio.timeout(OPEN_TIMEOUT_S), app_server(env) as call:
            read = (await call("thread/read", {"threadId": thread_id})).get("thread")
            if not isinstance(read, dict) or read.get("name") not in (None, "", replaces):
                return False
            await call("thread/name/set", {"threadId": thread_id, "name": title})
    except (TimeoutError, ValueError, OSError, CliUnavailable) as exc:
        log.debug("agent chat: codex kept the provisional title (%s)", exc)
        return False
    return True


async def compact_codex_thread(
    thread_id: str, cwd: Path | None = None, *, timeout_s: float = 45.0
) -> tuple[bool, str]:
    """Compact a Codex conversation via ``thread/compact/start``."""
    try:
        env = dodaios_harness.apply_env(_rc._account_env("codex"))
        async with asyncio.timeout(timeout_s), app_server(env, cwd) as call:
            await call("thread/compact/start", {"threadId": thread_id})
    except (TimeoutError, ValueError, OSError, CliUnavailable) as exc:
        log.debug("agent chat: codex compact failed: %s", exc)
        return False, str(exc) or "Codex app-server did not complete compaction."
    return True, "Conversation compacted."
