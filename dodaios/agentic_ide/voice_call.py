"""What a thread's voice call is doing, read off its CLI's screen for the chat.

The call runs in the CLI's own terminal (:mod:`.thread_voice`). The person
stays in the thread and sees there what the terminal shows: whether the agent
listens, speaks or works, and the words it takes down.
"""

from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING, Any, Final

from dodaios.workspace import cli_voice

from . import pane_voice, task_state
from .activity import in_submit_wake, visible_rows

if TYPE_CHECKING:
    from .pane_state import Terminal

#: The CLIs' words for a call's state. Any other word reads as listening.
_WORDS: Final[tuple[tuple[str, str], ...]] = (
    ("mute", "muted"),
    ("speak", "speaking"),
    ("talk", "speaking"),
    ("think", "working"),
    ("heard", "working"),
    ("connect", "starting"),
    ("start", "starting"),
)

#: A CLI's microphone meter, quiet to loud. Claude Code draws it as the cursor
#: behind the text, Grok Build in its recording line.
METER: Final[str] = "▁▂▃▄▅▆▇█"
CURSOR: Final[str] = f" {METER}▉▊▋▌▍▎▏"


def read(term: Terminal, *, starting: bool = False) -> dict[str, Any] | None:
    """The call in ``term`` for the chat; ``None`` when it has no live CLI."""
    voice = cli_voice.for_agent(term.agent)
    if voice is None or term.status not in ("pending", "live"):
        return None
    on = pane_voice.shown(term, voice) if term.pty_id else None
    mode = on[0] if on is not None else voice.options()[-1]
    activity = str(term.reading().activity)
    if activity == "asking":
        phase = "asking"  # Approvals are answered in the terminal.
    elif on is not None:
        phase = _phase(*on)
    elif starting or not term.pty_id:
        phase = "starting"
    else:
        phase = "working" if working(term) else "off"
    dictating = on is not None and bool(mode.send_keys)
    said = _dictated(term) if dictating else ""
    return {
        "phase": phase,
        "heard": said.rstrip(CURSOR),
        "level": _level(said) or _level(on[1]) if on is not None else 0,
        "can_mute": on is not None and bool(mode.mute),
        "can_send": dictating,
    }


def working(term: Terminal) -> bool:
    """Is the agent at it? A message that was just sent counts before the CLI wrote of it.

    Until then the pane reads as ``unknown``, or as ``stopped`` by the turn before.
    """
    activity = str(term.reading().activity)
    if activity not in ("stopped", "unknown"):
        return activity == "working"
    now = time.time()
    proof = task_state.evidence(term, now=now)
    return (proof is None or proof.state == "unknown") and in_submit_wake(term, now)


def _phase(voice: cli_voice.CliVoice, line: str) -> str:
    found = re.search(voice.on_screen, line)
    word = " ".join(filter(None, found.groupdict().values())).lower() if found else ""
    return next((phase for part, phase in _WORDS if part in word), "listening")


def _level(text: str) -> float:
    """How loud the microphone is, 0 to 1, off the last bar of the CLI's meter."""
    bars = [char for char in text if char in METER]
    return (METER.index(bars[-1]) + 1) / len(METER) if bars else 0


def _dictated(term: Terminal) -> str:
    """The text in the CLI's prompt box, over all the rows it wrapped to."""
    # The rows as drawn: the transcript's own lines leave out the box around the text.
    rows = [row.strip(" \xa0│") for row in visible_rows(term)]
    starts = [i for i, row in enumerate(rows) if row[:1] in pane_voice.PROMPT_SIGNS and row]
    if not starts:
        return ""
    text = [rows[starts[-1]][1:].strip(" \xa0")]
    for row in rows[starts[-1] + 1 :]:
        if not row or row[0] in "─╰━":
            break
        text.append(row)
    return " ".join(filter(None, text))
