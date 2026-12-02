"""Async provider-cloud turn execution and session actions.

Handles runners whose CLI cloud mode is asynchronous rather than live
``stream-json``:

* ``claude-cli``: ``claude -p --output-format json --cloud [session_id]``
  returns ``{ok, session_id, url}`` and accepts follow-up messages into the
  same cloud session.
* ``codex-cli``: ``codex cloud exec --env <env_id>`` submits a cloud task,
  polled via ``codex cloud status <task_id>``, inspected via
  ``codex cloud diff <task_id>`` and applied via ``codex cloud apply``.

Streaming cloud runners (``agy-cli --remote-agent``) stay on the standard
streaming pipeline in :mod:`dodaios.agent_chat.runner_cli.drive`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import subprocess
import uuid
from pathlib import Path
from typing import Any, Final

from dodaios.agent_chat import runner_cli as _rc
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_cli.base import CliUnavailable
from dodaios.agent_chat.runner_cli.cloud import cloud_capability, cloud_session_url
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger("dodaios.agent_chat.runner_cli.cloud_runner")

_GIT_TIMEOUT_S: Final[float] = 5.0
_ACTION_TIMEOUT_S: Final[float] = 60.0
_EXEC_TIMEOUT_S: Final[float] = 120.0
_POLL_INITIAL_S: Final[float] = 3.0
_POLL_MAX_S: Final[float] = 10.0
_POLL_LIMIT_S: Final[float] = 1800.0
_DIFF_PREVIEW_CHARS: Final[int] = 12_000

_CLAUDE_ID_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:Session ID:\s*|claude\.ai/code/)([A-Za-z0-9_-]{8,})"
)
_CLAUDE_URL_RE: Final[re.Pattern[str]] = re.compile(r"(https://claude\.ai/code/[^\s)\"']+)")
_CODEX_TASK_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:chatgpt\.com/codex/tasks/|task[_-]id[\":\s=]+|\b)(task_[A-Za-z0-9_-]{4,}|[a-f0-9-]{16,})",
    re.IGNORECASE,
)
_CODEX_URL_RE: Final[re.Pattern[str]] = re.compile(
    r"(https://chatgpt\.com/codex/tasks/[^\s)\"']+)"
)
_CODEX_READY_TOKENS: Final[tuple[str, ...]] = (
    "ready",
    "completed",
    "complete",
    "succeeded",
    "done",
    "finished",
)
_CODEX_FAIL_TOKENS: Final[tuple[str, ...]] = ("failed", "error", "cancelled", "canceled")


def _git_branch(cwd: Path) -> str:
    """Current git branch name in ``cwd``, or ``""`` when detached/not a repo."""
    try:
        proc = subprocess.run(  # noqa: S603 — fixed git argv, no shell
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_GIT_TIMEOUT_S,
            creationflags=NO_WINDOW_CREATIONFLAGS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("git branch lookup failed for %s: %s", cwd, exc)
        return ""
    if proc.returncode != 0:
        return ""
    branch = proc.stdout.strip()
    return "" if not branch or branch == "HEAD" else branch


async def _run_subproc(
    argv: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    stdin_text: str | None = None,
    cancel: asyncio.Event | None = None,
    timeout_s: float = _EXEC_TIMEOUT_S,
) -> tuple[int, str, str, bool]:
    """Run ``argv`` asynchronously with UTF-8 pipes, timeout and cancellation."""
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(cwd),
        env=env,
        stdin=asyncio.subprocess.PIPE if stdin_text is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    comm = asyncio.create_task(
        proc.communicate(stdin_text.encode("utf-8") if stdin_text is not None else None)
    )
    cancel_task = asyncio.create_task(cancel.wait()) if cancel is not None else None
    waiters: set[asyncio.Task[Any]] = {comm}
    if cancel_task is not None:
        waiters.add(cancel_task)
    try:
        done, pending = await asyncio.wait(
            waiters, timeout=timeout_s, return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            task.cancel()
        if cancel_task is not None and cancel_task in done and comm not in done:
            proc.kill()
            await proc.wait()
            return -1, "", "", True
        if comm not in done:
            proc.kill()
            await proc.wait()
            return -1, "", f"Timed out after {int(timeout_s)}s.", False
        out_b, err_b = comm.result()
        return (
            proc.returncode or 0,
            out_b.decode("utf-8", errors="replace"),
            err_b.decode("utf-8", errors="replace"),
            False,
        )
    finally:
        if cancel_task is not None and not cancel_task.done():
            cancel_task.cancel()


def _parse_claude_cloud_output(stdout: str, stderr: str) -> tuple[str, str, str | None]:
    """Return ``(session_id, url, error)`` from ``claude --cloud -p --output-format json``."""
    raw = stdout.strip()
    if raw:
        for line in reversed(raw.splitlines()):
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                log.debug("claude cloud: skipped non-JSON output line")
                continue
            if isinstance(obj, dict):
                if obj.get("ok") is False:
                    return "", "", str(obj.get("error") or "Claude Cloud rejected the request.")
                sid = str(obj.get("session_id") or "").strip()
                url = str(obj.get("url") or "").strip()
                if sid or url:
                    return sid, url or cloud_session_url("claude-cli", sid), None
    combined = f"{stdout}\n{stderr}"
    url_m = _CLAUDE_URL_RE.search(combined)
    id_m = _CLAUDE_ID_RE.search(combined)
    sid = id_m.group(1).strip() if id_m else ""
    url = url_m.group(1).strip() if url_m else cloud_session_url("claude-cli", sid)
    if sid or url:
        return sid, url, None
    err = (stderr or stdout).strip() or "Claude Cloud returned no session identifier."
    return "", "", err


async def _emit_text(handle: Any, text: str) -> None:
    """Emit one persisted assistant text block into the thread timeline."""
    mid = f"cloud-{uuid.uuid4().hex[:12]}"
    await handle.emit(
        make_event(
            "assistant_text",
            {"turn_id": handle.turn_id, "message_id": mid, "text": text},
        )
    )


async def _run_claude_cloud_turn(
    handle: Any,
    *,
    prompt: str,
    cwd: Path,
    model: str,
    effort: str,
    resume: str | None,
    cloud_env: str,
) -> tuple[str, str | None, str | None]:
    argv = [*_rc.claude_argv_prefix(), "-p", "--output-format", "json"]
    if model:
        argv += ["--model", model]
    if effort:
        argv += ["--effort", effort]
    if cloud_env and not resume:
        argv += ["--environment", cloud_env]
    argv.append("--cloud")
    if resume:
        argv.append(resume)
    env = _rc._account_env("claude")
    code, stdout, stderr, cancelled = await _run_subproc(
        argv, cwd=cwd, env=env, stdin_text=prompt, cancel=getattr(handle, "cancel", None)
    )
    if cancelled:
        return "cancelled", None, resume
    sid, url, err = _parse_claude_cloud_output(stdout, stderr)
    if code != 0 or err:
        msg = err or (stderr or stdout).strip() or f"Claude Cloud failed (exit {code})."
        return "error", msg, resume
    final_sid = sid or resume or ""
    final_url = url or cloud_session_url("claude-cli", final_sid)
    if resume:
        lines = [f"Sent your follow-up to **Claude Cloud** session `{final_sid}`."]
    else:
        lines = ["Started a **Claude Cloud** session."]
        if final_sid:
            lines.append(f"- Session: `{final_sid}`")
    if final_url:
        lines.append(f"- Web: [Open in Claude Cloud]({final_url})")
    if not resume:
        lines.append(
            "\nFollow-up messages in this thread will continue the same cloud session."
        )
    await _emit_text(handle, "\n".join(lines))
    return "done", None, final_sid or None


def _parse_codex_exec_output(stdout: str, stderr: str) -> tuple[str, str]:
    """Extract ``(task_id, url)`` from ``codex cloud exec`` output."""
    combined = f"{stdout}\n{stderr}".strip()
    for line in combined.splitlines():
        text = line.strip()
        if text.startswith("{"):
            try:
                obj = json.loads(text)
            except ValueError:
                log.debug("codex cloud: skipped non-JSON output line")
                continue
            if isinstance(obj, dict):
                tid = str(obj.get("task_id") or obj.get("id") or "").strip()
                url = str(obj.get("url") or "").strip()
                if tid or url:
                    return tid, url or cloud_session_url("codex-cli", tid)
    url_m = _CODEX_URL_RE.search(combined)
    id_m = _CODEX_TASK_RE.search(combined)
    tid = id_m.group(1).strip() if id_m else ""
    url = url_m.group(1).strip() if url_m else cloud_session_url("codex-cli", tid)
    return tid, url


def _classify_codex_status(text: str) -> str:
    """Map ``codex cloud status`` output to ``ready | failed | pending``."""
    low = text.lower()
    if any(tok in low for tok in _CODEX_FAIL_TOKENS):
        return "failed"
    if any(tok in low for tok in _CODEX_READY_TOKENS):
        return "ready"
    return "pending"


async def _poll_codex_task(
    base_argv: list[str],
    task_id: str,
    *,
    cwd: Path,
    env: dict[str, str],
    cancel: asyncio.Event | None,
) -> tuple[str, str, bool]:
    """Poll ``codex cloud status <task_id>`` until terminal or cancelled."""
    deadline = asyncio.get_running_loop().time() + _POLL_LIMIT_S
    delay = _POLL_INITIAL_S
    last_output = ""
    while asyncio.get_running_loop().time() < deadline:
        code, stdout, stderr, cancelled = await _run_subproc(
            [*base_argv, "cloud", "status", task_id],
            cwd=cwd,
            env=env,
            cancel=cancel,
            timeout_s=_ACTION_TIMEOUT_S,
        )
        if cancelled:
            return "cancelled", last_output, True
        last_output = (stdout or stderr).strip()
        if code == 0:
            state = _classify_codex_status(last_output)
            if state in ("ready", "failed"):
                return state, last_output, False
        if cancel is not None and cancel.is_set():
            return "cancelled", last_output, True
        await asyncio.sleep(delay)
        delay = min(delay * 1.4, _POLL_MAX_S)
    return "pending", last_output, False


async def _run_codex_cloud_turn(
    handle: Any,
    *,
    prompt: str,
    cwd: Path,
    cloud_env: str,
) -> tuple[str, str | None, str | None]:
    if not cloud_env:
        return (
            "error",
            "Codex Cloud requires an environment ID. Open the machine menu under the "
            "composer to choose or enter your Codex Cloud environment (chatgpt.com/codex).",
            None,
        )
    base = _rc.codex_argv_prefix()
    branch = await asyncio.to_thread(_git_branch, cwd)
    argv = [*base, "cloud", "exec", "--env", cloud_env]
    if branch:
        argv += ["--branch", branch]
    argv.append(prompt)
    env = _rc._account_env("codex")
    cancel = getattr(handle, "cancel", None)
    code, stdout, stderr, cancelled = await _run_subproc(
        argv, cwd=cwd, env=env, cancel=cancel, timeout_s=_EXEC_TIMEOUT_S
    )
    if cancelled:
        return "cancelled", None, None
    if code != 0:
        msg = (stderr or stdout).strip() or f"Codex Cloud failed (exit {code})."
        return "error", msg, None
    task_id, url = _parse_codex_exec_output(stdout, stderr)
    intro = [f"Submitted **Codex Cloud** task{f' `{task_id}`' if task_id else ''}."]
    intro.append(f"- Environment: `{cloud_env}`")
    if branch:
        intro.append(f"- Branch: `{branch}`")
    if url:
        intro.append(f"- Web: [Open in Codex Cloud]({url})")
    await _emit_text(handle, "\n".join(intro))
    if not task_id:
        return "done", None, None

    state, status_text, poll_cancelled = await _poll_codex_task(
        base, task_id, cwd=cwd, env=env, cancel=cancel
    )
    if poll_cancelled:
        await _emit_text(
            handle,
            "Stopped waiting locally; the task continues in Codex Cloud.",
        )
        return "cancelled", None, task_id
    if state == "failed":
        return "error", status_text or f"Codex Cloud task {task_id} failed.", task_id
    if state == "ready":
        _, diff_out, _, _ = await _run_subproc(
            [*base, "cloud", "diff", task_id],
            cwd=cwd,
            env=env,
            cancel=cancel,
            timeout_s=_ACTION_TIMEOUT_S,
        )
        diff_text = diff_out.strip()
        if diff_text:
            clipped = diff_text[:_DIFF_PREVIEW_CHARS]
            suffix = "\n... (diff truncated)" if len(diff_text) > _DIFF_PREVIEW_CHARS else ""
            await _emit_text(
                handle,
                f"**Codex Cloud task finished.**\n\n```diff\n{clipped}{suffix}\n```",
            )
        else:
            await _emit_text(
                handle,
                f"**Codex Cloud task finished.**\n\n{status_text}",
            )
        return "done", None, task_id
    await _emit_text(
        handle,
        "Still running in Codex Cloud — use Refresh below to check progress.",
    )
    return "done", None, task_id


async def run_async_cloud_turn(
    handle: Any,
    *,
    runner: str,
    prompt: str,
    cwd: Path,
    model: str,
    effort: str,
    resume: str | None,
    cloud_env: str,
) -> tuple[str, str | None, str | None]:
    """Execute one turn against an async provider cloud CLI (Claude or Codex)."""
    try:
        if runner == "claude-cli":
            return await _run_claude_cloud_turn(
                handle,
                prompt=prompt,
                cwd=cwd,
                model=model,
                effort=effort,
                resume=resume,
                cloud_env=cloud_env,
            )
        if runner == "codex-cli":
            return await _run_codex_cloud_turn(
                handle,
                prompt=prompt,
                cwd=cwd,
                cloud_env=cloud_env,
            )
    except CliUnavailable as exc:
        log.warning("cloud turn unavailable for %s: %s", runner, exc)
        return "error", str(exc), resume
    return "error", f"{runner} does not support async cloud execution.", resume


def _run_sync(argv: list[str], cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 — fixed argv, no shell
        argv,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=_ACTION_TIMEOUT_S,
        creationflags=NO_WINDOW_CREATIONFLAGS,
        check=False,
    )


def read_cloud_status(runner: str, vendor_session: str, cwd: Path) -> dict[str, Any]:
    """Inspect current cloud status for an existing cloud thread."""
    cap = cloud_capability(runner)
    sid = (vendor_session or "").strip()
    url = cloud_session_url(runner, sid)
    if cap is None or not sid:
        return {
            "runner": runner,
            "mode": cap.mode if cap else "",
            "task_id": sid,
            "status": "idle",
            "url": url,
            "summary": "",
            "can_diff": bool(cap and cap.supports_diff and sid),
            "can_apply": bool(cap and cap.supports_apply and sid),
        }
    if runner == "codex-cli":
        proc = _run_sync(
            [*_rc.codex_argv_prefix(), "cloud", "status", sid],
            cwd,
            _rc._account_env("codex"),
        )
        summary = (proc.stdout or proc.stderr).strip()
        state = _classify_codex_status(summary) if proc.returncode == 0 else "error"
        return {
            "runner": runner,
            "mode": cap.mode,
            "task_id": sid,
            "status": state,
            "url": url,
            "summary": summary,
            "can_diff": cap.supports_diff,
            "can_apply": cap.supports_apply,
        }
    return {
        "runner": runner,
        "mode": cap.mode,
        "task_id": sid,
        "status": "active",
        "url": url,
        "summary": "",
        "can_diff": cap.supports_diff,
        "can_apply": cap.supports_apply,
    }


def read_cloud_diff(runner: str, vendor_session: str, cwd: Path) -> dict[str, Any]:
    """Fetch the unified diff of a cloud task (Codex Cloud)."""
    cap = cloud_capability(runner)
    sid = (vendor_session or "").strip()
    if cap is None or not cap.supports_diff or not sid:
        raise ValueError("Cloud diff is not available for this thread.")
    proc = _run_sync(
        [*_rc.codex_argv_prefix(), "cloud", "diff", sid],
        cwd,
        _rc._account_env("codex"),
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip() or "Could not fetch cloud diff.")
    return {"task_id": sid, "diff": proc.stdout}


def apply_cloud_result(runner: str, vendor_session: str, cwd: Path) -> dict[str, Any]:
    """Apply a finished cloud task locally or return its teleport command."""
    cap = cloud_capability(runner)
    sid = (vendor_session or "").strip()
    if cap is None or not cap.supports_apply or not sid:
        raise ValueError("Applying cloud changes is not supported for this thread.")
    if runner == "codex-cli":
        proc = _run_sync(
            [*_rc.codex_argv_prefix(), "cloud", "apply", sid],
            cwd,
            _rc._account_env("codex"),
        )
        output = (proc.stdout or proc.stderr).strip()
        if proc.returncode != 0:
            raise RuntimeError(output or "Could not apply Codex Cloud diff.")
        return {
            "ok": True,
            "applied": True,
            "task_id": sid,
            "output": output,
            "command": f"codex cloud apply {sid}",
            "url": cloud_session_url(runner, sid),
        }
    return {
        "ok": True,
        "applied": False,
        "task_id": sid,
        "output": "",
        "command": f"claude --teleport {sid}",
        "url": cloud_session_url(runner, sid),
    }
