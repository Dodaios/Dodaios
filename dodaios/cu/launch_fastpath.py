"""Deterministic launch-only fast-path for Computer Use.

When a Computer-Use goal asks strictly to open/launch a single local
application (e.g. "open Notepad", "launch Calculator", "abrir Spotify"),
running a multi-turn screenshot -> vision LLM -> judge loop wastes latency
and tokens.

This module:
1. Conservatively detects pure app-launch goals (rejecting any goal with
   follow-up steps, URLs, file paths, or multi-clause connectors).
2. Dispatches ``open_app`` through the engine's existing ToolExecutor choke
   point (preserving all permission, policy, and system-dialog guards).
3. Verifies the launch locally via OS window/foreground probes (bounded poll),
   returning a deterministic completion verdict without any vision LLM call.
4. Fails open (returns ``None``) whenever the goal is ambiguous, ``open_app``
   is unavailable or fails, or local verification cannot confirm the launch,
   falling back seamlessly to the standard Computer-Use loop.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from dodaios.core.protocols import CancelToken

log = logging.getLogger(__name__)

#: Maximum words allowed in an extracted application name.
_MAX_APP_WORDS = 4
#: Default bounded local verification wait (seconds), scaled by settle_scale.
_DEFAULT_VERIFY_TIMEOUT_S = 2.5
_VERIFY_POLL_INTERVAL_S = 0.15

#: Polite request prefixes stripped before matching the launch verb.
_PREFIX_RE = re.compile(
    r"^(?:(?:please|just|kindly|por\s+favor|bitte|can\s+you|could\s+you|"  # i18n-allow
    r"would\s+you|pode|podes|puedes|podrias|kannst\s+du)\s+)+",  # i18n-allow
    re.IGNORECASE,
)

#: Launch verb at the start of the normalized goal (EN/PT/ES/DE/ZH).
_VERB_RE = re.compile(
    r"^(?P<verb>open|launch|start|run|abrir|abre|iniciar|inicia|executar|"
    r"oeffnen|oeffne|\u00f6ffnen|\u00f6ffne|starten|starte|\u6253\u5f00|\u542f\u52a8)"  # i18n-allow
    r"(?:\s+up)?(?:\s+|(?<=[\u6253\u5f00\u542f\u52a8]))(?P<rest>.+)$",
    re.IGNORECASE,
)

#: Trailing polite filler or app nouns stripped from the extracted target.
_LEADING_ARTICLE_RE = re.compile(
    r"^(?:the|my|a|an|o|a|el|la|die|der|das)\s+",  # i18n-allow
    re.IGNORECASE,
)
_TRAILING_NOISE_RE = re.compile(
    r"(?:\s+(?:app|application|program|programa|aplicativo|aplicaci\u00f3n|"
    r"for\s+me|please|por\s+favor|bitte))+$",  # i18n-allow
    re.IGNORECASE,
)

#: Punctuation or symbols that imply multi-step instructions, URLs, or paths.
_DISQUALIFYING_CHARS_RE = re.compile(r"[,;:\n\r/|\\<>=\[\]{}()\"'`]|->|=>")
#: URL/domain indicators (e.g. "open github.com", "open https://...").
_URL_OR_DOMAIN_RE = re.compile(
    r"(?:https?://|www\.|\b[a-z0-9-]+\.(?:com|org|net|io|dev|app|ai|edu|gov|br|de|es|co)\b)",
    re.IGNORECASE,
)

#: Connectors or follow-up action words that mean the goal does MORE than launch.
_MULTI_STEP_TOKENS: frozenset[str] = frozenset(
    {
        "and",
        "then",
        "after",
        "before",
        "next",
        "also",
        "with",
        "into",
        "inside",
        "onto",
        "click",
        "type",
        "write",
        "enter",
        "search",
        "find",
        "look",
        "navigate",
        "browse",
        "visit",
        "scroll",
        "drag",
        "press",
        "send",
        "play",
        "pause",
        "close",
        "quit",
        "exit",
        "delete",
        "create",
        "edit",
        "save",
        "download",
        "upload",
        "login",
        "signin",
        "sign",
        "check",
        "read",
        "open",
        "go",
        "select",
        "copy",
        "paste",
        "e",
        "y",
        "depois",
        "entao",
        "ent\u00e3o",
        "luego",
        "und",  # i18n-allow
        "dann",  # i18n-allow
        "pesquisar",
        "buscar",
        "clicar",
        "digitar",
        "escrever",
        "enviar",
    }
)

#: Tokens that are generic objects rather than launchable app names.
_NON_APP_TARGETS: frozenset[str] = frozenset(
    {
        "it",
        "this",
        "that",
        "window",
        "tab",
        "page",
        "link",
        "file",
        "folder",
        "menu",
        "settings",
        "email",
        "message",
        "website",
        "site",
        "url",
        "document",
    }
)


@dataclass(frozen=True)
class LaunchIntent:
    """A pure single-app launch goal eligible for the deterministic fast-path."""

    raw_goal: str
    app_name: str
    verb: str


@dataclass(frozen=True)
class LaunchFastPathResult:
    """Outcome of a fast-path attempt.

    ``status`` is one of:
    - ``"verified"``: ``open_app`` succeeded and local OS check confirmed it.
    - ``"cancelled"``: the mission cancel token fired before/during launch.
    - ``"blocked_permission"``: a permission or system-dialog guard refused dispatch.
    """

    status: str
    app_name: str
    proof: str = ""
    detail: str = ""


def detect_launch_only_goal(goal: str) -> LaunchIntent | None:
    """Return a :class:`LaunchIntent` iff ``goal`` strictly asks to launch one app.

    Conservative by design: any extra clause, URL, file path, punctuation chain,
    or ambiguous pronoun returns ``None`` so the standard vision loop handles it.
    """
    cleaned = " ".join((goal or "").strip().split())
    if not cleaned or len(cleaned) > 120:
        return None
    cleaned = cleaned.rstrip(".!?").strip()
    if not cleaned:
        return None
    if _DISQUALIFYING_CHARS_RE.search(cleaned) or _URL_OR_DOMAIN_RE.search(cleaned):
        return None

    stripped = _PREFIX_RE.sub("", cleaned).strip()
    match = _VERB_RE.match(stripped)
    if match is None:
        return None

    verb = match.group("verb").strip().lower()
    target = match.group("rest").strip()
    target = _LEADING_ARTICLE_RE.sub("", target).strip()
    target = _TRAILING_NOISE_RE.sub("", target).strip()
    if not target:
        return None

    words = target.split()
    if len(words) > _MAX_APP_WORDS:
        return None

    lowered_words = [w.casefold() for w in words]
    if any(w in _MULTI_STEP_TOKENS for w in lowered_words):
        return None
    if len(lowered_words) == 1 and lowered_words[0] in _NON_APP_TARGETS:
        return None
    if not any(ch.isalnum() for ch in target):
        return None

    return LaunchIntent(raw_goal=goal, app_name=target, verb=verb)


def _match_title_locally(app_name: str, title: str) -> bool:
    """True when ``title`` clearly matches ``app_name`` (tokens >= 3 chars)."""
    norm_title = (title or "").strip().casefold()
    if not norm_title:
        return False
    norm_app = " ".join(app_name.strip().split()).casefold()
    if len(norm_app) >= 3 and norm_app in norm_title:
        return True
    tokens = [tok for tok in re.split(r"[\s._-]+", norm_app) if len(tok) >= 3]
    return bool(tokens) and all(tok in norm_title for tok in tokens)


def _default_window_probe(app_name: str) -> str | None:
    """Return matching window title via cross-platform window_state, or None."""
    from dodaios.platform import window_state  # noqa: PLC0415

    win = window_state.is_app_running(app_name)
    if win is not None:
        return str(getattr(win, "title", "") or app_name)
    fg_title = str(window_state.get_foreground_title() or "")
    if _match_title_locally(app_name, fg_title):
        return fg_title
    return None


async def verify_app_launched(
    app_name: str,
    *,
    timeout_s: float = _DEFAULT_VERIFY_TIMEOUT_S,
    poll_interval_s: float = _VERIFY_POLL_INTERVAL_S,
    cancel_token: CancelToken | None = None,
    window_probe: Callable[[str], str | None] | None = None,
) -> tuple[bool, str]:
    """Poll locally until a window matching ``app_name`` is observable.

    Runs the OS probe in a worker thread so the event loop is never blocked.
    Returns ``(True, window_title)`` on match or ``(False, "")`` on timeout/cancel.
    """
    probe = window_probe or _default_window_probe
    deadline = time.monotonic() + max(0.0, timeout_s)
    while True:
        if cancel_token is not None and cancel_token.is_cancelled():
            return False, ""
        try:
            title = await asyncio.to_thread(probe, app_name)
        except (OSError, RuntimeError, ValueError) as exc:
            log.debug("[cu] launch fast-path probe error for %r: %s", app_name, exc)
            title = None
        if title:
            return True, title
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False, ""
        await asyncio.sleep(min(poll_interval_s, remaining))


async def try_launch_only_fastpath(
    goal: str,
    ctx: Any,
    *,
    trace_id: Any,
    cancel_token: CancelToken | None = None,
    settle_scale: float = 1.0,
    dispatch_tool: Callable[
        [Any, str, dict[str, Any], Any], Awaitable[tuple[bool, str]]
    ],
    permission_block: Callable[[str], str | None],
    window_probe: Callable[[str], str | None] | None = None,
) -> LaunchFastPathResult | None:
    """Attempt deterministic app-launch completion without any vision LLM turns.

    Returns a :class:`LaunchFastPathResult` when the fast-path handled the goal
    terminally (verified launch, cancelled, or permission blocked), or ``None``
    to fail open into the standard perceive->act->verify loop.
    """
    intent = detect_launch_only_goal(goal)
    if intent is None:
        return None

    tools = getattr(ctx, "tools", None) or {}
    if "open_app" not in tools or getattr(ctx, "tool_executor", None) is None:
        return None

    if cancel_token is not None and cancel_token.is_cancelled():
        return LaunchFastPathResult(status="cancelled", app_name=intent.app_name)

    log.info("[cu] launch fast-path candidate: %r -> open_app(%r)", goal[:80], intent.app_name)
    ok, detail = await dispatch_tool(
        ctx,
        "open_app",
        {"app_name": intent.app_name},
        trace_id,
    )
    if cancel_token is not None and cancel_token.is_cancelled():
        return LaunchFastPathResult(status="cancelled", app_name=intent.app_name)

    if not ok:
        blocked = permission_block(detail)
        if blocked is not None:
            return LaunchFastPathResult(
                status="blocked_permission",
                app_name=intent.app_name,
                detail=blocked,
            )
        log.info(
            "[cu] launch fast-path open_app(%r) failed (%s); falling back to CU loop",
            intent.app_name,
            detail[:120],
        )
        return None

    verify_timeout = _DEFAULT_VERIFY_TIMEOUT_S * max(0.0, float(settle_scale))
    verified, title = await verify_app_launched(
        intent.app_name,
        timeout_s=verify_timeout,
        cancel_token=cancel_token,
        window_probe=window_probe,
    )
    if cancel_token is not None and cancel_token.is_cancelled():
        return LaunchFastPathResult(status="cancelled", app_name=intent.app_name)

    if verified:
        proof = (
            f"{intent.app_name} is open ({title})"
            if title != intent.app_name
            else f"{intent.app_name} is open"
        )
        log.info("[cu] launch fast-path verified: %s", proof)
        return LaunchFastPathResult(
            status="verified",
            app_name=intent.app_name,
            proof=proof,
            detail=detail,
        )

    log.info(
        "[cu] launch fast-path could not locally verify %r; falling back to CU loop",
        intent.app_name,
    )
    return None
