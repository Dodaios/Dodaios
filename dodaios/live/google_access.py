"""Official Google client entitlement probe for Gemini Live subscriptions."""
from __future__ import annotations

import asyncio
import logging
import re

from dodaios.core.google_access import (
    PROVIDER,
    Access,
    access_mode,
    client_path,
    model_id_ok,
    subscription_selected,
)

__all__ = [
    "Access",
    "PROVIDER",
    "access_mode",
    "check_subscription",
    "client_models",
    "client_path",
    "parse_models",
    "subscription_selected",
]

log = logging.getLogger(__name__)
_MODELS_TIMEOUT_S = 20.0
#: ``Gemini 4 Neon (High)``: the model's name, then how hard it thinks.
_EFFORT = re.compile(r"(.*\S)\s*\((minimal|low|medium|high|xhigh|max)\)", re.I)


def parse_models(text: str) -> tuple[dict[str, str], ...]:
    """The client's ``models`` listing: one ``id<TAB>name`` line per choice."""
    found = []
    for line in text.splitlines():
        ident, tab, label = line.partition("\t")
        ident, label = ident.strip(), label.strip()
        # Only an id the call can be started with is offered.
        if not tab or not label or not model_id_ok(ident):
            continue
        effort = _EFFORT.fullmatch(label)
        found.append({
            "id": ident,
            "label": label,
            "family": effort.group(1) if effort else label,
            "effort": effort.group(2).lower() if effort else "",
        })
    return tuple(found)


async def client_models() -> tuple[dict[str, str], ...]:
    """The thinking models the signed-in account may use; ``()`` when unknown.

    Only the settings picker asks. Its listing contains no account identifier,
    so a process-wide cache could give a new login the previous account's models.
    A call never waits for this command or chooses from its results.
    """
    executable = client_path()
    if not executable:
        return ()
    from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
    from dodaios.live.antigravity_handoff import _client_env

    try:
        process = await asyncio.create_subprocess_exec(
            executable, "models",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=_client_env(),
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except OSError as exc:
        log.info("Google client models unavailable (%s)", type(exc).__name__)
        return ()
    try:
        output, _ = await asyncio.wait_for(process.communicate(), _MODELS_TIMEOUT_S)
    except TimeoutError:
        process.kill()
        await process.wait()
        log.info("Google client did not list its models within %.0f s", _MODELS_TIMEOUT_S)
        return ()
    if process.returncode != 0:
        log.info("Google client model listing failed (exit %s)", process.returncode)
        return ()
    return parse_models(output.decode("utf-8", "replace"))


async def check_subscription() -> str:
    """Ask the official client's plan reporter without starting voice or inference."""
    from dodaios.live.antigravity_handoff import run_voice_client
    from dodaios.terminal.pty_manager import PtyManager

    executable = client_path()
    if not executable:
        return "missing_cli"
    result = "unavailable"

    async def report(state: str) -> None:
        nonlocal result
        result = state

    await run_voice_client(PtyManager(), executable, report, check_only=True)
    return result
