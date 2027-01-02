"""Who the person has written to from here before.

A recipient becomes known the moment a send to them actually ran: by then a
person approved it (the ``new_recipient`` hard limit saw to that) or the
address was already known. The ledger is a small JSON file under the data dir;
addresses are compared case-insensitively and without surrounding ``<>``.

A ledger of an earlier version misses the sends that version did not count as
one, so it takes them from the activity log, once (:func:`_reached_before`).
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

#: Anchored on its left edge, so a long run of letters is read once.
_EDGE = r"\s<>()\[\]\",;:"
_ADDRESS = re.compile(rf"(?<![^{_EDGE}])[^{_EDGE}@]+@[^{_EDGE}@]+(?![^{_EDGE}])")


#: Arguments that name a channel or a chat, which a routine writes to unasked.
_PLACE = re.compile(
    r"(?:^|_)(?:channels?|chats?|rooms?|conversations?|spaces?|topic|webhook)(?:_(?:ids?|url))?$|^url$"
)


def _is_person(value: Any) -> bool:
    """A mail address or a phone number, also as the name of a chat."""
    return re.search(r"\w@|^\+\d", str(value)) is not None


def normalize_recipient(value: str) -> str:
    """``"Ada <Ada@Example.com>"`` -> ``ada@example.com``; a handle keeps its text.

    ``""`` when the text does not name exactly one address: a second one, in a
    display name or a comment, is where the message may really go.
    """
    text = (value or "").strip()
    if "@" not in text and "<" not in text:
        return text.lower()
    found = [address.lower() for address in _ADDRESS.findall(text)]
    if found and len(set(found)) == 1 and text.count("@") == len(found):
        return found[0]
    return text.lower() if re.fullmatch(r"@[\w.-]+", text) else ""


def _reached_before() -> dict[str, int]:
    """``{recipient: first time}`` of the sends in the activity log an earlier version ran
    without counting them: a channel named by its id, a guest, ``slack_post_message``.

    Else a routine would stop at the channel it has written to every night. An address of
    a plain send was always counted: one that is missing was taken off the list. A person
    is taken over only where somebody allowed the call: that version let some of them
    through unasked, and this one is to ask about them.
    """
    from .audit import audit_log
    from .hard_limits import fields_of, send_kind, written_to

    found: dict[str, int] = {}
    for row in audit_log().query(outcome="executed", limit=5000)["entries"]:
        args = _logged_args(row["args_preview"])
        kind = send_kind(row["tool"], args)
        names = written_to(row["tool"], args) if kind else []
        if row["approval"] not in ("owner_click", "explicit_intent"):
            places = {k: v for k, v in fields_of(args) if _PLACE.search(k) and not _is_person(v)}
            names = [name for name in names if name in written_to(row["tool"], places)]
        for name in names:
            key = normalize_recipient(name)
            if key and not (kind == "plain" and "@" in key) and "<redacted" not in key:
                found[key] = row["ts_ms"]
    return found


def _logged_args(preview: str) -> dict[str, Any]:
    """The arguments of a logged call; of one that was cut short its whole texts and numbers."""
    try:
        args = json.loads(preview)
    except ValueError:  # the log keeps the first 500 characters
        pairs = re.findall(r'"(\w+)": ("(?:[^"\\]|\\.)*"|-?\d+(?=[,}]))', preview)
        args = {key: json.loads(value) for key, value in pairs}
    return args if isinstance(args, dict) else {}


class KnownRecipients:
    def __init__(self, path: Path, *, earlier: Callable[[], dict[str, int]] | None = None) -> None:
        self._path = path
        self._earlier = earlier
        self._lock = threading.Lock()
        self._known: dict[str, int] = {}
        self._loaded = False

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        raw: Any = None
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:  # nobody has been written to yet: an empty ledger
            pass
        except (OSError, ValueError) as exc:
            log.warning("known recipients: could not read %s: %s", self._path, exc)
            return
        items = raw.get("recipients") if isinstance(raw, dict) else None
        if isinstance(items, dict):
            # A damaged time costs the time, never the person's list.
            self._known = {str(k): v if type(v) is int else 0 for k, v in items.items()}
        if self._earlier is None or (isinstance(raw, dict) and raw.get("log_read")):
            return
        try:
            self._known = self._earlier() | self._known
            self._save()
        except Exception:  # broad-except: without the log these recipients ask once more
            log.warning("known recipients: could not read the activity log", exc_info=True)

    def _save(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(
                json.dumps(
                    {"recipients": self._known, "log_read": True}, ensure_ascii=False, indent=1
                ),
                encoding="utf-8",
            )
        except OSError as exc:
            log.warning("known recipients: could not write %s: %s", self._path, exc)

    def knows(self, value: str) -> bool:
        key = normalize_recipient(value)
        if not key:
            return False
        with self._lock:
            self._load()
            return key in self._known

    def knows_all(self, values: Iterable[str]) -> bool:
        return all(self.knows(v) for v in values)

    def remember(self, values: Iterable[str]) -> list[str]:
        """Mark ``values`` as written to; returns the ones that were new."""
        now = int(time.time() * 1000)
        added: list[str] = []
        with self._lock:
            self._load()
            for value in values:
                key = normalize_recipient(value)
                if key and key not in self._known:
                    self._known[key] = now
                    added.append(key)
            if added:
                self._save()
        return added

    def forget(self, value: str) -> bool:
        key = normalize_recipient(value)
        with self._lock:
            self._load()
            if key not in self._known:
                return False
            del self._known[key]
            self._save()
            return True

    def items(self) -> list[dict[str, Any]]:
        with self._lock:
            self._load()
            return [
                {"recipient": k, "first_ms": v}
                for k, v in sorted(self._known.items(), key=lambda kv: kv[1])
            ]


_DEFAULT: list[KnownRecipients] = []


def known_recipients() -> KnownRecipients:
    """The process-wide ledger under the data dir (built on first use)."""
    if not _DEFAULT:
        from dodaios.core.config import DATA_DIR

        path = Path(DATA_DIR) / "trust" / "recipients.json"
        _DEFAULT.append(KnownRecipients(path, earlier=_reached_before))
    return _DEFAULT[0]


def set_known_recipients(ledger: KnownRecipients | None) -> None:
    """Swap the process-wide ledger (tests, a custom data dir)."""
    _DEFAULT.clear()
    if ledger is not None:
        _DEFAULT.append(ledger)


__all__ = ["KnownRecipients", "known_recipients", "normalize_recipient", "set_known_recipients"]
