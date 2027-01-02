"""Resolve model effort levels in the active account and project scope."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from dodaios.agent_chat import runner_cli as _rc
from dodaios.agent_chat import speed_access
from dodaios.agent_chat.runner_cli.base import CliPlan, CliUnavailable
from dodaios.agent_chat.speed import apply_speed

log = logging.getLogger(__name__)


async def prepare_turn_model(
    runner: str, session: Any, placement: Any, handle: Any, ollama: bool
) -> tuple[str, list[str] | tuple[str, ...] | None]:
    """Validate only against the inventory that will actually serve this model."""
    if not ollama:
        return "", await turn_model_ladder(runner, session, placement, handle)
    from dodaios.agent_chat.ollama_coding import checked_root
    from dodaios.brain.ollama_inventory import OllamaServerError

    if placement is not None or runner not in _rc._PLANNERS:
        raise CliUnavailable("Ollama requires a local harness.")
    try:
        return await checked_root(session.model, bool(getattr(handle, "images", ()))), None
    except OllamaServerError as exc:
        raise CliUnavailable(str(exc)) from exc


async def turn_model_ladder(
    runner: str, session: Any, placement: Any, handle: Any
) -> list[str] | tuple[str, ...] | None:
    """Check the selected coding-thread model against the launching account's catalog."""
    model_ladder: list[str] | tuple[str, ...] | None = None
    if runner == "codex-cli" and placement is None:
        models = await asyncio.to_thread(_rc.read_codex_models, required_model=session.model)
        if session.model and (
            models is None or not any(row["id"] == session.model for row in models)
        ):
            if models is not None and getattr(session, "surface", "") == "agent":
                raise CliUnavailable(
                    f"The selected runner does not offer {session.model!r} for this "
                    "account. Select an available model in the thread."
                )
            log.warning(
                "agent chat %s: model %r is not in the Codex catalog; passing it on",
                handle.turn_id,
                session.model,
            )
        for row in models or []:
            if row["id"] == session.model:
                model_ladder = list(row.get("efforts", []))
                break
    if runner == "claude-cli":
        from dodaios.agent_chat.catalog import claude_model_efforts

        # Claude Code folds a level the model lacks on its own (Opus
        # 4.6 runs ``--effort xhigh`` as high); fold it here first so
        # the flag, the note below and the composer name one level.
        model_ladder = claude_model_efforts(session.model)
    if runner == "agy-cli" and placement is None:
        # A chat can start before the model picker has loaded its catalog.
        # Resolve the installed CLI's effort ladder off the event loop so
        # newly available models keep the required model/effort pairing.
        models = await asyncio.to_thread(_rc.read_agy_models_for_turn, session.model)
        if session.model and getattr(session, "surface", "") == "agent":
            from dodaios.agent_chat.runner_cli.agy import agy_lists

            if _rc._agy_catalog_is_live() and not agy_lists(models, session.model):
                raise CliUnavailable(
                    f"The selected runner does not offer {session.model!r} for this "
                    "account. Select an available model in the thread."
                )
    return model_ladder


async def apply_requested_speed(plan: CliPlan, runner: str, session: Any, placement: Any) -> None:
    speed = getattr(session, "speed", "")
    if not speed or runner in speed_access.OWN_TIER_RUNNERS:
        return
    if placement is not None:
        raise CliUnavailable("Select standard speed for remote execution.")
    tier = await speed_access.check_speed(plan, runner, session.model, speed)
    apply_speed(plan.argv, runner, tier)
