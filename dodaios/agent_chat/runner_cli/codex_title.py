"""Native Codex thread-title generator matching Codex CLI's own cloud title flow.

Headless ``codex exec`` skips the client-side title request that Codex's
interactive TUI (``tui/src/app/thread_title.rs``) and desktop client
(``app-server-client/src/cloud_backend/thread_title.rs``) make against
``https://chatgpt.com/backend-api/codex/responses`` with
``x-codex-turn-metadata: {"thread_source":"thread_title"}``.

This module calls that same subscription endpoint using the active seat's
``$CODEX_HOME/auth.json`` OAuth token (never an API key) and records the
resulting name in ``$CODEX_HOME/session_index.jsonl`` when the thread has no
name there yet.
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from dodaios.agent_chat.runner_cli.base import log
from dodaios.agent_chat.runner_cli.cloud import _codex_auth_tokens
from dodaios.core.native_title import clean_native_title

_CODEX_RESPONSES_URL: Final[str] = "https://chatgpt.com/backend-api/codex/responses"
_CODEX_TITLE_TIMEOUT_S: Final[float] = 12.0
_CODEX_TITLE_USER_AGENT: Final[str] = "codex_cli_rs/0.174.0"
_CODEX_TITLE_INSTRUCTIONS: Final[str] = (
    "Generate a short, concise title (3-6 words, no quotes, no trailing punctuation) "
    "for this conversation in the same language as the user prompt. Output only the title."
)
_FALLBACK_TITLE_MODELS: Final[tuple[str, ...]] = ("gpt-6-luna", "gpt-5.6-luna")
_LIGHTWEIGHT_MARKERS: Final[tuple[str, ...]] = ("luna", "mini", "nano")
_SESSION_INDEX_LOCK = threading.Lock()


def _codex_home_dir(env: Mapping[str, str] | None) -> Path:
    raw = str((env or {}).get("CODEX_HOME") or "").strip()
    return Path(raw).expanduser() if raw else Path.home() / ".codex"


def pick_codex_title_model(env: Mapping[str, str] | None, *, fallback_model: str = "") -> str:
    """Pick the lightest listed Codex model from ``models_cache.json`` for thread titling."""
    cache_path = _codex_home_dir(env) / "models_cache.json"
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError) as exc:
        log.debug("codex title: models_cache.json unreadable (%s)", exc)
        raw = None
    models = raw.get("models") if isinstance(raw, dict) else None
    if isinstance(models, list):
        visible: list[tuple[int, str]] = []
        for entry in models:
            if not isinstance(entry, dict):
                continue
            slug = str(entry.get("slug") or entry.get("id") or "").strip()
            if not slug or str(entry.get("visibility") or "list").lower() == "hide":
                continue
            prio = int(entry.get("priority") or 999)
            visible.append((prio, slug))
        visible.sort(key=lambda item: item[0])
        for marker in _LIGHTWEIGHT_MARKERS:
            for _, slug in visible:
                if marker in slug.lower():
                    return slug
        if visible:
            return visible[0][1]
    clean_fallback = (fallback_model or "").strip()
    return clean_fallback or _FALLBACK_TITLE_MODELS[0]


def _parse_sse_event(line_bytes: bytes) -> dict[str, Any] | None:
    line = line_bytes.decode("utf-8", errors="replace").strip()
    if not line.startswith("data:"):
        return None
    body = line[5:].strip()
    if not body or body == "[DONE]":
        return None
    try:
        ev = json.loads(body)
    except ValueError as exc:
        log.debug("codex title: malformed SSE frame skipped (%s)", exc)
        return None
    return ev if isinstance(ev, dict) else None


def _completed_output_text(ev: dict[str, Any]) -> str:
    resp = ev.get("response")
    if not isinstance(resp, dict):
        return ""
    for item in resp.get("output") or ():
        if not isinstance(item, dict):
            continue
        for part in item.get("content") or ():
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                return part["text"]
    return ""


def _extract_sse_title(raw_bytes: bytes) -> str:
    deltas: list[str] = []
    done_text = ""
    for line_bytes in raw_bytes.splitlines():
        ev = _parse_sse_event(line_bytes)
        if ev is None:
            continue
        etype = str(ev.get("type") or "")
        if etype == "response.output_text.delta" and isinstance(ev.get("delta"), str):
            deltas.append(ev["delta"])
        elif etype == "response.output_text.done" and isinstance(ev.get("text"), str):
            done_text = ev["text"].strip() or done_text
        elif etype == "response.completed" and not deltas and not done_text:
            done_text = _completed_output_text(ev)
    combined = ("".join(deltas) or done_text).strip()
    raw_title = combined.splitlines()[0] if combined else ""
    stripped = raw_title.strip().strip('"\'`').rstrip(".:;!? ")
    return clean_native_title(stripped)


def _post_codex_title(
    *,
    prompt: str,
    model: str,
    access: str,
    account_id: str,
    timeout_s: float,
) -> tuple[int, str]:
    payload = {
        "model": model,
        "instructions": _CODEX_TITLE_INSTRUCTIONS,
        "input": [
            {
                "type": "message",
                "role": "user",
                "content": [
                    {
                        "type": "input_text",
                        "text": (
                            "Generate a thread title from the user prompt.\n\n"
                            f"<conversation>\n{prompt}\n</conversation>"
                        ),
                    }
                ],
            }
        ],
        "store": False,
        "stream": True,
        "tool_choice": "none",
        "parallel_tool_calls": False,
    }
    headers = {
        "Authorization": f"Bearer {access}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "User-Agent": _CODEX_TITLE_USER_AGENT,
        "x-codex-turn-metadata": json.dumps({"thread_source": "thread_title"}),
    }
    if account_id:
        headers["ChatGPT-Account-ID"] = account_id
    req = urllib.request.Request(  # noqa: S310 — fixed https Codex endpoint
        _CODEX_RESPONSES_URL,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310
            return int(getattr(resp, "status", 200) or 200), _extract_sse_title(resp.read())
    except urllib.error.HTTPError as exc:
        log.debug("codex title: HTTP %s for model %s", exc.code, model)
        return int(exc.code), ""
    except (urllib.error.URLError, OSError, TimeoutError, ValueError) as exc:
        log.debug("codex title: request failed for model %s: %s", model, exc)
        return 0, ""


def request_codex_native_title(
    prompt: str,
    env: Mapping[str, str] | None,
    *,
    fallback_model: str = "",
    timeout_s: float = _CODEX_TITLE_TIMEOUT_S,
) -> str:
    """Call Codex's native ``thread_title`` responses endpoint using the seat's OAuth token."""
    cleaned_prompt = " ".join(str(prompt or "").split()).strip()
    if not cleaned_prompt:
        return ""
    access, account_id = _codex_auth_tokens(dict(env) if env else None)
    if not access:
        return ""
    primary = pick_codex_title_model(env, fallback_model=fallback_model)
    status, title = _post_codex_title(
        prompt=cleaned_prompt,
        model=primary,
        access=access,
        account_id=account_id,
        timeout_s=timeout_s,
    )
    if title or status not in (400, 404):
        return title
    alt = (fallback_model or "").strip()
    if alt and alt != primary:
        _, title = _post_codex_title(
            prompt=cleaned_prompt,
            model=alt,
            access=access,
            account_id=account_id,
            timeout_s=timeout_s,
        )
    return title


def record_codex_session_name(
    env: Mapping[str, str] | None, vendor_session: str, title: str
) -> bool:
    """Append ``thread_name`` to ``$CODEX_HOME/session_index.jsonl`` if unnamed there."""
    sid = (vendor_session or "").strip()
    cleaned = clean_native_title(title)
    if not sid or not cleaned or "/" in sid or "\\" in sid or "\n" in sid:
        return False
    codex_home = _codex_home_dir(env)
    if not codex_home.is_dir():
        return False
    index_path = codex_home / "session_index.jsonl"
    with _SESSION_INDEX_LOCK:
        try:
            if index_path.is_file():
                for raw_line in index_path.read_text(
                    encoding="utf-8", errors="replace"
                ).splitlines():
                    if sid not in raw_line:
                        continue
                    try:
                        row = json.loads(raw_line)
                    except ValueError as exc:
                        log.debug("codex title: skipping bad session_index line (%s)", exc)
                        continue
                    if (
                        isinstance(row, dict)
                        and row.get("id") == sid
                        and str(row.get("thread_name") or "").strip()
                    ):
                        return False
            stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            record = json.dumps(
                {"id": sid, "thread_name": cleaned, "updated_at": stamp},
                ensure_ascii=False,
            )
            with index_path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(record + "\n")
            return True
        except OSError as exc:
            log.debug("codex title: could not update %s: %s", index_path, exc)
            return False
