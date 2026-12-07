"""A plugin tool that fails for want of a connection puts the Connect card into the chat.

The card (``connect_tool.py``) used to appear only when the chat's model called
``society_request_connect``. A model that calls ``gmail`` first reads "Gmail is
not connected — connect it in the Plugins view", opens the Plugins page and
writes the steps into its reply; on a CLI seat the tool that would have shown
the card is loaded on demand, so its description never reached the model.

Here the chat does not depend on that choice. Every tool call of a chat passes
the ``ToolExecutor``; a failed call of a marketplace plugin's tool whose error
names the missing connection, and whose connection really is missing, opens
the card in that chat and tells the model what the person now sees. A spoken
call, a routine and every other caller get the tool's own error unchanged.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Mapping
from typing import Any, Final

from dodaios.agent_chat.credential_requests import (
    PLUGIN,
    CredentialSpec,
    TooManyCredentialRequests,
)
from dodaios.core.protocols import ToolResult
from dodaios.core.redact import redact_secrets

log = logging.getLogger(__name__)

__all__ = ["CARD_STATUS", "names_missing_connection", "offer_connect"]

#: ``output["status"]`` of a failed call whose Connect card is on screen.
CARD_STATUS: Final[str] = "connect_card"

_CHAT_REF: Final[str] = "agent-chat:"
#: How the plugin tools word it: "… is not connected — connect it in the Plugins
#: view." and "… please reconnect … in the Plugins view." (plugins/tool/*_rest.py).
_MISSING: Final[re.Pattern[str]] = re.compile(
    r"\bnot connected\b|\breconnect\b|\bwrong account\b"
    r"|\baccount mismatch\b|\bidentity[_ ]mismatch\b",
    re.IGNORECASE,
)
_WRONG_ACCOUNT: Final[re.Pattern[str]] = re.compile(
    r"\bwrong account\b|\baccount mismatch\b|\bidentity[_ ]mismatch\b",
    re.IGNORECASE,
)


def names_missing_connection(error: str | None) -> bool:
    """Whether a tool's error says its service has to be connected (again)."""
    return bool(error) and _MISSING.search(str(error)) is not None


def _chat_session(config: Mapping[str, Any]) -> str:
    """The attended chat a call belongs to, or "" when nobody could press Connect."""
    ref = str(config.get("approval_ref") or "")
    if not ref.startswith(_CHAT_REF) or config.get("approval_surface") == "unattended":
        return ""
    from .routine_runner import is_routine_session

    session_id = ref.removeprefix(_CHAT_REF)
    return "" if not session_id or is_routine_session(session_id) else session_id


def _asker(runtime: Any, service: Any, session_id: str) -> str:
    """Whose card it is: a society chat's agent, or the assistant in its own chat.

    A coding thread has no name of its own here; its card says "your agent".
    """
    from .surface import agent_id_of

    agent_id = agent_id_of(session_id)
    if agent_id is not None:
        cached = getattr(runtime, "cached_agent", None)
        agent = cached(agent_id) if callable(cached) else None
        return str(getattr(agent, "name", "") or "")
    try:
        session = service.store.get_session(session_id)
        if getattr(session, "surface", "") == "jarvis":
            return str(service._assistant_name() or "")  # noqa: SLF001 — the chat's own name
    except Exception:  # noqa: BLE001 — a card without a name still connects
        log.debug("society connect: no name for the card in %s", session_id, exc_info=True)
    return ""


_SENSITIVE_INPUT_TOKENS: Final[tuple[str, ...]] = (
    "token",
    "secret",
    "password",
    "cookie",
    "auth",
    "key",
    "bearer",
    "credential",
    "passphrase",
    "private",
)


def _is_sensitive_key(key: str) -> bool:
    low = key.lower()
    return any(tok in low for tok in _SENSITIVE_INPUT_TOKENS)


def _sanitize_value(value: Any, depth: int = 0) -> Any:
    """Keep scalar/shallow task values while redacting any secret-shaped substrings."""
    if isinstance(value, str):
        return redact_secrets(value)[:200]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if depth >= 2:
        return None
    if isinstance(value, Mapping):
        return _sanitize_inputs(value, depth=depth + 1)
    if isinstance(value, (list, tuple)):
        items: list[Any] = []
        for elem in value[:8]:
            clean = _sanitize_value(elem, depth=depth + 1)
            if clean is not None or elem is None:
                items.append(clean)
        return items
    return None


def _sanitize_inputs(args: Mapping[str, Any] | None, *, depth: int = 0) -> dict[str, Any]:
    """Keep task inputs for resumption while dropping any secret-like keys."""
    if not isinstance(args, Mapping):
        return {}
    out: dict[str, Any] = {}
    for k, v in args.items():
        if len(out) >= 12:
            break
        key = str(k)
        if _is_sensitive_key(key):
            continue
        clean = _sanitize_value(v, depth=depth)
        if clean is not None or v is None:
            out[key] = clean
    return out


def _resolve_account_email(session_id: str, config: Mapping[str, Any]) -> str:
    explicit = str(config.get("account_email") or "").strip()
    if explicit:
        return explicit
    try:
        from dodaios.accounts import AccountRegistry, session_account_for

        from .surface import agent_id_of

        remembered = session_account_for(session_id)
        if remembered:
            return remembered
        reg = AccountRegistry()
        candidates = (
            agent_id_of(session_id),
            str(config.get("agent_id") or "").strip(),
            str(config.get("character_id") or "").strip(),
            "jarvis",
        )
        seen: set[str] = set()
        for candidate in candidates:
            if not candidate or candidate in seen:
                continue
            seen.add(candidate)
            ctx = reg.resolve_agent_account_context(candidate)
            if ctx.account_email:
                return str(ctx.account_email)
        return ""
    except (OSError, ValueError, RuntimeError) as exc:
        log.debug("society connect: account context unavailable (%s)", type(exc).__name__)
        return ""


def _account_needs_connect(account_email: str, target_id: str) -> bool:
    if not account_email:
        return False
    try:
        from dodaios.accounts import AccountRegistry

        acct = AccountRegistry().get_account(account_email)
        services = acct.get("services") or {}
        if target_id not in services:
            return False
        svc = services.get(target_id) or {}
        return bool(svc.get("identity_mismatch") or svc.get("status") != "verified")
    except (OSError, ValueError, RuntimeError) as exc:
        log.debug("society connect: account state unavailable (%s)", type(exc).__name__)
        return False


def _needs_connect_card(target: Any, error: str | None, account_email: str) -> bool:
    if target is None:
        return False
    if target.connected is False:
        return True
    if _WRONG_ACCOUNT.search(str(error or "")) is not None:
        return True
    return bool(account_email and _account_needs_connect(account_email, target.id))


async def offer_connect(
    tool_name: str,
    result: ToolResult,
    config: Mapping[str, Any] | None,
    *,
    tool_args: Mapping[str, Any] | None = None,
) -> ToolResult:
    """``result``, or the same failure with the Connect card now shown in the chat."""
    if result.success or not names_missing_connection(result.error):
        return result
    cfg = config or {}
    session_id = _chat_session(cfg)
    if not session_id:
        return result
    from .connect_tool import connect_save, resolve_target
    from .runtime import current_runtime

    runtime = current_runtime()
    if runtime is None:
        return result
    target = await asyncio.to_thread(resolve_target, PLUGIN, tool_name)
    if target is None:
        return result
    account_email = await asyncio.to_thread(_resolve_account_email, session_id, cfg)
    needs_card = await asyncio.to_thread(_needs_connect_card, target, result.error, account_email)
    # Unknown state (None) is not a reason to ask for a sign-in unless scoped/mismatch.
    if not needs_card:
        return result
    service = runtime.chat_service()
    if service is None or not callable(getattr(service, "open_credential_request", None)):
        return result
    task_context = {
        "tool_name": tool_name,
        "inputs": _sanitize_inputs(tool_args),
        "account_email": account_email,
        "progress": f"Paused before {tool_name}; waiting for {target.label} connection.",
        "alternative_hint": f"Choose another approved account or continue without {target.label}.",
        "options": ["sign_in", "choose_account", "alternative", "cancel"],
    }
    spec = CredentialSpec.build(
        target.id,
        target.label,
        kind=PLUGIN,
        account_email=account_email,
        task_context=task_context,
    )
    try:
        request_id = await service.open_credential_request(
            session_id,
            spec,
            connect_save(PLUGIN, target.id, expected_account=account_email),
            asker=_asker(runtime, service, session_id),
            # Asked again in a later turn, the card stands under that turn's message.
            renew=True,
        )
    except (TooManyCredentialRequests, RuntimeError) as exc:
        # The turn used its cards, or it is over: the tool's own error stands.
        log.info("society connect: no card for %s in %s (%s)", target.id, session_id, exc)
        return result
    label = target.label
    return ToolResult(
        success=False,
        output={
            "status": CARD_STATUS,
            "kind": PLUGIN,
            "id": target.id,
            "request_id": request_id,
        },
        error=(
            f"{label} is not connected. A Connect card for {label} is now shown to the "
            "person in this chat; its button starts the sign-in. Tell them in one short "
            f"sentence that you need {label} for this and that they can press Connect on "
            "the card. Do not open or name the Plugins page, do not describe sign-in "
            f"steps and do not look for another way to reach {label}. End your reply "
            "there: once they have connected it, this chat continues the request by "
            f"itself. (request_id {request_id})"
        ),
    )
