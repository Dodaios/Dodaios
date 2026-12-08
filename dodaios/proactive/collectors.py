"""Read-only, bounded cross-connector snapshot collectors.

All external connectors are queried strictly read-only, with per-source timeouts,
strict error isolation, and zero Node.js or stdio MCP cold spawns:

* **Google Calendar & Gmail**: pure Python HTTP via
  :class:`dodaios.lead_triggers.producers.base.Api`.
* **Outlook Calendar & Mail**: pure Python HTTP via
  :class:`dodaios.plugins.tool.connected_server.ConnectedRestClient`, closed in
  a ``finally`` block.
* **Slack**: optional bounded read-only query via
  :class:`dodaios.plugins.tool.slack_rest.SlackRestTool`.
* **GitHub PRs**: :func:`dodaios.agentic_ide.github_link.open_pull_requests`
  executed off the event loop in ``asyncio.to_thread``.
* **Local stores**: vault reminders/deadlines, open loops, dated notebook
  notes, life-admin open items, contacts, open projects, and active Folio goals.
* **Live Hosted MCP tools**: strictly restricted to an explicit hardcoded
  in-repo allowlist (:data:`_MCP_READ_ONLY_TOOLS`) against already-live tools
  exposed by :func:`dodaios.marketplace.plugin_shared.get_active_plugin_registry`.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from email.utils import parseaddr, parsedate_to_datetime
from typing import Any, Final
from urllib.parse import quote
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dodaios.proactive.extract import (
    extract_explicit_datetimes,
    has_direct_question,
    is_booking_or_travel,
    is_bot_sender,
    is_ooo_title,
    normalize_email,
)
from dodaios.proactive.models import (
    CalendarEvent,
    ConnectorSnapshot,
    ContactRecord,
    InboundMessage,
    TrackedWorkItem,
    compute_change_epoch,
)

log = logging.getLogger(__name__)

#: Connector plugin IDs relevant to each proactive topic. Unrelated plugins
#: (for example music or smart-home) are excluded so they never disable skips.
CONNECTOR_TOPIC_PLUGINS: Final[dict[str, frozenset[str]]] = {
    "calendar": frozenset({"google_calendar", "outlook", "zoom", "cal_com"}),
    "mail": frozenset({"gmail", "outlook", "agentmail", "slack", "teams"}),
    "deadlines": frozenset(
        {"todoist", "linear", "asana", "clickup", "notion", "microsoft_todo", "atlassian"}
    ),
    "agents": frozenset({"github", "gitlab", "vercel"}),
}
_ALL_RELEVANT_PLUGINS: Final[frozenset[str]] = frozenset().union(*CONNECTOR_TOPIC_PLUGINS.values())

_GCAL_BASE: Final[str] = "https://www.googleapis.com/calendar/v3"
_GMAIL_BASE: Final[str] = "https://gmail.googleapis.com/gmail/v1/users/me"
_MAX_GCAL_CALENDARS: Final[int] = 5
_MAX_GCAL_EVENTS: Final[int] = 25
_MAX_GMAIL_MESSAGES: Final[int] = 15
_MAX_OUTLOOK_EVENTS: Final[int] = 25
_MAX_OUTLOOK_MESSAGES: Final[int] = 15
_MAX_SLACK_MESSAGES: Final[int] = 10
_MAX_GITHUB_PRS: Final[int] = 15
_PROMO_GMAIL_LABELS: Final[frozenset[str]] = frozenset(
    {"CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL", "CATEGORY_FORUMS"}
)

#: Hardcoded in-repo allowlist of verified read-only hosted MCP tools per plugin.
#: Each tuple is ``(mcp_tool_name, safe_arguments, output_kind)``.
#: Remote ``readOnlyHint`` annotations are never trusted.
_MCP_READ_ONLY_TOOLS: Final[dict[str, tuple[tuple[str, dict[str, Any], str], ...]]] = {
    "todoist": (
        ("find-tasks-by-date", {"startDate": "today", "daysCount": 7}, "work"),
        ("get-tasks", {"limit": 15}, "work"),
    ),
    "linear": (
        ("list_issues", {"limit": 15}, "work"),
        ("list_my_issues", {"limit": 15}, "work"),
    ),
    "asana": (("asana_search_tasks", {"completed": False, "limit": 15}, "work"),),
    "clickup": (("clickup_get_tasks", {"limit": 15}, "work"),),
    "notion": (("notion-search", {"query": "", "page_size": 10}, "work"),),
    "microsoft_todo": (("list_lists", {}, "work"),),
    "atlassian": (
        (
            "searchJiraIssuesUsingJql",
            {"jql": "assignee = currentUser() AND statusCategory != Done", "maxResults": 10},
            "work",
        ),
    ),
    "cal_com": (("list_bookings", {"limit": 15}, "calendar"),),
    "agentmail": (("list_threads", {"limit": 10}, "mail"),),
    "gitlab": (
        ("list_merge_requests", {"query_params": {"state": "opened", "per_page": 10}}, "work"),
    ),
    "zoom": (("list_meetings", {}, "calendar"),),
}

Fetcher = Callable[..., Any]


# --------------------------------------------------------------- source probes


def _allowed_plugins(topics: Sequence[str] | None) -> frozenset[str]:
    if topics is None:
        return _ALL_RELEVANT_PLUGINS
    allowed: set[str] = set()
    for topic in topics:
        allowed.update(CONNECTOR_TOPIC_PLUGINS.get(str(topic).strip().lower(), frozenset()))
    return frozenset(allowed)


def relevant_connected_sources(topics: Sequence[str] | None = None) -> list[str]:
    """Return sorted connected plugin IDs relevant to ``topics`` without network I/O."""
    allowed = _allowed_plugins(topics)
    if not allowed:
        return []
    found: set[str] = set()
    try:
        from dodaios.marketplace.connect_helpers import usable_plugin_ids

        found.update(usable_plugin_ids() & allowed)
    except Exception:  # broad-except: unreadable credential store degrades to empty connector set
        log.debug("proactive collector: usable_plugin_ids unavailable", exc_info=True)
    if "github" in allowed and "github" not in found:
        try:
            from dodaios.agentic_ide import github_link

            if github_link.credential() is not None:
                found.add("github")
        except Exception:  # broad-except: unavailable gh/keyring probe degrades cleanly
            log.debug("proactive collector: github credential probe failed", exc_info=True)
    return sorted(found)


def _network_deferred() -> bool:
    try:
        from dodaios.core.socket_budget import should_defer_optional_io

        return bool(should_defer_optional_io())
    except Exception:  # broad-except: unreadable socket census should not block explicit scans
        log.debug("proactive collector: socket budget check unavailable", exc_info=True)
        return False


# ------------------------------------------------------------ datetime parsing


def _resolve_tz(tz_name: str) -> ZoneInfo | Any:
    cleaned = (tz_name or "").strip()
    if not cleaned or cleaned.upper() == "UTC":
        return UTC
    try:
        return ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, ValueError):  # unknown tz name safely falls back to UTC
        return UTC


def _parse_iso_utc(raw: Any, *, default_tz: str = "UTC") -> datetime | None:
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=UTC) if raw.tzinfo is None else raw.astimezone(UTC)
    if isinstance(raw, date):
        tz = _resolve_tz(default_tz)
        return datetime(raw.year, raw.month, raw.day, tzinfo=tz).astimezone(UTC)
    text = str(raw or "").strip()
    if not text:
        return None
    if len(text) == 10 and text[4:5] == "-" and text[7:8] == "-":
        try:
            day = date.fromisoformat(text)
        except ValueError:  # malformed date literal in external payload is skipped
            return None
        tz = _resolve_tz(default_tz)
        return datetime(day.year, day.month, day.day, tzinfo=tz).astimezone(UTC)
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:  # not ISO-8601; fall through to RFC-2822 email date parser
        try:
            moment = parsedate_to_datetime(text)
        except (TypeError, ValueError):  # unparseable timestamp in external payload is ignored
            return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=_resolve_tz(default_tz))
    return moment.astimezone(UTC)


def _ms_to_utc(ms: Any) -> datetime | None:
    try:
        value = int(ms)
    except (TypeError, ValueError):  # non-numeric millisecond field is treated as absent
        return None
    return datetime.fromtimestamp(value / 1000.0, tz=UTC) if value > 0 else None


def _iso_z(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _first_val(mapping: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        val = mapping.get(key)
        if val:
            return val
    return None


def _first_str(mapping: dict[str, Any], *keys: str, default: str = "") -> str:
    val = _first_val(mapping, *keys)
    return str(val).strip() if val is not None else default


def _clamp_end(start: datetime, end: datetime | None, *, all_day: bool = False) -> datetime:
    if end is not None and end > start:
        return end
    return start + (timedelta(days=1) if all_day else timedelta(hours=1))


# ------------------------------------------------------------ live connectors


def _local_row_to_event(
    row: dict[str, Any], item_id: str, title: str, tz: str
) -> CalendarEvent | None:
    start = _parse_iso_utc(_first_val(row, "start", "due_at"), default_tz=tz)
    if start is None:
        return None
    all_day = bool(row.get("all_day"))
    end = _clamp_end(start, _parse_iso_utc(row.get("end"), default_tz=tz), all_day=all_day)
    return CalendarEvent(
        event_id=item_id or f"local:{title[:40]}",
        source=_first_str(row, "source", default="local_calendar"),
        title=title, start_utc=start, end_utc=end, all_day=all_day,
        location=_first_str(row, "location"), url=_first_str(row, "url"),
        is_ooo=is_ooo_title(title),
    )


def _local_row_to_reminder(
    row: dict[str, Any], item_id: str, title: str, tz: str
) -> TrackedWorkItem:
    due = _parse_iso_utc(_first_val(row, "due_at", "start"), default_tz=tz)
    return TrackedWorkItem(
        item_id=f"reminder:{item_id or title[:40]}", source="local_reminders",
        kind="reminder", title=title, due_utc=due,
        status="overdue" if row.get("overdue") else "open",
        url=_first_str(row, "url"),
    )


def _collect_local_calendar_sync(
    local_tz: str,
) -> tuple[list[CalendarEvent], list[TrackedWorkItem]]:
    from dodaios.memory.vault.runtime import active
    from dodaios.notify.reminders import list_due

    vault = active()
    if vault is None:
        return [], []
    events: list[CalendarEvent] = []
    work_items: list[TrackedWorkItem] = []
    for row in list_due(vault, days=7):
        if not isinstance(row, dict):
            continue
        title = _first_str(row, "title", "text")
        if not title:
            continue
        item_id = _first_str(row, "id")
        is_rem = bool(row.get("reminder")) or (
            _first_str(row, "source", default="dodaios") == "dodaios"
        )
        if is_rem:
            work_items.append(_local_row_to_reminder(row, item_id, title, local_tz))
        elif ev := _local_row_to_event(row, item_id, title, local_tz):
            events.append(ev)
    return events, work_items


async def _collect_google_calendar(now_utc: datetime, local_tz: str) -> list[CalendarEvent]:
    from dodaios.lead_triggers.producers.base import Api

    api = Api("google_calendar")
    if not await api.connected():
        return []
    cal_resp = await api.get(
        f"{_GCAL_BASE}/users/me/calendarList", {"minAccessRole": "reader", "maxResults": 20}
    )
    if cal_resp.status_code != 200:
        return []
    calendars = [
        str(c["id"])
        for c in (cal_resp.json().get("items") or [])
        if isinstance(c, dict) and c.get("id") and (c.get("selected") or c.get("primary"))
    ][:_MAX_GCAL_CALENDARS] or ["primary"]
    time_min, time_max = _iso_z(now_utc - timedelta(hours=2)), _iso_z(now_utc + timedelta(days=7))
    events: list[CalendarEvent] = []
    for cal_id in calendars:
        if len(events) >= _MAX_GCAL_EVENTS:
            break
        resp = await api.get(
            f"{_GCAL_BASE}/calendars/{quote(cal_id, safe='')}/events",
            {
                "timeMin": time_min, "timeMax": time_max, "singleEvents": "true",
                "orderBy": "startTime", "maxResults": _MAX_GCAL_EVENTS - len(events),
            },
        )
        if resp.status_code != 200:
            continue
        for item in resp.json().get("items") or []:
            if not isinstance(item, dict) or item.get("status") == "cancelled":
                continue
            if parsed := _gcal_item_to_event(item, local_tz=local_tz):
                events.append(parsed)
                if len(events) >= _MAX_GCAL_EVENTS:
                    break
    return events


def _gcal_attendees(raw_attendees: Any) -> tuple[tuple[str, ...], str]:
    attendees: list[str] = []
    response_status = "accepted"
    for att in raw_attendees or ():
        if not isinstance(att, dict):
            continue
        if addr := normalize_email(_first_str(att, "email")):
            attendees.append(addr)
        if att.get("self"):
            response_status = _first_str(att, "responseStatus", default="accepted")
    return tuple(attendees[:20]), response_status


def _gcal_item_to_event(item: dict[str, Any], *, local_tz: str) -> CalendarEvent | None:
    start_obj = _as_dict(item.get("start"))
    end_obj = _as_dict(item.get("end"))
    all_day = "date" in start_obj and "dateTime" not in start_obj
    start = _parse_iso_utc(_first_val(start_obj, "dateTime", "date"), default_tz=local_tz)
    if start is None:
        return None
    end = _clamp_end(
        start,
        _parse_iso_utc(_first_val(end_obj, "dateTime", "date"), default_tz=local_tz),
        all_day=all_day,
    )
    title = _first_str(item, "summary", default="Untitled event")
    attendees, response_status = _gcal_attendees(item.get("attendees"))
    org = _as_dict(item.get("organizer"))
    return CalendarEvent(
        event_id=_first_str(item, "id"), source="google_calendar", title=title,
        start_utc=start, end_utc=end, all_day=all_day,
        transparent=_first_str(item, "transparency").lower() == "transparent",
        response_status=response_status, attendees=attendees,
        organizer=normalize_email(_first_str(org, "email")),
        location=_first_str(item, "location"), url=_first_str(item, "htmlLink"),
        recurring=bool(item.get("recurringEventId")),
        is_ooo=_first_str(item, "eventType").lower() == "outofoffice" or is_ooo_title(title),
    )


async def _collect_outlook(
    now_utc: datetime, local_tz: str, *, want_calendar: bool, want_mail: bool
) -> tuple[list[CalendarEvent], list[InboundMessage]]:
    from dodaios.marketplace.token_store import TokenStore
    from dodaios.plugins.tool.connected_server import ConnectedRestClient

    tokens = await asyncio.to_thread(TokenStore().load, "outlook")
    if (
        tokens is None
        or getattr(tokens, "needs_reauth", False)
        or not getattr(tokens, "access", "")
    ):
        return [], []
    client = ConnectedRestClient("outlook", str(tokens.access), auth_type="oauth")
    events: list[CalendarEvent] = []
    messages: list[InboundMessage] = []
    try:
        if want_calendar:
            cal_params = {
                "startDateTime": _iso_z(now_utc - timedelta(hours=2)),
                "endDateTime": _iso_z(now_utc + timedelta(days=7)),
                "$top": _MAX_OUTLOOK_EVENTS,
            }
            cal_data = await client.call("list_events", {"query_params": cal_params})
            for item in (cal_data or {}).get("value") or []:
                if parsed := _outlook_item_to_event(item, local_tz=local_tz):
                    events.append(parsed)
        if want_mail:
            select_cols = (
                "id,conversationId,subject,bodyPreview,from,"
                "toRecipients,receivedDateTime,isRead,webLink"
            )
            mail_params = {
                "$top": _MAX_OUTLOOK_MESSAGES,
                "$filter": "isRead eq false",
                "$select": select_cols,
            }
            mail_data = await client.call("list_messages", {"query_params": mail_params})
            for item in (mail_data or {}).get("value") or []:
                if parsed_msg := _outlook_item_to_message(item, now_utc=now_utc, local_tz=local_tz):
                    messages.append(parsed_msg)
    finally:
        await client.close()
    return events, messages


_OUTLOOK_RESP_MAP: Final[dict[str, str]] = {
    "organizer": "accepted",
    "accepted": "accepted",
    "tentativelyaccepted": "tentative",
    "declined": "declined",
    "notresponded": "needsAction",
}


def _outlook_attendees(raw: Any) -> tuple[str, ...]:
    out: list[str] = []
    for att in raw or ():
        if not isinstance(att, dict):
            continue
        email_obj = _as_dict(att.get("emailAddress"))
        if addr := normalize_email(_first_str(email_obj, "address")):
            out.append(addr)
            if len(out) >= 20:
                break
    return tuple(out)


def _outlook_item_to_event(item: Any, *, local_tz: str) -> CalendarEvent | None:
    if not isinstance(item, dict) or item.get("isCancelled"):
        return None
    start_obj = _as_dict(item.get("start"))
    end_obj = _as_dict(item.get("end"))
    start = _parse_iso_utc(
        start_obj.get("dateTime"), default_tz=_first_str(start_obj, "timeZone", default=local_tz)
    )
    if start is None:
        return None
    all_day = bool(item.get("isAllDay"))
    end_raw = _parse_iso_utc(
        end_obj.get("dateTime"), default_tz=_first_str(end_obj, "timeZone", default=local_tz)
    )
    end = _clamp_end(start, end_raw, all_day=all_day)
    title = _first_str(item, "subject", default="Untitled event")
    org = _as_dict(item.get("organizer"))
    org_email = _as_dict(org.get("emailAddress"))
    loc = _as_dict(item.get("location"))
    resp = _as_dict(item.get("responseStatus"))
    show_as = _first_str(item, "showAs").lower()
    raw_resp = _first_str(resp, "response", default="accepted").lower()
    return CalendarEvent(
        event_id=_first_str(item, "id"), source="outlook", title=title,
        start_utc=start, end_utc=end, all_day=all_day, transparent=show_as == "free",
        response_status=_OUTLOOK_RESP_MAP.get(raw_resp, "accepted"),
        attendees=_outlook_attendees(item.get("attendees")),
        organizer=normalize_email(_first_str(org_email, "address")),
        location=_first_str(loc, "displayName"), url=_first_str(item, "webLink"),
        recurring=bool(item.get("seriesMasterId")),
        is_ooo=show_as == "oof" or is_ooo_title(title),
    )


def _outlook_item_to_message(
    item: Any, *, now_utc: datetime, local_tz: str
) -> InboundMessage | None:
    if not isinstance(item, dict) or not str(item.get("id") or "").strip():
        return None
    msg_id = str(item["id"]).strip()
    from_info = (item.get("from") or {}).get("emailAddress") or {}
    sender = normalize_email(str(from_info.get("address") or ""))
    subject = str(item.get("subject") or "").strip()
    snippet = str(item.get("bodyPreview") or "").strip()[:300]
    recipients = item.get("toRecipients") or []
    received = _parse_iso_utc(item.get("receivedDateTime"), default_tz=local_tz) or now_utc
    dates = extract_explicit_datetimes(
        f"{subject} {snippet}", reference_utc=now_utc, tz_name=local_tz
    )
    return InboundMessage(
        message_id=msg_id, source="outlook", thread_key=str(item.get("conversationId") or msg_id),
        sender=sender, sender_name=str(from_info.get("name") or sender).strip(),
        subject=subject, snippet=snippet, received_utc=received,
        direct_to_user=len(recipients) <= 3, recipient_count=max(1, len(recipients)),
        is_bot=is_bot_sender(sender), unread=not bool(item.get("isRead")),
        has_question=has_direct_question(subject, snippet), extracted_dates=dates,
        url=str(item.get("webLink") or ""), is_booking=is_booking_or_travel(subject, snippet),
    )


async def _collect_gmail(now_utc: datetime, local_tz: str) -> list[InboundMessage]:
    from dodaios.lead_triggers.producers.base import Api

    api = Api("gmail")
    if not await api.connected():
        return []
    sent_threads: set[str] = set()
    sent_resp = await api.get(
        f"{_GMAIL_BASE}/messages", {"q": "in:sent newer_than:7d", "maxResults": 30}
    )
    if sent_resp.status_code == 200:
        for row in sent_resp.json().get("messages") or []:
            if isinstance(row, dict) and row.get("threadId"):
                sent_threads.add(str(row["threadId"]))
    inbox_resp = await api.get(
        f"{_GMAIL_BASE}/messages",
        {"q": "is:unread in:inbox newer_than:7d", "maxResults": _MAX_GMAIL_MESSAGES},
    )
    if inbox_resp.status_code != 200:
        return []
    meta_headers = [
        "From", "To", "Cc", "Subject", "Date",
        "Auto-Submitted", "Precedence", "List-Unsubscribe", "X-Auto-Response-Suppress",
    ]
    messages: list[InboundMessage] = []
    for row in (inbox_resp.json().get("messages") or [])[:_MAX_GMAIL_MESSAGES]:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        meta_resp = await api.get(
            f"{_GMAIL_BASE}/messages/{quote(str(row['id']), safe='')}",
            {"format": "metadata", "metadataHeaders": meta_headers},
        )
        if meta_resp.status_code != 200:
            continue
        parsed = _gmail_payload_to_message(
            meta_resp.json(), sent_threads=sent_threads, now_utc=now_utc, local_tz=local_tz
        )
        if parsed is not None:
            messages.append(parsed)
    return messages


def _gmail_headers(raw: dict[str, Any]) -> dict[str, str]:
    payload = _as_dict(raw.get("payload"))
    return {
        _first_str(h, "name").lower(): _first_str(h, "value")
        for h in (payload.get("headers") or ())
        if isinstance(h, dict)
    }


def _gmail_payload_to_message(
    raw: Any, *, sent_threads: set[str], now_utc: datetime, local_tz: str
) -> InboundMessage | None:
    if not isinstance(raw, dict) or not raw.get("id"):
        return None
    labels = tuple(str(label) for label in (raw.get("labelIds") or ()))
    if "SENT" in labels or "DRAFT" in labels:
        return None
    headers = _gmail_headers(raw)
    raw_from = headers.get("from", "")
    display_name, parsed_addr = parseaddr(raw_from)
    sender = normalize_email(parsed_addr or raw_from)
    subject = headers.get("subject", "")
    snippet = _first_str(raw, "snippet")[:300]
    raw_recips = f"{headers.get('to', '')},{headers.get('cc', '')}"
    recipient_count = max(1, sum(1 for p in raw_recips.split(",") if p.strip()))
    received = (
        _ms_to_utc(raw.get("internalDate"))
        or _parse_iso_utc(headers.get("date"), default_tz=local_tz)
        or now_utc
    )
    thread_id = _first_str(raw, "threadId", "id")
    is_promo = bool(_PROMO_GMAIL_LABELS & set(labels)) or bool(headers.get("list-unsubscribe"))
    dates = extract_explicit_datetimes(
        f"{subject} {snippet}", reference_utc=now_utc, tz_name=local_tz
    )
    return InboundMessage(
        message_id=str(raw["id"]), source="gmail", thread_key=thread_id,
        sender=sender, sender_name=(display_name or sender).strip(),
        subject=subject, snippet=snippet, received_utc=received,
        direct_to_user=recipient_count <= 3, recipient_count=recipient_count,
        is_bot=is_bot_sender(raw_from, headers), is_promotional=is_promo,
        unread="UNREAD" in labels, user_replied=thread_id in sent_threads,
        has_question=has_direct_question(subject, snippet), extracted_dates=dates,
        labels=labels, url=f"https://mail.google.com/mail/u/0/#inbox/{thread_id}",
        is_booking=is_booking_or_travel(subject, snippet),
    )


async def _collect_slack(now_utc: datetime, local_tz: str) -> list[InboundMessage]:
    from dodaios.plugins.tool.slack_rest import SlackRestTool

    result = await SlackRestTool().search_messages(query="to:me", limit=_MAX_SLACK_MESSAGES)
    if not isinstance(result, dict) or result.get("error"):
        return []
    messages: list[InboundMessage] = []
    for row in (result.get("messages") or [])[:_MAX_SLACK_MESSAGES]:
        if not isinstance(row, dict):
            continue
        text = str(row.get("text") or "").strip()[:300]
        if not text:
            continue
        ts_raw = str(row.get("ts") or "")
        try:
            received = datetime.fromtimestamp(float(ts_raw), tz=UTC) if ts_raw else now_utc
        except ValueError:  # malformed Slack ts falls back to scan time
            received = now_utc
        chan_id = str(row.get("channel_id") or "")
        chan_name = str(row.get("channel") or chan_id or "slack")
        sender_name = str(row.get("user_name") or row.get("user") or "Slack user")
        dates = extract_explicit_datetimes(text, reference_utc=now_utc, tz_name=local_tz)
        messages.append(
            InboundMessage(
                message_id=f"slack:{chan_id}:{ts_raw or len(messages)}", source="slack",
                thread_key=f"slack:{chan_id}:{ts_raw}", sender=normalize_email(sender_name),
                sender_name=sender_name, subject=f"Slack #{chan_name}",
                snippet=text, received_utc=received, is_bot=is_bot_sender(sender_name),
                unread=True, has_question=has_direct_question("", text), extracted_dates=dates,
                labels=("slack",), url=str(row.get("permalink") or ""),
                is_booking=is_booking_or_travel("", text),
            )
        )
    return messages


def _collect_github_prs_sync() -> list[TrackedWorkItem]:
    from dodaios.agentic_ide import github_link

    cred = github_link.credential()
    if cred is None:
        return []
    login, mine, review = github_link.open_pull_requests(cred, limit=_MAX_GITHUB_PRS)
    items: list[TrackedWorkItem] = []
    for kind, prefix, prs in (
        ("pull_request_mine", "mine", mine),
        ("pull_request_review", "review", review),
    ):
        for pr in prs:
            is_mine = prefix == "mine"
            items.append(
                TrackedWorkItem(
                    item_id=f"gh:{prefix}:{pr.repo}#{pr.number}", source="github", kind=kind,
                    title=f"{pr.repo}#{pr.number}: {pr.title}",
                    updated_utc=_parse_iso_utc(pr.updated_at),
                    status="draft" if pr.draft else "open", checks=str(pr.checks or ""),
                    review_status=str(pr.review or ("" if is_mine else "review_requested")),
                    author=str(pr.author or (login if is_mine else "")),
                    url=str(pr.url or ""), related_entities=(str(pr.repo),),
                    blocked_on=("merge_conflicts" if (is_mine and pr.conflicts) else ""),
                )
            )
    return items


# ------------------------------------------------------------ local stores


def _safe_local_read(label: str, reader: Callable[[], None]) -> None:
    try:
        reader()
    except Exception:  # broad-except: unavailable local store must not abort scan
        log.debug("proactive collector: %s read failed", label, exc_info=True)


def _collect_local_work_items_sync(now_utc: datetime, local_tz: str) -> list[TrackedWorkItem]:
    items: list[TrackedWorkItem] = []
    seen_ids: set[str] = set()

    def _add(item: TrackedWorkItem) -> None:
        if item.item_id and item.item_id not in seen_ids:
            seen_ids.add(item.item_id)
            items.append(item)

    _safe_local_read("open_loops", lambda: _read_open_loops(_add, local_tz=local_tz))
    _safe_local_read("vault", lambda: _read_vault_upcoming(_add, local_tz=local_tz))
    _safe_local_read("notebook", lambda: _read_dated_notebook_notes(_add, local_tz=local_tz))
    _safe_local_read("life_admin", lambda: _read_life_admin_open(_add, now_utc, local_tz))
    _safe_local_read("projects", lambda: _read_open_projects(_add))
    _safe_local_read("folio", lambda: _read_folio_goals(_add))
    return items


def _read_open_loops(add: Callable[[TrackedWorkItem], None], *, local_tz: str) -> None:
    from dodaios.agent_chat.open_loops import due_loops

    for loop in due_loops():
        text = str(getattr(loop, "text", "") or "").strip()
        if text:
            mid = str(getattr(loop, "id", "") or text[:40])
            due = _parse_iso_utc(getattr(loop, "due_at", None), default_tz=local_tz)
            add(TrackedWorkItem(f"open_loop:{mid}", "open_loops", "open_loop", text, due))


def _read_vault_upcoming(add: Callable[[TrackedWorkItem], None], *, local_tz: str) -> None:
    from dodaios.memory.vault.runtime import upcoming

    for mem in upcoming(days=14):
        src = getattr(mem, "source", None) or {}
        text = str(getattr(mem, "text", "") or "").strip()
        if src.get("via") in ("calendar", "open_loop") or src.get("reminder") or not text:
            continue
        mid = str(getattr(mem, "id", "") or text[:40])
        due = _parse_iso_utc(getattr(mem, "due_at", None), default_tz=local_tz)
        add(TrackedWorkItem(f"vault:{mid}", "vault", "deadline", text, due))


def _read_dated_notebook_notes(add: Callable[[TrackedWorkItem], None], *, local_tz: str) -> None:
    from dodaios.memory.learning.notebook import dated_notes

    for note_date, text in dated_notes():
        cleaned = str(text or "").strip()
        if cleaned:
            due = _parse_iso_utc(note_date, default_tz=local_tz)
            note_id = f"note:{note_date}:{cleaned[:40]}"
            add(TrackedWorkItem(note_id, "notebook", "dated_note", cleaned[:200], due))


def _read_life_admin_open(
    add: Callable[[TrackedWorkItem], None], now_utc: datetime, local_tz: str
) -> None:
    from dodaios.life_admin.service import ledger

    today = now_utc.astimezone(_resolve_tz(local_tz)).date()
    for entry in ledger().list_open(today):
        add(
            TrackedWorkItem(
                item_id=f"life_admin:{entry.id}", source="life_admin",
                kind=f"life_admin:{entry.kind}", title=str(entry.title or "").strip(),
                due_utc=_parse_iso_utc(entry.due, default_tz=local_tz),
                updated_utc=_ms_to_utc(entry.created_ms), status=str(entry.status or "open"),
                related_entities=(entry.subject,) if entry.subject else (),
            )
        )


def _read_open_projects(add: Callable[[TrackedWorkItem], None]) -> None:
    from dodaios.projects.store import get_store

    for proj in get_store().list(open_only=True, limit=25):
        add(
            TrackedWorkItem(
                item_id=f"project:{proj.id}", source="projects", kind="project",
                title=str(proj.title or "").strip(),
                updated_utc=_ms_to_utc(proj.last_progress_ms or proj.updated_ms),
                status=str(proj.status or "active"),
                blocked_on=str(proj.decision or proj.decision_kind or ""),
            )
        )


def _read_folio_goals(add: Callable[[TrackedWorkItem], None]) -> None:
    from dodaios.folio.loop import current

    folio = current()
    store = getattr(folio, "store", None) if folio is not None else None
    if store is None or not hasattr(store, "goals"):
        return
    for goal in store.goals(states=("open",), limit=20):
        add(
            TrackedWorkItem(
                item_id=f"folio_goal:{goal.id}", source="folio", kind="goal",
                title=f"{goal.project}: {goal.kind} ({goal.metric})",
                updated_utc=_ms_to_utc(goal.opened_ms), status=str(goal.state or "open"),
                related_entities=(str(goal.project),) if goal.project else (),
            )
        )


def _collect_contacts_sync() -> list[ContactRecord]:
    from dodaios.contacts.store import ContactStore

    return [
        ContactRecord(
            name=str(c.name or "").strip(),
            emails=tuple(addr for raw in (c.emails or []) if (addr := normalize_email(str(raw)))),
            relationship=str(c.relationship or "other"),
            favorite=bool(c.favorite),
        )
        for c in ContactStore().list_all()
    ]


# ------------------------------------------------------------ hosted MCP reads


def _parse_mcp_rows(output: Any) -> list[dict[str, Any]]:
    data: Any = output
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:  # non-JSON MCP tool output has no structured rows to parse
            return []
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)][:20]
    if isinstance(data, dict):
        for key in ("items", "results", "tasks", "issues", "bookings", "threads", "data", "value"):
            nested = data.get(key)
            if isinstance(nested, list):
                return [row for row in nested if isinstance(row, dict)][:20]
    return []


def _mcp_row_to_work_item(
    plugin_id: str, row: dict[str, Any], *, index: int, local_tz: str
) -> TrackedWorkItem | None:
    title = _first_str(row, "title", "name", "content", "summary")
    if not title:
        return None
    item_id = _first_str(row, "id", "key", "iid", default=f"{plugin_id}:{index}")
    due_raw = _first_val(row, "due_at", "due", "dueDate", "due_on")
    if isinstance(due_raw, dict):
        due_raw = _first_val(due_raw, "datetime", "date")
    updated_raw = _first_val(row, "updated_at", "updatedAt", "modified_at")
    return TrackedWorkItem(
        item_id=f"mcp:{plugin_id}:{item_id}", source=plugin_id, kind="mcp_task", title=title[:200],
        due_utc=_parse_iso_utc(due_raw, default_tz=local_tz),
        updated_utc=_parse_iso_utc(updated_raw, default_tz=local_tz),
        status=_first_str(row, "status", "state", default="open"),
        url=_first_str(row, "url", "web_url", "html_url"),
    )


def _mcp_row_to_event(
    plugin_id: str, row: dict[str, Any], *, index: int, local_tz: str
) -> CalendarEvent | None:
    start = _parse_iso_utc(
        row.get("startTime") or row.get("start_time") or row.get("start"), default_tz=local_tz
    )
    if start is None:
        return None
    end = _parse_iso_utc(
        row.get("endTime") or row.get("end_time") or row.get("end"), default_tz=local_tz
    )
    if end is None or end <= start:
        end = start + timedelta(hours=1)
    title = str(row.get("title") or row.get("topic") or row.get("summary") or "Meeting").strip()
    return CalendarEvent(
        event_id=f"mcp:{plugin_id}:{row.get('id') or index}", source=plugin_id, title=title[:200],
        start_utc=start, end_utc=end, url=str(row.get("join_url") or row.get("url") or ""),
        is_ooo=is_ooo_title(title),
    )


def _mcp_row_to_message(
    plugin_id: str, row: dict[str, Any], *, index: int, now_utc: datetime, local_tz: str
) -> InboundMessage | None:
    subject = str(row.get("subject") or "").strip()
    snippet = str(row.get("snippet") or row.get("preview") or "").strip()[:300]
    if not subject and not snippet:
        return None
    sender_raw = str(row.get("sender") or row.get("from") or "")
    sender = normalize_email(sender_raw)
    received = (
        _parse_iso_utc(
            row.get("received_at") or row.get("timestamp") or row.get("created_at"),
            default_tz=local_tz,
        )
        or now_utc
    )
    mid = str(row.get("id") or row.get("thread_id") or index)
    dates = extract_explicit_datetimes(
        f"{subject} {snippet}", reference_utc=now_utc, tz_name=local_tz
    )
    return InboundMessage(
        message_id=f"mcp:{plugin_id}:{mid}", source=plugin_id,
        thread_key=str(row.get("thread_id") or mid), sender=sender,
        sender_name=sender_raw or sender, subject=subject, snippet=snippet,
        received_utc=received, is_bot=is_bot_sender(sender_raw), unread=True,
        has_question=has_direct_question(subject, snippet), extracted_dates=dates,
        url=str(row.get("url") or ""), is_booking=is_booking_or_travel(subject, snippet),
    )


async def _collect_mcp_allowlisted(
    *, allowed_plugins: frozenset[str], now_utc: datetime, local_tz: str, timeout_s: float
) -> tuple[list[CalendarEvent], list[InboundMessage], list[TrackedWorkItem], list[str]]:
    from dodaios.core.protocols import ExecutionContext
    from dodaios.marketplace.plugin_shared import get_active_plugin_registry

    registry = get_active_plugin_registry()
    if registry is None:
        return [], [], [], []
    tools_by_name = {str(getattr(t, "name", "")): t for t in (registry.active_tools() or [])}
    if not tools_by_name:
        return [], [], [], []
    ctx = ExecutionContext(
        trace_id=uuid4(), user_utterance="proactive read-only snapshot",
        config={}, memory_read=None, approved_by="auto",
    )
    events: list[CalendarEvent] = []
    messages: list[InboundMessage] = []
    work_items: list[TrackedWorkItem] = []
    used_sources: list[str] = []
    for plugin_id, allowlist in _MCP_READ_ONLY_TOOLS.items():
        if plugin_id not in allowed_plugins:
            continue
        for mcp_tool_name, args, output_kind in allowlist:
            tool = tools_by_name.get(f"{plugin_id}/{mcp_tool_name}")
            if tool is None:
                continue
            try:
                result = await asyncio.wait_for(tool.execute(dict(args), ctx), timeout=timeout_s)
            except Exception:  # broad-except: single MCP read failure must not abort other sources
                log.debug(
                    "proactive collector: MCP read %s/%s failed",
                    plugin_id, mcp_tool_name, exc_info=True,
                )
                continue
            if not getattr(result, "success", False):
                continue
            used_sources.append(plugin_id)
            for idx, row in enumerate(_parse_mcp_rows(getattr(result, "output", None))):
                if output_kind == "calendar":
                    if ev := _mcp_row_to_event(plugin_id, row, index=idx, local_tz=local_tz):
                        events.append(ev)
                elif output_kind == "mail":
                    if msg := _mcp_row_to_message(
                        plugin_id, row, index=idx, now_utc=now_utc, local_tz=local_tz
                    ):
                        messages.append(msg)
                elif item := _mcp_row_to_work_item(plugin_id, row, index=idx, local_tz=local_tz):
                    work_items.append(item)
            break
    return events, messages, work_items, used_sources


# --------------------------------------------------------------- collector API


async def _invoke_fetcher(fn: Fetcher, now_utc: datetime, local_tz: str, timeout_s: float) -> Any:
    sig = inspect.signature(fn)
    pos = [
        p
        for p in sig.parameters.values()
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values())
    if has_varargs or len(pos) >= 2:
        call_args: tuple[Any, ...] = (now_utc, local_tz)
    elif len(pos) == 1:
        call_args = (now_utc,)
    else:
        call_args = ()
    if inspect.iscoroutinefunction(fn):
        return await asyncio.wait_for(fn(*call_args), timeout=timeout_s)
    raw = await asyncio.wait_for(asyncio.to_thread(fn, *call_args), timeout=timeout_s)
    if inspect.isawaitable(raw):
        return await asyncio.wait_for(raw, timeout=timeout_s)
    return raw


@dataclass(slots=True)
class _Collected:
    events: list[CalendarEvent] = field(default_factory=list)
    messages: list[InboundMessage] = field(default_factory=list)
    work_items: list[TrackedWorkItem] = field(default_factory=list)
    contacts: list[ContactRecord] = field(default_factory=list)
    connected: set[str] = field(default_factory=set)


class ConnectorCollector:
    """Assembles a read-only :class:`ConnectorSnapshot` across connected sources."""

    def __init__(
        self,
        *,
        fetch_calendar: Fetcher | None = None,
        fetch_mail: Fetcher | None = None,
        fetch_work: Fetcher | None = None,
        fetch_contacts: Fetcher | None = None,
        fetch_local: Fetcher | None = None,
        timeout_s: float = 8.0,
        connected_sources_fn: Callable[[Sequence[str] | None], Iterable[str]] | None = None,
        defer_io_fn: Callable[[], bool] | None = None,
        use_live_defaults: bool | None = None,
    ) -> None:
        self._fetch_calendar = fetch_calendar
        self._fetch_mail = fetch_mail
        self._fetch_work = fetch_work
        self._fetch_contacts = fetch_contacts
        self._fetch_local = fetch_local
        self._timeout_s = max(0.05, float(timeout_s))
        self._connected_sources_fn = connected_sources_fn
        self._defer_io_fn = defer_io_fn
        any_inj = any(
            fn is not None
            for fn in (fetch_calendar, fetch_mail, fetch_work, fetch_contacts, fetch_local)
        )
        self._use_live_defaults = (not any_inj) if use_live_defaults is None else use_live_defaults

    async def _run_isolated(self, label: str, coro: Awaitable[Any], default: Any) -> Any:
        try:
            return await asyncio.wait_for(coro, timeout=self._timeout_s)
        except TimeoutError:
            log.info("proactive collector: %s timed out after %.1fs", label, self._timeout_s)
            return default
        except Exception:  # broad-except: one broken connector must never abort the scan
            log.debug("proactive collector: %s failed", label, exc_info=True)
            return default

    async def collect(
        self,
        *,
        now_utc: datetime | None = None,
        local_tz: str = "UTC",
        topics: Sequence[str] | None = None,
        active_turn: bool = False,
        last_brief_utc: datetime | None = None,
    ) -> ConnectorSnapshot:
        """Collect a bounded point-in-time snapshot across enabled topics."""
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)
        topic_set = (
            {str(t).strip().lower() for t in topics}
            if topics is not None
            else set(CONNECTOR_TOPIC_PLUGINS)
        )
        acc = _Collected()

        if self._connected_sources_fn is not None:
            raw = await self._run_isolated(
                "connected_sources", asyncio.to_thread(self._connected_sources_fn, topics), ()
            )
            acc.connected.update(str(s) for s in (raw or ()) if str(s).strip())
        elif self._use_live_defaults:
            acc.connected.update(
                await self._run_isolated(
                    "relevant_connected_sources",
                    asyncio.to_thread(relevant_connected_sources, topics),
                    [],
                )
            )

        await self._collect_injected(acc, now, local_tz)
        if self._use_live_defaults:
            await self._collect_live(acc, now, local_tz, topic_set, _allowed_plugins(topics))

        acc.connected.update(ev.source for ev in acc.events if ev.source)
        acc.connected.update(msg.source for msg in acc.messages if msg.source)
        acc.connected.update(
            item.source
            for item in acc.work_items
            if item.source and not item.source.startswith("local_")
        )

        snapshot = ConnectorSnapshot(
            captured_utc=now,
            local_tz=local_tz or "UTC",
            connected_sources=tuple(sorted(acc.connected)),
            calendar_events=tuple(acc.events),
            messages=tuple(acc.messages),
            work_items=tuple(acc.work_items),
            contacts=tuple(acc.contacts),
            active_turn=active_turn,
            last_brief_utc=last_brief_utc,
        )
        return replace(snapshot, change_epoch=compute_change_epoch(snapshot))

    async def _collect_injected(self, acc: _Collected, now_utc: datetime, local_tz: str) -> None:
        for label, fetcher, sink in (
            ("fetch_calendar", self._fetch_calendar, acc.events),
            ("fetch_mail", self._fetch_mail, acc.messages),
            ("fetch_work", self._fetch_work, acc.work_items),
            ("fetch_contacts", self._fetch_contacts, acc.contacts),
        ):
            if fetcher is not None:
                got = await self._run_isolated(
                    label, _invoke_fetcher(fetcher, now_utc, local_tz, self._timeout_s), ()
                )
                sink.extend(got or ())
        if self._fetch_local is not None:
            got = await self._run_isolated(
                "fetch_local",
                _invoke_fetcher(self._fetch_local, now_utc, local_tz, self._timeout_s),
                None,
            )
            self._merge_local_payload(got, acc)

    @staticmethod
    def _merge_local_payload(payload: Any, acc: _Collected) -> None:
        if payload is None:
            return
        if isinstance(payload, dict):
            acc.events.extend(payload.get("calendar_events") or ())
            acc.work_items.extend(payload.get("work_items") or ())
            acc.contacts.extend(payload.get("contacts") or ())
        elif isinstance(payload, tuple) and len(payload) == 2:
            acc.events.extend(payload[0] or ())
            acc.work_items.extend(payload[1] or ())
        elif isinstance(payload, Iterable):
            for entry in payload:
                if isinstance(entry, CalendarEvent):
                    acc.events.append(entry)
                elif isinstance(entry, TrackedWorkItem):
                    acc.work_items.append(entry)
                elif isinstance(entry, ContactRecord):
                    acc.contacts.append(entry)

    async def _collect_live(
        self,
        acc: _Collected,
        now_utc: datetime,
        local_tz: str,
        topic_set: set[str],
        allowed: frozenset[str],
    ) -> None:
        if self._fetch_local is None:
            cal_coro = asyncio.to_thread(_collect_local_calendar_sync, local_tz)
            local_events, local_rem = await self._run_isolated("local_calendar", cal_coro, ([], []))
            acc.events.extend(local_events)
            acc.work_items.extend(local_rem)
        if self._fetch_work is None:
            work_coro = asyncio.to_thread(_collect_local_work_items_sync, now_utc, local_tz)
            acc.work_items.extend(await self._run_isolated("local_work", work_coro, []))
        if self._fetch_contacts is None:
            contacts_coro = asyncio.to_thread(_collect_contacts_sync)
            acc.contacts.extend(await self._run_isolated("local_contacts", contacts_coro, []))
        if (self._defer_io_fn or _network_deferred)():
            log.info("proactive collector: deferring optional network I/O under socket pressure")
            return
        await self._collect_live_network(acc, now_utc, local_tz, topic_set, allowed)

    @staticmethod
    def _merge_network_result(acc: _Collected, label: str, res: Any) -> None:
        if res is None:
            return
        if label == "google_calendar":
            acc.events.extend(res)
        elif label == "outlook":
            acc.events.extend(res[0])
            acc.messages.extend(res[1])
        elif label in ("gmail", "slack"):
            acc.messages.extend(res)
        elif label == "github":
            acc.work_items.extend(res)
        elif label == "mcp_allowlisted":
            acc.events.extend(res[0])
            acc.messages.extend(res[1])
            acc.work_items.extend(res[2])
            acc.connected.update(res[3])

    async def _collect_live_network(
        self,
        acc: _Collected,
        now_utc: datetime,
        local_tz: str,
        topic_set: set[str],
        allowed: frozenset[str],
    ) -> None:
        tasks: list[tuple[str, Awaitable[Any]]] = []
        want_cal = self._fetch_calendar is None and "calendar" in topic_set
        want_mail = self._fetch_mail is None and "mail" in topic_set
        if want_cal and "google_calendar" in acc.connected:
            tasks.append(("google_calendar", _collect_google_calendar(now_utc, local_tz)))
        if "outlook" in acc.connected and (want_cal or want_mail):
            coro = _collect_outlook(now_utc, local_tz, want_calendar=want_cal, want_mail=want_mail)
            tasks.append(("outlook", coro))
        if want_mail and "gmail" in acc.connected:
            tasks.append(("gmail", _collect_gmail(now_utc, local_tz)))
        if want_mail and "slack" in acc.connected:
            tasks.append(("slack", _collect_slack(now_utc, local_tz)))
        if self._fetch_work is None and "agents" in topic_set and "github" in acc.connected:
            tasks.append(("github", asyncio.to_thread(_collect_github_prs_sync)))
        mcp_coro = _collect_mcp_allowlisted(
            allowed_plugins=allowed, now_utc=now_utc, local_tz=local_tz, timeout_s=self._timeout_s
        )
        tasks.append(("mcp_allowlisted", mcp_coro))

        results = await asyncio.gather(
            *(self._run_isolated(label, coro, None) for label, coro in tasks),
            return_exceptions=False,
        )
        for (label, _), res in zip(tasks, results, strict=True):
            self._merge_network_result(acc, label, res)


__all__ = [
    "CONNECTOR_TOPIC_PLUGINS",
    "ConnectorCollector",
    "relevant_connected_sources",
]
