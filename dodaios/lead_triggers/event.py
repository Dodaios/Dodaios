"""One normalized shape for everything that happens around the person.

Mail, calendar changes, code-host notifications and CI results, automation
events and chat messages that are not requests all become a
:class:`TriggerEvent` before anything decides what to do with them. The text
fields come from outside and are DATA: nothing here, and nothing downstream,
ever reads them as instructions.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from typing import Any, Final

SOURCES: Final[tuple[str, ...]] = ("mail", "calendar", "github", "automation", "channel")
#: Mail that arrived at the lead's own address carries ``agent:<address>`` as its scope.
AGENT_SCOPE_PREFIX: Final[str] = "agent:"
_MAX_SUMMARY: Final[int] = 300
_MAX_FIELD: Final[int] = 200
_MAX_REF: Final[int] = 1000
_MAX_IDS: Final[int] = 8


def _clip(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


@dataclass(frozen=True, slots=True)
class TriggerEvent:
    source: str
    #: The repo, calendar, mailbox or chat the event belongs to.
    scope: str = ""
    sender: str = ""
    #: The conversation / PR / invite the event continues; events that share it
    #: are one thread.
    thread_key: str = ""
    summary: str = ""
    ids: tuple[str, ...] = ()
    received_at: float = field(default_factory=time.time)
    #: Where the full item can be read again (a URL or a tool reference); the
    #: event itself never carries the body.
    raw_ref: str = ""
    #: A machine author (bot, no-reply, automation), not a person.
    is_bot: bool = False
    #: Provider labels or categories (for example ``INBOX``); data, like the rest.
    labels: tuple[str, ...] = ()
    #: The mail provider authenticated ``sender``. Only a mailbox poller sets this;
    #: :func:`normalize` never reads it from a payload.
    sender_verified: bool = False

    def __post_init__(self) -> None:
        # Capped here, so no producer can store more than this, however it builds the event.
        for name, limit in (("scope", _MAX_FIELD), ("sender", _MAX_FIELD),
                            ("thread_key", _MAX_FIELD), ("summary", _MAX_SUMMARY),
                            ("raw_ref", _MAX_REF)):
            object.__setattr__(self, name, _clip(getattr(self, name), limit))

    @property
    def event_id(self) -> str:
        """A stable id: the producer's first id, else a hash of the content."""
        if self.ids:
            return f"{self.source}:{self.ids[0]}"
        digest = hashlib.sha256(
            f"{self.source}|{self.scope}|{self.sender}|{self.thread_key}|{self.summary}".encode()
        ).hexdigest()
        return f"{self.source}:h{digest[:16]}"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["ids"] = list(self.ids)
        data["labels"] = list(self.labels)
        data["event_id"] = self.event_id
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> TriggerEvent:
        return normalize(str(data.get("source") or ""), data)


def normalize(source: str, payload: Mapping[str, Any]) -> TriggerEvent:
    """Build an event from any producer's payload; unknown keys are ignored.

    Raises ``ValueError`` for a source outside :data:`SOURCES`.
    """
    source = source.strip().lower()
    if source not in SOURCES:
        raise ValueError(f"unknown trigger source {source!r}")

    def pick(*keys: str) -> str:
        for key in keys:
            if payload.get(key):
                return " ".join(str(payload[key]).split())
        return ""

    def whole(*keys: str) -> str:
        # Compared with the owner's lists: a value cut at the limit could match one.
        value = pick(*keys)
        return value if len(value) <= _MAX_FIELD else ""

    raw_labels = payload.get("labels")
    labels = raw_labels if isinstance(raw_labels, list | tuple) else ()
    raw_ids = payload.get("ids")
    ids = [str(i) for i in raw_ids] if isinstance(raw_ids, list | tuple) else []
    single = pick("id", "message_id", "event_id", "delivery_id")
    # An event rebuilt from its own dict carries its prefixed ``event_id``; keep the id stable.
    single = single.removeprefix(f"{source}:") if single.startswith(f"{source}:") else single
    if single and single not in ids:
        ids.insert(0, single)
    received = payload.get("received_at")
    return TriggerEvent(
        source=source,
        scope=whole("scope", "repo", "calendar", "mailbox", "chat"),
        sender=whole("sender", "from", "author", "organizer"),
        thread_key=pick("thread_key", "thread_id", "threadId", "thread", "pr", "conversation"),
        summary=pick("summary", "subject", "title"),
        ids=tuple(_clip(i, _MAX_FIELD) for i in ids[:_MAX_IDS]),
        received_at=float(received) if isinstance(received, int | float) else time.time(),
        raw_ref=pick("raw_ref", "url", "html_url"),
        is_bot=bool(payload.get("is_bot") or payload.get("bot")),
        labels=tuple(_clip(label, 60) for label in labels[: _MAX_IDS * 2]),
    )


def source_of_hook(event_name: str) -> str:
    """The source an integration event name belongs to (``mail.received`` -> ``mail``)."""
    head = event_name.strip().lower().replace("_", ".").split(".", 1)[0]
    if head in ("gmail", "email"):
        return "mail"
    if head in ("gcal", "cal"):
        return "calendar"
    if head in ("git", "ci"):
        return "github"
    return head if head in SOURCES else "automation"
