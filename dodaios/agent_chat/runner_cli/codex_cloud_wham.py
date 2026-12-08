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
)
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger("dodaios.agent_chat.runner_cli.codex_cloud_wham")

_POLL_INITIAL_S: Final[float] = 2.5
_POLL_MAX_S: Final[float] = 6.0
#: How long a task may sit without progress (no new worklog step and not
#: reported in progress) before the thread stops waiting for it. A task the
#: cloud reports working keeps the turn open, however long it runs.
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
    turn_id: str = ""
    user_turn_id: str = ""
    previous_assistant_id: str = ""
    model_version: str = ""

    def matches_followup(self, parent_id: str, submitted_id: str) -> bool:
        """A ready task can still point at the answer before the follow-up."""
        if not self.turn_id or self.turn_id == parent_id:
            return False
        if submitted_id:
            return submitted_id in (self.turn_id, self.user_turn_id)
        return self.previous_assistant_id == parent_id


@dataclass(frozen=True)
class WhamTurnReceipt:
    """IDs acknowledged by the provider for a single submission."""

    task_id: str
    turn_id: str
    error: str = ""


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def submit_wham_turn(
    prompt: str,
    target: dict[str, Any],
    *,
    env: dict[str, str],
) -> WhamTurnReceipt | None:
    """Submit one new task or follow-up. Only missing auth permits a CLI fallback.

    After a POST, a lost or malformed receipt cannot rule out remote acceptance.
    """
    access, account_id = _codex_auth_tokens(env)
    if not access:
        return None
    payload = {
        **target,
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
        return WhamTurnReceipt("", "")
    tid = _as_dict(resp.get("task")).get("id") or resp.get("id") or resp.get("task_id")
    turn = _as_dict(resp.get("turn")) or _as_dict(resp.get("user_turn"))
    turn_id = turn.get("id") or resp.get("turn_id")
    return WhamTurnReceipt(
        str(tid or "").strip(),
        str(turn_id or "").strip(),
        str(resp.get("detail") or resp.get("error") or "").strip(),
    )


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

    turn_status = str(asst.get("turn_status") or latest.get("turn_status") or "").lower()
    disp_state = str(display.get("state") or "").lower()

    if turn_status in ("failed", "cancelled", "canceled"):
        return "failed", turn_status
    if turn_status and turn_status != "completed":
        return "pending", turn_status
    if disp_state in ("applied", "ready"):
        return disp_state, turn_status
    if disp_state == "error":
        return "failed", turn_status
    return ("ready" if turn_status == "completed" else "pending"), turn_status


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


def parse_wham_task_details(
    task_id: str, data: dict[str, Any], *, current_turn_only: bool = False
) -> CodexTaskDetails:
    """Parse a raw ``GET /backend-api/wham/tasks/{id}`` JSON payload."""
    state, turn_status = _extract_status(data)
    task = data.get("task") if isinstance(data.get("task"), dict) else {}
    title = str(task.get("title") or "").strip()
    assistant = _as_dict(data.get("current_assistant_turn"))
    user = _as_dict(data.get("current_user_turn"))
    diff_turn = _as_dict(data.get("current_diff_task_turn"))
    turn_id = str(assistant.get("id") or "")
    user_id = str(assistant.get("previous_turn_id") or "")
    previous = user.get("previous_turn_id") if user.get("id") == user_id else ""
    # The last turn with a patch can predate today's question. Keep that patch
    # for the task's diff/apply actions, and its transcript out of this reply.
    turns = [diff_turn, assistant]
    current = turns if not assistant or assistant.get("id") == diff_turn.get("id") else [assistant]
    asst_msgs, worklog_steps = _extract_turn_texts(current)
    return CodexTaskDetails(
        task_id=task_id,
        state=state,
        turn_status=turn_status,
        title=title,
        assistant_messages=tuple(asst_msgs),
        worklog_steps=tuple(worklog_steps),
        diff=_extract_diff(current if current_turn_only else turns),
        error=_extract_error(data),
        turn_id=turn_id,
        user_turn_id=user_id,
        previous_assistant_id=str(previous or ""),
        model_version=str(assistant.get("model_version") or "").strip(),
    )


def get_wham_task_details(
    task_id: str, *, env: dict[str, str] | None = None, current_turn_only: bool = False
) -> CodexTaskDetails | None:
    """Fetch and parse ``GET /backend-api/wham/tasks/{task_id}``."""
    access, account_id = _codex_auth_tokens(env or {})
    clean_id = (task_id or "").strip()
    if not access or not clean_id:
        return None
    url = f"{_WHAM_BASE}/tasks/{urllib.parse.quote(clean_id, safe='')}"
    data = _chatgpt_get_json(url, access, account_id)
    if not isinstance(data, dict):
        return None
    return parse_wham_task_details(clean_id, data, current_turn_only=current_turn_only)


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
    parent_id: str = "",
    submitted_id: str = "",
) -> tuple[CodexTaskDetails | None, bool]:
    """Poll WHAM task details while emitting setup steps and live worklog progress."""
    deadline = asyncio.get_running_loop().time() + _POLL_LIMIT_S
    delay = _POLL_INITIAL_S
    seen_worklog = 0
    emitted_steps: set[str] = set()
    last_details: CodexTaskDetails | None = None

    async def _emit_step(step: str, **extra: str) -> None:
        if not parent_id and step not in emitted_steps:
            emitted_steps.add(step)
            await handle.emit(
                make_event("setup_step", {"turn_id": handle.turn_id, "step": step, **extra})
            )

    await _emit_step("fetch", host="github.com")
    while asyncio.get_running_loop().time() < deadline:
        if cancel is not None and cancel.is_set():
            return last_details, True
        details = await asyncio.to_thread(
            get_wham_task_details, task_id, env=env, current_turn_only=True
        )
        if details is not None and (
            not parent_id or details.matches_followup(parent_id, submitted_id)
        ):
            last_details = details
            if details.turn_status == "in_progress" or len(details.worklog_steps) > seen_worklog:
                # Still working: the limit counts from the last sign of life.
                deadline = asyncio.get_running_loop().time() + _POLL_LIMIT_S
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
