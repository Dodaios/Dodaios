"""What the team said about a project lately, as one more thing the idea step reads.

When the person connected the Slack plugin, Folio asks Slack once a day per
project for the newest messages that name the project (one search call, with
the person's own permissions, the same way the ``slack`` tool does it). The
messages are shown to the idea step as data. They are other people's words:

* they cannot start anything by themselves. An idea the model says came from
  them is stored with the source ``signal`` and always waits for the person's
  seal, in every mode;
* the messages are not kept. What the model wrote about them (a question with
  its reason, a proposal) is stored, unless it quotes one. The coding CLI that
  answers is told to keep no session.

Without a connected Slack plugin this returns nothing and asks nobody.
"""

from __future__ import annotations

import asyncio
from typing import Any, Final

from loguru import logger

MAX_MESSAGES: Final[int] = 10
_CHARS: Final[int] = 240


def _line(message: dict[str, Any]) -> str:
    text = " ".join(str(message.get("text") or "").split())[:_CHARS]
    if not text:
        return ""
    where = str(message.get("channel") or "").strip()
    who = str(message.get("user_name") or "").strip() or "someone"
    return f"{who} in #{where}: {text}" if where else f"{who}: {text}"


async def team_talk(name: str, *, search: Any = None) -> list[str]:
    """The newest team messages that name ``name``; ``[]`` when Slack is not connected.

    ``search``: the Slack client's ``search_messages`` (a test passes a fake).
    """
    name = name.strip()
    if len(name) < 3:
        return []
    try:
        if search is None:
            from dodaios.plugins.tool.slack_rest import SlackRestTool, is_connected

            if not is_connected():
                return []
            search = SlackRestTool().search_messages
        found = await search(query=f'"{name}"', limit=MAX_MESSAGES)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001  # broad-except: Slack not connected or not answering: no team talk today
        logger.debug("folio: no team talk for {} ({})", name, type(exc).__name__)
        return []
    messages = found.get("messages") if isinstance(found, dict) else None
    lines = [_line(m) for m in (messages or []) if isinstance(m, dict)]
    return [line for line in lines if line][:MAX_MESSAGES]
