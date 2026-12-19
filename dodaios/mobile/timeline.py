"""The lead conversation folded into the few row kinds a phone screen shows.

The desktop renders the full event log (tool calls, reasoning, sub-agents).
The phone shows what a person reads on the go: what was said, what waits for
them, and short status lines. Folding here keeps the phone bundle tiny and
gives the rows one shape to test.
"""

from __future__ import annotations

from typing import Any

from dodaios.agent_chat.events import is_background_notice

#: Notice kinds that are plumbing, not news.
_SILENT_NOTICES = frozenset(
    {"chat_control", "approval_rule", "message_dequeued", "message_queued", "turn_host"}
)
_MAX_TEXT = 6000


def _text(value: Any, limit: int = _MAX_TEXT) -> str:
    return str(value or "").strip()[:limit]


def _sanitize_sources(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        value = _text(item, 60)
        if value and value not in out:
            out.append(value)
        if len(out) >= 6:
            break
    return out


def _sanitize_options(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        label = _text(item.get("label"), 120)
        if not label:
            continue
        out.append(
            {
                "id": _text(item.get("id"), 80),
                "label": label,
                "action": _text(item.get("action"), 40) or "send_prompt",
                "prompt": _text(item.get("prompt"), 600),
                "primary": bool(item.get("primary")),
            }
        )
        if len(out) >= 4:
            break
    return out


def _fold_notice(
    payload: dict[str, Any],
    *,
    seq: int,
    ts: int,
    rows: list[dict[str, Any]],
    open_insights: dict[str, dict[str, Any]],
) -> None:
    notice_kind = str(payload.get("kind") or "")
    if notice_kind == "proactive_insight_resolved":
        insight_id = str(payload.get("insight_id") or "")
        row = open_insights.get(insight_id)
        if row is not None:
            status = _text(payload.get("status") or payload.get("outcome"), 40)
            row["resolved"] = "" if status == "reopened" else status
            row["status"] = status
            row["chosen_option_label"] = _text(payload.get("option_label"), 120)
        return
    if payload.get("voice_covered"):
        return
    if notice_kind == "proactive_insight":
        text = _text(payload.get("voice") or payload.get("text") or payload.get("title"), 1200)
        if not text:
            return
        insight_id = _text(payload.get("insight_id"), 120)
        row = {
            "id": f"n-{seq}",
            "kind": "notice",
            "notice_kind": notice_kind,
            "text": text,
            "status": _text(payload.get("status"), 40),
            "ts_ms": ts,
            "insight_id": insight_id,
            "category": _text(payload.get("category"), 80),
            "urgency": _text(payload.get("urgency"), 32) or "normal",
            "title": _text(payload.get("title"), 200),
            "sources": _sanitize_sources(payload.get("sources")),
            "options": _sanitize_options(payload.get("options")),
            "resolved": "",
            "chosen_option_label": "",
        }
        if insight_id:
            open_insights[insight_id] = row
        rows.append(row)
        return
    # What the assistant said on its own (``agent_chat/proactive_voice``)
    # reads in its words; an item told inside the message before it is not
    # drawn again.
    text = _text(payload.get("voice") or payload.get("text") or payload.get("report"), 1200)
    if notice_kind in _SILENT_NOTICES or not text or is_background_notice(payload):
        return
    rows.append(
        {
            "id": f"n-{seq}",
            "kind": "notice",
            "notice_kind": notice_kind,
            "text": text,
            "status": _text(payload.get("status"), 40),
            "ts_ms": ts,
        }
    )


def fold_events(events: list[dict[str, Any]], *, running: bool = False) -> dict[str, Any]:
    """Rows for the phone plus the open approvals and the last event seq."""
    rows: list[dict[str, Any]] = []
    open_approvals: dict[str, dict[str, Any]] = {}
    open_questions: dict[str, dict[str, Any]] = {}
    open_insights: dict[str, dict[str, Any]] = {}
    turn_text: dict[str, int] = {}  # turn_id -> index of its assistant row
    last_seq = 0

    for event in events:
        kind = str(event.get("kind") or "")
        payload = event.get("payload") or {}
        if not isinstance(payload, dict):
            payload = {}
        seq = int(event.get("seq") or 0)
        ts = int(event.get("ts_ms") or 0)
        last_seq = max(last_seq, seq)
        turn_id = str(payload.get("turn_id") or "")

        if kind == "user_message":
            text = _text(payload.get("text"))
            if text:
                rows.append({"id": f"u-{seq}", "kind": "user", "text": text, "ts_ms": ts})
        elif kind == "assistant_text":
            text = _text(payload.get("text"))
            if not text:
                continue
            index = turn_text.get(turn_id)
            if index is not None and turn_id:
                rows[index]["text"] = (rows[index]["text"] + "\n\n" + text)[:_MAX_TEXT]
            else:
                rows.append({"id": f"a-{seq}", "kind": "assistant", "text": text, "ts_ms": ts})
                if turn_id:
                    turn_text[turn_id] = len(rows) - 1
        elif kind == "approval_required":
            approval_id = str(payload.get("approval_id") or "")
            if not approval_id:
                continue
            preview = payload.get("preview") if isinstance(payload.get("preview"), dict) else {}
            row = {
                "id": f"ap-{approval_id}",
                "kind": "approval",
                "approval_id": approval_id,
                "name": _text(payload.get("name"), 120),
                "text": _text(
                    preview.get("compact") or payload.get("brief") or payload.get("summary"), 600  # type: ignore[union-attr]
                ),
                "ts_ms": ts,
                "decision": None,
            }
            open_approvals[approval_id] = row
            rows.append(row)
        elif kind == "approval_resolved":
            approval_id = str(payload.get("approval_id") or "")
            row = open_approvals.pop(approval_id, None)  # type: ignore[arg-type]
            if row is not None:
                row["decision"] = str(payload.get("decision") or "decided")
        elif kind == "question_required":
            question_id = str(payload.get("question_id") or payload.get("ref_id") or "")
            questions = payload.get("questions")
            first = questions[0] if isinstance(questions, list) and questions else {}
            prompt = first.get("prompt") if isinstance(first, dict) else ""
            row = {
                "id": f"q-{question_id or seq}",
                "kind": "question",
                "text": _text(prompt or payload.get("summary") or payload.get("text"), 600),
                "ts_ms": ts,
                "answered": False,
            }
            if question_id:
                open_questions[question_id] = row
            rows.append(row)
        elif kind == "question_resolved":
            row = open_questions.pop(str(payload.get("question_id") or ""), None)  # type: ignore[arg-type]
            if row is not None:
                row["answered"] = True
        elif kind == "notice":
            _fold_notice(payload, seq=seq, ts=ts, rows=rows, open_insights=open_insights)
        elif kind == "error":
            text = _text(payload.get("message") or payload.get("text"), 600)
            if text:
                rows.append({"id": f"e-{seq}", "kind": "error", "text": text, "ts_ms": ts})

    return {
        "rows": rows,
        "pending_approvals": [row["approval_id"] for row in open_approvals.values()],
        "waiting": bool(open_approvals or open_questions),
        "running": running,
        "last_seq": last_seq,
    }


__all__ = ["fold_events"]
