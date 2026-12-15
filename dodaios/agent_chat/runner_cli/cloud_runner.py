"""Async provider-cloud turn execution and session actions.

Handles runners whose CLI cloud mode is asynchronous rather than live
``stream-json``:

* ``claude-cli``: ``claude --cloud "<prompt>"`` creates a cloud session on
  ``claude.ai/code`` and ``claude -p --output-format json --cloud <session_id>``
  sends follow-up messages into the same cloud session.
* ``codex-cli``: WHAM creates a cloud task and appends follow-up turns.
  The CLI provides a fallback for initial submission, status, diff and apply.
* ``devin-cli``: ``devin --cloud -p "<prompt>"`` starts a cloud session on
  ``app.devin.ai`` and ``devin --cloud -r <session_id> -p "<prompt>"``
  sends follow-ups.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Final

from dodaios.agent_chat import runner_cli as _rc
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_cli import codex_cloud_wham
from dodaios.agent_chat.runner_cli.base import CliUnavailable, _argv_prompt, _json_flag_value
from dodaios.agent_chat.runner_cli.claude_cloud_stream import (
    fetch_claude_cloud_status,
    fetch_latest_sequence_num,
    load_claude_cloud_auth,
    stream_claude_cloud_turn,
)
from dodaios.agent_chat.runner_cli.cloud import (
    CodexEnvResolution,
    _env_matches_repo,
    _github_numeric_repo_id,
    cloud_capability,
    cloud_session_url,
    provision_codex_wham_environment,
    resolve_codex_environment,
)
from dodaios.agent_chat.runner_cli.cloud_patch import saved_turn_patch
from dodaios.agent_chat.runner_cli.cloud_prompts import (
    answer_pty_prompt,
    choose_cloud_environment,
    confirm_cloud_environment_provision,
    parse_pty_prompt,
)
from dodaios.agent_chat.runner_cli.cloud_pty import (
    PtyPromptAction,
    run_pty_for_url,
    strip_terminal_noise,
)
from dodaios.agent_chat.runner_cli.codex_cloud_wham import (
    CodexTaskDetails,
    apply_diff_with_git,
    get_wham_task_details,
    poll_wham_task,
    submit_wham_turn,
)
from dodaios.agent_chat.runner_cli.codex_cloud_ws import (
    codex_cloud_ws_enabled,
    is_cloud_environment_config,
    is_durable_codex_thread_id,
    read_ws_turn,
    run_codex_cloud_ws_turn,
)
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.core.turn_language import resolve_output_language
from dodaios.i18n import t

log = logging.getLogger("dodaios.agent_chat.runner_cli.cloud_runner")

_GIT_TIMEOUT_S: Final[float] = 5.0
_ACTION_TIMEOUT_S: Final[float] = 60.0
_EXEC_TIMEOUT_S: Final[float] = 120.0
_POLL_INITIAL_S: Final[float] = 3.0
_POLL_MAX_S: Final[float] = 10.0
_POLL_LIMIT_S: Final[float] = 21600.0
_DIFF_PREVIEW_CHARS: Final[int] = 12_000
_WIN_ARGV_MAX_CHARS: Final[int] = 28_000


class CloudTurnResult(tuple[str, str | None, str | None]):
    """3-tuple ``(status, error, vendor_session)`` carrying optional usage and cost."""

    usage: dict[str, int]
    cost_usd: float | None

    def __new__(
        cls,
        status: str,
        error: str | None,
        vendor_session: str | None,
        *,
        usage: dict[str, int] | None = None,
        cost_usd: float | None = None,
    ) -> CloudTurnResult:
        obj = super().__new__(cls, (status, error, vendor_session))
        obj.usage = dict(usage or {})
        obj.cost_usd = cost_usd
        return obj


_CLAUDE_ID_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:Session ID:\s*|claude\.ai/code/)([A-Za-z0-9_-]{8,})"
)
_CLAUDE_URL_RE: Final[re.Pattern[str]] = re.compile(r"(https://claude\.ai/code/[^\s)\"']+)")
_CODEX_URL_RE: Final[re.Pattern[str]] = re.compile(
    r"(https://chatgpt\.com/codex/tasks/([A-Za-z0-9_-]{4,}))"
)
_CODEX_TASK_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:task[_-]id[\":\s=]+|\b)(task_[A-Za-z0-9_-]{4,}|[a-f0-9]{8}-[a-f0-9-]{8,})",
    re.IGNORECASE,
)
_CODEX_HEADER_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*\[(PENDING|READY|APPLIED|ERROR|FAILED|CANCELLED|CANCELED|RUNNING|QUEUED)\b",
    re.IGNORECASE,
)
_DEVIN_URL_RE: Final[re.Pattern[str]] = re.compile(
    r"(https://app\.devin\.ai/sessions/([A-Za-z0-9_-]{6,}))"
)
_DEVIN_ID_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:session[_\s-]*id[\":\s=]+)(devin-[A-Za-z0-9_-]{4,}|[A-Za-z0-9_-]{8,})",
    re.IGNORECASE,
)


def _strip_ansi(text: str) -> str:
    """Remove OSC, CSI and terminal escape sequences from CLI/PTY output."""
    return strip_terminal_noise(text)


def _safe_cwd(cwd: Path) -> Path:
    """Return ``cwd`` when it exists on disk, otherwise the user's home folder."""
    return cwd if cwd.is_dir() else Path.home()


def _detect_github_repo(cwd: Path) -> str:
    """Best-effort ``owner/repo`` detected from ``cwd``'s git remote or binding."""
    if not cwd.is_dir():
        return ""
    try:
        from dodaios.agentic_ide import github_link

        return github_link.folder_repository(cwd)
    except (OSError, ImportError) as exc:
        log.debug("github repo detection skipped for %s: %s", cwd, exc)
        return ""


def _linked_folder_for_repo(repo: str) -> Path | None:
    """Return a locally connected folder for ``owner/repo`` when one exists."""
    clean = (repo or "").strip().lower()
    if not clean:
        return None
    try:
        from dodaios.agentic_ide import github_clone

        folders = github_clone.linked_folders()
        match = folders.get(clean)
        if match:
            candidate = Path(match)
            if candidate.is_dir():
                return candidate
    except (OSError, ImportError) as exc:
        log.debug("linked folder lookup failed for %s: %s", repo, exc)
    return None


def _run_git(cwd: Path, *args: str) -> tuple[int, str]:
    """Run a short read-only git query in ``cwd``."""
    try:
        proc = subprocess.run(  # noqa: S603 — fixed git argv, no shell
            ["git", *args],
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
        log.debug("git %s failed for %s: %s", " ".join(args), cwd, exc)
        return -1, ""
    return proc.returncode, proc.stdout.strip()


def _git_branch(cwd: Path) -> str:
    """Current git branch name in ``cwd``, or ``""`` when detached/not a repo."""
    if not cwd.is_dir():
        return ""
    code, branch = _run_git(cwd, "rev-parse", "--abbrev-ref", "HEAD")
    if code != 0 or not branch or branch == "HEAD":
        return ""
    return branch


def _remote_cloud_branch(cwd: Path, explicit_branch: str = "") -> str:
    """Resolve a GitHub-safe branch for Codex Cloud.

    Prefers ``explicit_branch`` (from the cloud branch picker). Otherwise uses
    the local branch only when ``refs/remotes/origin/<branch>`` exists locally;
    unpushed local branches fall back to ``origin/HEAD`` so cloud checkout
    never fails on a local-only branch.
    """
    picked = (explicit_branch or "").strip()
    if picked:
        return picked
    if not cwd.is_dir():
        return ""
    local = _git_branch(cwd)
    if local:
        code, _ = _run_git(cwd, "show-ref", "--verify", "--quiet", f"refs/remotes/origin/{local}")
        if code == 0:
            return local
    code, ref = _run_git(cwd, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    if code == 0 and ref:
        return ref.split("/", 1)[-1]
    return ""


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
    work = _safe_cwd(cwd)
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(work),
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


def _persist_conversation(handle: Any, sid: str) -> None:
    """Persist ``vendor_session`` immediately if ``handle`` exposes a hook."""
    clean = (sid or "").strip()
    if not clean:
        return
    hook = getattr(handle, "on_conversation", None)
    if callable(hook):
        try:
            hook(clean)
        except (OSError, RuntimeError, ValueError) as exc:
            log.debug("cloud on_conversation hook failed: %s", exc)


def _persist_remote_turn(handle: Any, kind: str, state: dict[str, Any]) -> None:
    """Persist live remote-turn state so a later app restart can reattach."""
    hook = getattr(handle, "on_remote_turn", None)
    if callable(hook):
        try:
            hook(kind, dict(state))
        except (OSError, RuntimeError, ValueError) as exc:
            log.debug("cloud on_remote_turn hook failed (%s): %s", kind, exc)


def _parse_claude_cloud_output(stdout: str, stderr: str) -> tuple[str, str, str | None]:
    """Return ``(session_id, url, error)`` from ``claude --cloud`` output."""
    clean_out = _strip_ansi(stdout)
    clean_err = _strip_ansi(stderr)
    raw = clean_out.strip()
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
    combined = f"{clean_out}\n{clean_err}"
    url_m = _CLAUDE_URL_RE.search(combined)
    id_m = _CLAUDE_ID_RE.search(combined)
    sid = id_m.group(1).strip() if id_m else ""
    url = url_m.group(1).strip().rstrip(".,;:") if url_m else cloud_session_url("claude-cli", sid)
    if sid or url:
        return sid, url, None
    err = (clean_err or clean_out).strip() or "Claude Cloud returned no session identifier."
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


def _build_claude_cloud_argv(
    *,
    prefix: list[str],
    prompt: str,
    model: str,
    effort: str,
    resume: str | None,
    cloud_env: str,
) -> tuple[list[str], str | None, str | None]:
    """Build ``(argv, stdin_text, error)`` for a Claude Cloud create or follow-up turn."""
    argv = [*prefix]
    if model:
        argv += ["--model", model]
    if effort == "ultracode":
        argv += [
            "--effort",
            "xhigh",
            "--settings",
            _json_flag_value(prefix, json.dumps({"ultracode": True})),
        ]
    elif effort:
        argv += ["--effort", effort]
    if resume:
        return [*argv, "-p", "--output-format", "json", "--cloud", resume], prompt, None
    safe_prompt = _argv_prompt(prefix, prompt)
    if os.name == "nt" and len(safe_prompt) > _WIN_ARGV_MAX_CHARS:
        return (
            [],
            None,
            "This prompt is too long for a new Claude Cloud session on Windows. "
            "Shorten the opening message and send details as a follow-up.",
        )
    if cloud_env:
        if not cloud_env.startswith("ccpool_"):
            return (
                [],
                None,
                "Claude Cloud CLI --environment only accepts self-hosted ccpool_... IDs. "
                "Use the default Claude Cloud target for Anthropic-hosted environments.",
            )
        argv += ["--environment", cloud_env]
    argv += ["--cloud", safe_prompt]
    return argv, None, None


def _has_interactive_surface(handle: Any) -> bool:
    """True when ``handle`` can render approval or question cards in the UI."""
    if callable(getattr(handle, "request_approval", None)):
        return True
    svc = getattr(handle, "control_service", None)
    return callable(getattr(svc, "open_questions", None)) or callable(
        getattr(svc, "ask_questions", None)
    )


def _session_permission_mode(handle: Any) -> str:
    session = getattr(handle, "session", None)
    return str(getattr(session, "permission_mode", "") or "").strip()


def _claude_pty_prompt_handler(handle: Any) -> Any:
    if not _has_interactive_surface(handle):
        return None
    seen_prompts: set[str] = set()

    async def _on_pty_prompt(cleaned_output: str) -> PtyPromptAction | None:
        parsed = parse_pty_prompt(cleaned_output)
        if parsed is None or parsed.fingerprint in seen_prompts:
            return None
        seen_prompts.add(parsed.fingerprint)
        keys, declined = await answer_pty_prompt(handle, parsed, provider_label="Claude Cloud")
        return PtyPromptAction(
            keys=keys or "",
            abort=declined,
            abort_error="Claude Cloud startup confirmation was declined." if declined else "",
        )

    return _on_pty_prompt


async def _run_claude_cloud_turn(
    handle: Any,
    *,
    prompt: str,
    cwd: Path,
    model: str,
    effort: str,
    resume: str | None,
    cloud_env: str,
    cloud_repo: str = "",
    spend: dict[str, Any] | None = None,
) -> tuple[str, str | None, str | None]:
    prefix = _rc.claude_argv_prefix()
    work = _safe_cwd(cwd)
    if cloud_repo:
        linked = await asyncio.to_thread(_linked_folder_for_repo, cloud_repo)
        if linked is not None:
            work = linked

    argv, stdin_text, argv_err = _build_claude_cloud_argv(
        prefix=prefix,
        prompt=prompt,
        model=model,
        effort=effort,
        resume=resume,
        cloud_env=cloud_env,
    )
    if argv_err:
        return "error", argv_err, None

    env = _rc._account_env("claude")
    cancel = getattr(handle, "cancel", None)
    start_seq: int | None = 0
    if resume:
        pre_auth = await asyncio.to_thread(load_claude_cloud_auth, env)
        start_seq = await fetch_latest_sequence_num(resume, pre_auth)
        code, stdout, stderr, cancelled = await _run_subproc(
            argv, cwd=work, env=env, stdin_text=stdin_text, cancel=cancel
        )
    else:
        code, stdout, stderr, cancelled = await run_pty_for_url(
            argv,
            cwd=work,
            env=env,
            url_pattern=_CLAUDE_URL_RE,
            cancel=cancel,
            timeout_s=_EXEC_TIMEOUT_S,
            on_prompt=_claude_pty_prompt_handler(handle),
        )
    if cancelled:
        return "cancelled", None, resume
    sid, url, err = _parse_claude_cloud_output(stdout, stderr)
    if code != 0 or err:
        msg = err or _strip_ansi(stderr or stdout).strip() or f"Claude Cloud failed (exit {code})."
        return "error", msg, resume
    final_sid = sid or resume or ""
    final_url = url or cloud_session_url("claude-cli", final_sid)
    _persist_conversation(handle, final_sid)

    auth = await asyncio.to_thread(load_claude_cloud_auth, env)
    if auth is not None and final_sid and start_seq is not None:
        started_at = time.time()
        remote_state: dict[str, Any] = {
            "runner": "claude-cli",
            "vendor_session": final_sid,
            "session_url": final_url,
            "start_seq": start_seq,
            "last_seq": start_seq,
            "new_session": not resume,
            "started_at": started_at,
        }
        _persist_remote_turn(handle, "claude_cloud", remote_state)

        def _on_seq(seq: int) -> None:
            remote_state["last_seq"] = seq
            _persist_remote_turn(handle, "claude_cloud", remote_state)

        outcome = await stream_claude_cloud_turn(
            handle,
            sid=final_sid,
            auth=auth,
            env=env,
            start_seq=start_seq,
            session_url=final_url,
            cancel=cancel,
            new_session=not resume,
            on_seq=_on_seq,
            existing_history=getattr(handle, "history", None),
            permission_mode=_session_permission_mode(handle),
        )
        if outcome.streamed:
            _note_spend(spend, outcome)
            return CloudTurnResult(
                outcome.status,
                outcome.error,
                final_sid or None,
                usage=outcome.usage,
                cost_usd=outcome.cost_usd,
            )

    lines = _format_claude_cloud_reply(resume, final_sid, final_url, cloud_repo)
    await _emit_text(handle, "\n".join(lines))
    return CloudTurnResult("done", None, final_sid or None)


async def resume_claude_cloud_turn(
    handle: Any,
    state: dict[str, Any],
    *,
    wake: asyncio.Event | None = None,
) -> CloudTurnResult:
    """Reattach to a Claude Cloud turn after an app restart or reboot."""
    sid = str(state.get("vendor_session") or "").strip()
    if not sid:
        return CloudTurnResult("error", "Claude Cloud session identifier is missing.", None)
    env = _rc._account_env("claude")
    auth = await asyncio.to_thread(load_claude_cloud_auth, env)
    if auth is None:
        return CloudTurnResult(
            "error",
            "Claude Cloud credentials are unavailable on this computer.",
            sid,
        )
    start_seq = max(0, int(state.get("start_seq") or 0))
    replay_upto = max(start_seq, int(state.get("last_seq") or 0))
    final_url = str(state.get("session_url") or "") or cloud_session_url("claude-cli", sid)
    remote_state = dict(state)
    remote_state.setdefault("runner", "claude-cli")
    remote_state["vendor_session"] = sid
    remote_state["session_url"] = final_url
    remote_state["start_seq"] = start_seq
    remote_state["last_seq"] = replay_upto
    _persist_remote_turn(handle, "claude_cloud", remote_state)

    def _on_seq(seq: int) -> None:
        if seq > int(remote_state.get("last_seq") or 0):
            remote_state["last_seq"] = seq
            _persist_remote_turn(handle, "claude_cloud", remote_state)

    outcome = await stream_claude_cloud_turn(
        handle,
        sid=sid,
        auth=auth,
        env=env,
        start_seq=start_seq,
        replay_upto=replay_upto,
        session_url=final_url,
        cancel=getattr(handle, "cancel", None),
        new_session=bool(state.get("new_session", False)),
        on_seq=_on_seq,
        existing_history=getattr(handle, "history", None),
        reattach=True,
        wake=wake,
        permission_mode=_session_permission_mode(handle),
    )
    if outcome.streamed:
        return CloudTurnResult(
            outcome.status,
            outcome.error,
            sid,
            usage=outcome.usage,
            cost_usd=outcome.cost_usd,
        )
    return CloudTurnResult(
        "error",
        outcome.error or "Could not reconnect to Claude Cloud.",
        sid,
    )


def _note_spend(spend: dict[str, Any] | None, outcome: Any) -> None:
    """Hand the turn's tokens and cost to the caller, as the cloud's ``result`` told them.

    The thread's turn footer and plan meter read them like a local turn's.
    """
    if spend is not None:
        spend["usage"] = dict(outcome.usage)
        spend["cost_usd"] = outcome.cost_usd


def _format_claude_cloud_reply(
    resume: str | None, final_sid: str, final_url: str, cloud_repo: str
) -> list[str]:
    if resume:
        lines = [f"Sent your follow-up to **Claude Cloud** session `{final_sid}`."]
    else:
        lines = ["Started a **Claude Cloud** session."]
        if cloud_repo:
            lines.append(f"- Repository: `{cloud_repo}`")
        if final_sid:
            lines.append(f"- Session: `{final_sid}`")
    if final_url:
        lines.append(f"- Web: [Open in Claude Cloud]({final_url})")
    if not resume:
        lines.append("\nFollow-up messages in this thread will continue the same cloud session.")
    return lines


def _parse_codex_exec_output(stdout: str, stderr: str) -> tuple[str, str]:
    """Extract ``(task_id, url)`` from ``codex cloud exec`` output."""
    clean_out = _strip_ansi(stdout)
    clean_err = _strip_ansi(stderr)
    for line in clean_out.splitlines():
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
    combined = f"{clean_out}\n{clean_err}"
    url_m = _CODEX_URL_RE.search(combined)
    if url_m:
        url = url_m.group(1).strip().rstrip(".,;:")
        tid = url_m.group(2).strip()
        return tid, url
    # Only scan stdout (never stderr) for bare task IDs to avoid matching request UUIDs.
    id_m = _CODEX_TASK_RE.search(clean_out)
    tid = id_m.group(1).strip() if id_m else ""
    return tid, cloud_session_url("codex-cli", tid)


def _classify_codex_status(text: str) -> str:
    """Map ``codex cloud status`` output to ``ready | applied | failed | pending``.

    Matches only the leading bracketed status header (``[PENDING]``, ``[READY]``,
    ``[APPLIED]``, ``[ERROR]``) so words like "error" or "ready" inside the
    user's task title never misclassify the task.
    """
    clean = _strip_ansi(text).strip()
    if not clean:
        return "pending"
    first_line = clean.splitlines()[0].strip()
    m = _CODEX_HEADER_RE.match(first_line)
    if m:
        state_tag = m.group(1).upper()
        if state_tag in ("ERROR", "FAILED", "CANCELLED", "CANCELED"):
            return "failed"
        if state_tag == "APPLIED":
            return "applied"
        if state_tag == "READY":
            return "ready"
        return "pending"
    low = first_line.lower()
    if low in ("ready", "completed", "complete", "succeeded", "done", "finished"):
        return "ready"
    if low == "applied":
        return "applied"
    if low in ("error", "failed", "cancelled", "canceled"):
        return "failed"
    return "pending"


async def _sleep_cancellable(delay: float, cancel: asyncio.Event | None) -> bool:
    """Sleep up to ``delay`` seconds; return ``True`` if cancelled."""
    if cancel is None:
        await asyncio.sleep(delay)
        return False
    if cancel.is_set():
        return True
    try:
        await asyncio.wait_for(cancel.wait(), timeout=delay)
        return True
    except TimeoutError:
        log.debug("codex cloud poll interval elapsed (%.1fs)", delay)
        return False


async def _poll_codex_task(
    base_argv: list[str],
    task_id: str,
    *,
    cwd: Path,
    env: dict[str, str],
    cancel: asyncio.Event | None,
) -> tuple[str, str, bool]:
    """Poll ``codex cloud status <task_id>`` until terminal or cancelled.

    ``codex cloud status`` exits with code 1 whenever the task is not READY
    (including PENDING, APPLIED and ERROR), so stdout is always parsed before
    treating exit code 1 as a transport failure.
    """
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
        raw_out = _strip_ansi(stdout).strip()
        raw_err = _strip_ansi(stderr).strip()
        if raw_out and raw_out != last_output:
            # The task reports something new: it still works, so the limit
            # counts from here (a long cloud task keeps the turn open).
            deadline = asyncio.get_running_loop().time() + _POLL_LIMIT_S
        last_output = raw_out or raw_err
        if raw_out:
            state = _classify_codex_status(raw_out)
            if state in ("ready", "applied", "failed"):
                return state, last_output, False
        elif code != 0 and raw_err and "not found" in raw_err.lower():
            return "failed", raw_err, False
        if await _sleep_cancellable(delay, cancel):
            return "cancelled", last_output, True
        delay = min(delay * 1.4, _POLL_MAX_S)
    return "pending", last_output, False


def _resolve_codex_env_or_error(
    cloud_env: str, repo: str, work: Path
) -> tuple[str, str, str | None]:
    """Return ``(env_id, label, error_message)`` for a Codex Cloud turn."""
    cleaned = (cloud_env or "").strip()
    if cleaned:
        return cleaned, "", None
    resolution = resolve_codex_environment(repo, work, auto_provision=True)
    if resolution.env_id:
        return resolution.env_id, resolution.label, None
    if resolution.caas_only:
        return (
            "",
            "",
            "Your Codex Cloud account currently uses newer Codex Cloud environments that "
            "the Codex CLI cannot target yet. Create or connect a compatible environment "
            "at https://chatgpt.com/codex, then try again.",
        )
    if repo:
        return (
            "",
            "",
            f"No Codex Cloud environment is connected for `{repo}` yet. "
            "Connect this repository at https://chatgpt.com/codex, then try again.",
        )
    return (
        "",
        "",
        "No Codex Cloud environment was found for your account. "
        "Connect a GitHub repository at https://chatgpt.com/codex, then try again.",
    )


async def _emit_codex_ready_result(
    handle: Any,
    base: list[str],
    task_id: str,
    status_text: str,
    *,
    work: Path,
    env: dict[str, str],
    cancel: asyncio.Event | None,
) -> None:
    _, diff_out, _, _ = await _run_subproc(
        [*base, "cloud", "diff", task_id],
        cwd=work,
        env=env,
        cancel=cancel,
        timeout_s=_ACTION_TIMEOUT_S,
    )
    diff_text = diff_out.strip()
    if diff_text:
        clipped = diff_text[:_DIFF_PREVIEW_CHARS]
        suffix = "\n... (diff truncated)" if len(diff_text) > _DIFF_PREVIEW_CHARS else ""
        await _emit_text(
            handle, f"**Codex Cloud task finished.**\n\n```diff\n{clipped}{suffix}\n```"
        )
        return
    await _emit_text(handle, f"**Codex Cloud task finished.**\n\n{status_text}")


def _format_codex_intro(task_id: str, repo: str, env_label: str, branch: str, url: str) -> str:
    intro = [f"Submitted **Codex Cloud** task{f' `{task_id}`' if task_id else ''}."]
    if repo or env_label:
        intro.append(f"- {'Repository' if repo else 'Environment'}: `{repo or env_label}`")
    if branch:
        intro.append(f"- Branch: `{branch}`")
    if url:
        intro.append(f"- Web: [Open in Codex Cloud]({url})")
    return "\n".join(intro)


def _format_codex_wham_answer(details: CodexTaskDetails, fallback: str) -> str:
    """Format assistant messages and optional unified diff from WHAM task details."""
    parts: list[str] = []
    if details.assistant_messages:
        parts.append("\n\n".join(details.assistant_messages))
    if details.diff:
        clipped = details.diff[:_DIFF_PREVIEW_CHARS]
        suffix = "\n... (diff truncated)" if len(details.diff) > _DIFF_PREVIEW_CHARS else ""
        parts.append(f"```diff\n{clipped}{suffix}\n```")
    if parts:
        return "\n\n".join(parts)
    return fallback


async def _submit_codex_task(
    resolved_env: str,
    prompt: str,
    branch: str,
    *,
    work: Path,
    env: dict[str, str],
    cancel: asyncio.Event | None,
    language: str,
) -> tuple[str, str, str | None, bool, bool]:
    """Submit a Codex Cloud task via WHAM HTTP (falling back to ``codex cloud exec``).

    Returns ``(task_id, url, error, cancelled, used_wham)``.
    """
    target = {
        "new_task": {
            "environment_id": resolved_env,
            "branch": branch or "main",
            "run_environment_in_qa_mode": False,
        }
    }
    receipt = await asyncio.to_thread(submit_wham_turn, prompt, target, env=env)
    if receipt is not None:
        tid = receipt.task_id
        err = None if tid else receipt.error or t("clis.cloud.unconfirmed", language)
        return tid, cloud_session_url("codex-cli", tid), err, False, True

    base = _rc.codex_argv_prefix()
    argv = [*base, "cloud", "exec", "--env", resolved_env]
    if branch:
        argv += ["--branch", branch]
    argv.append("-")
    code, stdout, stderr, cancelled = await _run_subproc(
        argv, cwd=work, env=env, stdin_text=prompt, cancel=cancel, timeout_s=_EXEC_TIMEOUT_S
    )
    if cancelled:
        return "", "", None, True, False
    if code != 0:
        msg = _strip_ansi(stderr or stdout).strip() or f"Codex Cloud failed (exit {code})."
        return "", "", msg, False, False
    cli_tid, cli_url = _parse_codex_exec_output(stdout, stderr)
    err = None if cli_tid else t("clis.cloud.unconfirmed", language)
    return cli_tid, cli_url, err, False, False


async def _finish_wham_turn(
    handle: Any,
    task_id: str,
    details: CodexTaskDetails | None,
    cancelled: bool,
    language: str,
) -> tuple[str, str | None, str]:
    if cancelled:
        await _emit_text(handle, t("clis.cloud.stopped_waiting", language))
        return "cancelled", None, task_id
    if details is None or details.state == "pending":
        await _emit_text(handle, t("clis.cloud.check_progress", language))
    elif details.state == "failed":
        return "error", details.error or t("clis.cloud.failed", language), task_id
    else:
        await _emit_text(
            handle, _format_codex_wham_answer(details, t("clis.cloud.no_output", language))
        )
    return "done", None, task_id


def _codex_progress_tracker(
    handle: Any,
    remote_state: dict[str, Any],
) -> Any:
    """Persist initial Codex Cloud turn state and return a progress callback."""
    _persist_remote_turn(handle, "codex_cloud", remote_state)

    def _on_progress(seen: int) -> None:
        if seen > int(remote_state.get("seen_worklog") or 0):
            remote_state["seen_worklog"] = seen
            _persist_remote_turn(handle, "codex_cloud", remote_state)

    return _on_progress


async def _continue_codex_task(
    handle: Any,
    task_id: str,
    prompt: str,
    env: dict[str, str],
    language: str,
    model: str = "",
    effort: str = "",
    fallback_reason: str = "",
) -> tuple[str, str | None, str]:
    parent = await asyncio.to_thread(get_wham_task_details, task_id, env=env)
    if handle.cancel.is_set():
        return "cancelled", None, task_id
    if parent is None or not parent.turn_id:
        return "error", t("clis.cloud.unavailable", language), task_id
    if parent.state == "pending":
        return "error", t("clis.cloud.busy", language), task_id
    target = {
        "follow_up": {
            "task_id": task_id,
            "turn_id": parent.turn_id,
            "run_environment_in_qa_mode": False,
        }
    }
    receipt = await asyncio.to_thread(submit_wham_turn, prompt, target, env=env)
    if receipt and receipt.error:
        return "error", receipt.error, task_id
    if receipt is None or receipt.task_id != task_id:
        return "error", t("clis.cloud.unconfirmed", language), task_id
    await _note_codex_default_model(
        handle, model=model, effort=effort, reason=fallback_reason, language=language
    )
    started_at = time.time()
    on_progress = _codex_progress_tracker(
        handle,
        {
            "runner": "codex-cli",
            "vendor_session": task_id,
            "used_wham": True,
            "parent_id": parent.turn_id,
            "submitted_id": receipt.turn_id,
            "seen_worklog": 0,
            "language": language,
            "cwd": str(getattr(getattr(handle, "session", None), "cwd", "") or ""),
            "started_at": started_at,
        },
    )
    details, cancelled = await poll_wham_task(
        handle,
        task_id,
        env=env,
        cancel=handle.cancel,
        parent_id=parent.turn_id,
        submitted_id=receipt.turn_id,
        on_progress=on_progress,
        started_at=started_at,
    )
    return await _finish_wham_turn(handle, task_id, details, cancelled, language)


def _codex_env_missing_error(resolution: CodexEnvResolution, repo: str) -> str:
    if resolution.caas_only:
        return (
            "Your Codex Cloud account currently uses newer Codex Cloud environments that "
            "the Codex CLI cannot target yet. Create or connect a compatible environment "
            "at https://chatgpt.com/codex, then try again."
        )
    if repo:
        return (
            f"No Codex Cloud environment is connected for `{repo}` yet. "
            "Connect this repository at https://chatgpt.com/codex, then try again."
        )
    return (
        "No Codex Cloud environment was found for your account. "
        "Connect a GitHub repository at https://chatgpt.com/codex, then try again."
    )


async def _pick_caas_environment_id(
    handle: Any,
    *,
    explicit_caas_env: str,
    repo: str,
    caas_envs: tuple[dict[str, str], ...],
) -> tuple[str, bool]:
    """Select a CaaS environment id for WS turns, asking only when ambiguous."""
    if explicit_caas_env:
        return explicit_caas_env, False
    if not caas_envs:
        return "", False
    if repo:
        matched = [e for e in caas_envs if _env_matches_repo(e, repo)]
        if len(matched) == 1:
            return matched[0]["id"], False
        if len(matched) > 1 and _has_interactive_surface(handle):
            picked_id, _, _, cancelled = await choose_cloud_environment(
                handle,
                provider_label="Codex Cloud",
                repo=repo,
                environments=tuple(matched),
                allow_create=False,
            )
            return picked_id, cancelled
    if len(caas_envs) == 1:
        return caas_envs[0]["id"], False
    if _has_interactive_surface(handle):
        picked_id, _, _, cancelled = await choose_cloud_environment(
            handle,
            provider_label="Codex Cloud",
            repo=repo,
            environments=caas_envs,
            allow_create=False,
        )
        return picked_id, cancelled
    return caas_envs[0]["id"], False


async def _resolve_codex_wham_interactive(
    handle: Any,
    *,
    resolution: CodexEnvResolution,
    repo: str,
    branch: str,
    access: str,
    account_id: str,
) -> tuple[str, str, str | None, bool]:
    """Resolve a WHAM environment with interactive disambiguation and provision confirmation.

    Returns ``(env_id, label, error_message, cancelled)``.
    """
    if resolution.env_id:
        return resolution.env_id, resolution.label, None, False

    wants_create = False
    if resolution.environments and _has_interactive_surface(handle):
        picked_id, picked_label, wants_create, cancelled = await choose_cloud_environment(
            handle,
            provider_label="Codex Cloud",
            repo=repo,
            environments=resolution.environments,
            allow_create=bool(repo and access),
        )
        if cancelled:
            return "", "", None, True
        if picked_id:
            return picked_id, picked_label, None, False

    if (
        repo
        and access
        and (wants_create or not resolution.environments or not _has_interactive_surface(handle))
    ):
        decision = await confirm_cloud_environment_provision(
            handle,
            provider_label="Codex Cloud",
            repo=repo,
            branch=branch,
            detail="Machine: wham-public/wham-universal",
        )
        if decision in ("deny", "cancel"):
            return "", "", None, True
        created = await asyncio.to_thread(
            provision_codex_wham_environment, repo, access, account_id
        )
        if created is not None:
            return created["id"], created["label"], None, False

    return "", "", _codex_env_missing_error(resolution, repo), False


async def _try_codex_ws_first(
    handle: Any,
    *,
    prompt: str,
    access: str,
    account_id: str,
    explicit_caas_env: str,
    repo: str,
    branch: str,
    caas_envs: tuple[dict[str, str], ...],
    permission_mode: str,
    model: str,
    effort: str,
    cancel: asyncio.Event | None,
) -> tuple[tuple[str, str | None, str | None] | None, str]:
    """Attempt the Codex Cloud WS path.

    Returns ``(result, fallback_reason)``: the turn's result when the WebSocket
    admitted it, else ``None`` and why it fell back to WHAM.
    """
    ws_env_id, caas_cancelled = await _pick_caas_environment_id(
        handle,
        explicit_caas_env=explicit_caas_env,
        repo=repo,
        caas_envs=caas_envs,
    )
    if caas_cancelled:
        return ("cancelled", None, None), ""
    selected = next((e for e in caas_envs if e["id"] == ws_env_id), {})
    repository_ids = selected.get("repository_ids", "").split(",")
    checkout = None
    if branch and repo and (selected.get("repository_ids") or explicit_caas_env):
        numeric_id = await asyncio.to_thread(_github_numeric_repo_id, repo)
        if numeric_id and (explicit_caas_env or f"github-{numeric_id}" in repository_ids):
            checkout = {"repositoryId": f"github-{numeric_id}", "ref": branch}
    ws_res = await run_codex_cloud_ws_turn(
        handle,
        prompt=prompt,
        access_token=access,
        account_id=account_id,
        resume=None,
        environment_id=ws_env_id,
        checkout=checkout,
        permission_mode=permission_mode,
        model=model,
        effort=effort,
        cancel=cancel,
    )
    if ws_res.admitted:
        return (ws_res.status, ws_res.error, ws_res.thread_id), ""
    log.info("codex cloud ws fell back to WHAM: %s", ws_res.fallback_reason)
    return None, ws_res.fallback_reason


async def _note_codex_default_model(
    handle: Any, *, model: str, effort: str, reason: str, language: str
) -> None:
    """Say in the thread that this turn runs on Codex Cloud's default model.

    Only the App-Server WebSocket takes a model and an effort; a turn that goes
    through WHAM runs whatever the cloud is set to. A thread that picked
    neither has nothing to be told.
    """
    if not model and not effort:
        return
    picked = " · ".join(part for part in (model, effort) if part)
    key = "clis.cloud.codex_default_model_reason" if reason else "clis.cloud.codex_default_model"
    fields: dict[str, str] = {"model": picked}
    if reason:
        fields["reason"] = reason[:200]
    await handle.emit(
        make_event(
            "notice",
            {
                "kind": "cloud_model_default",
                "turn_id": handle.turn_id,
                "text": t(key, language, **fields),
                "model": model,
                "effort": effort,
            },
        )
    )


async def _run_codex_wham_or_cli_turn(
    handle: Any,
    *,
    resolved_env: str,
    env_label: str,
    repo: str,
    branch: str,
    prompt: str,
    work: Path,
    env: dict[str, str],
    cancel: asyncio.Event | None,
    language: str,
    model: str = "",
    effort: str = "",
    fallback_reason: str = "",
) -> tuple[str, str | None, str | None]:
    await handle.emit(
        make_event(
            "setup_step",
            {"turn_id": handle.turn_id, "step": "connect", "where": "Codex Cloud"},
        )
    )
    if cancel is not None and cancel.is_set():
        return "cancelled", None, None
    task_id, url, submit_err, cancelled, used_wham = await _submit_codex_task(
        resolved_env, prompt, branch, work=work, env=env, cancel=cancel, language=language
    )
    if cancelled:
        return "cancelled", None, None
    if submit_err:
        return "error", submit_err, None
    _persist_conversation(handle, task_id)
    await _note_codex_default_model(
        handle, model=model, effort=effort, reason=fallback_reason, language=language
    )
    started_at = time.time()
    on_progress = _codex_progress_tracker(
        handle,
        {
            "runner": "codex-cli",
            "vendor_session": task_id,
            "used_wham": used_wham,
            "parent_id": "",
            "submitted_id": "",
            "seen_worklog": 0,
            "language": language,
            "cwd": str(work),
            "started_at": started_at,
        },
    )
    if used_wham:
        details, stopped = await poll_wham_task(
            handle,
            task_id,
            env=env,
            cancel=cancel,
            on_progress=on_progress,
            started_at=started_at,
        )
        if details is not None or stopped:
            return await _finish_wham_turn(handle, task_id, details, stopped, language)

    await _emit_text(handle, _format_codex_intro(task_id, repo, env_label, branch, url))
    base = _rc.codex_argv_prefix()
    state, status_text, poll_cancelled = await _poll_codex_task(
        base, task_id, cwd=work, env=env, cancel=cancel
    )
    if poll_cancelled:
        await _emit_text(handle, "Stopped waiting locally; the task continues in Codex Cloud.")
        return "cancelled", None, task_id
    if state == "failed":
        return "error", status_text or f"Codex Cloud task {task_id} failed.", task_id
    if state in ("ready", "applied"):
        await _emit_codex_ready_result(
            handle, base, task_id, status_text, work=work, env=env, cancel=cancel
        )
        return "done", None, task_id
    await _emit_text(handle, "Still running in Codex Cloud — use Refresh below to check progress.")
    return "done", None, task_id


async def _reattach_ws_turn(
    handle: Any,
    task_id: str,
    state: dict[str, Any],
    env: dict[str, str],
    wake: asyncio.Event | None,
) -> CloudTurnResult:
    """Retry offline boots without ever falling back to a second submission."""
    cancel = getattr(handle, "cancel", None)
    remote_id = str(state.get("remote_turn_id") or "").strip()
    if not remote_id:
        return CloudTurnResult("error", "Missing remote turn identifier.", task_id)
    delay = 1.0
    while True:
        access, account_id = await asyncio.to_thread(codex_cloud_wham._codex_auth_tokens, env)
        outcome = await run_codex_cloud_ws_turn(
            handle, prompt="", access_token=access, account_id=account_id,
            resume=task_id, existing_turn=remote_id, cancel=cancel,
        )
        if outcome.admitted:
            return CloudTurnResult(outcome.status, outcome.error, task_id)
        if not outcome.retryable:
            return CloudTurnResult("error", outcome.fallback_reason, task_id)
        if await codex_cloud_wham._sleep_wait(delay, cancel, wake):
            return CloudTurnResult("cancelled", None, task_id)
        delay = min(60.0, delay * 2)


async def resume_codex_cloud_turn(
    handle: Any,
    state: dict[str, Any],
    *,
    wake: asyncio.Event | None = None,
) -> CloudTurnResult:
    """Reattach to a Codex Cloud task after an app restart or reboot."""
    task_id = str(state.get("vendor_session") or "").strip()
    if not task_id:
        return CloudTurnResult("error", "Codex Cloud task identifier is missing.", None)
    env = _rc._account_env("codex")
    language = str(state.get("language") or getattr(handle, "output_language", "") or "en")
    cancel = getattr(handle, "cancel", None)
    started_at = float(state.get("started_at") or time.time())
    if state.get("transport") == "websocket":
        return await _reattach_ws_turn(handle, task_id, state, env, wake)
    used_wham = bool(state.get("used_wham", True))
    remote_state = dict(state)
    remote_state.setdefault("runner", "codex-cli")
    remote_state["vendor_session"] = task_id
    remote_state["used_wham"] = used_wham
    on_progress = _codex_progress_tracker(handle, remote_state)
    if used_wham:
        details, stopped = await poll_wham_task(
            handle,
            task_id,
            env=env,
            cancel=cancel,
            parent_id=str(state.get("parent_id") or ""),
            submitted_id=str(state.get("submitted_id") or ""),
            initial_seen_worklog=int(state.get("seen_worklog") or 0),
            reattach=True,
            on_progress=on_progress,
            wake=wake,
            started_at=started_at,
        )
        status, err, sid = await _finish_wham_turn(handle, task_id, details, stopped, language)
        return CloudTurnResult(status, err, sid)
    raw_cwd = str(state.get("cwd") or getattr(getattr(handle, "session", None), "cwd", "") or "")
    work = _safe_cwd(Path(raw_cwd) if raw_cwd else Path.home())
    base = _rc.codex_argv_prefix()
    poll_state, status_text, poll_cancelled = await _poll_codex_task(
        base, task_id, cwd=work, env=env, cancel=cancel
    )
    if poll_cancelled:
        await _emit_text(handle, t("clis.cloud.stopped_waiting", language))
        return CloudTurnResult("cancelled", None, task_id)
    if poll_state == "failed":
        return CloudTurnResult(
            "error", status_text or f"Codex Cloud task {task_id} failed.", task_id
        )
    if poll_state in ("ready", "applied"):
        await _emit_codex_ready_result(
            handle, base, task_id, status_text, work=work, env=env, cancel=cancel
        )
        return CloudTurnResult("done", None, task_id)
    await _emit_text(handle, t("clis.cloud.check_progress", language))
    return CloudTurnResult("done", None, task_id)


async def _resume_codex_cloud_turn(
    handle: Any,
    *,
    resume: str,
    prompt: str,
    access: str,
    account_id: str,
    permission_mode: str,
    model: str,
    effort: str,
    env: dict[str, str],
    language: str,
    cancel: asyncio.Event | None,
) -> tuple[str, str | None, str | None]:
    if is_durable_codex_thread_id(resume) and access and codex_cloud_ws_enabled():
        ws_res = await run_codex_cloud_ws_turn(
            handle,
            prompt=prompt,
            access_token=access,
            account_id=account_id,
            resume=resume,
            permission_mode=permission_mode,
            model=model,
            effort=effort,
            cancel=cancel,
        )
        if ws_res.admitted:
            return ws_res.status, ws_res.error, ws_res.thread_id or resume
        log.info("codex cloud ws follow-up fell back to WHAM: %s", ws_res.fallback_reason)
        reason = ws_res.fallback_reason
    else:
        reason = ""
    return await _continue_codex_task(
        handle, resume, prompt, env, language, model=model, effort=effort, fallback_reason=reason
    )


async def _run_codex_cloud_turn(
    handle: Any,
    *,
    prompt: str,
    cwd: Path,
    resume: str | None,
    cloud_env: str,
    cloud_repo: str = "",
    cloud_branch: str = "",
    model: str = "",
    effort: str = "",
) -> tuple[str, str | None, str | None]:
    env = _rc._account_env("codex")
    language = resolve_output_language(getattr(handle, "output_language", ""), "", prompt)
    cancel = getattr(handle, "cancel", None)
    if handle.cancel.is_set():
        return "cancelled", None, resume
    permission_mode = _session_permission_mode(handle)
    access, account_id = await asyncio.to_thread(codex_cloud_wham._codex_auth_tokens, env)

    if resume:
        return await _resume_codex_cloud_turn(
            handle,
            resume=resume,
            prompt=prompt,
            access=access,
            account_id=account_id,
            permission_mode=permission_mode,
            model=model,
            effort=effort,
            env=env,
            language=language,
            cancel=cancel,
        )

    work = _safe_cwd(cwd)
    repo = (cloud_repo or "").strip() or await asyncio.to_thread(_detect_github_repo, work)
    branch = await asyncio.to_thread(_remote_cloud_branch, work, cloud_branch)
    cleaned_env = (cloud_env or "").strip()
    explicit_wham_env = bool(cleaned_env) and not is_cloud_environment_config(cleaned_env)
    explicit_caas_env = cleaned_env if is_cloud_environment_config(cleaned_env) else ""

    resolution = (
        CodexEnvResolution()
        if (explicit_wham_env or explicit_caas_env)
        else await asyncio.to_thread(resolve_codex_environment, repo, work, auto_provision=False)
    )

    ws_reason = ""
    if not explicit_wham_env and access and codex_cloud_ws_enabled():
        ws_done, ws_reason = await _try_codex_ws_first(
            handle,
            prompt=prompt,
            access=access,
            account_id=account_id,
            explicit_caas_env=explicit_caas_env,
            repo=repo,
            caas_envs=resolution.caas_environments,
            branch=branch,
            permission_mode=permission_mode,
            model=model,
            effort=effort,
            cancel=cancel,
        )
        if ws_done is not None:
            return ws_done

    if explicit_wham_env:
        resolved_env, env_label, env_err, env_cancelled = cleaned_env, "", None, False
    else:
        resolved_env, env_label, env_err, env_cancelled = await _resolve_codex_wham_interactive(
            handle,
            resolution=resolution,
            repo=repo,
            branch=branch,
            access=access,
            account_id=account_id,
        )
    if env_cancelled:
        return "cancelled", None, None
    if env_err:
        return "error", env_err, None
    return await _run_codex_wham_or_cli_turn(
        handle,
        model=model,
        effort=effort,
        fallback_reason=ws_reason,
        resolved_env=resolved_env,
        env_label=env_label,
        repo=repo,
        branch=branch,
        prompt=prompt,
        work=work,
        env=env,
        cancel=cancel,
        language=language,
    )


def _parse_devin_cloud_output(stdout: str, stderr: str) -> tuple[str, str]:
    """Extract ``(session_id, url)`` from ``devin --cloud`` output."""
    combined = _strip_ansi(f"{stdout}\n{stderr}")
    url_m = _DEVIN_URL_RE.search(combined)
    if url_m:
        url = url_m.group(1).strip().rstrip(".,;:")
        sid = url_m.group(2).strip()
        return sid, url
    id_m = _DEVIN_ID_RE.search(combined)
    sid = id_m.group(1).strip() if id_m else ""
    return sid, cloud_session_url("devin-cli", sid)


def _devin_cloud_env(model: str) -> dict[str, str]:
    """Build subprocess env for Devin Cloud with optional model override."""
    env = _rc._registry_env("devin", _rc._account_env("devin"))
    if model:
        return {**env, "DEVIN_MODEL": model}
    return env


def _format_devin_cloud_reply(
    resume: str | None,
    final_sid: str,
    final_url: str,
    cloud_repo: str,
    clean_out: str,
) -> list[str]:
    lines = [
        f"Sent your follow-up to **Devin Cloud** session `{final_sid}`."
        if resume
        else "Started a **Devin Cloud** session."
    ]
    if cloud_repo and not resume:
        lines.append(f"- Repository: `{cloud_repo}`")
    if final_url:
        lines.append(f"- Web: [Open in Devin Cloud]({final_url})")
    if clean_out and clean_out != final_url:
        lines.append(f"\n{clean_out}")
    return lines


async def _run_devin_cloud_turn(
    handle: Any,
    *,
    prompt: str,
    cwd: Path,
    model: str = "",
    resume: str | None,
    cloud_repo: str = "",
) -> tuple[str, str | None, str | None]:
    if os.name == "nt" and len(prompt) > _WIN_ARGV_MAX_CHARS:
        return (
            "error",
            "This prompt is too long for Devin Cloud on Windows. "
            "Shorten the message and try again.",
            resume,
        )
    work = _safe_cwd(cwd)
    if cloud_repo:
        linked = await asyncio.to_thread(_linked_folder_for_repo, cloud_repo)
        if linked is not None:
            work = linked
    argv = [*_rc.devin_argv_prefix(), "--cloud"]
    if resume:
        argv += ["-r", resume]
    argv += ["-p", prompt]
    env = _devin_cloud_env(model)
    code, stdout, stderr, cancelled = await _run_subproc(
        argv, cwd=work, env=env, cancel=getattr(handle, "cancel", None)
    )
    if cancelled:
        return "cancelled", None, resume
    sid, url = _parse_devin_cloud_output(stdout, stderr)
    if code != 0:
        msg = _strip_ansi(stderr or stdout).strip() or f"Devin Cloud failed (exit {code})."
        return "error", msg, resume
    final_sid = sid or resume or ""
    final_url = url or cloud_session_url("devin-cli", final_sid)
    _persist_conversation(handle, final_sid)
    lines = _format_devin_cloud_reply(
        resume, final_sid, final_url, cloud_repo, _strip_ansi(stdout).strip()
    )
    await _emit_text(handle, "\n".join(lines))
    return "done", None, final_sid or None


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
    cloud_repo: str = "",
    cloud_branch: str = "",
    spend: dict[str, Any] | None = None,
) -> tuple[str, str | None, str | None]:
    """Execute one turn against an async provider cloud CLI.

    ``spend``, when given, receives the turn's ``usage`` and ``cost_usd`` as the
    provider reported them (only Claude Cloud's stream reports them today).
    """
    if cloud_repo and not resume:
        # A thread set up before the repository was renamed still names the old
        # one; GitHub answers under both, but the cloud should see today's name.
        from dodaios.agentic_ide import github_link

        cloud_repo = await asyncio.to_thread(github_link.current_repository, cloud_repo)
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
                cloud_repo=cloud_repo,
                spend=spend,
            )
        if runner == "codex-cli":
            return await _run_codex_cloud_turn(
                handle,
                prompt=prompt,
                cwd=cwd,
                resume=resume,
                cloud_env=cloud_env,
                cloud_repo=cloud_repo,
                cloud_branch=cloud_branch,
                model=model,
                effort=effort,
            )
        if runner == "devin-cli":
            return await _run_devin_cloud_turn(
                handle,
                prompt=prompt,
                cwd=cwd,
                model=model,
                resume=resume,
                cloud_repo=cloud_repo,
            )
    except CliUnavailable as exc:
        log.warning("cloud turn unavailable for %s: %s", runner, exc)
        return "error", str(exc), resume
    return "error", f"{runner} does not support async cloud execution.", resume


def _run_sync(argv: list[str], cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 — fixed argv, no shell
        argv,
        cwd=str(_safe_cwd(cwd)),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=_ACTION_TIMEOUT_S,
        creationflags=NO_WINDOW_CREATIONFLAGS,
        check=False,
    )


def _cloud_details(sid: str, env: dict[str, str]) -> CodexTaskDetails | None:
    if not is_durable_codex_thread_id(sid):
        return get_wham_task_details(sid, env=env)
    turn = read_ws_turn(sid, *codex_cloud_wham._codex_auth_tokens(env))
    status = str(turn.get("status") or "")
    state = {"completed": "ready", "failed": "failed", "interrupted": "cancelled"}.get(
        status, "pending"
    )
    messages = tuple(
        str(item["text"])
        for item in turn.get("items") or []
        if isinstance(item, dict) and item.get("type") == "agentMessage" and item.get("text")
    )
    return CodexTaskDetails(
        task_id=sid,
        state=state,
        turn_status=status,
        title="",
        assistant_messages=messages,
        worklog_steps=(),
        diff=saved_turn_patch(turn),
        error="",
    )


def _read_codex_status(sid: str, cwd: Path, cap: Any, url: str) -> dict[str, Any]:
    env = _rc._account_env("codex")
    details = _cloud_details(sid, env)
    if details is not None:
        summary = (
            details.assistant_messages[-1] if details.assistant_messages else details.title
        ) or ""
        return {
            "runner": "codex-cli",
            "mode": cap.mode,
            "task_id": sid,
            "status": details.state,
            "url": url,
            "summary": summary[:400],
            "can_diff": bool(cap.supports_diff and details.diff),
            "can_apply": bool(cap.supports_apply and details.diff and details.state == "ready"),
        }
    proc = _run_sync([*_rc.codex_argv_prefix(), "cloud", "status", sid], cwd, env)
    raw_out = _strip_ansi(proc.stdout).strip()
    raw_err = _strip_ansi(proc.stderr).strip()
    summary = raw_out or raw_err
    if raw_out:
        state = _classify_codex_status(raw_out)
    elif proc.returncode == 0:
        state = "pending"
    else:
        state = "error"
    return {
        "runner": "codex-cli",
        "mode": cap.mode,
        "task_id": sid,
        "status": state,
        "url": url,
        "summary": summary,
        "can_diff": bool(cap.supports_diff and state in ("ready", "applied")),
        "can_apply": bool(cap.supports_apply and state == "ready"),
    }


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
            "can_diff": False,
            "can_apply": False,
        }
    if runner == "codex-cli":
        return _read_codex_status(sid, cwd, cap, url)
    status, summary = "active", ""
    if runner == "claude-cli":
        live = fetch_claude_cloud_status(sid, _rc._account_env("claude"))
        if live is not None:
            status, summary = live
    return {
        "runner": runner,
        "mode": cap.mode,
        "task_id": sid,
        "status": status,
        "url": url,
        "summary": summary,
        "can_diff": cap.supports_diff,
        "can_apply": cap.supports_apply,
    }


def read_cloud_diff(runner: str, vendor_session: str, cwd: Path) -> dict[str, Any]:
    """Fetch the unified diff of a cloud task (Codex Cloud)."""
    cap = cloud_capability(runner)
    sid = (vendor_session or "").strip()
    if cap is None or not cap.supports_diff or not sid:
        raise ValueError("Cloud diff is not available for this thread.")
    env = _rc._account_env("codex")
    details = _cloud_details(sid, env)
    if details is not None:
        return {"task_id": sid, "diff": details.diff}
    proc = _run_sync([*_rc.codex_argv_prefix(), "cloud", "diff", sid], cwd, env)
    if proc.returncode != 0:
        raise RuntimeError(
            _strip_ansi(proc.stderr or proc.stdout).strip() or "Could not fetch cloud diff."
        )
    return {"task_id": sid, "diff": proc.stdout}


def _apply_live_patch(sid: str, env: dict[str, str], cwd: Path) -> dict[str, Any]:
    details = _cloud_details(sid, env)
    if not details or details.state != "ready" or not details.diff:
        raise ValueError("No completed cloud patch is available.")
    if not cwd.is_dir():
        raise ValueError("The target directory is unavailable.")
    ok, output = apply_diff_with_git(details.diff, cwd)
    if not ok:
        raise RuntimeError(output or "Could not apply cloud patch.")
    return {
        "ok": True,
        "applied": True,
        "task_id": sid,
        "output": output,
        "command": "git apply",
        "url": cloud_session_url("codex-cli", sid),
    }


def apply_cloud_result(runner: str, vendor_session: str, cwd: Path) -> dict[str, Any]:
    """Apply a finished cloud task locally or return its teleport command."""
    cap = cloud_capability(runner)
    sid = (vendor_session or "").strip()
    if cap is None or not cap.supports_apply or not sid:
        raise ValueError("Applying cloud changes is not supported for this thread.")
    if runner == "codex-cli":
        env = _rc._account_env("codex")
        if is_durable_codex_thread_id(sid):
            return _apply_live_patch(sid, env, cwd)
        output = ""
        try:
            proc = _run_sync([*_rc.codex_argv_prefix(), "cloud", "apply", sid], cwd, env)
            output = _strip_ansi(proc.stdout or proc.stderr).strip()
            if proc.returncode == 0:
                return {
                    "ok": True,
                    "applied": True,
                    "task_id": sid,
                    "output": output,
                    "command": f"codex cloud apply {sid}",
                    "url": cloud_session_url(runner, sid),
                }
        except CliUnavailable as exc:
            log.debug("codex CLI apply unavailable, trying WHAM git apply: %s", exc)
        details = _cloud_details(sid, env)
        if details is not None and details.diff:
            ok, git_out = apply_diff_with_git(details.diff, _safe_cwd(cwd))
            if ok:
                return {
                    "ok": True,
                    "applied": True,
                    "task_id": sid,
                    "output": git_out,
                    "command": "git apply",
                    "url": cloud_session_url(runner, sid),
                }
            raise RuntimeError(git_out or output or "Could not apply Codex Cloud diff.")
        raise RuntimeError(output or "Could not apply Codex Cloud diff.")
    if runner == "claude-cli":
        return {
            "ok": True,
            "applied": False,
            "task_id": sid,
            "output": "",
            "command": f"claude --teleport {sid}",
            "url": cloud_session_url(runner, sid),
        }
    raise ValueError("Applying cloud changes is not supported for this thread.")
