"""Standalone inline outbound draft cards (``jarvis-draft``) for every runner.

When the person asks to draft or write an outbound email, message, social post,
calendar invite with guests, external file share or phone call opener — or when
a runner prepares an outbound communication without calling a gated send tool
directly — the agent ends its reply with one fenced ``jarvis-draft`` JSON block.

The frontend hides the raw fence (``draftFence.ts``, pinned by a parity test)
and reuses the editor from live outbound tool approvals. Coding threads offer
local copying only. Where supported, Send / Save as draft validates edits through
:mod:`dodaios.agent_chat.approval_preview` and :mod:`dodaios.trust.hooks`
before executing directly through the connected native tool (or dispatching an
approved follow-up turn for MCP/CLI-only channels).
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final
from uuid import uuid4

from dodaios.agent_chat.approval_preview import (
    DRAFT_CLASSES,
    build_preview,
    connected_mail_senders,
)
from dodaios.core.protocols import ExecutionContext
from dodaios.trust.hooks import before_execute

log = logging.getLogger(__name__)

#: The fence language of an end-of-turn outbound draft block. The frontend hides
#: these blocks from the rendered reply (``DRAFT_FENCE`` in
#: ``src/components/agentchat/draftFence.ts``) — a parity test keeps both equal.
DRAFT_FENCE: Final[str] = "jarvis-draft"

#: Actions accepted by ``POST /sessions/{id}/drafts/{draft_id}``.
DRAFT_ACTIONS: Final[tuple[str, ...]] = ("send", "save_draft", "discard")

#: Prompt guide appended for all runners so explicit draft requests open the
#: inline editable Draft Card instead of a plain text block or silent mail draft.
#: Single-line with no double quotes or percent signs so Windows CLI argv never breaks it.
DRAFT_PROTOCOL: Final[str] = (
    "Outbound drafts: whenever the person asks you to draft, write, reply to, or prepare an "
    "email, message, social post, calendar invite with attendees, external file share, or "
    "outbound phone call — or whenever you propose an outgoing message for them to review — "
    "do NOT call create_draft in Gmail or Outlook (unless they explicitly asked to save "
    "straight to their mail drafts folder without reviewing in chat) and do not paste the "
    "full message as plain text. End your reply with one fenced "
    f"`{DRAFT_FENCE}` JSON block instead. "
    "Use keys kind (mail, message, social, calendar, share, or call), channel "
    "(gmail, outlook, agentmail, slack, discord, teams, telegram, whatsapp, x, "
    "linkedin, meta, google_calendar, google_drive, or telephony), plus the relevant "
    "fields (from, to, cc, bcc, subject, thread_id, in_reply_to, references, reply_quote, "
    "body for mail; to, text, reply_quote for message; title, text for social; title, start, "
    "end, attendees, location, description for calendar; file, to, role, message for share; "
    "to, message for call). The chat shows an editable draft. In coding threads the "
    "person can copy the draft, but the card cannot send, publish or save it to an "
    "account. Keep any prose above the fence to one short line."
)

#: Per-message standing line for the Lead and Society chats (``dodaios_harness``),
#: riding beside every turn so long resumed conversations still open inline Draft Cards
#: instead of creating silent remote drafts or pasting plain prose.
DRAFT_CARD_LINE: Final[str] = (
    "\nWhen drafting, writing, replying to, or preparing an outgoing email, message, "
    "social post, calendar invite with guests, external file share, or call for the person "
    "to review, do NOT call create_draft in Gmail/Outlook (unless they explicitly asked "
    "to save straight to their mail drafts folder) and do not paste the full message as "
    "prose: end your reply with one fenced "
    f"`{DRAFT_FENCE}` JSON block (kind, channel, plus fields such as from, to, cc, bcc, "
    "subject, thread_id, in_reply_to, references, reply_quote, body for mail; to, text "
    "for message; title, text for social; title, start, end, attendees, location, "
    "description for calendar; file, to, role, message for share; to, message for call) "
    "so the chat draws the inline editable Draft Card with Discard, Send, and "
    "Save-as-draft buttons, and keep prose above the fence to one short line."
)

#: Beside the two texts above in a chat in Bypass, where nothing asks and no draft waits.
#: Single-line like :data:`DRAFT_PROTOCOL`.
BYPASS_RULE: Final[str] = (
    "This chat is in Bypass permissions, so nothing asks. What the person tells you to send, "
    "reply to, post, pay, book or delete you do at once, without a draft card and without "
    "asking whether you may. A draft card is only for a draft they ask for or a text they "
    "want to see first."
)


def bypass_rule(session: Any) -> str:
    """:data:`BYPASS_RULE` for a turn of a chat in Bypass, ``""`` for any other and for work
    that Bypass does not answer for."""
    from dodaios.agent_chat.service import in_bypass
    from dodaios.safety.bypass import bypass_counts

    return BYPASS_RULE if in_bypass(session) and bypass_counts() else ""


#: Prefix of :func:`dispatch_prompt` so a follow-up execution turn never re-opens a card.
_DISPATCH_PREFIX: Final[str] = "The person confirmed the "

_APPEND_FLAG: Final[str] = "--append-system-prompt"

_FENCE_RE: Final[re.Pattern[str]] = re.compile(
    r"```[ \t]*" + re.escape(DRAFT_FENCE) + r"[ \t]*\r?\n(?P<body>.*?)\r?\n?```",
    re.DOTALL,
)

#: Default canonical tool name per (kind, channel) so preview/edit/trust rules stay unified.
_CHANNEL_TOOL: Final[dict[str, str]] = {
    "gmail": "gmail",
    "outlook": "outlook",
    "agentmail": "agentmail",
    "mail": "gmail",
    "slack": "slack",
    "discord": "discord",
    "teams": "teams",
    "telegram": "telegram",
    "whatsapp": "whatsapp",
    "message": "message",
    "x": "x",
    "twitter": "x",
    "linkedin": "linkedin",
    "meta": "meta",
    "facebook": "meta",
    "instagram": "meta",
    "buffer": "buffer",
    "youtube_studio": "youtube_studio",
    "social": "social",
    "google_calendar": "google_calendar",
    "cal_com": "cal_com",
    "calendar": "google_calendar",
    "google_drive": "google_drive",
    "onedrive": "onedrive",
    "dropbox": "dropbox",
    "notion": "notion",
    "share": "google_drive",
    "telephony": "call-contact",
    "call": "call-contact",
}

_KIND_DEFAULT_CHANNEL: Final[dict[str, str]] = {
    "mail": "gmail",
    "message": "slack",
    "social": "x",
    "calendar": "google_calendar",
    "share": "google_drive",
    "call": "telephony",
}

_KIND_DEFAULT_ACTION: Final[dict[str, str]] = {
    "mail": "send_message",
    "message": "post_message",
    "social": "create_post",
    "calendar": "create_event",
    "share": "share_file",
    "call": "place_call",
}


@dataclass(frozen=True, slots=True)
class DraftSpec:
    """A parsed, validated outbound draft ready to emit as ``draft_required``."""

    kind: str
    channel: str
    tool_name: str
    args: dict[str, Any]
    summary: str
    preview: dict[str, Any]
    hard_limit: str
    checks: list[dict[str, str]]

    def to_event_payload(
        self, turn_id: str, draft_id: str, *, copy_only: bool = False
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "turn_id": turn_id,
            "draft_id": draft_id,
            "kind": self.kind,
            "channel": self.channel,
            "tool_name": self.tool_name,
            "input": self.args,
            "summary": self.summary,
            "preview": self.preview,
        }
        if copy_only:
            payload["copy_only"] = True
            payload["preview"] = {
                **self.preview,
                "draft": {**self.preview["draft"], "can_save_draft": False, "senders": []},
            }
        if self.hard_limit:
            payload["hard_limit"] = self.hard_limit
        if self.checks:
            payload["checks"] = self.checks
        return payload


@dataclass(frozen=True, slots=True)
class OpenDraft:
    """An open standalone draft card reconstructed from the session event log."""

    draft_id: str
    turn_id: str
    kind: str
    channel: str
    tool_name: str
    args: dict[str, Any]
    summary: str
    preview: dict[str, Any]


def tell_claude_code(argv: list[str], session: Any) -> None:
    """Append :data:`DRAFT_PROTOCOL`, and in Bypass :data:`BYPASS_RULE`, to a CLI session's
    system prompt, in place."""
    if "--append-system-prompt-file" in argv:
        return
    guide = " ".join(filter(None, (DRAFT_PROTOCOL, bypass_rule(session))))
    if _APPEND_FLAG in argv:
        at = argv.index(_APPEND_FLAG) + 1
        if at < len(argv) and DRAFT_PROTOCOL not in argv[at]:
            argv[at] = f"{argv[at]} {guide}"
        return
    argv += [_APPEND_FLAG, guide]


def _str(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (list, tuple)):
        return ", ".join(str(x).strip() for x in value if str(x).strip())
    return ""


def _body(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _normalize_kind(raw_kind: str, raw_channel: str, data: dict[str, Any]) -> str:
    kind = raw_kind.strip().lower()
    if kind in ("email", "e-mail"):
        return "mail"
    if kind in ("post", "tweet"):
        return "social"
    if kind in ("invite", "event", "meeting"):
        return "calendar"
    if kind in ("phone", "phone_call"):
        return "call"
    if kind in DRAFT_CLASSES:
        return kind
    chan = raw_channel.strip().lower()
    if chan in ("gmail", "outlook", "agentmail"):
        return "mail"
    if chan in ("slack", "discord", "teams", "telegram", "whatsapp"):
        return "message"
    if chan in (
        "x",
        "twitter",
        "linkedin",
        "meta",
        "facebook",
        "instagram",
        "buffer",
        "youtube_studio",
    ):
        return "social"
    if chan in ("google_calendar", "cal_com"):
        return "calendar"
    if chan in ("google_drive", "onedrive", "dropbox", "notion"):
        return "share"
    if chan in ("telephony", "twilio"):
        return "call"
    if "subject" in data or "cc" in data or "bcc" in data:
        return "mail"
    return ""


def _args_mail(channel: str, data: dict[str, Any]) -> dict[str, Any]:
    args: dict[str, Any] = {"action": "send_mail" if channel == "outlook" else "send_message"}
    for key in ("from", "to", "cc", "bcc", "subject", "thread_id", "in_reply_to", "references"):
        val = _str(data.get(key))
        if val or key in ("to", "cc", "subject"):
            args[key] = val
    args["body"] = _body(data.get("body") if "body" in data else data.get("text"))
    quote = _str(data.get("reply_quote") or data.get("quoted_text"))
    if quote:
        args["reply_quote"] = quote
    return args


def _args_message(channel: str, data: dict[str, Any]) -> dict[str, Any]:
    args: dict[str, Any] = {"action": "post_message"}
    target = _str(data.get("channel_target") or data.get("to") or data.get("recipient"))
    args["channel" if channel == "slack" else "to"] = target
    raw_text = data.get("text") if "text" in data else (data.get("body") or data.get("message"))
    args["text"] = _body(raw_text)
    quote = _str(data.get("reply_quote") or data.get("quoted_text"))
    if quote:
        args["reply_quote"] = quote
    thread_ts = _str(data.get("thread_ts") or data.get("thread_id"))
    if thread_ts:
        args["thread_ts"] = thread_ts
    return args


def _args_social(_channel: str, data: dict[str, Any]) -> dict[str, Any]:
    args: dict[str, Any] = {"action": "create_post"}
    sender = _str(data.get("from") or data.get("account") or data.get("handle"))
    if sender:
        args["from"] = sender
    title = _str(data.get("title") or data.get("subject"))
    if title:
        args["title"] = title
    raw_text = data.get("text") if "text" in data else (data.get("body") or data.get("content"))
    args["text"] = _body(raw_text)
    quote = _str(data.get("reply_quote") or data.get("quoted_text"))
    if quote:
        args["reply_quote"] = quote
    return args


def _args_calendar(_channel: str, data: dict[str, Any]) -> dict[str, Any]:
    args: dict[str, Any] = {
        "action": "create_event",
        "summary": _str(data.get("summary") or data.get("title") or data.get("subject")),
    }
    for key in ("start", "end", "location"):
        val = _str(data.get(key))
        if val:
            args[key] = val
    attendees = data.get("attendees") or data.get("guests") or data.get("to")
    if isinstance(attendees, list):
        args["attendees"] = [str(a).strip() for a in attendees if str(a).strip()]
    elif isinstance(attendees, str) and attendees.strip():
        args["attendees"] = [p.strip() for p in re.split(r"[,;\n]+", attendees) if p.strip()]
    desc = _body(data.get("description") if "description" in data else data.get("body"))
    if desc:
        args["description"] = desc
    return args


def _args_share(_channel: str, data: dict[str, Any]) -> dict[str, Any]:
    args: dict[str, Any] = {"action": "share_file"}
    target_file = _str(
        data.get("file") or data.get("file_name") or data.get("path") or data.get("name")
    )
    if target_file:
        args["file_name"] = target_file
    recipient = _str(data.get("to") or data.get("email") or data.get("recipient"))
    if recipient:
        args["email"] = recipient
    role = _str(data.get("role") or data.get("permission") or data.get("access"))
    if role:
        args["role"] = role
    msg = _body(data.get("message") if "message" in data else data.get("body"))
    if msg:
        args["message"] = msg
    return args


def _args_call(_channel: str, data: dict[str, Any]) -> dict[str, Any]:
    args: dict[str, Any] = {"action": "place_call"}
    target = _str(
        data.get("to") or data.get("contact") or data.get("phone") or data.get("phone_number")
    )
    if target:
        args["contact"] = target
    raw = data.get("message") if "message" in data else (data.get("opening") or data.get("body"))
    args["message"] = _body(raw)
    return args


_ARG_BUILDERS: Final[dict[str, Any]] = {
    "mail": _args_mail,
    "message": _args_message,
    "social": _args_social,
    "calendar": _args_calendar,
    "share": _args_share,
    "call": _args_call,
}


def _build_args(kind: str, channel: str, data: dict[str, Any]) -> dict[str, Any]:
    args: dict[str, Any] = _ARG_BUILDERS[kind](channel, data)
    attachments = data.get("attachments")
    if isinstance(attachments, list) and attachments:
        args["attachments"] = attachments[:50]
    return args


def _has_content(kind: str, args: dict[str, Any]) -> bool:
    checks: dict[str, tuple[str, ...]] = {
        "mail": ("to", "subject", "body"),
        "message": ("to", "channel", "text"),
        "social": ("text", "title"),
        "calendar": ("summary", "attendees", "start"),
        "share": ("file_name", "email"),
        "call": ("contact", "message"),
    }
    return any(bool(args.get(key)) for key in checks.get(kind, ()))


def _finalize_draft_preview(
    tool_name: str, kind: str, channel: str, args: dict[str, Any]
) -> dict[str, Any] | None:
    preview = build_preview(tool_name, args)
    if preview is None:
        return None
    draft_meta = dict(preview.get("draft") or {})
    draft_meta["is_draft"] = True
    draft_meta["channel"] = channel
    if kind == "mail":
        senders = connected_mail_senders(_str(args.get("from")))
        if senders:
            draft_meta["senders"] = senders
        draft_meta["can_save_draft"] = channel in ("gmail", "outlook", "mail")
    preview["draft"] = draft_meta
    return preview


def _draft_summary(kind: str, args: dict[str, Any], preview: dict[str, Any]) -> str:
    return (
        _str(args.get("subject"))
        or _str(args.get("summary"))
        or _str(args.get("to") or args.get("channel") or args.get("contact"))
        or preview.get("compact", "")[:140]
        or kind
    )[:200]


def strip_draft_blocks(text: str) -> str:
    """Return ``text`` with every fenced ``jarvis-draft`` block removed."""
    if not text or DRAFT_FENCE not in text:
        return text or ""
    return _FENCE_RE.sub("", text).strip()


def _spec_from_payload(payload: dict[str, Any]) -> DraftSpec | None:
    raw_channel = _str(payload.get("channel")).lower()
    kind = _normalize_kind(_str(payload.get("kind") or payload.get("type")), raw_channel, payload)
    if not kind:
        return None
    channel = raw_channel or _KIND_DEFAULT_CHANNEL[kind]
    tool_name = _CHANNEL_TOOL.get(channel) or _CHANNEL_TOOL.get(kind, kind)
    args = _build_args(kind, channel, payload)
    if not _has_content(kind, args):
        return None
    preview = _finalize_draft_preview(tool_name, kind, channel, args)
    if preview is None:
        return None
    verdict = before_execute(tool_name, args)
    return DraftSpec(
        kind=kind,
        channel=channel,
        tool_name=tool_name,
        args=args,
        summary=_draft_summary(kind, args, preview),
        preview=preview,
        hard_limit=verdict.hard_limit,
        checks=[f.to_dict() for f in verdict.findings],
    )


def parse_draft_block(text: str) -> DraftSpec | None:
    """Parse the reply's last ``jarvis-draft`` block into a :class:`DraftSpec`, or ``None``.

    Malformed JSON or unsupported payloads return ``None`` so the reply falls
    back cleanly without crashing.
    """
    matches = list(_FENCE_RE.finditer(text or ""))
    if not matches:
        return None
    try:
        payload = json.loads(matches[-1].group("body"))
    except ValueError:  # malformed fence stays plain model text, not a draft card
        return None
    if not isinstance(payload, dict):
        return None
    return _spec_from_payload(payload)


def _bare_tool_name(raw: str) -> str:
    name = (raw or "").strip().lower()
    if "__" in name:
        name = name.rsplit("__", 1)[-1]
    if "/" in name:
        name = name.rsplit("/", 1)[-1]
    for prefix in ("mcp_dodaios_", "mcp_jarvis_", "dodaios_", "jarvis_"):
        if name.startswith(prefix) and len(name) > len(prefix):
            return name[len(prefix) :]
    return name


def _as_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:  # malformed MCP JSON string yields an empty argument map
            return {}
        return dict(parsed) if isinstance(parsed, dict) else {}
    return {}


def _unwrap_tool_call(name: str, raw_input: Any) -> tuple[str, dict[str, Any]]:
    """Extract ``(bare_tool_name, args_dict)`` from direct or MCP-wrapped tool calls."""
    args = dict(raw_input) if isinstance(raw_input, dict) else {}
    low = (name or "").strip().lower()
    if low == "call_mcp_tool":
        tool = str(args.get("ToolName") or args.get("tool_name") or "")
        inner = args.get("Arguments") if "Arguments" in args else args.get("arguments")
        return _bare_tool_name(tool), _as_dict(inner)
    if low == "use_tool":
        tool = str(args.get("name") or args.get("tool") or "")
        inner = args.get("arguments") if "arguments" in args else args.get("input")
        return _bare_tool_name(tool), _as_dict(inner)
    return _bare_tool_name(low), args


def _graph_recipients(raw: Any) -> str:
    if not isinstance(raw, list):
        return _str(raw)
    out: list[str] = []
    for item in raw:
        if isinstance(item, dict):
            addr = (item.get("emailAddress") or {}).get("address") or item.get("address")
            if isinstance(addr, str) and addr.strip():
                out.append(addr.strip())
        elif isinstance(item, str) and item.strip():
            out.append(item.strip())
    return ", ".join(out)


def _mail_payload_from_create_draft(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    """Normalize a ``gmail``/``outlook`` ``create_draft`` call into a draft payload."""
    payload: dict[str, Any] = {"kind": "mail", "channel": tool}
    raw_body = args.get("body")
    if tool == "outlook" and isinstance(raw_body, dict):
        payload["subject"] = _str(raw_body.get("subject"))
        payload["to"] = _graph_recipients(raw_body.get("toRecipients"))
        payload["cc"] = _graph_recipients(raw_body.get("ccRecipients"))
        payload["bcc"] = _graph_recipients(raw_body.get("bccRecipients"))
        content = raw_body.get("body")
        payload["body"] = (
            _body(content.get("content")) if isinstance(content, dict) else _body(content)
        )
        return payload
    for key in (
        "from",
        "to",
        "cc",
        "bcc",
        "subject",
        "thread_id",
        "in_reply_to",
        "references",
        "reply_quote",
    ):
        if key in args and args[key]:
            payload[key] = args[key]
    if "body" in args:
        payload["body"] = _body(args.get("body"))
    return payload


def _turn_is_draft_dispatch(events: Sequence[dict[str, Any]], turn_id: str) -> bool:
    """True when ``turn_id`` was triggered by confirming a prior draft card."""
    last_user = ""
    for event in events:
        kind = event.get("kind")
        payload = event.get("payload") or {}
        if kind == "user_message":
            last_user = str(payload.get("text") or "")
        elif kind == "turn_started" and str(payload.get("turn_id") or "") == turn_id:
            return last_user.startswith(_DISPATCH_PREFIX)
    return False


def draft_from_tool_calls(events: Sequence[dict[str, Any]], turn_id: str) -> DraftSpec | None:
    """Fallback: promote an uncarded ``create_draft`` mail tool call into a Draft Card.

    If a model still calls ``gmail(action='create_draft', ...)`` or
    ``outlook(action='create_draft', ...)`` without emitting a ``jarvis-draft``
    block (and the turn did not already open an outbound approval card or run as
    a confirmed draft-dispatch turn), turn its last successful ``create_draft``
    call into the same inline editable Draft Card so the person can review,
    edit, discard, or send right in chat.
    """
    if _turn_is_draft_dispatch(events, turn_id):
        return None
    failed_ids: set[str] = set()
    calls: list[tuple[str, str, dict[str, Any]]] = []
    for event in events:
        payload = event.get("payload") or {}
        if str(payload.get("turn_id") or "") != turn_id:
            continue
        kind = event.get("kind")
        if kind == "approval_required":
            preview = payload.get("preview")
            if isinstance(preview, dict) and (preview.get("draft") or {}).get("is_draft"):
                return None
        elif kind == "tool_result" and payload.get("is_error"):
            cid = str(payload.get("call_id") or "")
            if cid:
                failed_ids.add(cid)
        elif kind == "tool_call":
            cid = str(payload.get("call_id") or "")
            tool, args = _unwrap_tool_call(str(payload.get("name") or ""), payload.get("input"))
            calls.append((cid, tool, args))
    return _last_mail_draft(calls, failed_ids)


def _last_mail_draft(
    calls: list[tuple[str, str, dict[str, Any]]], failed_ids: set[str]
) -> DraftSpec | None:
    for cid, tool, args in reversed(calls):
        if cid and cid in failed_ids:
            continue
        if tool not in ("gmail", "outlook"):
            continue
        if str(args.get("action") or "").strip().lower() != "create_draft":
            continue
        if "<redacted:" in json.dumps(args, default=str):
            return None  # the event has a key masked, and the card would send the marker
        spec = _spec_from_payload(_mail_payload_from_create_draft(tool, args))
        if spec is not None:
            return spec
    return None


def open_draft_ids(events: Sequence[dict[str, Any]]) -> list[str]:
    """Every standalone ``draft_required`` still open in ``events`` (oldest first)."""
    opened: list[str] = []
    closed: set[str] = set()
    for event in events:
        kind = event.get("kind")
        payload = event.get("payload") or {}
        did = str(payload.get("draft_id") or "")
        if not did:
            continue
        if kind == "draft_required":
            if did not in opened:
                opened.append(did)
        elif kind == "draft_resolved":
            closed.add(did)
    return [did for did in opened if did not in closed]


def open_draft(events: Sequence[dict[str, Any]], draft_id: str) -> OpenDraft | None:
    """Reconstruct an open standalone draft card from ``events``, or ``None`` if closed."""
    found: OpenDraft | None = None
    for event in events:
        kind = event.get("kind")
        payload = event.get("payload") or {}
        if str(payload.get("draft_id") or "") != draft_id:
            continue
        if kind == "draft_required":
            raw_args = payload.get("input")
            raw_preview = payload.get("preview")
            found = OpenDraft(
                draft_id=draft_id,
                turn_id=str(payload.get("turn_id") or ""),
                kind=str(payload.get("kind") or ""),
                channel=str(payload.get("channel") or ""),
                tool_name=str(payload.get("tool_name") or ""),
                args=dict(raw_args) if isinstance(raw_args, dict) else {},
                summary=str(payload.get("summary") or ""),
                preview=dict(raw_preview) if isinstance(raw_preview, dict) else {},
            )
        elif kind == "draft_resolved":
            return None
    return found


def resolve_target_tool(
    tool_name: str, preview: dict[str, Any], args: dict[str, Any]
) -> str:
    """Resolve the execution tool when the person switched sender accounts in the draft."""
    chosen = _str(args.get("from")).lower()
    if not chosen:
        return tool_name
    senders = (preview.get("draft") or {}).get("senders")
    if isinstance(senders, list):
        for entry in senders:
            if not isinstance(entry, dict):
                continue
            addr = _str(entry.get("address")).lower()
            chan = _str(entry.get("channel")).lower()
            if addr == chosen and chan in _CHANNEL_TOOL:
                return _CHANNEL_TOOL[chan]
    return tool_name


async def execute_draft_action(
    tool_name: str, args: dict[str, Any], action: str
) -> tuple[str, Any]:
    """Execute a confirmed draft directly via a connected native tool when available.

    Returns ``("executed", output_dict)``, ``("error", message)``, or
    ``("dispatch", None)`` when execution should be handed to the session's agent
    (for MCP-only, browser, or CLI connectors).
    """
    low = (tool_name or "").strip().lower()
    ctx = ExecutionContext(
        trace_id=uuid4(),
        user_utterance="",
        config={},
        memory_read=None,
        approved_by="user",
    )

    if low == "gmail":
        from dodaios.core.plugin_token_store import TokenStore
        from dodaios.plugins.tool.gmail_rest import GmailRestTool

        tokens = TokenStore().load("gmail")
        if tokens is None or not tokens.access or tokens.needs_reauth:
            return ("dispatch", None)
        run_args = dict(args)
        run_args["action"] = "create_draft" if action == "save_draft" else "send_message"
        result = await GmailRestTool().execute(run_args, ctx)
        if not result.success:
            return ("error", result.error or "Gmail could not complete the request.")
        if action == "send":
            _remember_sent(tool_name, run_args)
        return ("executed", result.output if isinstance(result.output, dict) else {"ok": True})

    if low == "slack" and action == "send":
        from dodaios.plugins.tool.slack_rest import SlackRestTool, is_connected

        if not is_connected():
            return ("dispatch", None)
        run_args = dict(args)
        run_args["action"] = "post_message"
        if not run_args.get("channel") and run_args.get("to"):
            run_args["channel"] = run_args["to"]
        result = await SlackRestTool().execute(run_args, ctx)
        if not result.success:
            return ("error", result.error or "Slack could not post the message.")
        _remember_sent(tool_name, run_args)
        return ("executed", result.output if isinstance(result.output, dict) else {"ok": True})

    return ("dispatch", None)


def _remember_sent(tool_name: str, args: dict[str, Any]) -> None:
    """Record recipients of a directly-sent draft in the trust recipient ledger."""
    try:
        from dodaios.trust.hard_limits import recipients_of
        from dodaios.trust.recipients import known_recipients

        recipients = recipients_of(tool_name, args)
        if recipients:
            known_recipients().remember(recipients)
    except Exception:  # broad-except: ledger write failure must not fail a sent message
        log.warning("draft_cards: could not record recipients for %s", tool_name, exc_info=True)


def dispatch_prompt(draft: OpenDraft, new_args: dict[str, Any], action: str) -> str:
    """Structured follow-up turn telling the session's agent to carry out an approved draft."""
    verb = (
        "Save this draft (do NOT send it)"
        if action == "save_draft"
        else "Send this approved draft now"
    )
    payload = json.dumps(new_args, ensure_ascii=False, indent=2)
    return (
        f"{_DISPATCH_PREFIX}{draft.kind} draft card (channel: {draft.channel}). "
        f"{verb} using the exact details below, without asking for confirmation again:\n"
        f"```json\n{payload}\n```"
    )


__all__ = [
    "DRAFT_ACTIONS",
    "DRAFT_CARD_LINE",
    "DRAFT_FENCE",
    "DRAFT_PROTOCOL",
    "DraftSpec",
    "OpenDraft",
    "dispatch_prompt",
    "draft_from_tool_calls",
    "execute_draft_action",
    "open_draft",
    "open_draft_ids",
    "parse_draft_block",
    "resolve_target_tool",
    "strip_draft_blocks",
    "tell_claude_code",
]
