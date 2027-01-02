"""Multi-command speech splitter and sequential FIFO execution queue.

Allows a single spoken utterance containing explicit sequential connectors
(such as "what time is it and then open settings" or "que horas são e depois
abra configurações") to split cleanly into ordered commands and execute one
after another, honouring cancellation / STOP between steps.

Conservative by design:
- Never splits on bare coordinating conjunctions ("and", "e", "und", "y") so
  ordinary compound queries ("what is the date and time", "compare Python and
  Rust") stay a single turn.
- Never splits inside quoted strings, backticks or URLs.
- Refuses to split if any resulting clause is too short to be an independent
  command.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Final

DEFAULT_MAX_COMMANDS: Final[int] = 4

# Explicit sequential connectors across supported locales (never bare "and").
_CONNECTOR_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:"
    r"\s*;\s*"
    r"|\s*；\s*"  # i18n-allow
    r"|(?:\s*,\s*|\s+)(?:and\s+then|after\s+that|next\s+please|then)\s+"
    r"|(?:\s*,\s*|\s+)(?:e\s+depois|e\s+ent[aã]o|depois\s+disso)\s+"  # i18n-allow
    r"|(?:\s*,\s*|\s+)(?:und\s+dann|und\s+danach|danach)\s+"  # i18n-allow
    r"|(?:\s*,\s*|\s+)(?:y\s+luego|y\s+despu[eé]s|despu[eé]s\s+de\s+eso)\s+"  # i18n-allow
    r"|(?:\s*,\s*|\s+)(?:et\s+puis|et\s+ensuite|ensuite)\s+"  # i18n-allow
    r"|(?:[，,]?\s*(?:然后|接着|之后)\s*)"  # i18n-allow
    r")",
    re.IGNORECASE,
)

# Protected spans whose interior must never be split.
_PROTECTED_RE: Final[re.Pattern[str]] = re.compile(
    r"`[^`]*`|\"[^\"]*\"|'[^']*'|“[^”]*”|«[^»]*»|https?://\S+"
)

_CJK_RE: Final[re.Pattern[str]] = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_EDGE_PUNCT_RE: Final[re.Pattern[str]] = re.compile(r"^[\s,，;；:：\-]+|[\s,，;；:：\-]+$")


def _is_viable_command(segment: str) -> bool:
    """True when *segment* looks complete enough to execute as its own command."""
    cleaned = _EDGE_PUNCT_RE.sub("", segment).strip()
    if not cleaned:
        return False
    if _CJK_RE.search(cleaned):
        return len(re.sub(r"\s+", "", cleaned)) >= 2
    words = [w for w in re.split(r"\s+", cleaned) if any(ch.isalnum() for ch in w)]
    return len(words) >= 2 and len(cleaned) >= 5


def split_spoken_commands(
    text: str, *, max_commands: int = DEFAULT_MAX_COMMANDS
) -> list[str]:
    """Split *text* into sequential spoken commands, or return ``[text]`` unchanged."""
    raw = (text or "").strip()
    if not raw:
        return []

    cap = max(1, int(max_commands))
    if cap == 1:
        return [raw]

    protected_spans = [m.span() for m in _PROTECTED_RE.finditer(raw)]

    def _inside_protected(start: int, end: int) -> bool:
        return any(p_start < end and start < p_end for p_start, p_end in protected_spans)

    cuts: list[tuple[int, int]] = [
        m.span()
        for m in _CONNECTOR_RE.finditer(raw)
        if not _inside_protected(m.start(), m.end())
    ]
    if not cuts:
        return [raw]

    parts: list[str] = []
    cursor = 0
    for start, end in cuts:
        if len(parts) + 1 >= cap:
            break
        parts.append(raw[cursor:start])
        cursor = end
    parts.append(raw[cursor:])

    cleaned = [_EDGE_PUNCT_RE.sub("", part).strip() for part in parts]
    if len(cleaned) < 2 or not all(_is_viable_command(item) for item in cleaned):
        return [raw]
    return cleaned


@dataclass(frozen=True, slots=True)
class CommandStepResult:
    """Outcome of one step in a sequential spoken command queue."""

    command: str
    reply: str
    cancelled: bool = False


class SpeechCommandQueue:
    """Execute a sequence of spoken commands in FIFO order with STOP checks."""

    def __init__(self, *, max_commands: int = DEFAULT_MAX_COMMANDS) -> None:
        self._max_commands = max(1, int(max_commands))

    def enqueue(self, utterance: str) -> list[str]:
        """Parse an utterance into ordered commands bounded by ``max_commands``."""
        return split_spoken_commands(utterance, max_commands=self._max_commands)

    async def run(
        self,
        commands: list[str],
        runner: Callable[[str], Awaitable[str]],
        *,
        is_stopped: Callable[[], bool] | None = None,
    ) -> list[CommandStepResult]:
        """Run *commands* sequentially; halt queued tail items if *is_stopped* triggers."""
        results: list[CommandStepResult] = []
        queue: asyncio.Queue[str] = asyncio.Queue()
        for cmd in commands[: self._max_commands]:
            stripped = cmd.strip()
            if stripped:
                queue.put_nowait(stripped)

        while not queue.empty():
            cmd = queue.get_nowait()
            if is_stopped is not None and is_stopped():
                results.append(CommandStepResult(command=cmd, reply="", cancelled=True))
                break
            reply = await runner(cmd)
            results.append(CommandStepResult(command=cmd, reply=(reply or "").strip()))
        return results


def format_queue_replies(results: list[CommandStepResult]) -> str:
    """Combine non-empty step replies into one natural spoken/written response."""
    non_empty = [r.reply for r in results if not r.cancelled and r.reply]
    if not non_empty:
        return ""
    if len(non_empty) == 1:
        return non_empty[0]
    if all("\n" not in item and len(item) <= 120 for item in non_empty):
        return " ".join(non_empty)
    return "\n\n".join(non_empty)


__all__ = [
    "CommandStepResult",
    "DEFAULT_MAX_COMMANDS",
    "SpeechCommandQueue",
    "format_queue_replies",
    "split_spoken_commands",
]
