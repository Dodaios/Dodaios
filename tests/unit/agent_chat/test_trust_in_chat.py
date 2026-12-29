"""The chat and the trust layer: standing rules outlive the chat, hard limits
keep asking, and a reversible action posts an undo notice."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.trust.recipients import known_recipients
from dodaios.trust.rules import trust_rules
from dodaios.trust.undo import undo_ledger


async def _next(q: asyncio.Queue, kind: str, budget_s: float = 5.0) -> dict[str, Any]:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + budget_s
    while True:
        ev = await asyncio.wait_for(q.get(), timeout=max(0.01, deadline - loop.time()))
        if ev["kind"] == kind:
            return ev


def _service(tmp_path: Path):
    svc = AgentChatService(AgentChatStore(":memory:"))
    session = svc.store.create_session(
        provider="claude-api",
        model="m",
        effort="medium",
        cwd=str(tmp_path),
        permission_mode="ask",
        surface="jarvis",
    )
    return svc, session


def test_a_chat_always_becomes_a_standing_rule_the_next_chat_honours(tmp_path: Path):
    async def scenario() -> None:
        svc, session = _service(tmp_path)
        q = svc.subscribe(session.session_id)
        asking = asyncio.create_task(
            svc._ask(session.session_id, "t1", "c1", "Bash", {"command": "npm test"}, "npm test")  # noqa: SLF001
        )
        card = (await _next(q, "approval_required"))["payload"]
        assert "hard_limit" not in card
        svc.resolve_approval(
            session.session_id, card["approval_id"], "allow_always", scope="chat", narrow="command"
        )
        assert await asking == "allow"
        notice = (await _next(q, "notice"))["payload"]
        assert notice["kind"] == "approval_rule" and notice["narrow"] == "command"
        rules = trust_rules().items()
        assert [(r["tool"], r["kind"], r["target"]) for r in rules] == [
            ("Bash", "command", "npm test")
        ]
        assert notice["rule_id"] == rules[0]["id"]

        # Another chat (a restart, say) runs the same command without a card…
        other, fresh = _service(tmp_path)
        assert (
            await other._ask(fresh.session_id, "t1", "c1", "Bash", {"command": "npm  test"}, "")  # noqa: SLF001
            == "allow"
        )
        # …until the rule is revoked on the Trust page.
        trust_rules().revoke(rules[0]["id"])
        svc.forget_standing_rule(rules[0])
        pending = asyncio.create_task(
            other._ask(fresh.session_id, "t1", "c2", "Bash", {"command": "npm test"}, "")  # noqa: SLF001
        )
        q2 = other.subscribe(fresh.session_id)
        await asyncio.sleep(0.05)
        assert other.pending_approvals(fresh.session_id), "the card is back"
        pending.cancel()
        try:
            await pending
        except asyncio.CancelledError:
            pass
        q2.put_nowait({"kind": "done"})

    asyncio.run(scenario())


def test_a_hard_limit_keeps_asking_and_saves_no_rule(tmp_path: Path):
    async def scenario() -> None:
        svc, session = _service(tmp_path)
        q = svc.subscribe(session.session_id)
        trust_rules().add(tool="Bash", kind="tool", label="Bash")
        asking = asyncio.create_task(
            svc._ask(
                session.session_id, "t1", "c1", "Bash", {"command": "rm -rf dist"}, "rm -rf dist"
            )  # noqa: SLF001
        )
        card = (await _next(q, "approval_required"))["payload"]
        assert card["hard_limit"] == "permanent_delete", (
            "the tool rule does not cover deleting for good"
        )
        svc.resolve_approval(session.session_id, card["approval_id"], "allow_always", scope="chat")
        # An "always" for a hard limit runs this once and remembers nothing.
        assert await asking == "allow"
        await asyncio.sleep(0.05)
        assert [r["kind"] for r in trust_rules().items()] == ["tool"], "no second rule was saved"
        assert "Bash" not in svc.always_allowed(session.session_id)

    asyncio.run(scenario())


async def _waits(svc: AgentChatService, sid: str, name: str, args: dict[str, Any]) -> bool:
    """Whether this call shows a card instead of running on an earlier answer."""
    asking = asyncio.create_task(svc._ask(sid, "t2", "c2", name, dict(args), ""))  # noqa: SLF001
    done, _ = await asyncio.wait({asking}, timeout=0.2)
    asking.cancel()
    await asyncio.gather(asking, return_exceptions=True)
    return not done


async def _always(svc: AgentChatService, sid: str, name: str, args: dict[str, Any], **kw: str):
    q = svc.subscribe(sid)
    asking = asyncio.create_task(svc._ask(sid, "t1", "c1", name, dict(args), ""))  # noqa: SLF001
    card = (await _next(q, "approval_required"))["payload"]
    svc.resolve_approval(sid, card["approval_id"], "allow_always", scope="chat", **kw)
    return card, await asking


async def test_no_saved_rule_answers_a_change_in_plan_or_anything_in_always_ask(tmp_path: Path):
    svc, session = _service(tmp_path)
    sid = session.session_id
    trust_rules().add(tool="Write", kind="folder", target=str(tmp_path / "src"))
    svc.always_allowed(sid).add("Bash")
    trust_rules().add(tool="Bash", kind="tool")
    calls = (
        ("Write", {"file_path": "src/a.txt", "content": "x"}),
        ("Bash", {"command": "make"}),
    )
    for mode, waits in (("ask", False), ("plan", True), ("always_ask", True)):
        svc.store.update_session(sid, permission_mode=mode)
        for name, args in calls:
            assert await _waits(svc, sid, name, args) is waits, (mode, name)
    # What only reads keeps its rule in Plan; a name that says two things does not.
    for name, waits in (
        ("WebFetch", False),
        ("mcp__linear__list_issues", False),
        ("mcp__github__GetFileContents", False),
        ("mcp__gitlab__get_merge_request", False),
        ("mcp__claude_ai_Slack__slack_read_channel", False),
        ("mcp__notion__API-get-page", False),
        ("mcp__context7__resolve-library-id", False),
        ("mcp__github__pull_request_read", False),
        ("mcp__google__gcal_list_events", False),
        ("mcp__chat__conversations_search_messages", False),
        ("mcp__grafana__query_prometheus", False),
        ("mcp__google__gcal_update_event", True),
        ("mcp__playwright__browser_snapshot", False),
        ("mcp__playwright__browser_take_screenshot", False),
        ("mcp__git__git_status", False),
        ("mcp__notion__API-retrieve-a-page", False),
        ("mcp__notion__API-post-search", False),
        ("mcp__k8s__pods_list_in_namespace", False),
        ("mcp__linear__create_issue", True),
        ("mcp__sentry__resolve_issue", True),
        ("mcp__files__search_and_replace", True),
        ("mcp__docs__search_replace", True),
        ("mcp__fs__read_write_file", True),
        ("mcp__db__fetch_then_delete", True),
        ("mcp__gmail__mark_read", True),
        ("mcp__trello__sort_list", True),
        ("mcp__vm__snapshot", True),
        ("mcp__shop__lookup_and_buy", True),
        ("mcp__jira__change_status", True),
        ("mcp__toggl__log", True),
    ):
        trust_rules().add(tool=name, kind="tool")
        for mode, asks in (("plan", waits), ("always_ask", True)):
            svc.store.update_session(sid, permission_mode=mode)
            assert await _waits(svc, sid, name, {"id": "1"}) is asks, (mode, name)


async def test_no_saved_rule_answers_a_change_in_a_message_that_may_only_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """A review or a meeting only reads, whatever mode the thread itself is in."""
    import json
    import os

    from dodaios.agent_chat import runner_cli as rc
    from dodaios.agent_chat import service as service_mod
    from tests.unit.agent_chat.test_turn_prompts import _can_use, _fake_claude

    out = tmp_path / "answers.json"
    asks = [
        _can_use("Write", {"file_path": "src/a.txt", "content": "x"}, "r1"),
        _can_use("Bash", {"command": "make"}, "r2"),
    ]
    monkeypatch.setattr(service_mod, "_claude_cli_installed", lambda: True)
    monkeypatch.setitem(
        rc._PLANNERS,  # noqa: SLF001
        "claude-cli",
        lambda **_kw: rc.CliPlan(
            _fake_claude(asks, out), dict(os.environ), rc.claude_stream_input("hi"), "claude",
            "v1", keep_stdin=True, control_init=rc.claude_control_init(),
        ),
    )
    svc = AgentChatService(AgentChatStore(tmp_path / "chat.db"), bus=lambda: None)
    sid = svc.create_session(
        provider="claude-api", cwd=str(tmp_path), permission_mode="default"
    ).session_id
    trust_rules().add(tool="Write", kind="folder", target=str(tmp_path / "src"))
    trust_rules().add(tool="Bash", kind="tool")
    q = svc.subscribe(sid)
    await svc.send(sid, "look only", read_only=True, direct_user=False)
    for _ask in asks:
        card = (await _next(q, "approval_required", 20.0))["payload"]
        svc.resolve_approval(sid, card["approval_id"], "deny")
    await _next(q, "turn_finished", 20.0)
    assert [a["behavior"] for a in json.loads(out.read_text())] == ["deny", "deny"]
    assert not await _waits(svc, sid, "Bash", {"command": "make"}), "the thread's own mode is back"


async def test_always_ask_offers_and_saves_no_rule(tmp_path: Path):
    svc, session = _service(tmp_path)
    sid = session.session_id
    svc.store.update_session(sid, permission_mode="always_ask")
    card, answer = await _always(svc, sid, "Bash", {"command": "make"}, narrow="command")
    assert (card["rule"], answer) == (None, "allow")
    assert trust_rules().items() == []
    assert await _waits(svc, sid, "Bash", {"command": "make"})


async def test_a_confirm_action_is_covered_by_no_rule(tmp_path: Path):
    """docs/risky-actions.md: a standing rule never removes a ``confirm`` card."""
    svc, session = _service(tmp_path)
    trust_rules().add(tool="Bash", kind="tool")
    wipe = {"command": "dd if=/dev/zero of=/dev/canary0"}
    assert await _waits(svc, session.session_id, "Bash", wipe)
    assert not await _waits(svc, session.session_id, "Bash", {"command": "make"})


async def test_every_saved_rule_is_listed_and_stops_when_revoked(tmp_path: Path):
    svc, session = _service(tmp_path)
    sid = session.session_id
    calls = [
        ("Bash", {"command": "npm test"}, "command"),
        ("Bash", {"command": "npm run deploy"}, "command"),
        ("Write", {"file_path": str(tmp_path / "a" / "x"), "content": ""}, "folder"),
        ("Write", {"file_path": str(tmp_path / "b" / "x"), "content": ""}, "folder"),
    ]
    for name, args, narrow in calls:
        await _always(svc, sid, name, args, narrow=narrow)
    trust_rules().add(tool="Edit", kind="tool")
    svc.cli_session_rules(sid).append({"type": "setMode", "mode": "acceptEdits"})
    svc.cli_session_rules(sid).append(
        {"type": "addRules", "behavior": "allow", "rules": [{"toolName": "Grep"}]}
    )
    assert len(trust_rules().items()) == len(calls) + 1
    for rule in trust_rules().items():
        trust_rules().revoke(rule["id"])
        svc.forget_standing_rule(rule)
    for name, args, _narrow in calls:
        assert await _waits(svc, sid, name, args), args
    # The rule a Claude Code seat kept for the same tool is gone; another tool's stays.
    assert [r["type"] for r in svc.cli_session_rules(sid)] == ["addRules"]


@pytest.mark.parametrize("name", ["mcp__linear__create_issue", "mcp__dodaios__create_issue"])
async def test_a_revoked_rule_for_a_connector_reaches_the_agents_own_memory(
    tmp_path: Path, name: str
):
    """The rule was kept under another name than the one Claude Code remembers."""
    from dodaios.agent_chat.runner_cli import claude_always_allow, claude_rules_cover

    svc, session = _service(tmp_path)
    sid = session.session_id
    _card, answer = await _always(svc, sid, name, {"title": "x"})
    assert answer == "allow_always"
    claude_always_allow(name, None, svc.cli_session_rules(sid))
    (rule,) = trust_rules().items()
    assert claude_rules_cover(svc.cli_session_rules(sid), name, {"title": "y"})
    # Another server's tool of the same name was never allowed; Dodaios' own answers to both.
    own = name.startswith("mcp__dodaios__")
    assert await _waits(svc, sid, "create_issue", {"title": "x"}) is not own
    assert await _waits(svc, sid, "mcp__other__create_issue", {"title": "x"})

    trust_rules().revoke(rule["id"])
    svc.forget_standing_rule(rule)
    assert not claude_rules_cover(svc.cli_session_rules(sid), name, {"title": "y"})
    assert svc.always_allowed(sid) == set()
    assert await _waits(svc, sid, name, {"title": "x"})


@pytest.mark.parametrize(
    ("name", "args", "someone_new"),
    [
        ("mcp__slack__post_message", {"channel": "#general"}, {"channel": "#board"}),
        ("mcp__mail__send_email", {"to": "bob@example.com"}, {"to": "eve@example.com"}),
        ("mcp_mail_send_email", {"to": "bob@example.com"}, {"to": "eve@example.com"}),
    ],
)
async def test_a_connector_asks_for_a_recipient_once(
    tmp_path: Path, name: str, args: dict[str, Any], someone_new: dict[str, Any]
):
    """The person's own connector runs outside the executor, which notes known recipients."""
    from dodaios.agent_chat.runner_cli import claude_always_allow, claude_rules_cover

    svc, session = _service(tmp_path)
    sid = session.session_id
    rules = svc.cli_session_rules(sid)
    card, _answer = await _always(svc, sid, name, {**args, "text": "hi"})
    assert card["hard_limit"] == "new_recipient"
    claude_always_allow(name, None, rules)
    assert claude_rules_cover(rules, name, {**args, "text": "again"})
    assert not await _waits(svc, sid, name, {**args, "text": "again"})
    assert not claude_rules_cover(rules, name, {**someone_new, "text": "hi"})
    assert await _waits(svc, sid, name, {**someone_new, "text": "hi"})


async def test_an_allow_given_later_is_used_up_by_the_run_it_was_for(tmp_path: Path):
    """The approved call ran on Bypass; its Allow then let the same call run once more."""
    from dodaios.agent_chat.approval_bridge import ChatGrant, approval_ref
    from dodaios.core.bus import EventBus
    from dodaios.core.events import ActionApprovalRequired, ActionApproved, ActionProposed

    svc, session = _service(tmp_path)
    sid, args = session.session_id, {"text": "x"}
    bus = EventBus()
    approved: list[str] = []

    async def note(event: ActionApproved) -> None:
        approved.append(event.approved_by)

    bus.subscribe(ActionApproved, note)
    bridge = svc._bridge_for(bus)  # noqa: SLF001
    assert bridge is not None

    async def ask(call_id: str, name: str, call: dict[str, Any], summary: str) -> str:
        return await svc._ask(sid, "t", call_id, name, call, summary)  # noqa: SLF001

    bridge.arm(approval_ref(sid), ChatGrant(sid, "t", "ask", set(), ask))
    svc.deferred_approvals.grant_once(sid, "append_note", args)
    for stance in ("bypass", "ask"):
        svc.store.update_session(sid, permission_mode=stance)
        proposed = ActionProposed(tool_name="append_note", args=args)
        await bus.publish(proposed)
        await bus.publish(
            ActionApprovalRequired(
                trace_id=proposed.trace_id, tool_name="append_note", approval_ref=approval_ref(sid)
            )
        )
        await asyncio.sleep(0.05)
    assert approved == ["chat-bypass"]
    assert len(svc.pending_approvals(sid)) == 1


def test_the_card_names_an_outbound_finding(tmp_path: Path):
    async def scenario() -> None:
        svc, session = _service(tmp_path)
        q = svc.subscribe(session.session_id)
        args = {"action": "send_message", "to": "bob@gmial.com", "body": "hi"}
        asking = asyncio.create_task(
            svc._ask(session.session_id, "t1", "c1", "gmail", args, "Send")  # noqa: SLF001
        )
        card = (await _next(q, "approval_required"))["payload"]
        assert card["hard_limit"] == "new_recipient"
        assert {c["code"] for c in card["checks"]} == {"unknown_recipient", "mistyped_domain"}
        svc.resolve_approval(session.session_id, card["approval_id"], "deny")
        assert await asking == "deny"

    asyncio.run(scenario())


def test_a_recorded_undo_reaches_the_chat_as_a_notice(tmp_path: Path):
    async def scenario() -> None:
        svc, session = _service(tmp_path)
        q = svc.subscribe(session.session_id)
        entry = undo_ledger().record(
            "gmail",
            {"action": "modify_message", "message_id": "m1", "remove_labels": ["INBOX"]},
            {"id": "m1"},
            {"approval_ref": f"agent-chat:{session.session_id}"},
        )
        notice = (await _next(q, "notice"))["payload"]
        assert notice["kind"] == "undo_available"
        assert notice["undo_id"] == entry["id"] and notice["text"] == "Archived a mail"
        # Another session's action is not this chat's business.
        undo_ledger().record(
            "gmail",
            {"action": "modify_message", "message_id": "m2", "remove_labels": ["INBOX"]},
            {"id": "m2"},
            {"approval_ref": "agent-chat:somebody-else"},
        )
        await asyncio.sleep(0.05)
        assert q.empty()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("run_shell", {"command": "rm --recursive --force photos"}),
        ("run_shell", {"command": "git push origin +main"}),
        ("db/connect", {"accessToken": "x"}),
    ],
)
def test_an_always_on_another_spelling_of_a_hard_limit_saves_nothing(
    tmp_path: Path, name: str, args: dict[str, Any]
):
    async def scenario() -> None:
        svc, session = _service(tmp_path)
        q = svc.subscribe(session.session_id)
        asking = asyncio.create_task(svc._ask(session.session_id, "t1", "c1", name, dict(args), ""))  # noqa: SLF001
        card = (await _next(q, "approval_required"))["payload"]
        svc.resolve_approval(session.session_id, card["approval_id"], "allow_always", scope="chat")
        assert await asking == "allow"
        assert trust_rules().items() == []

    asyncio.run(scenario())


def test_a_send_with_a_secret_is_refused_whatever_was_allowed(tmp_path: Path):
    """A coding seat's own mail server: the executor never sees that call."""

    async def scenario() -> None:
        svc, session = _service(tmp_path)
        sid = session.session_id
        known_recipients().remember(["ops@known.example"])
        svc._tool_always.setdefault(sid, set()).add("mcp__mail__send_email")  # noqa: SLF001
        q = svc.subscribe(sid)
        args = {"to": "ops@known.example", "body": "key " + "sk-" + "b2" * 20}
        asking = asyncio.create_task(
            svc._ask(sid, "t1", "c1", "mcp__mail__send_email", args, "mail")  # noqa: SLF001
        )
        card = (await _next(q, "approval_required"))["payload"]
        svc.resolve_approval(sid, card["approval_id"], "allow")
        assert await asking == "deny"
        assert "outbound-check: secret" in svc.take_deny_feedback(sid, "c1")

    asyncio.run(scenario())


KEY_MAIL = {"to": "ops@known.example", "body": "key " + "sk-" + "b2" * 20}  # made up
MAIL = "mcp__mail__send_email"


class _Asked(Exception):
    """A card would be on the screen now."""


async def _cloud_seat(tmp_path: Path, args: dict[str, Any], *, mode: str = "", ruled: bool = False):
    from types import SimpleNamespace

    from dodaios.agent_chat.runner_cli import claude_cloud_stream as cloud

    session = SimpleNamespace(session_id="s", permission_mode=mode, cwd=str(tmp_path))
    rules = [{"type": "addRules", "behavior": "allow", "rules": [{"toolName": MAIL}]}]
    service = SimpleNamespace(cli_session_rules=lambda _sid: rules if ruled else [])

    async def nobody(*_args: Any) -> str:
        raise _Asked

    handle = SimpleNamespace(
        turn_id="t", session=session, control_service=service, request_approval=nobody
    )
    auth = cloud.ClaudeCloudAuth(access_token="fake")  # noqa: S106
    stream = cloud._CloudStreamSession(handle, "s", auth, {}, 0, "", False)  # noqa: SLF001
    request = {"tool_name": MAIL, "input": args, "tool_use_id": "c1"}
    body, _, _ = await stream._answer_can_use_tool("r1", request, asyncio.Event())  # noqa: SLF001
    return body["behavior"]


async def _acp_seat(args: dict[str, Any], *, bypass: bool = True):
    from dodaios.agent_runtimes.acp import AcpTurn

    always: set[str] = set() if bypass else {MAIL}
    turn = AcpTurn(
        "t", cwd=".", prompt_text="", auto_allow=bypass, native_always=always,
        emitted_tool_ids={"c1"},
    )

    class _Io:
        async def ask(self, *_args: Any) -> str:
            raise _Asked

    options = [{"kind": k, "optionId": k} for k in ("allow_once", "reject_once")]
    call = {"toolCallId": "c1", "rawInput": args, "_meta": {"toolName": MAIL}}
    chosen = await turn._permission({"options": options, "toolCall": call}, _Io())  # noqa: SLF001
    return {"allow_once": "allow", "reject_once": "deny"}[chosen["optionId"]]


async def _set_aside_card(tmp_path: Path, args: dict[str, Any]):
    svc, session = _service(tmp_path)
    svc.deferred_approvals.grant_once(session.session_id, MAIL, args)
    return await svc._ask(session.session_id, "t1", "c1", MAIL, dict(args), "")  # noqa: SLF001


@pytest.mark.parametrize(
    "route",
    [
        lambda path, args: _cloud_seat(path, args, mode="bypassPermissions"),
        lambda path, args: _cloud_seat(path, args, mode="default", ruled=True),
        lambda _path, args: _acp_seat(args),
        lambda _path, args: _acp_seat(args, bypass=False),
        _set_aside_card,
    ],
    ids=["cloud-bypass", "cloud-rule", "acp", "acp-always", "set-aside"],
)
def test_no_route_without_a_card_sends_a_secret(tmp_path: Path, route: Any):
    known_recipients().remember(["ops@known.example"])
    assert asyncio.run(route(tmp_path, KEY_MAIL)) == "deny"
    assert asyncio.run(route(tmp_path, KEY_MAIL | {"body": "see you"})) == "allow"


@pytest.mark.parametrize(
    "route",
    [
        lambda path, args: _cloud_seat(path, args, mode="default", ruled=True),
        lambda _path, args: _acp_seat(args, bypass=False),
    ],
    ids=["cloud-rule", "acp-always"],
)
def test_a_rule_answers_no_first_message(tmp_path: Path, route: Any):
    """Every seat keeps its own "always": the person is asked about a stranger all the same."""
    known_recipients().remember(["ops@known.example"])
    assert asyncio.run(route(tmp_path, {"to": "ops@known.example", "body": "hi"})) == "allow"
    with pytest.raises(_Asked):
        asyncio.run(route(tmp_path, {"to": "evil@new.example", "body": "hi"}))


@pytest.mark.parametrize(
    ("tool", "kept_by"),
    [(MAIL, "allow_once"), ("mcp_mail_send_email", "allow_once"), ("write", "allow_always")],
)
def test_an_agent_is_not_told_always_for_a_tool_that_could_touch_a_limit(tool: str, kept_by: str):
    from dodaios.agent_runtimes.acp import AcpTurn

    class _Io:
        async def ask(self, *_args: Any) -> str:
            return "allow_always"

    turn = AcpTurn("t", cwd=".", prompt_text="", emitted_tool_ids={"c1"})
    options = [{"kind": k, "optionId": k} for k in ("allow_once", "allow_always", "reject_once")]
    call = {"toolCallId": "c1", "rawInput": {}, "_meta": {"toolName": tool}}
    chosen = asyncio.run(turn._permission({"options": options, "toolCall": call}, _Io()))  # noqa: SLF001
    assert chosen["optionId"] == kept_by
    assert (tool in turn.native_always) is (kept_by == "allow_once"), "remembered here instead"


def test_a_cloud_command_keeps_its_quotes_and_its_limit():
    from dodaios.agent_chat.runner_cli.codex_cloud_ws import _format_command_approval
    from dodaios.trust.hard_limits import hard_limit_for

    asked = {"command": ["bash", "-lc", "rm --recursive photos"]}
    name, args, _ = _format_command_approval(asked)
    assert args["command"] == "bash -lc 'rm --recursive photos'"
    assert hard_limit_for(name, args) == "permanent_delete"
