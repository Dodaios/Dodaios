"""Direct WHAM HTTP client for Codex Cloud tasks, live progress and answers.

Calls ``https://chatgpt.com/backend-api/wham/tasks`` directly using the user's
``$CODEX_HOME/auth.json`` OAuth credentials so Dodaios:

* shows real environment-setup and worklog progress while a task runs,
* renders the assistant's actual text response (even for pure Q&A prompts
  with no code diff),
* survives the upstream removal of ``codex cloud`` CLI subcommands, and
* applies unified diffs locally via ``git apply`` when needed.
"""

from __future__ import annotations

import asyncio
import logging
import subprocess
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_cli.cloud import (
    _WHAM_BASE,
    _chatgpt_get_json,
    _chatgpt_post_json,
    _codex_auth_tokens,
    cloud_session_url,
)
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger("dodaios.agent_chat.runner_cli.codex_cloud_wham")

_POLL_INITIAL_S: Final[float] = 2.5
_POLL_MAX_S: Final[float] = 6.0
_POLL_LIMIT_S: Final[float] = 1800.0
_GIT_APPLY_TIMEOUT_S: Final[float] = 60.0


@dataclass(frozen=True)
class CodexTaskDetails:
    """Structured snapshot parsed from ``GET /backend-api/wham/tasks/{id}``."""

    task_id: str
    state: str
    turn_status: str
    title: str
    assistant_messages: tuple[str, ...]
    worklog_steps: tuple[str, ...]
    diff: str
    error: str


def create_wham_task(
    env_id: str,
    prompt: str,
    branch: str,
    *,
    env: dict[str, str] | None = None,
) -> tuple[str, str, str | None]:
    """Create a Codex Cloud task via ``POST /backend-api/wham/tasks``.

    Returns ``(task_id, url, error)``. Returns ``("", "", None)`` when no
    WHAM auth tokens are available so the caller can fall back to the CLI.
    """
    access, account_id = _codex_auth_tokens(env)
    if not access:
        return "", "", None
    payload = {
        "new_task": {
            "environment_id": env_id,
            "branch": branch or "main",
            "run_environment_in_qa_mode": False,
        },
        "input_items": [
            {
                "type": "message",
                "role": "user",
                "content": [{"content_type": "text", "text": prompt}],
            }
        ],
    }
    resp = _chatgpt_post_json(f"{_WHAM_BASE}/tasks", access, account_id, payload)
    if not isinstance(resp, dict):
        return "", "", None
    task = resp.get("task")
    tid = ""
    if isinstance(task, dict):
        tid = str(task.get("id") or "").strip()
    if not tid:
        tid = str(resp.get("id") or resp.get("task_id") or "").strip()
    if not tid:
        err = str(resp.get("detail") or resp.get("error") or "").strip()
        return "", "", err or None
    return tid, cloud_session_url("codex-cli", tid), None


def _extract_content_texts(parts: Any) -> list[str]:
    out: list[str] = []
    if not isinstance(parts, list):
        return out
    for part in parts:
        if isinstance(part, str) and part.strip():
            out.append(part.strip())
        elif isinstance(part, dict):
            ctype = str(part.get("content_type") or part.get("type") or "").lower()
            text = str(part.get("text") or "").strip()
            if text and ctype in ("", "text", "output_text"):
                out.append(text)
    return out


def _extract_turn_texts(turns: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    """Return ``(assistant_messages, worklog_steps)`` deduplicated in order."""
    assistant_msgs: list[str] = []
    worklog_steps: list[str] = []
    seen_asst: set[str] = set()

    def _add_asst(text: str) -> None:
        if text and text not in seen_asst:
            seen_asst.add(text)
            assistant_msgs.append(text)

    for turn in turns:
        items = turn.get("output_items")
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and item.get("type") == "message":
                    for text in _extract_content_texts(item.get("content")):
                        _add_asst(text)
        worklog = turn.get("worklog")
        msgs = worklog.get("messages") if isinstance(worklog, dict) else None
        if isinstance(msgs, list):
            for msg in msgs:
                if not isinstance(msg, dict):
                    continue
                author = msg.get("author")
                role = str(author.get("role") if isinstance(author, dict) else "").lower()
                content = msg.get("content")
                parts = content.get("parts") if isinstance(content, dict) else None
                for text in _extract_content_texts(parts):
                    worklog_steps.append(text)
                    if role == "assistant":
                        _add_asst(text)
    return assistant_msgs, worklog_steps


def _extract_diff(turns: list[dict[str, Any]]) -> str:
    for turn in turns:
        items = turn.get("output_items")
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            itype = item.get("type")
            if itype == "output_diff":
                diff = str(item.get("diff") or "").strip()
                if diff:
                    return diff
            elif itype == "pr":
                od = item.get("output_diff")
                if isinstance(od, dict):
                    diff = str(od.get("diff") or "").strip()
                    if diff:
                        return diff
    return ""


def _extract_status(data: dict[str, Any]) -> tuple[str, str]:
    task = data.get("task") if isinstance(data.get("task"), dict) else {}
    display = data.get("task_status_display")
    if not isinstance(display, dict):
        display = task.get("task_status_display")
    display = display if isinstance(display, dict) else {}
    latest = display.get("latest_turn_status_display")
    latest = latest if isinstance(latest, dict) else {}
    asst = data.get("current_assistant_turn")
    asst = asst if isinstance(asst, dict) else {}

    turn_status = str(latest.get("turn_status") or asst.get("turn_status") or "").lower()
    disp_state = str(display.get("state") or "").lower()

    if disp_state == "applied":
        return "applied", turn_status
    if turn_status == "completed" or disp_state == "ready":
        return "ready", turn_status
    if turn_status in ("failed", "cancelled", "canceled") or disp_state == "error":
        return "failed", turn_status
    return "pending", turn_status


def _extract_error(data: dict[str, Any]) -> str:
    asst = data.get("current_assistant_turn")
    err = asst.get("error") if isinstance(asst, dict) else None
    if isinstance(err, dict):
        code = str(err.get("code") or "").strip()
        msg = str(err.get("message") or "").strip()
        if code and msg:
            return f"{code}: {msg}"
        return msg or code
    if isinstance(err, str):
        return err.strip()
    return ""


def parse_wham_task_details(task_id: str, data: dict[str, Any]) -> CodexTaskDetails:
    """Parse a raw ``GET /backend-api/wham/tasks/{id}`` JSON payload."""
    state, turn_status = _extract_status(data)
    task = data.get("task") if isinstance(data.get("task"), dict) else {}
    title = str(task.get("title") or "").strip()
    turns = [
        t
        for t in (data.get("current_diff_task_turn"), data.get("current_assistant_turn"))
        if isinstance(t, dict)
    ]
    asst_msgs, worklog_steps = _extract_turn_texts(turns)
    return CodexTaskDetails(
        task_id=task_id,
        state=state,
        turn_status=turn_status,
        title=title,
        assistant_messages=tuple(asst_msgs),
        worklog_steps=tuple(worklog_steps),
        diff=_extract_diff(turns),
        error=_extract_error(data),
    )


def get_wham_task_details(
    task_id: str, *, env: dict[str, str] | None = None
) -> CodexTaskDetails | None:
    """Fetch and parse ``GET /backend-api/wham/tasks/{task_id}``."""
    access, account_id = _codex_auth_tokens(env)
    clean_id = (task_id or "").strip()
    if not access or not clean_id:
        return None
    url = f"{_WHAM_BASE}/tasks/{urllib.parse.quote(clean_id, safe='')}"
    data = _chatgpt_get_json(url, access, account_id)
    if not isinstance(data, dict):
        return None
    return parse_wham_task_details(clean_id, data)


async def _sleep_cancel(delay: float, cancel: asyncio.Event | None) -> bool:
    if cancel is None:
        await asyncio.sleep(delay)
        return False
    if cancel.is_set():
        return True
    try:
        await asyncio.wait_for(cancel.wait(), timeout=delay)
        return True
    except TimeoutError:
        log.debug("codex wham poll interval elapsed (%.1fs)", delay)
        return False


async def poll_wham_task(
    handle: Any,
    task_id: str,
    *,
    env: dict[str, str],
    cancel: asyncio.Event | None,
) -> tuple[CodexTaskDetails | None, bool]:
    """Poll WHAM task details while emitting setup steps and live worklog progress."""
    deadline = asyncio.get_running_loop().time() + _POLL_LIMIT_S
    delay = _POLL_INITIAL_S
    seen_worklog = 0
    emitted_steps: set[str] = set()
    last_details: CodexTaskDetails | None = None

    async def _emit_step(step: str, **extra: str) -> None:
        if step not in emitted_steps:
            emitted_steps.add(step)
            await handle.emit(
                make_event("setup_step", {"turn_id": handle.turn_id, "step": step, **extra})
            )

    await _emit_step("fetch", host="github.com")
    while asyncio.get_running_loop().time() < deadline:
        if cancel is not None and cancel.is_set():
            return last_details, True
        details = await asyncio.to_thread(get_wham_task_details, task_id, env=env)
        if details is not None:
            last_details = details
            if details.turn_status == "in_progress":
                await _emit_step("start", cli="Codex")
            for step_text in details.worklog_steps[seen_worklog:]:
                snippet = step_text if len(step_text) <= 400 else f"{step_text[:397]}..."
                await handle.emit(
                    make_event(
                        "reasoning_delta",
                        {"turn_id": handle.turn_id, "text": f"{snippet}\n"},
                    )
                )
            seen_worklog = len(details.worklog_steps)
            if details.state in ("ready", "applied", "failed"):
                return details, False
        if await _sleep_cancel(delay, cancel):
            return last_details, True
        delay = min(delay * 1.25, _POLL_MAX_S)
    return last_details, False


def apply_diff_with_git(diff_text: str, cwd: Path) -> tuple[bool, str]:
    """Apply a unified diff in ``cwd`` via ``git apply`` when CLI apply is absent."""
    if not diff_text.strip():
        return False, "No diff available to apply."
    try:
        proc = subprocess.run(  # noqa: S603 — fixed git argv, no shell
            ["git", "apply", "--whitespace=nowarn", "-"],
            cwd=str(cwd),
            input=diff_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_GIT_APPLY_TIMEOUT_S,
            creationflags=NO_WINDOW_CREATIONFLAGS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("git apply failed for %s: %s", cwd, exc)
        return False, str(exc)
    out = (proc.stdout or proc.stderr or "").strip()
    return proc.returncode == 0, out
