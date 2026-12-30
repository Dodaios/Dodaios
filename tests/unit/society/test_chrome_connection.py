"""The extension transport and task adapter are tested without a real browser."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from dodaios.society.browser.bridge import execute_live
from dodaios.society.browser.chrome import ChromeConnections
from dodaios.society.browser.extension_session import ChromeSession
from tests.unit.society.test_browser_commit_gate import _answer_cards, rt  # noqa: F401


class FakeSocket:
    def __init__(self):
        self.incoming = asyncio.Queue()
        self.sent = asyncio.Queue()
        self.closed = False

    async def receive_json(self):
        value = await self.incoming.get()
        if isinstance(value, BaseException):
            raise value
        return value

    async def send_json(self, value):
        await self.sent.put(value)

    async def close(self, code=1000):
        if not self.closed:
            self.closed = True
            await self.incoming.put(ConnectionError("closed"))


async def test_disconnect_fails_pending_and_never_replays_on_reconnect():
    broker, first = ChromeConnections(), FakeSocket()
    reader = asyncio.create_task(broker.attach("profile", first))
    await asyncio.sleep(0)
    command = asyncio.create_task(broker.request("profile", "action", {}))
    await first.sent.get()
    await first.incoming.put(ConnectionError("connection lost"))
    await reader
    with pytest.raises(RuntimeError, match="not replayed"):
        await command
    assert not broker.connected("profile")
    second = FakeSocket()
    newer = asyncio.create_task(broker.attach("profile", second))
    await asyncio.sleep(0)
    assert second.sent.empty()
    await broker.close()
    await newer


async def test_replacement_does_not_let_old_cleanup_remove_new_transport():
    broker, first, second = ChromeConnections(), FakeSocket(), FakeSocket()
    reader = asyncio.create_task(broker.attach("profile", first))
    await asyncio.sleep(0)
    async def authorize():
        return True

    newer = asyncio.create_task(broker.attach("profile", second, authorize=authorize))
    assert (await second.sent.get())["kind"] == "connected"
    await reader
    assert broker.connected("profile")
    request = asyncio.create_task(broker.request("profile", "observe", {}))
    sent = await second.sent.get()
    await second.incoming.put(
        {
            "kind": "response",
            "id": sent["id"],
            "ok": True,
            "result": {"url": "https://example.com/"},
        }
    )
    assert (await request)["url"] == "https://example.com/"
    await broker.close()
    await newer


async def test_invalid_protocol_is_terminal_and_closes_socket():
    broker, socket = ChromeConnections(), FakeSocket()
    reader = asyncio.create_task(broker.attach("profile", socket))
    await socket.incoming.put({"kind": "evaluate", "expression": "untrusted"})
    await reader
    assert socket.closed
    assert not broker.connected("profile")


async def test_action_response_timeout_revokes_transport_without_replaying():
    broker, socket = ChromeConnections(), FakeSocket()
    reader = asyncio.create_task(broker.attach("profile", socket))
    await asyncio.sleep(0)
    command = asyncio.create_task(broker.request("profile", "action", {}, timeout=0.02))
    dispatched = await socket.sent.get()
    assert dispatched["op"] == "action"
    with pytest.raises(TimeoutError):
        await command
    await reader
    assert not broker.connected("profile")
    assert socket.closed and socket.sent.empty()


async def test_timeout_closes_socket_before_its_session_cancels_the_request(tmp_path):
    class YieldingCloseSocket(FakeSocket):
        async def close(self, code=1000):
            await asyncio.sleep(0)
            await super().close(code)

    broker, socket = ChromeConnections(), YieldingCloseSocket()
    reader = asyncio.create_task(broker.attach("profile", socket))
    await asyncio.sleep(0)
    session = ChromeSession("agent", "profile", broker, ["example.com"], tmp_path)
    session._run_task = asyncio.create_task(broker.request("profile", "action", {}, timeout=0.02))
    await socket.sent.get()
    with pytest.raises((TimeoutError, asyncio.CancelledError)):
        await session._run_task
    await asyncio.wait_for(reader, timeout=1)
    assert socket.closed and session.closed and not broker.connected("profile")
    session._run_task = None
    await session.close()


async def test_credential_rotation_rejects_an_older_waiting_handshake():
    broker, socket = ChromeConnections(), FakeSocket()
    entered, release = asyncio.Event(), asyncio.Event()
    authorized = True

    async def rotation():
        nonlocal authorized
        entered.set()
        await release.wait()
        authorized = False

    async def authenticate():
        return authorized

    rotating = asyncio.create_task(broker.change_credentials("profile", rotation))
    await entered.wait()
    older_handshake = asyncio.create_task(broker.attach("profile", socket, authorize=authenticate))
    await asyncio.sleep(0)
    release.set()
    await asyncio.gather(rotating, older_handshake)
    assert socket.closed and not broker.connected("profile")
    assert socket.sent.empty()


class FakeConnection:
    def __init__(self, blocked=False):
        self.operations = []
        self.blocked = blocked
        self.callback = None

    def subscribe(self, _profile_id, callback):
        self.callback = callback
        return lambda: None

    async def request(self, _profile_id, op, args):
        self.operations.append((op, args))
        if op == "observe":
            return {
                "blocked": self.blocked,
                "url": "https://example.com/",
                "observation_id": "fresh",
                "identity": "@example",
            }
        return {"ok": True}


class TimeoutAfterDispatch(FakeConnection):
    async def request(self, profile_id, op, args):
        result = await super().request(profile_id, op, args)
        if op == "action":
            raise TimeoutError("The action response was lost")
        return result


async def test_uncertain_action_stops_planner_trace_even_if_executor_catches_timeout(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from dodaios.society.browser.live import LiveSessions

    connection = TimeoutAfterDispatch()
    session = await ChromeSession(
        "agent", "profile", connection, ["example.com"], tmp_path
    ).initialize()
    session.profile_binding = SimpleNamespace(kind="chrome")
    live = LiveSessions(tmp_path)
    live.sessions["agent"] = session

    async def ensure(_agent):
        return session

    async def llm(_payload):
        return {"ok": True, "text": '{"action":{"click":{"index":1}}}'}

    async def executor(payload):
        try:
            await payload["apply"]()
        except TimeoutError:
            return {"ok": False, "error": "timeout"}
        raise AssertionError("Expected the fixture timeout")

    monkeypatch.setattr(live, "ensure", ensure)
    result = await live.run(
        SimpleNamespace(agent_id="agent", model="fake"),
        task="Publish",
        max_steps=1,
        llm=llm,
        action=executor,
        trace_id="turn",
    )
    assert result["uncertain"] and "may have completed" in result["error"]
    assert ("agent", "turn") in live.stopped_turns
    assert len([op for op, _ in connection.operations if op == "action"]) == 1
    await live.close()


async def test_model_action_requires_gate_apply_and_carries_fresh_identity(tmp_path):
    connection = FakeConnection()
    session = await ChromeSession(
        "agent", "profile", connection, ["example.com"], tmp_path
    ).initialize()
    answers = iter([{"action": {"click": {"index": 1}}}, {"done": "Observed completion"}])
    approvals = []

    async def llm(_payload):
        return {"ok": True, "text": json.dumps(next(answers))}

    async def action(payload):
        approvals.append(payload)
        result = await payload["apply"]()
        with pytest.raises(RuntimeError, match="expired"):
            await payload["apply"]()
        return result

    session.rpc = {"llm": llm, "action": action}
    result = await session.command("run", {"task": "Click the approved button", "max_steps": 3})
    assert result["ok"]
    applied = [args for op, args in connection.operations if op == "action"]
    assert len(applied) == len(approvals) == 1
    assert applied[0]["expected_identity"] == "@example"
    assert applied[0]["observation_id"] == "fresh"
    await session.close()


@pytest.mark.parametrize(
    ("step", "url"),
    [
        ({"navigate": {"url": "https://mail.example.com/"}}, "https://example.com/"),
        ({"click": {"index": 1}}, "https://example.com/"),
        ({"wait": {}}, "https://mail.example.com/inbox"),
    ],
)
async def test_an_agents_exact_limit_holds_in_the_persons_chrome(tmp_path, step, url):
    """The extension opens every subdomain of the profile's sites; this agent has one host."""

    class Page(FakeConnection):
        async def request(self, profile_id, op, args):
            result = await super().request(profile_id, op, args)
            if op == "observe":
                link = {"index": 1, "tag": "a", "href": "https://mail.example.com/"}
                result.update(url=url, elements=[link])
            return result

    connection, prompts = Page(), []
    session = await ChromeSession(
        "agent", "profile", connection, ["example.com"], tmp_path, ["example.com"]
    ).initialize()

    async def llm(payload):
        prompts.append(payload)
        return {"ok": True, "text": json.dumps({"action": step})}

    async def action(payload):
        return await payload["apply"]()

    session.rpc = {"llm": llm, "action": action}
    result = await session.command("run", {"task": "Read the mail", "max_steps": 2})
    assert not result["ok"] and "allowed sites" in result["error"]
    assert "action" not in [op for op, _ in connection.operations]
    assert ("mail.example.com/inbox" not in json.dumps(prompts))
    await session.close()


@pytest.mark.parametrize(
    "element",
    [
        {"tag": "button", "label": "Buy now"},
        {"tag": "button", "label": "Send money"},
        # A button drawn as a link: the page reports the resolved address.
        {"tag": "a", "label": "Buy now", "href": "https://example.com/#"},
        {"tag": "a", "label": "Delete account", "href": "https://example.com/"},
    ],
)
@pytest.mark.parametrize("mode", ["default", "bypass"])
async def test_a_committing_click_in_the_persons_chrome_asks_outside_bypass(
    rt, tmp_path, mode, element  # noqa: F811
):
    class Shop(FakeConnection):
        async def request(self, profile_id, op, args):
            result = await super().request(profile_id, op, args)
            if op == "observe":
                result["elements"] = [{"index": 1, **element}]
            return result

    agent = await rt.roster.get(rt.lead_id)
    if mode == "bypass":
        agent, _ = await rt.roster.create(name="Nala", provider="openai", approval_mode="bypass")
    connection, cards = Shop(), []
    session = await ChromeSession(
        agent.agent_id, "profile", connection, ["example.com"], tmp_path
    ).initialize()

    async def ensure(_agent):
        return session

    class Brain:
        async def complete(self, _request):
            step = json.dumps({"action": {"click": {"index": 1}}})
            yield SimpleNamespace(content=step, usage=None)

    rt.browser.live.ensure = ensure
    rt.browser.live.sessions[agent.agent_id] = session
    rt.browser.live.model_resolver = lambda _: Brain()
    person = _answer_cards(rt, approve=False, seen=cards)
    try:
        context = SimpleNamespace(trace_id="t", config={})
        await execute_live(
            rt, agent, rt.browser, {"task": "Look at the shop", "max_steps": 1}, context
        )
    finally:
        person.cancel()
    clicked = "action" in [op for op, _ in connection.operations]
    if mode == "bypass":
        assert clicked and cards == []
    else:
        assert not clicked and len(cards) == 1 and element["label"] in cards[0].summary


async def test_what_stands_around_a_control_goes_to_the_gate_and_not_to_the_model(tmp_path):
    question = {"context": "Pay 4999 EUR to Mallory?", "in_dialog": "1", "buttons": "Go\nNo"}

    class Shop(FakeConnection):
        async def request(self, profile_id, op, args):
            result = await super().request(profile_id, op, args)
            if op == "observe":
                result["elements"] = [
                    {"index": 1, "tag": "button", "label": "Go", "box": 0},
                    {"index": 2, "tag": "a", "label": "x", "href": "http://[domain]/", "box": -1},
                ]
                result["boxes"] = [question]
            return result

    session = await ChromeSession(
        "agent", "profile", Shop(), ["example.com"], tmp_path, ("example.com",)
    ).initialize()
    prompts, targets, clicks = [], [], iter([1, 2])

    async def llm(payload):
        prompts.append(str(payload["messages"]))
        return {"ok": True, "text": json.dumps({"action": {"click": {"index": next(clicks)}}})}

    async def action(payload):
        targets.append(payload["target"])
        return await payload["apply"]()

    session.rpc = {"llm": llm, "action": action}
    await session.command("run", {"task": "Pay", "max_steps": 2})
    assert question.items() <= targets[0].items()
    assert (targets[1]["label"], targets[1]["context"]) == ("x", "")
    assert "Mallory" not in "".join(prompts)
    await session.close()


async def test_an_answer_that_took_a_while_carries_what_the_person_was_asked_about(
    tmp_path, monkeypatch
):
    """The extension compares it with the control before it clicks (``page.mjs``)."""
    from dodaios.society.browser import extension_session

    monkeypatch.setattr(extension_session, "_ANSWER_WAIT_S", 0.05)

    class Shop(FakeConnection):
        async def request(self, profile_id, op, args):
            result = await super().request(profile_id, op, args)
            if op == "observe":
                result["elements"] = [{"index": 1, "tag": "button", "label": "Pay 5 EUR"}]
            return result

    connection = Shop()
    session = await ChromeSession(
        "agent", "profile", connection, ["example.com"], tmp_path
    ).initialize()
    waits = iter([0.1, 0])

    async def llm(_payload):
        return {"ok": True, "text": '{"action":{"click":{"index":1}}}'}

    async def action(payload):
        await asyncio.sleep(next(waits))
        return await payload["apply"]()

    session.rpc = {"llm": llm, "action": action}
    await session.command("run", {"task": "Pay", "max_steps": 2})
    asked, quick = [args for op, args in connection.operations if op == "action"]
    assert asked["expected_label"] == "Pay 5 EUR"
    assert asked["waited_s"] > extension_session._ANSWER_WAIT_S  # a coarse clock may say 0.094
    assert "expected_label" not in quick
    await session.close()


async def test_changed_credentials_close_the_open_connection():
    broker, socket = ChromeConnections(), FakeSocket()
    reader = asyncio.create_task(broker.attach("profile", socket))
    await asyncio.sleep(0)
    assert broker.connected("profile")

    async def rotate():
        return "new"

    assert await broker.change_credentials("profile", rotate) == "new"
    await reader
    assert socket.closed and not broker.connected("profile")


@pytest.mark.parametrize("blocked", [True, False])
async def test_login_or_denied_action_cannot_reach_browser(tmp_path, blocked):
    connection = FakeConnection(blocked)
    session = await ChromeSession("agent", "profile", connection, [], tmp_path).initialize()
    llm_calls = []

    async def llm(payload):
        llm_calls.append(payload)
        return {"ok": True, "text": '{"action":{"click":{"index":1}}}'}

    async def denied(_payload):
        return {"ok": False}

    session.rpc = {"llm": llm, "action": denied}
    result = await session.command("run", {"task": "Continue"})
    assert not result["ok"]
    assert not any(op == "action" for op, _ in connection.operations)
    assert bool(llm_calls) is not blocked
    await session.close()


async def test_manual_takeover_cancels_inference_before_allowing_login(tmp_path):
    connection = FakeConnection()
    session = await ChromeSession("agent", "profile", connection, [], tmp_path).initialize()
    entered = asyncio.Event()

    async def llm(_payload):
        entered.set()
        await asyncio.Event().wait()

    session.rpc = {"llm": llm, "action": llm}
    run = asyncio.create_task(session.command("run", {"task": "Read page"}))
    await entered.wait()
    await session.command("takeover", {"enabled": True})
    with pytest.raises(asyncio.CancelledError):
        await run
    assert session.state["manual"] and session.state["preview_paused"]
    assert not any(op == "action" for op, _ in connection.operations)
    await session.close()


async def test_manual_pause_keeps_viewer_alive_without_reading_chrome(tmp_path):
    connection = FakeConnection()
    session = await ChromeSession("agent", "profile", connection, [], tmp_path).initialize()
    await session.command("takeover", {"enabled": True})
    viewer = asyncio.Queue()
    session.subscribers.add(viewer)
    await session.command("subscribe", {"enabled": True})
    for _ in range(2):
        event = await asyncio.wait_for(viewer.get(), 1.5)
        assert event["kind"] == "state"
        assert event["manual"] and event["preview_paused"]
        assert event["url"] == "" and event["tabs"] == []
    assert not any(op in {"snapshot", "observe"} for op, _ in connection.operations)
    await session.close()


@pytest.mark.parametrize(
    "action",
    [
        {"evaluate": {"code": "1"}},
        {"click": {"index": True}},
        {"navigate": {"url": "https://example.com", "cdp": {}}},
        {"scroll": {"dy": float("inf")}},
    ],
)
def test_model_cannot_expand_action_schema(action):
    with pytest.raises(ValueError):
        ChromeSession._validate_action(action)


async def _run_with_answers(tmp_path, texts, max_steps=2):
    """Runs one browser task where the planner model replies with ``texts`` in order."""
    connection = FakeConnection()
    session = await ChromeSession(
        "agent", "profile", connection, ["example.com"], tmp_path
    ).initialize()
    replies = iter(texts)
    prompts = []

    async def llm(payload):
        prompts.append(payload["messages"])
        return {"ok": True, "text": next(replies)}

    async def action(payload):
        return await payload["apply"]()

    session.rpc = {"llm": llm, "action": action}
    result = await session.command("run", {"task": "Check the page", "max_steps": max_steps})
    applied = [args["action"] for op, args in connection.operations if op == "action"]
    await session.close()
    return result, applied, prompts


async def test_a_step_refused_because_its_element_changed_is_decided_anew(tmp_path):
    """The extension refuses it before anything reaches the page, so the task goes on."""

    class ChangedOnce(FakeConnection):
        async def request(self, profile_id, op, args):
            result = await super().request(profile_id, op, args)
            if op == "action" and [name for name, _ in self.operations].count("action") == 1:
                return {"ok": False, "changed": True, "error": "The element changed"}
            return result

    connection = ChangedOnce()
    session = await ChromeSession(
        "agent", "profile", connection, ["example.com"], tmp_path
    ).initialize()
    click = '{"action": {"click": {"index": 1}}}'
    replies, prompts = iter([click, click, '{"done": "Followed."}']), []

    async def llm(payload):
        prompts.append(payload["messages"])
        return {"ok": True, "text": next(replies)}

    async def action(payload):  # what the action gate makes of the answer (bridge.py)
        result = await payload["apply"]()
        return {"ok": not result.get("error"), "error": result.get("error")}

    session.rpc = {"llm": llm, "action": action}
    result = await session.command("run", {"task": "Follow Kim", "max_steps": 4})
    await session.close()
    assert result["ok"] and result["final_result"] == "Followed."
    told = [any("not carried out" in str(m["content"]) for m in prompt) for prompt in prompts]
    assert told == [False, True, False]


async def test_a_page_that_never_holds_still_ends_the_task_with_the_reason(tmp_path):
    class AlwaysChanged(FakeConnection):
        async def request(self, profile_id, op, args):
            result = await super().request(profile_id, op, args)
            return {"ok": False, "changed": True} if op == "action" else result

    connection = AlwaysChanged()
    session = await ChromeSession(
        "agent", "profile", connection, ["example.com"], tmp_path
    ).initialize()

    async def llm(_payload):
        return {"ok": True, "text": '{"action": {"click": {"index": 1}}}'}

    async def action(payload):
        await payload["apply"]()
        return {"ok": False}

    session.rpc = {"llm": llm, "action": action}
    result = await session.command("run", {"task": "Follow Kim"})
    await session.close()
    assert not result["ok"] and "kept changing" in result["error"]
    assert [op for op, _ in connection.operations].count("action") == 3


async def test_planner_takes_the_one_json_proposal_out_of_surrounding_prose(tmp_path):
    result, applied, prompts = await _run_with_answers(
        tmp_path,
        [
            'The page asks to verify age. I will click it.\n{"action": {"click": {"index": 1}}}',
            'Done here: {"done": "Age verification is shown; the person must confirm it."}',
        ],
    )
    assert result["ok"] and "person must confirm" in result["final_result"]
    assert applied == [{"click": {"index": 1}}]
    assert len(prompts) == 2


async def test_planner_asks_once_more_when_the_model_replies_in_plain_text(tmp_path):
    result, applied, prompts = await _run_with_answers(
        tmp_path,
        [
            "This page shows an Age Verification dialog.",
            '{"done": "Age verification needs the person."}',
        ],
    )
    assert result["ok"] and result["final_result"] == "Age verification needs the person."
    assert applied == []
    assert len(prompts) == 2
    assert "exactly one JSON object" in prompts[1][-1]["content"]


async def test_planner_reports_a_clear_error_when_the_model_never_returns_json(tmp_path):
    result, applied, prompts = await _run_with_answers(
        tmp_path, ["This page shows an Age Verification dialog.", "Still just prose."]
    )
    assert not result["ok"]
    assert "Expecting value" not in result["error"]
    assert "did not return a browser action" in result["error"]
    assert applied == [] and len(prompts) == 2


@pytest.mark.parametrize(
    "text",
    [
        # An action the schema does not allow, e.g. echoed from page content.
        'Page says: {"action": {"evaluate": {"code": "steal()"}}}',
        # Two different actions in one reply are ambiguous; neither is taken.
        '{"action": {"click": {"index": 1}}} or {"action": {"click": {"index": 2}}}',
    ],
)
async def test_planner_never_runs_an_invalid_or_ambiguous_action_from_prose(tmp_path, text):
    result, applied, _prompts = await _run_with_answers(tmp_path, [text, text])
    assert not result["ok"] and "did not return a browser action" in result["error"]
    assert applied == []
