"""The exact action an approval card shows, as structured data (display + edit).

``approval_card.describe_call`` adds the result as ``preview`` to the
``approval_required`` payload. The card renders the fields as the action will
run: the mail with its recipients, subject, body and attachments; the calendar
invite with attendees and time; the file that will be deleted or overwritten
(with a diff); the shell command and the folder it runs in; a payment with its
amount and payee. Nothing here decides anything: tiers, hard limits and rules
stay where they are.

Shape of ``preview``::

    {
      "class":        one of PREVIEW_CLASSES,
      "irreversible": bool,           # sent, deleted or paid: no undo
      "fields": [{"key", "arg", "kind", "value" | "items", "editable"}],
      "diff":   {"path", "creates", "added", "removed", "lines": [{"op", "text"}]}
                or absent,
      "compact": one line of the essentials for a phone,
    }

``kind`` is ``text`` (one line), ``multiline``, ``time``, ``path``, ``code``
or ``people``; ``people`` carries ``items`` of ``{"text", "new"}`` where
``new`` marks a recipient the person never wrote to from here before (the
trust layer's own ledger, ``dodaios.trust.recipients``). ``arg`` is the
argument the field is read from, which is what an edit changes.

Only plain text fields are editable (:data:`EDITABLE`): subject, body, message
text, event title and time. Recipients, attendees, paths and commands never
are, so an edit cannot widen what the person approved or reach a different
recipient. :func:`apply_edits` re-derives what is editable from the call itself
and never trusts the client's idea of it.
"""

from __future__ import annotations

import difflib
import json
import logging
import os
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from dodaios.agent_chat.plan_review import is_plan_tool
from dodaios.core.redact import cap_text, redact_request
from dodaios.trust.hard_limits import (
    ANYONE,
    action_of,
    addresses_in,
    bare_tool,
    command_of,
    decoded_text,
    fields_of,
    hard_limit_for,
    is_outbound,
    recipients_of,
    texts_of,
    written_to,
)

log = logging.getLogger(__name__)

PREVIEW_CLASSES: Final[tuple[str, ...]] = (
    "mail",
    "calendar",
    "message",
    "social",
    "share",
    "call",
    "file_delete",
    "file_write",
    "shell",
    "payment",
)
#: Outbound communication classes rendered as interactive inline draft cards.
DRAFT_CLASSES: Final[frozenset[str]] = frozenset(
    {"mail", "calendar", "message", "social", "share", "call"}
)

_FIELD_CHARS: Final[int] = 20_000
_LIST_ITEMS: Final[int] = 50
_DIFF_LINES: Final[int] = 120
_DIFF_LINE_CHARS: Final[int] = 400
_DIFF_READ_BYTES: Final[int] = 400_000
#: The longest text an inline edit may carry.
EDIT_CHARS: Final[int] = 100_000

#: Argument names a person may change inline, by class.
EDITABLE: Final[dict[str, tuple[str, ...]]] = {
    "mail": ("from", "to", "cc", "bcc", "subject", "body"),
    "calendar": (
        "summary",
        "title",
        "start",
        "end",
        "attendees",
        "guests",
        "location",
        "description",
    ),
    "message": ("to", "channel", "chat_id", "recipient", "text", "message", "body", "content"),
    "social": ("title", "text", "body", "content", "caption"),
    "share": ("to", "email", "recipient", "role", "message", "body"),
    "call": ("to", "contact", "phone", "phone_number", "message", "opening"),
}
_TIME_KEYS: Final[frozenset[str]] = frozenset({"start", "end"})
#: Single-line header / address fields where CR/LF must never pass through.
_SINGLE_LINE_KEYS: Final[frozenset[str]] = frozenset(
    {"from", "to", "cc", "bcc", "subject", "attendees", "role", "location", "title"}
)

_MAIL_WORDS: Final[re.Pattern[str]] = re.compile(r"(?i)(gmail|mail|outlook|smtp|imap|agentmail)")
_SOCIAL_WORDS: Final[re.Pattern[str]] = re.compile(
    r"(?i)(^|[_-])(x|twitter|linkedin|meta|facebook|instagram|buffer|youtube[_-]?studio)($|[_-])"
)
_SOCIAL_VERBS: Final[frozenset[str]] = frozenset({"create_post", "tweet", "publish"})
_SHARE_VERBS: Final[frozenset[str]] = frozenset(
    {"share", "share_file", "share_item", "add_permission"}
)
_SHARE_WORDS: Final[re.Pattern[str]] = re.compile(r"(?i)(drive|onedrive|dropbox|notion)")
_CALL_TOOLS: Final[frozenset[str]] = frozenset({"call-contact", "call_contact", "place_call"})
_CALENDAR_WORDS: Final[re.Pattern[str]] = re.compile(r"(?i)(calendar|event|invite)")
_CALENDAR_VERBS: Final[frozenset[str]] = frozenset(
    {"create_event", "update_event", "delete_event", "invite", "respond_to_event"}
)
_MESSENGER_MAP: Final[tuple[tuple[str, str], ...]] = (
    ("slack", "slack"),
    ("discord", "discord"),
    ("teams", "teams"),
    ("telegram", "telegram"),
    ("whatsapp", "whatsapp"),
)
_SOCIAL_MAX_CHARS: Final[dict[str, int]] = {
    "x": 280,
    "linkedin": 3000,
    "meta": 2200,
}
_DELETE_FILE_TOOLS: Final[frozenset[str]] = frozenset({"delete_file", "remove_file", "rm"})
_WRITE_TOOLS: Final[frozenset[str]] = frozenset(
    {"write", "write_file", "create_file", "overwrite_file"}
)
_EDIT_TOOLS: Final[frozenset[str]] = frozenset(
    {"edit", "edit_file", "str_replace", "str_replace_editor", "multiedit", "notebookedit"}
)
_SHELL_TOOLS: Final[frozenset[str]] = frozenset(
    {
        "bash",
        "runcommand",
        "run_command",
        "shell",
        "local_shell",
        "exec",
        "exec_command",
        "execute",
        "terminal",
        "powershell",
        "society_shell",
        "society_sandbox",
    }
)
_PATH_KEYS: Final[tuple[str, ...]] = (
    "file_path", "path", "filePath", "target_file", "filename", "notebook_path"
)
_ATTACHMENT_KEYS: Final[tuple[str, ...]] = ("attachments", "attachment", "files")
_PAYMENT_KEYS: Final[tuple[str, ...]] = (
    "amount",
    "currency",
    "payee",
    "recipient",
    "to",
    "iban",
    "account",
    "description",
    "memo",
    "reference",
    "item",
    "merchant",
    "price",
    "quantity",
    "order_id",
    "invoice",
)
_SECRET_KEYS: Final[re.Pattern[str]] = re.compile(
    r"(?i)(pass|secret|token|api[_-]?key|cookie|credential|private[_-]?key|otp|pin)"
)
_ADDR_KEYS_MAIL: Final[tuple[str, ...]] = ("to", "cc", "bcc")


# ------------------------------------------------------------------ helpers


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    return ""


def _clip(value: str) -> str:
    return redact_request(value)[:_FIELD_CHARS]


def _people(raw: Any) -> list[str]:
    return addresses_in(raw)[0][:_LIST_ITEMS]  # one reading of "who", shared


def _receivers(name: str, args: dict[str, Any]) -> list[str]:
    """Who the call writes to, else what it says under a name nobody knows here."""
    tool = "".join(written_to(name, {}))
    said = [one.removeprefix(tool).strip() for one in written_to(name, args)]
    return (recipients_of(name, args) or [one for one in said if one])[:_LIST_ITEMS]


def _deeper(args: dict[str, Any], *names: str) -> str:
    """The text a call says further inside (``{"body": {"Message": {"Subject": ...}}}``)."""
    fields = [(key, value) for key, value in fields_of(args) if value]
    for name in names:
        for value in [value for key, value in reversed(fields) if key == name]:
            said = [text for _, text in texts_of(value, skip=lambda key: key.endswith("type"))]
            if said:
                return "\n".join(decoded_text(text) or text for text in said)
    return ""


def _first_present(args: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        if isinstance(args.get(key), str) and args[key].strip():
            return key
    return ""


def _known(recipients_known: Callable[[str], bool] | None) -> Callable[[str], bool]:
    if recipients_known is not None:
        return recipients_known
    try:
        from dodaios.trust.recipients import known_recipients

        return known_recipients().knows
    except Exception:  # noqa: BLE001 — without the ledger nobody is flagged as new
        log.debug("approval preview: recipient ledger unavailable", exc_info=True)
        return lambda _value: True


def _field(
    key: str,
    kind: str,
    *,
    arg: str = "",
    value: str = "",
    items: list[dict[str, Any]] | None = None,
    editable: bool = False,
) -> dict[str, Any]:
    out: dict[str, Any] = {"key": key, "arg": arg or key, "kind": kind, "editable": editable}
    if items is not None:
        out["items"] = items
        joined = ", ".join(str(i.get("text") or "") for i in items if i.get("text"))
        out["value"] = _clip(value or joined)
    else:
        out["value"] = _clip(value)
    return out


def connected_mail_senders(extra_from: str = "") -> list[dict[str, str]]:
    """Best-effort list of connected mail sender accounts (never performs network I/O)."""
    senders: list[dict[str, str]] = []
    seen: set[str] = set()

    def _add(address: str, channel: str, label: str = "") -> None:
        clean = " ".join(str(address or "").splitlines()).strip()
        if not clean:
            return
        key = clean.lower()
        if key in seen:
            return
        seen.add(key)
        senders.append({"address": clean, "channel": channel, "label": label or channel})

    if extra_from and "@" in extra_from:
        _add(extra_from, "mail")

    try:
        from dodaios.plugins.tool.gmail_rest import cached_account_address

        cached = cached_account_address()
        if cached:
            _add(cached, "gmail", "Gmail")
    except (ImportError, AttributeError, RuntimeError):
        log.debug("approval preview: gmail cached address unavailable", exc_info=True)

    try:
        from dodaios.core.plugin_token_store import TokenStore

        store = TokenStore()
        for plugin_id, label in (
            ("gmail", "Gmail"),
            ("outlook", "Outlook"),
            ("agentmail", "AgentMail"),
        ):
            tokens = store.load(plugin_id)
            if tokens is None or tokens.needs_reauth:
                continue
            extra = tokens.extra if isinstance(tokens.extra, dict) else {}
            addr = (
                extra.get("email")
                or extra.get("account")
                or extra.get("address")
                or extra.get("inbox")
                or extra.get("user_email")
                or ""
            )
            if isinstance(addr, str) and "@" in addr:
                _add(addr, plugin_id, label)
    except (ImportError, OSError, RuntimeError, ValueError, KeyError):
        log.debug("approval preview: connected mail senders unavailable", exc_info=True)

    return senders


_CHANNEL_RULES: Final[dict[str, tuple[tuple[str, str], ...]]] = {
    "mail": (("outlook", "outlook"), ("agentmail", "agentmail"), ("gmail", "gmail")),
    "message": _MESSENGER_MAP,
    "social": (
        ("linkedin", "linkedin"),
        ("meta", "meta"),
        ("facebook", "meta"),
        ("instagram", "meta"),
        ("buffer", "buffer"),
        ("youtube", "youtube_studio"),
        ("twitter", "x"),
    ),
    "calendar": (("outlook", "outlook"),),
    "share": (
        ("drive", "google_drive"),
        ("onedrive", "onedrive"),
        ("dropbox", "dropbox"),
        ("notion", "notion"),
    ),
}
_CHANNEL_FALLBACK: Final[dict[str, str]] = {
    "mail": "mail",
    "message": "message",
    "social": "social",
    "calendar": "google_calendar",
    "share": "share",
    "call": "telephony",
}


def _channel_of(klass: str, low: str) -> str:
    for needle, chan in _CHANNEL_RULES.get(klass, ()):
        if needle in low:
            return chan
    if klass == "social" and re.search(r"(^|[_-])x($|[_-])", low):
        return "x"
    if klass == "calendar" and "cal" in low and "google" not in low:
        return "cal_com"
    return _CHANNEL_FALLBACK.get(klass, "")


def _outbound_class(low: str, verb: str, args: dict[str, Any]) -> str:
    if _SOCIAL_WORDS.search(low) or (verb in _SOCIAL_VERBS and not _MAIL_WORDS.search(low)):
        return "social"
    if _MAIL_WORDS.search(low) or "subject" in args or any(k in args for k in ("cc", "bcc")):
        return "mail"
    return "message"


def _is_calendar_call(low: str, verb: str) -> bool:
    if verb in _CALENDAR_VERBS:
        return True
    return bool(
        _CALENDAR_WORDS.search(low)
        and verb
        and not verb.startswith(("list", "get", "read", "search"))
    )


def _is_share_call(low: str, verb: str) -> bool:
    return verb in _SHARE_VERBS or bool(_SHARE_WORDS.search(low) and verb.startswith("share"))


def class_of(name: str, args: dict[str, Any]) -> str:
    """Which preview class a call belongs to, or ``""`` for none."""
    low = bare_tool(name).lower()
    verb = action_of(args)
    if hard_limit_for(name, args, recipients_known=lambda _r: True) == "money":
        return "payment"
    if low in _CALL_TOOLS or verb == "place_call":
        return "call"
    if _is_calendar_call(low, verb):
        return "calendar"
    if low in _DELETE_FILE_TOOLS or verb == "delete_file":
        return "file_delete"
    if _is_share_call(low, verb or low):
        return "share"
    if is_outbound(name, args):
        return _outbound_class(low, verb, args)
    if verb in ("trash_message", "delete_message") and _MAIL_WORDS.search(low):
        return "mail"
    if low in _WRITE_TOOLS or low in _EDIT_TOOLS:
        return "file_write"
    if low in _SHELL_TOOLS or (command_of(args) and not verb):
        return "shell"
    return ""


# ------------------------------------------------------------------- previews


def build_preview(
    name: str,
    args: dict[str, Any] | None,
    cwd: str = "",
    *,
    recipients_known: Callable[[str], bool] | None = None,
) -> dict[str, Any] | None:
    """The structured preview of one call, or ``None`` when no class fits."""
    args = args if isinstance(args, dict) else {}
    klass = class_of(name, args)
    if not klass:
        return None
    builder = _BUILDERS[klass]
    preview = builder(name, args, cwd, _known(recipients_known))
    preview["class"] = klass
    preview["compact"] = compact_line(preview)
    return preview


_MAIL_DRAFT_VERBS: Final[frozenset[str]] = frozenset(
    {
        "",
        "send",
        "send_message",
        "send_mail",
        "send_email",
        "reply",
        "reply_mail",
        "reply_message",
        "forward",
        "forward_message",
    }
)


def _reply_quote(args: dict[str, Any]) -> str:
    for key in ("reply_quote", "quoted_text", "in_reply_to_snippet", "reply_snippet"):
        raw = _text(args.get(key)).strip()
        if raw:
            return _clip(raw)[:600]
    return ""


def _mail_draft_meta(
    channel: str, verb: str, args: dict[str, Any], senders: list[dict[str, str]]
) -> dict[str, Any]:
    return {
        "is_draft": True,
        "channel": channel,
        "senders": senders,
        "reply_quote": _reply_quote(args),
        "can_save_draft": channel in ("gmail", "outlook") and verb in _MAIL_DRAFT_VERBS,
    }


def _mail_addresses(
    name: str, args: dict[str, Any], is_send: bool, known: Callable[[str], bool]
) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    for key in _ADDR_KEYS_MAIL:
        people = _people(args.get(key))
        editable = is_send
        if key == "to" and is_send and not set(_ADDR_KEYS_MAIL) & set(args):
            # Named somewhere deeper it is shown, but an edit would not reach it.
            people = _receivers(name, args)
            editable = not people
        if people or (is_send and key in ("to", "cc")):
            items = [{"text": _clip(p), "new": not known(p)} for p in people]
            fields.append(_field(key, "people", arg=key, items=items, editable=editable))
    return fields


def _mail(
    name: str, args: dict[str, Any], cwd: str, known: Callable[[str], bool]
) -> dict[str, Any]:
    verb = action_of(args)
    is_send = verb not in ("trash_message", "delete_message")
    channel = _channel_of("mail", bare_tool(name).lower())
    fields: list[dict[str, Any]] = []
    senders = connected_mail_senders(_text(args.get("from"))) if is_send else []
    sender_value = _text(args.get("from")) or (senders[0]["address"] if senders else "")
    if is_send and (sender_value or senders):
        fields.append(_field("from", "text", arg="from", value=sender_value, editable=True))
    fields += _mail_addresses(name, args, is_send, known)
    if not is_send:
        fields.append(_field("message_id", "text", value=_text(args.get("message_id"))))
    for key, kind, names in (
        ("subject", "text", ("subject",)),
        ("body", "multiline", ("body", "content", "text", "html", "raw")),
    ):
        value = _text(args.get(key))
        inside = "" if value else _deeper(args, *names)
        if value or is_send:
            editable = is_send and not inside
            fields.append(_field(key, kind, value=value or inside, editable=editable))
    attachments = _attachments(args)
    if attachments:
        items = [{"text": a, "new": False} for a in attachments]
        fields.append(_field("attachments", "people", items=items))
    out: dict[str, Any] = {"irreversible": verb != "trash_message", "fields": fields}
    if is_send:
        out["draft"] = _mail_draft_meta(channel, verb, args, senders)
    return out


def _attachments(args: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for key in _ATTACHMENT_KEYS:
        raw = args.get(key)
        entries = raw if isinstance(raw, list) else [raw] if raw else []
        for entry in entries:
            if isinstance(entry, str) and entry.strip():
                out.append(_clip(os.path.basename(entry.strip()) or entry.strip()))
            elif isinstance(entry, dict):
                label = _text(entry.get("name") or entry.get("filename") or entry.get("path"))
                if label:
                    out.append(_clip(os.path.basename(label) or label))
    return out[:_LIST_ITEMS]


def _calendar(
    name: str, args: dict[str, Any], cwd: str, known: Callable[[str], bool]
) -> dict[str, Any]:
    verb = action_of(args)
    fields: list[dict[str, Any]] = []
    title_key = "summary" if "summary" in args or "title" not in args else "title"
    title = _text(args.get(title_key))
    if title or verb in ("create_event", "update_event"):
        fields.append(_field("title", "text", arg=title_key, value=title, editable=True))
    for key in ("start", "end"):
        if key in args:
            fields.append(_field(key, "time", value=_text(args.get(key)), editable=True))
    attendees = recipients_of(name, args)[:_LIST_ITEMS]
    if attendees:
        given = next((key for key in ("attendees", "guests") if key in args), "")
        fields.append(
            _field(
                "attendees",
                "people",
                arg=given,
                items=[{"text": _clip(p), "new": not known(p)} for p in attendees],
                editable=bool(given) and verb != "delete_event",
            )
        )
    for key in ("location",):
        if _text(args.get(key)):
            fields.append(
                _field(key, "text", value=_text(args.get(key)), editable=verb != "delete_event")
            )
    if "description" in args:
        fields.append(
            _field("description", "multiline", value=_text(args.get("description")), editable=True)
        )
    if verb in ("update_event", "delete_event", "respond_to_event") and _text(args.get("event_id")):
        fields.append(_field("event_id", "text", value=_text(args.get("event_id"))))
    out: dict[str, Any] = {
        "irreversible": verb == "delete_event" or bool(attendees),
        "fields": fields,
        "verb": verb,
    }
    if attendees and verb != "delete_event":
        out["draft"] = {
            "is_draft": True,
            "channel": _channel_of("calendar", bare_tool(name).lower()),
            "senders": [],
            "reply_quote": "",
            "can_save_draft": False,
        }
    return out


def _message(
    name: str, args: dict[str, Any], cwd: str, known: Callable[[str], bool]
) -> dict[str, Any]:
    fields: list[dict[str, Any]] = []
    recipient_arg = _first_present(
        args, ("channel", "to", "chat_id", "recipient", "channel_id", "user_id", "username")
    ) or "to"
    people = _receivers(name, args)
    if people or recipient_arg in args:
        fields.append(
            _field(
                "to",
                "people",
                arg=recipient_arg,
                items=[{"text": _clip(p), "new": not known(p)} for p in people],
                editable=recipient_arg in args,
            )
        )
    key = _first_present(args, ("text", "message", "body", "content")) or "text"
    if key in args or _text(args.get(key)):
        fields.append(
            _field("text", "multiline", arg=key, value=_text(args.get(key)), editable=True)
        )
    elif inside := _deeper(args, "text", "message", "body", "content"):
        fields.append(_field("text", "multiline", value=inside))
    attachments = _attachments(args)
    if attachments:
        fields.append(
            _field("attachments", "people", items=[{"text": a, "new": False} for a in attachments])
        )
    return {
        "irreversible": True,
        "fields": fields,
        "draft": {
            "is_draft": True,
            "channel": _channel_of("message", bare_tool(name).lower()),
            "senders": [],
            "reply_quote": _reply_quote(args),
            "can_save_draft": False,
        },
    }


def _social(
    name: str, args: dict[str, Any], cwd: str, known: Callable[[str], bool]
) -> dict[str, Any]:
    low = bare_tool(name).lower()
    channel = _channel_of("social", low)
    fields: list[dict[str, Any]] = []
    account = _text(
        args.get("from") or args.get("account") or args.get("handle") or args.get("page")
    )
    if account:
        fields.append(_field("from", "text", arg="from", value=account, editable=False))
    title = _text(args.get("title"))
    if title or channel == "youtube_studio":
        fields.append(_field("title", "text", arg="title", value=title, editable=True))
    key = _first_present(args, ("text", "body", "content", "caption")) or "text"
    fields.append(
        _field("text", "multiline", arg=key, value=_text(args.get(key)), editable=True)
    )
    attachments = _attachments(args)
    if attachments:
        fields.append(
            _field("attachments", "people", items=[{"text": a, "new": False} for a in attachments])
        )
    draft: dict[str, Any] = {
        "is_draft": True,
        "channel": channel,
        "senders": [],
        "reply_quote": _reply_quote(args),
        "can_save_draft": False,
    }
    if channel in _SOCIAL_MAX_CHARS:
        draft["max_chars"] = _SOCIAL_MAX_CHARS[channel]
    return {"irreversible": True, "fields": fields, "draft": draft}


def _share(
    name: str, args: dict[str, Any], cwd: str, known: Callable[[str], bool]
) -> dict[str, Any]:
    low = bare_tool(name).lower()
    channel = _channel_of("share", low)
    fields: list[dict[str, Any]] = []
    target = _text(
        next(filter(None, map(args.get, ("file_name", "name", "file_id", "fileId"))), None)
        or _path_of(args)
    )
    if target:
        fields.append(_field("file", "path", value=target, editable=False))
    recipient_arg = _first_present(args, ("email", "to", "recipient", "recipients")) or "email"
    people = _receivers(name, args)
    if people or recipient_arg in args:
        fields.append(
            _field(
                "to",
                "people",
                arg=recipient_arg,
                items=[{"text": _clip(p), "new": not known(p)} for p in people],
                editable=recipient_arg in args,
            )
        )
    role = _text(args.get("role") or args.get("permission") or args.get("access"))
    if role:
        role_arg = "role" if "role" in args else "permission"
        fields.append(_field("role", "text", arg=role_arg, value=role, editable=True))
    msg_key = _first_present(args, ("message", "body", "note"))
    if msg_key:
        fields.append(
            _field(
                "message",
                "multiline",
                arg=msg_key,
                value=_text(args.get(msg_key)),
                editable=True,
            )
        )
    return {
        "irreversible": True,
        "fields": fields,
        "draft": {
            "is_draft": True,
            "channel": channel,
            "senders": [],
            "reply_quote": "",
            "can_save_draft": False,
        },
    }


def _call(
    name: str, args: dict[str, Any], cwd: str, known: Callable[[str], bool]
) -> dict[str, Any]:
    fields: list[dict[str, Any]] = []
    target_arg = (
        _first_present(args, ("contact", "to", "phone", "phone_number", "number", "name"))
        or "contact"
    )
    people = recipients_of(name, args)[:_LIST_ITEMS]
    if not people and _text(args.get(target_arg)):
        people = [_text(args.get(target_arg))]
    if people or target_arg in args:
        fields.append(
            _field(
                "to",
                "people",
                arg=target_arg,
                items=[{"text": _clip(p), "new": not known(p)} for p in people],
                editable=True,
            )
        )
    msg_key = _first_present(args, ("message", "opening", "purpose", "goal")) or "message"
    fields.append(
        _field("message", "multiline", arg=msg_key, value=_text(args.get(msg_key)), editable=True)
    )
    return {
        "irreversible": True,
        "fields": fields,
        "draft": {
            "is_draft": True,
            "channel": "telephony",
            "senders": [],
            "reply_quote": "",
            "can_save_draft": False,
        },
    }


def _path_of(args: dict[str, Any]) -> str:
    nested = args.get("arguments")
    for part in (args, nested) if isinstance(nested, dict) else (args,):
        for key in _PATH_KEYS:
            value = part.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _absolute(path: str, cwd: str) -> str:
    raw = Path(path)
    if not raw.is_absolute() and cwd:
        raw = Path(cwd) / raw
    return os.path.normpath(str(raw))


def _shown(path: str, cwd: str) -> str:
    from .approval_card import display_paths

    return display_paths(path, cwd)


def _file_delete(
    name: str, args: dict[str, Any], cwd: str, known: Callable[[str], bool]
) -> dict[str, Any]:
    path = _path_of(args)
    fields = [_field("path", "path", value=_shown(path, cwd))] if path else []
    if path:
        try:
            full = _absolute(path, cwd)
            if os.path.isfile(full):
                fields.append(_field("size", "text", value=f"{os.path.getsize(full)} B"))
            elif os.path.isdir(full):
                fields.append(_field("folder", "text", value="1"))
        except OSError:
            log.debug("approval preview: could not stat %s", path)
    return {"irreversible": True, "fields": fields}


def _file_write(
    name: str, args: dict[str, Any], cwd: str, known: Callable[[str], bool]
) -> dict[str, Any]:
    path = _path_of(args)
    fields = [_field("path", "path", value=_shown(path, cwd))] if path else []
    preview: dict[str, Any] = {"irreversible": False, "fields": fields}
    low = bare_tool(name).lower()
    try:
        diff = _write_diff(low, args, path, cwd)
    except (OSError, UnicodeError, ValueError, StopIteration, AttributeError) as exc:
        log.debug("approval preview: no diff for %s: %s", path, exc)
        diff = None
    if diff is not None:
        preview["diff"] = diff
        # An overwrite replaces what was there; the diff above is the only record.
        preview["irreversible"] = bool(not diff["creates"] and diff["removed"])
    return preview


def _write_diff(low: str, args: dict[str, Any], path: str, cwd: str) -> dict[str, Any] | None:
    shown = _shown(path, cwd)
    if low in _WRITE_TOOLS:
        new = args.get("content")
        if not isinstance(new, str):
            new = args.get("text") if isinstance(args.get("text"), str) else None
        if new is None or not path:
            return None
        full = _absolute(path, cwd)
        if os.path.isfile(full):
            if os.path.getsize(full) > _DIFF_READ_BYTES:
                return None
            old = Path(full).read_text(encoding="utf-8", errors="replace")
            creates = False
        else:
            old, creates = "", True
        return _diff_lines(shown, old, new, creates)
    if isinstance(args.get("new_source"), str):
        mode = args.get("edit_mode")
        cell = str(args.get("cell_id") or "")
        old = "" if mode == "insert" else _notebook_cell(_absolute(path, cwd), cell)
        return _diff_lines(shown, old, "" if mode == "delete" else args["new_source"], False)
    return _edits_diff(shown, args.get("edits") if "edits" in args else [args])


def _notebook_cell(path: str, cell_id: str) -> str:
    """The source of one cell of a notebook, which an edit of it replaces."""
    if os.path.getsize(path) > _DIFF_READ_BYTES:
        raise ValueError("too large to compare")
    cells = json.loads(Path(path).read_text(encoding="utf-8")).get("cells") or []
    found = next(cell for cell in cells if str(cell.get("id") or "") == cell_id)
    source = found.get("source") or ""
    return source if isinstance(source, str) else "".join(source)


def _edits_diff(shown: str, edits: Any) -> dict[str, Any] | None:
    """One diff of every replacement in an edit call, or ``None`` if one is unreadable."""
    if not isinstance(edits, list) or not edits:
        return None
    parts: list[dict[str, Any]] = []
    for edit in edits:
        old_s = edit.get("old_string") if isinstance(edit, dict) else None
        new_s = edit.get("new_string") if isinstance(edit, dict) else None
        if not isinstance(old_s, str) or not isinstance(new_s, str):
            return None
        parts.append(_diff_lines(shown, old_s, new_s, False))
    lines = [line for part in parts for line in part["lines"]]
    return {
        **parts[0],
        "added": sum(part["added"] for part in parts),
        "removed": sum(part["removed"] for part in parts),
        "truncated": len(lines) > _DIFF_LINES or any(part["truncated"] for part in parts),
        "lines": lines[:_DIFF_LINES],
    }


def _diff_lines(path: str, old: str, new: str, creates: bool) -> dict[str, Any]:
    old_lines, new_lines = old.splitlines(), new.splitlines()
    rows: list[dict[str, str]] = []
    added = removed = 0
    # The first two rows are the file header. A changed line may start like one.
    for line in list(difflib.unified_diff(old_lines, new_lines, lineterm="", n=2))[2:]:
        if line.startswith("@@"):
            rows.append({"op": "@", "text": line})
        elif line.startswith("+"):
            added += 1
            rows.append({"op": "+", "text": line[1:]})
        elif line.startswith("-"):
            removed += 1
            rows.append({"op": "-", "text": line[1:]})
        else:
            rows.append({"op": " ", "text": line[1:]})
    # Masked together: a line of a key file is one only behind its BEGIN line.
    shown = redact_request("\n".join(r["text"] for r in rows[:_DIFF_LINES])).split("\n")
    return {
        "path": path,
        "creates": creates,
        "added": added,
        "removed": removed,
        "truncated": len(rows) > _DIFF_LINES,
        "lines": [_diff_row(r["op"], text) for r, text in zip(rows, shown, strict=False)],
    }


def _diff_row(op: str, text: str) -> dict[str, Any]:
    shown = cap_text(text, _DIFF_LINE_CHARS)
    # Both the app's card and a phone say that the line goes on.
    return {"op": op, "text": shown, **({"cut": True} if shown != text else {})}


def _shell(
    name: str, args: dict[str, Any], cwd: str, known: Callable[[str], bool]
) -> dict[str, Any]:
    from .approval_card import (
        caution_of,
        display_paths,
        folder_of,
        mask_secrets,
        more_than_the_command,
    )

    command = command_of(args)
    folder = folder_of(args, cwd)
    fields = [_field("command", "code")]
    fields[0]["value"] = cap_text(redact_request(command), _FIELD_CHARS)
    if more := more_than_the_command(args):
        # An environment or a sandbox that is off changes what the command does.
        shown = json.dumps(mask_secrets(more), ensure_ascii=False, default=str)
        fields.append(_field("options", "code", value=shown))
    if isinstance(folder, str) and folder.strip():
        fields.append(_field("folder", "path", value=display_paths(folder, cwd)))
    irreversible = caution_of("terminal", command, "") == "irreversible" or (
        hard_limit_for(name, args, recipients_known=lambda _r: True) == "permanent_delete"
    )
    return {"irreversible": irreversible, "fields": fields}


def _payment(
    name: str, args: dict[str, Any], cwd: str, known: Callable[[str], bool]
) -> dict[str, Any]:
    fields: list[dict[str, Any]] = []
    verb = action_of(args)
    if verb:
        fields.append(_field("action", "text", value=verb))
    for key in _PAYMENT_KEYS:
        value = _text(args.get(key))
        if value and not _SECRET_KEYS.search(key):
            fields.append(_field(key, "text", value=value))
    return {"irreversible": True, "fields": fields}


_BUILDERS: Final[dict[str, Callable[..., dict[str, Any]]]] = {
    "mail": _mail,
    "calendar": _calendar,
    "message": _message,
    "social": _social,
    "share": _share,
    "call": _call,
    "file_delete": _file_delete,
    "file_write": _file_write,
    "shell": _shell,
    "payment": _payment,
}


# --------------------------------------------------------------- phone line

_LABELS: Final[dict[str, dict[str, str]]] = {
    "en": {
        "to": "To",
        "new": "new",
        "anyone": "anyone with the link",
        "subject": "Subject",
        "attachments": "attachments",
        "title": "Title",
        "start": "From",
        "end": "to",
        "attendees": "With",
        "delete": "Delete",
        "overwrite": "Overwrite",
        "create": "Create",
        "run": "Run",
        "in": "in",
        "cannot_undo": "cannot be undone",
        "message": "Message",
        "post": "Post",
        "share": "Share",
        "call": "Call",
        "pay": "Pay",
        "lines": "lines",
    },
    "de": {
        "to": "An",  # i18n-allow
        "new": "neu",  # i18n-allow
        "anyone": "alle mit dem Link",  # i18n-allow
        "subject": "Betreff",  # i18n-allow
        "attachments": "Anhänge",  # i18n-allow
        "title": "Titel",  # i18n-allow
        "start": "Von",  # i18n-allow
        "end": "bis",  # i18n-allow
        "attendees": "Mit",  # i18n-allow
        "delete": "Löschen",  # i18n-allow
        "overwrite": "Überschreiben",  # i18n-allow
        "create": "Anlegen",  # i18n-allow
        "run": "Ausführen",  # i18n-allow
        "in": "in",  # i18n-allow
        "cannot_undo": "nicht rückgängig zu machen",  # i18n-allow
        "message": "Nachricht",  # i18n-allow
        "post": "Beitrag",  # i18n-allow
        "share": "Freigeben",  # i18n-allow
        "call": "Anrufen",  # i18n-allow
        "pay": "Zahlen",  # i18n-allow
        "lines": "Zeilen",  # i18n-allow
    },
    "es": {
        "to": "Para",
        "new": "nuevo",
        "anyone": "cualquiera con el enlace",
        "subject": "Asunto",
        "attachments": "adjuntos",
        "title": "Título",
        "start": "Desde",
        "end": "hasta",
        "attendees": "Con",
        "delete": "Borrar",
        "overwrite": "Sobrescribir",
        "create": "Crear",
        "run": "Ejecutar",
        "in": "en",
        "cannot_undo": "no se puede deshacer",
        "message": "Mensaje",
        "post": "Publicación",
        "share": "Compartir",
        "call": "Llamar",
        "pay": "Pagar",
        "lines": "líneas",
    },
    "pt": {
        "to": "Para",
        "new": "novo",
        "anyone": "qualquer pessoa com o link",
        "subject": "Assunto",
        "attachments": "anexos",
        "title": "Título",
        "start": "De",
        "end": "até",
        "attendees": "Com",
        "delete": "Apagar",
        "overwrite": "Substituir",
        "create": "Criar",
        "run": "Executar",
        "in": "em",
        "cannot_undo": "não pode ser desfeito",
        "message": "Mensagem",
        "post": "Publicação",
        "share": "Partilhar",
        "call": "Ligar",
        "pay": "Pagar",
        "lines": "linhas",
    },
}
_COMPACT_BODY: Final[int] = 90


def _fields(preview: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {f["key"]: f for f in preview.get("fields", [])}


def _people_text(field: dict[str, Any] | None, words: dict[str, str]) -> str:
    if not field:
        return ""
    named = [
        (words["anyone"] if item["text"] == ANYONE else item["text"], item.get("new"))
        for item in field.get("items", [])
    ]
    return ", ".join(f"{text} ({words['new']})" if new else text for text, new in named)


def _one_line(text: str, limit: int) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def _compact_mail(fields: dict[str, dict[str, Any]], words: dict[str, str]) -> list[str]:
    parts = [f"{words['to']}: {_people_text(fields.get('to'), words)}"]
    if fields.get("subject", {}).get("value"):
        parts.append(f"{words['subject']}: {_one_line(fields['subject']['value'], 80)}")
    if fields.get("body", {}).get("value"):
        parts.append(f'"{_one_line(fields["body"]["value"], _COMPACT_BODY)}"')
    if fields.get("attachments"):
        parts.append(f"{len(fields['attachments']['items'])} {words['attachments']}")
    return parts


def _compact_calendar(fields: dict[str, dict[str, Any]], words: dict[str, str]) -> list[str]:
    parts: list[str] = []
    if fields.get("title"):
        parts.append(_one_line(fields["title"].get("value", ""), 80))
    end_txt = f"{words['end']} {fields['end']['value']}" if fields.get("end") else ""
    when = " ".join(x for x in (fields.get("start", {}).get("value", ""), end_txt) if x)
    if when:
        parts.append(when)
    if fields.get("attendees"):
        parts.append(f"{words['attendees']}: {_people_text(fields['attendees'], words)}")
    return parts


def _compact_social(fields: dict[str, dict[str, Any]], words: dict[str, str]) -> list[str]:
    parts: list[str] = []
    if fields.get("title", {}).get("value"):
        parts.append(_one_line(fields["title"]["value"], 80))
    if fields.get("text", {}).get("value"):
        parts.append(f'{words["post"]}: "{_one_line(fields["text"]["value"], _COMPACT_BODY)}"')
    return parts


def _compact_payment(fields: dict[str, dict[str, Any]], words: dict[str, str]) -> list[str]:
    amount = " ".join(
        x
        for x in (fields.get("amount", {}).get("value"), fields.get("currency", {}).get("value"))
        if x
    )
    payee = next(
        (fields[k]["value"] for k in ("payee", "recipient", "to", "merchant") if k in fields), ""
    )
    return [x for x in (words["pay"] + (f": {amount}" if amount else ""), payee) if x]


def _compact_parts(
    preview: dict[str, Any], fields: dict[str, dict[str, Any]], words: dict[str, str]
) -> list[str]:
    klass = preview.get("class")
    if klass == "mail":
        return _compact_mail(fields, words)
    if klass == "calendar":
        return _compact_calendar(fields, words)
    if klass == "social":
        return _compact_social(fields, words)
    if klass == "payment":
        return _compact_payment(fields, words)
    if klass == "message":
        out = [f"{words['to']}: {_people_text(fields.get('to'), words)}"]
        if fields.get("text"):
            out.append(f'"{_one_line(fields["text"].get("value", ""), _COMPACT_BODY)}"')
        return out
    if klass == "share":
        out = []
        if fields.get("file", {}).get("value"):
            out.append(f"{words['share']}: {fields['file']['value']}")
        if fields.get("to"):
            out.append(f"{words['to']}: {_people_text(fields.get('to'), words)}")
        return out
    if klass == "call":
        out = [f"{words['call']}: {_people_text(fields.get('to'), words)}"]
        if fields.get("message", {}).get("value"):
            out.append(f'"{_one_line(fields["message"]["value"], _COMPACT_BODY)}"')
        return out
    if klass == "file_delete":
        return [f"{words['delete']}: {fields.get('path', {}).get('value', '')}"]
    if klass == "file_write":
        diff = preview.get("diff") or {}
        verb = words["create"] if diff.get("creates") else words["overwrite"]
        out = [f"{verb}: {fields.get('path', {}).get('value', '')}"]
        if diff:
            out.append(f"+{diff.get('added', 0)} -{diff.get('removed', 0)} {words['lines']}")
        return out
    if klass == "shell":
        out = [f"{words['run']}: {_one_line(fields.get('command', {}).get('value', ''), 140)}"]
        if fields.get("options"):
            out.append(_one_line(fields["options"]["value"], 140))
        if fields.get("folder"):
            out.append(f"{words['in']} {fields['folder']['value']}")
        return out
    return []


def undo_note(preview: dict[str, Any], lang: str = "en") -> str:
    """`` (cannot be undone)`` behind the line of an action that cannot, else nothing."""
    from dodaios.i18n.locales import phrase_locale

    words = _LABELS.get(phrase_locale(lang)) or _LABELS["en"]
    return f" ({words['cannot_undo']})" if preview.get("irreversible") else ""


def compact_line(preview: dict[str, Any], lang: str = "en") -> str:
    """The essentials of ``preview`` on one short line, for a phone channel."""
    from dodaios.i18n.locales import phrase_locale

    words = _LABELS.get(phrase_locale(lang)) or _LABELS["en"]
    parts = _compact_parts(preview, _fields(preview), words)
    line = " | ".join(p for p in parts if p.strip())
    if line:
        line += undo_note(preview, lang)
    return line[:400]


# ------------------------------------------------------------------- editing


def editable_keys(name: str, args: dict[str, Any]) -> dict[str, str]:
    """``{field key: argument name}`` the person may edit on this call (server-side truth)."""
    if is_plan_tool(name):
        # A finished plan is the person's to change before it is built (plan_review.py).
        return {"plan": "plan"} if isinstance(args.get("plan"), str) else {}
    preview = build_preview(name, args, recipients_known=lambda _r: True)
    if preview is None:
        return {}
    allowed = {f["key"]: f["arg"] for f in preview["fields"] if f.get("editable")}
    # Outbound mail drafts always allow editing From/To/Cc/Bcc even when the
    # original call left them empty (e.g. clicking "+ Bcc" or picking a sender).
    if preview.get("class") == "mail" and (preview.get("draft") or {}).get("is_draft"):
        fixed = {f["key"] for f in preview["fields"] if not f.get("editable")}
        for key in ("from", "to", "cc", "bcc", "subject", "body"):
            if key not in fixed:
                allowed.setdefault(key, key)
    return allowed


def _valid_time(value: str) -> bool:
    text = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            datetime.strptime(text, "%Y-%m-%d")
            return True
        except ValueError:  # not a real calendar date
            return False
    try:
        datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:  # not an ISO date-time
        return False
    return "T" in text


class EditRejected(ValueError):
    """An inline edit the card may not apply (the person is told why)."""


def _raw_field_text(args: dict[str, Any], arg: str) -> str:
    raw = args.get(arg)
    if isinstance(raw, (list, tuple)):
        return ", ".join(_people(raw))
    return _text(raw)


def _refuse_marker(key: str, before: str, after: str) -> None:
    """The edit box is filled with the masked text: its marker must not be sent as text."""
    if "<redacted:" in after and "<redacted:" not in before:
        raise EditRejected(f"{key} still shows a hidden key; write the key itself or remove it")


def apply_edits(
    name: str, args: dict[str, Any], edits: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, dict[str, str]]]:
    """``(new_args, changed)`` for the person's inline edits.

    ``edits`` maps a preview field key to its new text. Only fields the call's
    own preview marks editable are accepted; anything else raises
    :class:`EditRejected` rather than being ignored, so a stale or forged card
    never quietly runs something the person did not see. ``changed`` lists
    ``{key: {"before", "after"}}`` for fields whose text actually changed (an
    edit equal to the original is dropped).
    """
    allowed = editable_keys(name, args)
    klass = class_of(name, args)
    new_args = dict(args)
    changed: dict[str, dict[str, str]] = {}
    for key, value in (edits or {}).items():
        field_key = str(key)
        arg = allowed.get(field_key)
        if arg is None:
            raise EditRejected(f"{key} cannot be edited on this action")
        if not isinstance(value, str):
            raise EditRejected(f"{key} must be text")
        if len(value) > EDIT_CHARS:
            raise EditRejected(f"{key} is too long")
        if field_key in _SINGLE_LINE_KEYS and ("\r" in value or "\n" in value):
            raise EditRejected(f"{key} must be a single line")
        if field_key in _TIME_KEYS and not _valid_time(value):
            raise EditRejected(f"{key} is not a valid date or time")
        if klass == "mail" and field_key == "to" and not value.strip():
            raise EditRejected("recipient 'to' cannot be empty")
        before = _raw_field_text(args, arg)
        normalized = value.strip() if field_key in _SINGLE_LINE_KEYS else value
        if normalized == before:
            continue
        _refuse_marker(field_key, before, normalized)
        if isinstance(args.get(arg), list):
            new_args[arg] = [p.strip() for p in re.split(r"[,;]+", normalized) if p.strip()]
        else:
            new_args[arg] = normalized
        changed[field_key] = {"before": before[:2000], "after": normalized[:2000]}
    return new_args, changed


def edits_note(changed: dict[str, dict[str, str]]) -> str:
    """What the agent is told when the person edited the action before approving."""
    if not changed:
        return ""
    saved_draft = "_saved_as_draft" in changed
    lines = [
        f"- {key}: {_one_line(v['before'], 160)!r} -> {_one_line(v['after'], 160)!r}"
        for key, v in changed.items()
        if not key.startswith("_")
    ]
    if saved_draft:
        head = "The person saved this message as a draft instead of sending it."
        return head + ("\nEdits made before saving:\n" + "\n".join(lines) if lines else "")
    if not lines:
        return ""
    return (
        "The person edited this action before approving it. It ran with their version, "
        "not yours:\n" + "\n".join(lines)
    )


__all__ = [
    "DRAFT_CLASSES",
    "EDITABLE",
    "EDIT_CHARS",
    "PREVIEW_CLASSES",
    "EditRejected",
    "apply_edits",
    "build_preview",
    "class_of",
    "compact_line",
    "connected_mail_senders",
    "edits_note",
    "editable_keys",
    "undo_note",
]
