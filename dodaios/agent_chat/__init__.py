"""Agent chat — the typed chat: Jarvis with a keyboard, and the IDE's coding sessions.

One package, two surfaces (``store.SURFACES``):

* ``"jarvis"`` — the front page's chat. What you type is input to Jarvis:
  the same assistant the microphone talks to, on the model the composer
  picked for THIS chat (:mod:`.runner_brain` — ``BrainManager.generate``
  with a per-turn override; the live voice brain is never switched). Every
  seat here is a provider API behind a key — no vendor CLI runs this chat
  (``surface_kits.SurfaceKit.cli_seats``, maintainer 2026-08-26), so one
  pipeline answers, one place picks the model and one ledger counts the
  cost. The folder chip is Jarvis' working folder (:mod:`.folder_tools`),
  and the one permission ladder — Ask / Auto-accept edits / Bypass, plus
  Plan — decides what asks through a clickable card
  (:mod:`.approval_bridge`).
* ``"agent"`` — a plain coding-agent session in a folder, the Claude Code
  shape, which the Agentic IDE's chat mode runs: a vendor CLI or the API tool
  loop, with the vendor's own permission ladder.

The pieces:

* :mod:`.effort`   — which effort levels each provider family offers and how
  a picked level maps onto what a provider actually accepts;
* :mod:`.catalog`  — the provider rows the picker shows (labels, runner
  family, curated model lists for the CLI-backed providers) and which of
  them each surface may be seated on (``rows_for``);
* :mod:`.tools`    — the hands of the in-process agent (Read / Write / Edit /
  Ls / Glob / Grep / RunCommand) scoped to the session's working directory;
* :mod:`.events`   — the one event vocabulary both the store and the live
  stream speak;
* :mod:`.store`    — SQLite persistence for sessions and their event log;
* :mod:`.runner_api` / :mod:`.runner_cli` / :mod:`.runner_brain` — the
  three ways a turn runs: the provider's own chat API in a coding-agent tool
  loop, a vendor CLI driven non-interactively — every coding CLI the
  Agentic IDE registers: ``claude``, ``codex``, ``opencode``, ``kimi``, GLM
  Coding Plan, ``grok``, ``agy``, ``dsh`` — or Jarvis' own brain;
* :mod:`.folder_tools` / :mod:`.approval_bridge` — the Jarvis surface's
  hands in the folder and the card that answers the executor's ticket;
* :mod:`.service`  — sessions in flight, subscribers, cancel and approvals.

The voice path is untouched: nothing here subscribes to the event bus, and
nothing on the voice critical path imports this package (AP-9).
"""

from typing import TYPE_CHECKING, Any

from dodaios import lazy_attr, lazy_names

__all__ = [
    "HEADER_NAME",
    "NoSuchSession",
    "SessionBusy",
    "brain_manager",
    "claude_code_models",
    "cli_installed",
    "default_permission",
    "lead_session",
    "lead_session_id",
    "load_settings",
    "normalize_effort",
    "provider_row",
    "read_opencode_models",
    "resolve_runner",
    "rows_for",
    "service_from_state",
    "session_runner",
    "shown_text",
    "society_mode_supported",
]

if TYPE_CHECKING:
    from dodaios.agent_chat.app_service import service_from_state
    from dodaios.agent_chat.catalog import claude_code_models, provider_row, rows_for
    from dodaios.agent_chat.dodaios_harness import HEADER_NAME
    from dodaios.agent_chat.effort import normalize_effort
    from dodaios.agent_chat.events import shown_text
    from dodaios.agent_chat.lead import lead_session, lead_session_id
    from dodaios.agent_chat.permissions import default_permission, society_mode_supported
    from dodaios.agent_chat.proactive_settings import load_settings
    from dodaios.agent_chat.runner_brain import brain_manager
    from dodaios.agent_chat.runner_cli.base import cli_installed
    from dodaios.agent_chat.runner_cli.opencode import read_opencode_models
    from dodaios.agent_chat.service import (
        NoSuchSession,
        SessionBusy,
        resolve_runner,
        session_runner,
    )

_LAZY: dict[str, str] = {
    "HEADER_NAME": "dodaios_harness",
    "NoSuchSession": "service",
    "SessionBusy": "service",
    "brain_manager": "runner_brain",
    "claude_code_models": "catalog",
    "cli_installed": "runner_cli.base",
    "default_permission": "permissions",
    "lead_session": "lead",
    "lead_session_id": "lead",
    "load_settings": "proactive_settings",
    "normalize_effort": "effort",
    "provider_row": "catalog",
    "read_opencode_models": "runner_cli.opencode",
    "resolve_runner": "service",
    "rows_for": "catalog",
    "service_from_state": "app_service",
    "session_runner": "service",
    "shown_text": "events",
    "society_mode_supported": "permissions",
}


def __getattr__(name: str) -> Any:
    return lazy_attr(__name__, _LAZY, name)


def __dir__() -> list[str]:
    return lazy_names(__name__, _LAZY)
