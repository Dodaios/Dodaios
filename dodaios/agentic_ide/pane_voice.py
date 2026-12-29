"""Start and stop a pane's own voice mode, as the person would at its keyboard.

The CLI does all the work (``dodaios.workspace.cli_voice``). This presses its
key in the pane and reads from the pane's screen what came of it.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Final

from loguru import logger

from dodaios.workspace import cli_voice

if TYPE_CHECKING:
    from .pane_state import Terminal
    from .session import Registry, Session

#: How long a pane that is still starting may take to show its input line.
READY_TIMEOUT_S: Final[float] = 60.0
#: How long the CLI may take to show that voice is on, or why it is not.
CONFIRM_S: float = 10.0
#: Between the command that arms a talk key and the press of that key.
ARM_S: float = 0.6
#: How long a pane may take to come to rest before it counts as busy.
SETTLE_S: float = 8.0
#: How long a typed command may take to show in the prompt box, or to leave it.
TYPED_S: float = 3.0
#: The part of the screen a CLI's voice state is read from.
SCREEN_LINES: Final[int] = 30
PROMPT_SIGNS: Final[tuple[str, ...]] = ("❯", ">", "›")


async def start(registry: Registry, wanted: str, *, workspace_id: str | None = None) -> Terminal:
    """Turn on the voice mode of the CLI in pane ``wanted``; on already is fine.

    Raises ``SessionError`` with the sentence to show when it cannot: the CLI
    has none, the pane is on another computer, a turn is running, or the CLI
    itself refused.
    """
    from . import fleet_actions
    from .session import AgentBusyError, SessionError

    owner, term, voice = _voice_pane(registry, wanted, workspace_id)
    # Both looks are needed: Claude Code takes text before its prompt box is
    # drawn, and Codex drops a key pressed as soon as its box appears.
    for wait in (fleet_actions.wait_for_input_line, fleet_actions.wait_for_prompt_ready):
        if term.status == "live" and not await wait(owner, [term.name], timeout_s=READY_TIMEOUT_S):
            raise SessionError(f"{term.name} is still starting, so voice was not started.")
    async with term.prompt_lock:
        if term.status != "live" or not term.pty_id:
            raise SessionError(f"{term.name} is not running, so voice was not started.")
        if _line(term, voice.on_screen):
            return term
        earlier = _line(term, voice.refusal)
        if voice.start_command:
            # A key works beside a running turn; a typed line needs the prompt.
            if busy := await _busy(registry, term):
                raise AgentBusyError(f"{term.name} is busy ({busy}). Start voice when it is done.")
            await _command(registry, term, voice.start_command)
        if voice.start_key:
            await asyncio.sleep(ARM_S if voice.start_command else 0)
            if not registry._pool(term).write(term.pty_id, voice.start_key):
                raise SessionError(f"Could not write to {term.name}.")
        if problem := await _problem(term, voice, earlier):
            raise SessionError(problem)
    logger.info("Agentic IDE: {} voice started in {}", term.agent, term.name)
    return term


async def stop(registry: Registry, wanted: str, *, workspace_id: str | None = None) -> Terminal:
    """Turn the pane's voice mode off again. The conversation stays open."""
    from .session import SessionError

    _owner, term, voice = _voice_pane(registry, wanted, workspace_id)
    if not voice.stop_key:
        raise SessionError(f"{term.display_name} has no key that ends voice.")
    async with term.prompt_lock:
        # Pressed only while voice shows as on: off, the key starts it (a
        # toggle) or interrupts the agent (Escape).
        if term.pty_id and _line(term, voice.on_screen):
            registry._pool(term).write(term.pty_id, voice.stop_key)
    return term


async def toggle(registry: Registry, wanted: str, *, workspace_id: str | None = None) -> bool:
    """One press of the button: start voice, or end it while it is on. True = on now."""
    _owner, term, voice = _voice_pane(registry, wanted, workspace_id)
    on = bool(term.pty_id and voice.stop_key and _line(term, voice.on_screen))
    await (stop if on else start)(registry, wanted, workspace_id=workspace_id)
    return not on


def _voice_pane(
    registry: Registry, wanted: str, workspace_id: str | None
) -> tuple[Session, Terminal, cli_voice.CliVoice]:
    from .session import SessionError

    found = registry.find_terminal(wanted, workspace_id)
    if found is None:
        raise registry._unknown_terminal(wanted)
    owner, term = found
    voice = cli_voice.for_agent(term.agent)
    if voice is None:
        raise SessionError(f"{term.display_name} has no voice mode of its own.")
    if term.computer_id:
        raise SessionError(
            f"{term.name} runs on another computer, and its voice mode would listen there."
        )
    return owner, term, voice


async def _busy(registry: Registry, term: Terminal) -> str:
    """What the pane works on, or "". A pane that only just painted something
    reads as working for a moment, so it gets time to come to rest."""
    deadline = asyncio.get_running_loop().time() + SETTLE_S
    while busy := await registry.turn_in_progress(term):
        if asyncio.get_running_loop().time() >= deadline:
            return str(busy)
        await asyncio.sleep(0.25)
    return ""


async def _command(registry: Registry, term: Terminal, command: str) -> None:
    """Type one slash command into an EMPTY prompt box and press Enter."""
    from .session import SessionError

    pool, pty_id = registry._pool(term), term.pty_id or ""
    if not pool.write(pty_id, command):
        raise SessionError(f"Could not write to {term.name}.")
    if not await _until(lambda: _prompt_box(term) == command):
        # An unsent draft stands in front of it: Enter would send both as one
        # message. Take back exactly what was typed.
        pool.write(pty_id, "\x7f" * len(command))
        raise SessionError(
            f"The prompt box of {term.name} is not empty. Send or clear what is in it, "
            "then start voice again."
        )
    pool.write(pty_id, "\r")
    if not await _until(lambda: _prompt_box(term) != command):
        raise SessionError(f"{term.name} did not take {command}.")


def _prompt_box(term: Terminal) -> str:
    """The text in the pane's prompt box: its lowest line with a prompt sign."""
    rows = [row.strip(" \xa0│") for row in term.transcript.tail(12)]
    boxed = [row[1:].strip(" \xa0") for row in rows if row[:1] in PROMPT_SIGNS and row]
    return boxed[-1] if boxed else ""


async def _until(check: Callable[[], bool]) -> bool:
    deadline = asyncio.get_running_loop().time() + TYPED_S
    while not check():
        if asyncio.get_running_loop().time() >= deadline:
            return False
        await asyncio.sleep(0.05)
    return True


def _line(term: Terminal, pattern: str) -> str:
    """The newest screen line that matches ``pattern``, or ""."""
    if not pattern:
        return ""
    lines = [line.strip() for line in term.transcript.tail(SCREEN_LINES)]
    return next((line for line in reversed(lines) if re.search(pattern, line)), "")


async def _problem(term: Terminal, voice: cli_voice.CliVoice, earlier: str) -> str:
    """Why voice is not on after its key was pressed; "" once the CLI shows it."""
    if not voice.on_screen:
        return ""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + CONFIRM_S
    refused = ""
    while loop.time() < deadline:
        if _line(term, voice.on_screen):
            return ""
        refused = _line(term, voice.refusal)
        # The same line from an earlier try may still stand there.
        if refused and refused != earlier:
            break
        await asyncio.sleep(0.1)
    if refused:
        return refused.lstrip("■•⚠✗›⎿└│ \xa0")
    since = f" It needs version {voice.min_version} or later." if voice.min_version else ""
    return f"{term.display_name} did not show that its voice mode is on.{since}"
