"""Speed flags and model tiers. Eligibility is checked separately at launch."""

from __future__ import annotations

import re
from typing import Any, Final

#: The one tier Claude Code has.
CLAUDE_FAST: Final[str] = "fast"

#: Runners with a speed switch. Devin applies its speed tier via ACP model
#: variant selection (``devin_acp._model_requests``) rather than CLI flags.
SPEED_RUNNERS: Final[frozenset[str]] = frozenset({"claude-cli", "codex-cli", "devin-cli", "grok-cli"})

#: A tier id as a CLI catalog spells it; anything else is dropped, never
#: passed to a command line.
_TIER_ID = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,31}$")


def normalize_speed(speed: str | None) -> str:
    """The stored form of a speed pick: a lower-case tier id, or ``""``."""
    value = (speed or "").strip().lower()
    if value in ("", "standard", "default"):
        return ""
    return value if _TIER_ID.match(value) else ""


def codex_speeds(model: dict[str, Any]) -> list[dict[str, str]]:
    """A Codex ``model/list`` entry's ``serviceTiers``, in catalog-row form."""
    tiers = model.get("serviceTiers")
    if not isinstance(tiers, list):
        return []
    rows: list[dict[str, str]] = []
    for tier in tiers:
        if not isinstance(tier, dict):
            continue
        tier_id = normalize_speed(str(tier.get("id") or ""))
        if tier_id not in {"priority", "ultrafast"} or any(row["id"] == tier_id for row in rows):
            continue
        rows.append(
            {
                "id": tier_id,
                "label": str(tier.get("name") or tier_id).strip() or tier_id,
                "note": str(tier.get("description") or "").strip(),
            }
        )
    return rows


def speed_args(runner: str, speed: str) -> list[str]:
    """The flags that start ``runner`` at ``speed``; none for the standard speed."""
    tier = normalize_speed(speed)
    if not tier:
        return []
    if runner == "claude-cli":
        return ["--fast-mode", "on"] if tier == CLAUDE_FAST else []
    if runner == "codex-cli" and tier in {"priority", "ultrafast"}:
        return ["-c", f'service_tier="{tier}"']
    return []


def apply_speed(argv: list[str], runner: str, speed: str) -> None:
    """Add the speed flags to a planned command line, in place.

    Codex reads its prompt from stdin after a final ``-``; the flags go in
    front of it.
    """
    extra = speed_args(runner, speed)
    if not extra:
        return
    at = len(argv) - 1 if runner == "codex-cli" and argv and argv[-1] == "-" else len(argv)
    argv[at:at] = extra
