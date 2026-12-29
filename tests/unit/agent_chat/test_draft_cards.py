"""Tests for inline outbound draft cards (jarvis-draft, save_draft, and Gmail drafts)."""

from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
import pytest

from dodaios.agent_chat.approval_bridge import ChatApprovalBridge, ChatGrant, approval_ref
from dodaios.agent_chat.draft_cards import (
    BYPASS_RULE,
    DRAFT_CARD_LINE,
    DRAFT_FENCE,
    DRAFT_PROTOCOL,
    dispatch_prompt,
    draft_from_tool_calls,
    open_draft,
    open_draft_ids,
    parse_draft_block,
    strip_draft_blocks,
    tell_claude_code,
)
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.core.bus import EventBus
from dodaios.core.config import SafetyConfig
from dodaios.core.protocols import ExecutionContext, ToolResult
from dodaios.plugins.tool.gmail_rest import GmailRestTool
from dodaios.safety.approval import ApprovalWorkflow
from dodaios.safety.bypass import asks_first
from dodaios.safety.risk_tier import RiskTierEvaluator
from dodaios.safety.tool_executor import ToolExecutor
from dodaios.trust.recipients import known_recipients


def _service(tmp_path: Path, surface: str = "jarvis") -> tuple[AgentChatService, Any]:
    svc = AgentChatService(AgentChatStore(":memory:"))
    session = svc.store.create_session(
        provider="claude-api",
        model="m",
        effort="medium",
        cwd=str(tmp_path),
        permission_mode="ask",
        surface=surface,
    )
    return svc, session


async def _next(q: asyncio.Queue[dict[str, Any]], kind: str) -> dict[str, Any]:
    while True:
        ev = await asyncio.wait_for(q.get(), timeout=5)
        if ev["kind"] == kind:
            return ev


def test_draft_fence_contract_name() -> None:
    assert DRAFT_FENCE == "jarvis-draft"
    parsed = parse_draft_block('```jarvis-draft\n{"kind":"mail","to":"a@b.c","body":"hi"}\n```')
    assert parsed is not None and parsed.kind == "mail"


def test_draft_protocol_is_single_line_and_windows_argv_safe() -> None:
    assert "\n" not in DRAFT_PROTOCOL and "\r" not in DRAFT_PROTOCOL
    assert '"' not in DRAFT_PROTOCOL and "%" not in DRAFT_PROTOCOL
    assert f"`{DRAFT_FENCE}`" in DRAFT_PROTOCOL
    argv = ["claude", "--append-system-prompt", "BASE"]
    thread = SimpleNamespace(permission_mode="default", permission_picked="")
    tell_claude_code(argv, thread)
    assert argv[2] == f"BASE {DRAFT_PROTOCOL}"
    tell_claude_code(argv, thread)
    assert argv[2].count(DRAFT_PROTOCOL) == 1


@pytest.mark.parametrize("mode", ["default", "auto", "plan", "bypassPermissions"])
@pytest.mark.parametrize("base", [[], ["--append-system-prompt", "BASE"]])
def test_a_claude_code_thread_in_bypass_is_told_to_send_at_once(mode: str, base: list) -> None:
    """The draft rule alone would make it stop at a card although nothing asks there."""
    assert not set(BYPASS_RULE) & set('\n"%')  # argv-safe, like the draft rule
    thread = SimpleNamespace(
        permission_mode=mode, permission_picked="", permission_ladder="claude-cli"
    )
    argv = ["claude", *base]
    tell_claude_code(argv, thread)
    assert (BYPASS_RULE in argv[-1]) is (mode == "bypassPermissions")
    if mode == "bypassPermissions":  # work that asks is not told so, whatever the thread's mode
        argv = ["claude"]
        with asks_first():
            tell_claude_code(argv, thread)
        assert argv[-1] == DRAFT_PROTOCOL


def test_parse_draft_block_handles_all_communication_kinds() -> None:
    mail_reply = (
        "Here is your reply draft.\n\n```jarvis-draft\n"
        + json.dumps(
            {
                "kind": "mail",
                "channel": "gmail",
                "from": "ruben@example.com",
                "to": "support@githubsupport.com",
                "cc": "team@example.com",
                "subject": "Re: Ticket #5119056",
                "reply_quote": "Thank you for contacting GitHub Support.",
                "body": "Hi GitHub Support,\n\nFollowing up.",
            }
        )
        + "\n```"
    )
    spec = parse_draft_block(mail_reply)
    assert spec is not None
    assert spec.kind == "mail" and spec.channel == "gmail"
    assert spec.preview["draft"]["is_draft"] is True
    assert spec.preview["draft"]["can_save_draft"] is True
    assert "GitHub Support" in spec.preview["draft"]["reply_quote"]

    social = parse_draft_block(
        '```jarvis-draft\n{"kind":"social","channel":"x","text":"Hello world"}\n```'
    )
    assert social is not None and social.kind == "social"
    assert social.preview["draft"]["max_chars"] == 280
    assert social.preview["draft"]["can_save_draft"] is False

    cal = parse_draft_block(
        '```jarvis-draft\n{"kind":"calendar","title":"Sync","start":"2026-12-10T10:00:00Z",'
        '"end":"2026-12-10T11:00:00Z","attendees":["alex@example.com"]}\n```'
    )
    assert cal is not None and cal.kind == "calendar"
    assert cal.preview["draft"]["is_draft"] is True

    share = parse_draft_block(
        '```jarvis-draft\n{"kind":"share","channel":"google_drive","file":"Q4.pdf",'
        '"to":"alex@example.com","role":"reader"}\n```'
    )
    assert share is not None and share.kind == "share"

    call = parse_draft_block(
        '```jarvis-draft\n{"kind":"call","to":"Anna","message":"Confirm dinner at 7"}\n```'
    )
    assert call is not None and call.kind == "call"

    assert parse_draft_block("```jarvis-draft\n{not json\n```") is None
    assert parse_draft_block("plain text only") is None


async def test_turn_draft_lifecycle_supersedes_discards_and_blocks_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, session = _service(tmp_path)
    sid = session.session_id

    async def _finish_with(turn_id: str, draft_obj: dict[str, Any]) -> None:
        fence = f"```jarvis-draft\n{json.dumps(draft_obj)}\n```"
        await svc._emit(  # noqa: SLF001
            sid, {"kind": "assistant_text", "payload": {"turn_id": turn_id, "text": fence}}
        )
        await svc._emit(  # noqa: SLF001
            sid, {"kind": "turn_finished", "payload": {"turn_id": turn_id, "status": "done"}}
        )
        await svc._open_turn_drafts(sid, turn_id)  # noqa: SLF001

    await _finish_with("t1", {"kind": "mail", "to": "a@example.com", "subject": "V1", "body": "Hi"})
    ids = open_draft_ids(svc.store.list_events(sid))
    assert len(ids) == 1
    first_id = ids[0]

    # A second draft in a later turn supersedes the first one cleanly.
    await _finish_with(
        "t2", {"kind": "mail", "to": "a@example.com", "subject": "V2", "body": "Hi!"}
    )
    ids = open_draft_ids(svc.store.list_events(sid))
    assert len(ids) == 1 and ids[0] != first_id
    second_id = ids[0]
    assert open_draft(svc.store.list_events(sid), first_id) is None

    # Editing in a secret fails with ValueError and keeps the draft card open!
    with pytest.raises(ValueError, match="blocked"):
        await svc.resolve_draft(
            sid, second_id, "send", edits={"body": "my key is sk-" + "a1" * 20}
        )
    assert open_draft(svc.store.list_events(sid), second_id) is not None

    # Discarding closes it cleanly without executing anything.
    res = await svc.resolve_draft(sid, second_id, "discard")
    assert res == {"ok": True, "draft_id": second_id, "decision": "discard"}
    assert open_draft(svc.store.list_events(sid), second_id) is None


@pytest.mark.parametrize("surface", ["agent", "side"])
async def test_ide_drafts_are_copy_only_even_for_old_clients(
    tmp_path: Path, surface: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, session = _service(tmp_path, surface)
    sid = session.session_id
    fence = '```jarvis-draft\n{"kind":"mail","subject":"Update","body":"Ready"}\n```'
    await svc._emit(  # noqa: SLF001
        sid, {"kind": "assistant_text", "payload": {"turn_id": "t1", "text": fence}}
    )
    await svc._emit(  # noqa: SLF001
        sid, {"kind": "turn_finished", "payload": {"turn_id": "t1", "status": "done"}}
    )
    await svc._open_turn_drafts(sid, "t1")  # noqa: SLF001
    draft = svc.store.list_events(sid)[-1]["payload"]
    assert draft["copy_only"] is True
    assert not draft["preview"]["draft"]["can_save_draft"]
    assert not draft["preview"]["draft"]["senders"]

    async def unexpected_execution(*args: Any) -> None:
        pytest.fail("A preview must never invoke an outbound tool")

    monkeypatch.setattr("dodaios.agent_chat.draft_cards.execute_draft_action", unexpected_execution)
    for action in ("send", "save_draft", "discard"):
        with pytest.raises(ValueError, match="only be edited and copied"):
            await svc.resolve_draft(sid, draft["draft_id"], action)
    assert open_draft_ids(svc.store.list_events(sid)) == [draft["draft_id"]]


async def test_standalone_draft_executes_directly_or_dispatches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, session = _service(tmp_path)
    sid = session.session_id
    fence = (
        "```jarvis-draft\n"
        + json.dumps(
            {
                "kind": "mail",
                "channel": "gmail",
                "to": "ada@known.example",
                "subject": "Hello",
                "body": "Body",
            }
        )
        + "\n```"
    )
    await svc._emit(sid, {"kind": "assistant_text", "payload": {"turn_id": "t1", "text": fence}})  # noqa: SLF001
    await svc._emit(sid, {"kind": "turn_finished", "payload": {"turn_id": "t1", "status": "done"}})  # noqa: SLF001
    await svc._open_turn_drafts(sid, "t1")  # noqa: SLF001
    draft_id = open_draft_ids(svc.store.list_events(sid))[0]
    assert "copy_only" not in svc.store.list_events(sid)[-1]["payload"]

    calls: list[tuple[str, dict[str, Any], str]] = []

    async def fake_exec(tool: str, args: dict[str, Any], action: str) -> tuple[str, Any]:
        calls.append((tool, dict(args), action))
        return ("executed", {"id": "d1", "url": "https://mail.google.com/mail/u/0/#drafts/d1"})

    monkeypatch.setattr("dodaios.agent_chat.draft_cards.execute_draft_action", fake_exec)
    out = await svc.resolve_draft(
        sid,
        draft_id,
        "save_draft",
        edits={"cc": "boss@known.example", "subject": "Hello v2"},
    )
    assert out is not None and out["decision"] == "save_draft"
    assert out["url"].endswith("#drafts/d1")
    assert calls[0][0] == "gmail"
    assert calls[0][1]["cc"] == "boss@known.example"
    assert calls[0][1]["subject"] == "Hello v2"
    assert calls[0][2] == "save_draft"


async def test_live_approval_save_draft_rewrites_action_and_never_sends(tmp_path: Path) -> None:
    class _Mail:
        name = "gmail"
        risk_tier = "ask"
        description = "mail"
        schema: dict[str, Any] = {"type": "object", "properties": {}}

        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        async def execute(self, args: dict[str, Any], ctx: ExecutionContext) -> ToolResult:
            self.calls.append(dict(args))
            return ToolResult(success=True, output={"id": "dr1", "draft": True})

    svc, session = _service(tmp_path)
    sid = session.session_id
    q = svc.subscribe(sid)
    bus = EventBus()
    executor = ToolExecutor(
        bus,
        RiskTierEvaluator(SafetyConfig()),
        ApprovalWorkflow(bus, timeout_s=5.0),
        default_timeout_s=5.0,
    )
    bridge = ChatApprovalBridge(bus)

    async def ask(call_id: str, name: str, args: dict[str, Any], summary: str) -> str:
        return await svc._ask(sid, "t1", call_id, name, args, summary)  # noqa: SLF001

    bridge.arm(
        approval_ref(sid),
        ChatGrant(session_id=sid, turn_id="t1", stance="ask", always_allowed=set(), ask=ask),
    )
    tool = _Mail()
    known_recipients().remember(["ada@known.example"])
    running = asyncio.create_task(
        executor.execute(
            tool,
            {"action": "send_message", "to": "ada@known.example", "subject": "S", "body": "B"},
            config_snapshot={
                "approval_surface": "interactive",
                "approval_ref": approval_ref(sid),
                "approval_timeout_s": 5.0,
            },
        )
    )
    card = (await _next(q, "approval_required"))["payload"]
    assert card["preview"]["draft"]["can_save_draft"] is True

    # Secret edit raises immediately and leaves the card open.
    with pytest.raises(ValueError, match="blocked"):
        svc.resolve_approval(
            sid, card["approval_id"], "allow", edits={"body": "secret sk-" + "b2" * 20}
        )

    assert svc.resolve_approval(
        sid, card["approval_id"], "save_draft", edits={"cc": "copy@known.example", "body": "B2"}
    )
    result = await asyncio.wait_for(running, 5)
    assert result.success, result.error
    assert len(tool.calls) == 1
    assert tool.calls[0]["action"] == "create_draft"
    assert tool.calls[0]["cc"] == "copy@known.example"
    assert tool.calls[0]["body"] == "B2"
    assert "saved this message as a draft" in result.output["approval_edits"]


async def test_gmail_create_draft_and_cc_bcc_headers() -> None:
    seen: list[tuple[str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/profile"):
            return httpx.Response(200, json={"emailAddress": "ruben@example.com"})
        body = json.loads(request.content.decode("utf-8"))
        seen.append((request.url.path, body))
        return httpx.Response(200, json={"id": "draft-1", "message": {"id": "msg-1"}})

    tool = GmailRestTool(
        access_token_provider=lambda: "tok",
        transport=httpx.MockTransport(handler),
    )
    assert tool.risk_tier_for_args({"action": "create_draft"}) == "monitor"
    res = await tool.execute(
        {
            "action": "create_draft",
            "from": "ruben@example.com",
            "to": "support@githubsupport.com",
            "cc": "team@example.com",
            "bcc": "audit@example.com",
            "subject": "Re: Ticket #5119056",
            "thread_id": "thr-99",
            "in_reply_to": "<orig@githubsupport.com>",
            "body": "Hi there",
        },
        ExecutionContext(
            trace_id=uuid4(),
            user_utterance="",
            config={},
            memory_read=None,
            approved_by="user",
        ),
    )
    assert res.success, res.error
    assert res.output["draft"] is True
    assert "#drafts/msg-1" in res.output["url"]
    assert seen[0][0].endswith("/drafts")
    msg = seen[0][1]["message"]
    assert msg["threadId"] == "thr-99"
    raw = base64.urlsafe_b64decode(msg["raw"].encode("ascii")).decode("utf-8")
    assert "Cc: team@example.com" in raw
    assert "Bcc: audit@example.com" in raw
    assert "In-Reply-To: <orig@githubsupport.com>" in raw


def test_lead_and_society_harnesses_carry_draft_card_rule() -> None:
    from dodaios.agent_chat import dodaios_harness as h

    assert DRAFT_CARD_LINE in h.message_lines("antworte mal", continuation=False, brief="\nB")
    assert DRAFT_CARD_LINE in h.lead_message("antworte mal", continuation=True, brief=lambda: "\nB")
    assert DRAFT_CARD_LINE in h.SOCIETY_PREAMBLE
    assert f"`{DRAFT_FENCE}`" in h.ACTING_PREAMBLE
    assert "do NOT call create_draft" in DRAFT_PROTOCOL
    assert "do NOT call create_draft" in DRAFT_CARD_LINE


def test_draft_from_tool_calls_promotes_mcp_and_outlook_create_draft() -> None:
    mcp_events: list[dict[str, Any]] = [
        {"kind": "user_message", "payload": {"text": "antworte mal"}},
        {"kind": "turn_started", "payload": {"turn_id": "t1"}},
        {
            "kind": "tool_call",
            "payload": {
                "turn_id": "t1",
                "call_id": "c1",
                "name": "call_mcp_tool",
                "input": {
                    "ServerName": "jarvis-hands_dodaios",
                    "ToolName": "gmail",
                    "Arguments": {
                        "action": "create_draft",
                        "to": "torsten@example.com",
                        "subject": "Re: PR #2047",
                        "body": "Hey Torsten,\n\nThanks!",
                        "in_reply_to": "<msg@example.com>",
                        "references": "<msg@example.com>",
                        "reply_quote": "Original note",
                    },
                },
            },
        },
        {"kind": "tool_result", "payload": {"turn_id": "t1", "call_id": "c1", "is_error": False}},
    ]
    spec = draft_from_tool_calls(mcp_events, "t1")
    assert spec is not None
    assert spec.kind == "mail" and spec.channel == "gmail" and spec.tool_name == "gmail"
    assert spec.args["action"] == "send_message"
    assert spec.args["to"] == "torsten@example.com"
    assert spec.args["subject"] == "Re: PR #2047"
    assert spec.args["in_reply_to"] == "<msg@example.com>"
    assert spec.preview["draft"]["reply_quote"] == "Original note"

    # Outlook Graph JSON payload is normalized into a mail DraftSpec as well.
    outlook_events: list[dict[str, Any]] = [
        {"kind": "user_message", "payload": {"text": "draft a reply"}},
        {"kind": "turn_started", "payload": {"turn_id": "t2"}},
        {
            "kind": "tool_call",
            "payload": {
                "turn_id": "t2",
                "call_id": "c2",
                "name": "mcp__dodaios__outlook",
                "input": {
                    "action": "create_draft",
                    "body": {
                        "subject": "Hello",
                        "body": {"contentType": "Text", "content": "See you soon"},
                        "toRecipients": [{"emailAddress": {"address": "alex@example.com"}}],
                    },
                },
            },
        },
    ]
    outlook_spec = draft_from_tool_calls(outlook_events, "t2")
    assert outlook_spec is not None and outlook_spec.channel == "outlook"
    assert outlook_spec.args["to"] == "alex@example.com"
    assert outlook_spec.args["body"] == "See you soon"

    # Failed create_draft call, existing outbound approval card, or draft-dispatch turn -> None.
    failed = [
        *mcp_events[:-1],
        {"kind": "tool_result", "payload": {"turn_id": "t1", "call_id": "c1", "is_error": True}},
    ]
    assert draft_from_tool_calls(failed, "t1") is None

    prior_card = open_draft(
        [{"kind": "draft_required", "payload": spec.to_event_payload("t0", "d0")}],
        "d0",
    )
    assert prior_card is not None
    dispatched = [
        {
            "kind": "user_message",
            "payload": {"text": dispatch_prompt(prior_card, spec.args, "save_draft")},
        },
        *mcp_events[1:],
    ]
    assert draft_from_tool_calls(dispatched, "t1") is None


async def test_open_turn_drafts_falls_back_to_create_draft_tool_call(tmp_path: Path) -> None:
    svc, session = _service(tmp_path)
    sid = session.session_id
    await svc._emit(sid, {"kind": "user_message", "payload": {"text": "antworte mal"}})  # noqa: SLF001
    await svc._emit(sid, {"kind": "turn_started", "payload": {"turn_id": "t1"}})  # noqa: SLF001
    await svc._emit(  # noqa: SLF001
        sid,
        {
            "kind": "tool_call",
            "payload": {
                "turn_id": "t1",
                "call_id": "c1",
                "name": "call_mcp_tool",
                "input": {
                    "ServerName": "jarvis-hands_dodaios",
                    "ToolName": "gmail",
                    "Arguments": {
                        "action": "create_draft",
                        "to": "torsten@example.com",
                        "subject": "Re: Issue #2047",
                        "body": "Hey Torsten, thanks!",
                    },
                },
            },
        },
    )
    await svc._emit(  # noqa: SLF001
        sid,
        {"kind": "assistant_text", "payload": {"turn_id": "t1", "text": "The draft is ready."}},
    )
    await svc._emit(sid, {"kind": "turn_finished", "payload": {"turn_id": "t1", "status": "done"}})  # noqa: SLF001
    await svc._open_turn_drafts(sid, "t1")  # noqa: SLF001

    ids = open_draft_ids(svc.store.list_events(sid))
    assert len(ids) == 1
    card = open_draft(svc.store.list_events(sid), ids[0])
    assert card is not None
    assert card.channel == "gmail"
    assert card.args["to"] == "torsten@example.com"


async def test_turn_completion_ignores_draft_block_for_offer_and_language_checks() -> None:
    from types import SimpleNamespace

    from dodaios.agent_chat.turn_completion import TurnCompletion, offer_instead_of_action

    reply = (
        "Hier ist dein Antwort-Entwurf für Torsten:\n\n```jarvis-draft\n"  # i18n-allow
        + json.dumps(
            {
                "kind": "mail",
                "channel": "gmail",
                "to": "torsten@example.com",
                "subject": "Re: Windows resize PR",
                "body": (
                    "Hey Torsten, the repo has not moved yet. Please try again in a few days "
                    "once GitHub Support restores the organization, or email the patch directly."
                ),
            }
        )
        + "\n```"
    )
    assert (
        strip_draft_blocks(reply)
        == "Hier ist dein Antwort-Entwurf für Torsten:"  # i18n-allow
    )
    assert offer_instead_of_action("Schreib Torsten eine Antwort", reply) is False  # i18n-allow

    handle = SimpleNamespace(
        turn_id="t1",
        session=SimpleNamespace(session_id="s1"),
        cancel=asyncio.Event(),
        output_language="de",
        emit=lambda _ev: asyncio.sleep(0),
        request_approval=lambda *_a: asyncio.sleep(0, result="deny"),
    )
    svc = SimpleNamespace(pending_approvals=lambda _sid: [])
    comp = TurnCompletion(svc, handle, "antworte mal", allow_correction=True, lead=True)
    comp.last_text = reply
    comp.finish_event = {"kind": "turn_finished", "payload": {"status": "done"}}
    assert await comp.next_prompt() is None
