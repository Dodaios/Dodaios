"""A coding CLI's own voice mode, started from its pane or from a chat thread."""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.service import AgentChatService, SessionBusy
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agentic_ide import agent_transcript, chat_threads, pane_voice, thread_voice
from dodaios.agentic_ide import session as session_mod
from dodaios.agentic_ide.session import AgentBusyError, Registry, SessionError
from dodaios.audio import mic_level
from dodaios.workspace import agents as workspace_agents
from dodaios.workspace.cli_voice import CliVoice
from tests.fakes.fake_pty_manager import FakePtyManager

KEY = "\x1b[19~"
TALK = CliVoice(
    mode="conversation",
    start_key=KEY,
    stop_key=KEY,
    on_screen=r"voice [●◌]",
    refusal=r"Sign in to use voice",
    min_version="9.1",
)


class VoicePty(FakePtyManager):
    """A CLI whose voice key is a toggle and whose screen shows the state."""

    __slots__ = ("on", "refuses", "term")

    def __init__(self) -> None:
        super().__init__()
        self.on = False
        self.refuses = ""
        self.term: Any = None

    def write(self, terminal_id: str, data: str) -> bool:
        written = super().write(terminal_id, data)
        if data == KEY and self.term is not None:
            self.on = not self.on and not self.refuses
            self.term.transcript.clear()
            self.term.transcript.feed(self.refuses or ("voice ● listening" if self.on else "ready"))
        return written


@pytest.fixture
def registry(monkeypatch: pytest.MonkeyPatch) -> Registry:
    monkeypatch.setattr(session_mod, "agent_argv", lambda name: (f"/usr/bin/{name}",))
    monkeypatch.setattr(session_mod, "has_conversation", lambda *_args: True)
    monkeypatch.setattr("dodaios.agentic_ide.agent_sessions.has_conversation", lambda *_a: True)
    monkeypatch.setattr(thread_voice, "SETTLE_S", 0.0)
    monkeypatch.setattr(pane_voice, "CONFIRM_S", 0.3)
    monkeypatch.setattr(pane_voice, "TYPED_S", 0.3)
    monkeypatch.setattr(pane_voice, "SETTLE_S", 0.3)
    monkeypatch.setattr(pane_voice, "ARM_S", 0.0)
    reg = Registry(pty_manager=VoicePty())
    monkeypatch.setattr(session_mod, "get_registry", lambda: reg)

    async def ready(_owner: Any, names: list[str], **_kwargs: Any) -> list[str]:
        return names

    async def idle(_term: Any) -> str:
        return ""

    monkeypatch.setattr("dodaios.agentic_ide.fleet_actions.wait_for_prompt_ready", ready)
    monkeypatch.setattr("dodaios.agentic_ide.fleet_actions.wait_for_input_line", ready)
    monkeypatch.setattr(reg, "turn_in_progress", idle)
    reopened = reg.attach

    async def attach(name: str, *args: Any, **kwargs: Any) -> Any:
        term = await reopened(name, *args, **kwargs)
        reg._pty.term = term
        return term

    monkeypatch.setattr(reg, "attach", attach)
    return reg


@pytest.fixture
def voice(monkeypatch: pytest.MonkeyPatch) -> None:
    entry = workspace_agents.get_agent("claude")
    assert entry is not None
    monkeypatch.setitem(workspace_agents._AGENTS, "claude", replace(entry, cli_voice=TALK))


@pytest.fixture
def chat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AgentChatService:
    svc = AgentChatService(AgentChatStore(tmp_path / "chat.db"))
    monkeypatch.setattr(chat_threads, "_default_chat", lambda: svc)
    return svc


def _thread(svc: AgentChatService, folder: Path, **fields: Any) -> str:
    made = svc.create_session(provider="claude-api", cwd=str(folder), surface="agent")
    # The mode is named: a machine without the CLI gives the session another ladder.
    known = {
        "vendor_session": "11111111-1111-4111-8111-111111111111",
        "permission_mode": "default",
    }
    svc.store.update_session(made.session_id, **{**known, **fields})
    return made.session_id


async def _pane(registry: Registry, folder: Path) -> Any:
    async def noop(*_args: Any) -> None:
        return None

    await registry.start(str(folder), [{"agent": "claude"}])
    assert registry.session is not None
    term = registry.session.terminals[0]
    await registry.attach(term.name, 100, 30, noop, noop)
    return term


def _typed(registry: Registry) -> str:
    return "".join(data for _tid, data in registry._pty.writes)


async def _until(check: Any) -> None:
    async with asyncio.timeout(5):
        while not check():  # noqa: ASYNC110 - polls a fake's plain attributes
            await asyncio.sleep(0.01)


def _turn(at: int, asked: str, answer: str, turn_id: str = "turn-1") -> list[dict[str, Any]]:
    def event(kind: str, ts: int, **payload: Any) -> dict[str, Any]:
        return {"seq": 0, "ts_ms": ts, "kind": kind, "payload": payload}

    return [
        event("user_message", at, text=asked),
        event("turn_started", at + 1, turn_id=turn_id, provider="claude"),
        event("assistant_text", at + 2, turn_id=turn_id, message_id="m", text=answer),
        event("turn_finished", at + 3, turn_id=turn_id, status="done", usage={}),
    ]


# ------------------------------------------------------------------- the pane


async def test_the_pane_gets_the_clis_own_key(
    registry: Registry, voice: None, tmp_path: Path
) -> None:
    term = await _pane(registry, tmp_path)
    await pane_voice.start(registry, term.name)
    assert _typed(registry) == KEY
    # The key is a toggle: a second start must not switch voice off.
    await pane_voice.start(registry, term.name)
    assert _typed(registry) == KEY
    assert registry._pty.on
    await pane_voice.stop(registry, term.name)
    assert not registry._pty.on
    # And a second stop must not switch it on again.
    await pane_voice.stop(registry, term.name)
    assert not registry._pty.on
    assert term.prompts_sent == 0


async def test_the_clis_own_refusal_is_what_the_person_reads(
    registry: Registry, voice: None, tmp_path: Path
) -> None:
    term = await _pane(registry, tmp_path)
    registry._pty.refuses = "  ⎿  Sign in to use voice chat."
    for _attempt in range(2):  # Still on the screen from the first try.
        with pytest.raises(SessionError, match=r"^Sign in to use voice chat\.$"):
            await pane_voice.start(registry, term.name)


async def test_an_older_cli_without_the_key_is_named(
    registry: Registry, voice: None, tmp_path: Path
) -> None:
    term = await _pane(registry, tmp_path)
    registry._pty.term = None
    with pytest.raises(SessionError, match="needs version 9.1 or later"):
        await pane_voice.start(registry, term.name)


class CommandPty(VoicePty):
    """A CLI that takes a typed command, with a prompt box that may hold a draft."""

    __slots__ = ("box",)

    def __init__(self) -> None:
        super().__init__()
        self.box = ""

    def write(self, terminal_id: str, data: str) -> bool:
        written = FakePtyManager.write(self, terminal_id, data)
        if data == "\r":
            self.on, self.box = self.box == "/voice live", ""
        elif data.startswith("\x7f"):
            self.box = self.box[: -len(data)]
        else:
            self.box += data
        self.term.transcript.clear()
        state = "voice ● listening" if self.on else "ready"
        self.term.transcript.feed(f"{state}\r\n> {self.box}")
        return written


@pytest.fixture
def command_voice(registry: Registry, voice: None, monkeypatch: pytest.MonkeyPatch) -> None:
    entry = workspace_agents.get_agent("claude")
    assert entry is not None and entry.cli_voice is not None
    typed = replace(entry.cli_voice, start_command="/voice live", start_key="")
    monkeypatch.setitem(workspace_agents._AGENTS, "claude", replace(entry, cli_voice=typed))
    registry._pty = CommandPty()


async def test_a_command_goes_into_an_empty_prompt_box_only(
    registry: Registry, command_voice: None, tmp_path: Path
) -> None:
    term = await _pane(registry, tmp_path)
    registry._pty.write(term.pty_id, "half a draft ")
    with pytest.raises(SessionError, match="is not empty"):
        await pane_voice.start(registry, term.name)
    # Never sent, and exactly the person's own words are left.
    assert "\r" not in _typed(registry)
    assert registry._pty.box == "half a draft "
    registry._pty.box = ""
    await pane_voice.start(registry, term.name)
    assert registry._pty.on


async def test_a_busy_agent_gets_no_typed_command(
    registry: Registry, command_voice: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    term = await _pane(registry, tmp_path)

    async def working(_term: Any) -> str:
        return "working"

    monkeypatch.setattr(registry, "turn_in_progress", working)
    with pytest.raises(AgentBusyError):
        await pane_voice.start(registry, term.name)
    assert _typed(registry) == ""


async def test_a_cli_without_voice_says_so(
    registry: Registry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = workspace_agents.get_agent("claude")
    assert entry is not None
    monkeypatch.setitem(workspace_agents._AGENTS, "claude", replace(entry, cli_voice=None))
    term = await _pane(registry, tmp_path)
    with pytest.raises(SessionError, match="no voice mode of its own"):
        await pane_voice.start(registry, term.name)


# ----------------------------------------------------------------- the thread


async def test_a_thread_opens_its_own_conversation_with_voice_on(
    registry: Registry, voice: None, chat: AgentChatService, tmp_path: Path
) -> None:
    grid = await registry.start(str(tmp_path), [{"agent": "claude"}])
    sid = _thread(chat, tmp_path)
    place = await thread_voice.open_pane(chat, sid)
    assert thread_voice.holds(sid)
    await _until(lambda: _typed(registry) == KEY)
    argv = registry._pty.spawns[-1]["argv"]
    at = argv.index("--resume")
    assert argv[at + 1] == "11111111-1111-4111-8111-111111111111"
    # The person's grid keeps the front and its own panes.
    assert registry.active_id == grid.id != place["workspace_id"]
    assert len(grid.terminals) == 1


async def test_a_message_waits_while_the_cli_has_the_conversation(
    registry: Registry, voice: None, chat: AgentChatService, tmp_path: Path
) -> None:
    sid = _thread(chat, tmp_path)
    await thread_voice.open_pane(chat, sid)
    with pytest.raises(SessionBusy):
        await chat.send(sid, "typed meanwhile")
    assert chat.store.list_events(sid) == []


async def test_what_was_said_comes_back_to_the_thread(
    registry: Registry,
    voice: None,
    chat: AgentChatService,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sid = _thread(chat, tmp_path)
    await thread_voice.open_pane(chat, sid)
    await _until(lambda: _typed(registry))
    found = thread_voice.pane_of(sid)
    assert found is not None
    since = found[1].thread_since_ms
    record = [
        *_turn(since - 9000, "typed before", "old"),
        *_turn(since + 100, "spoken", "answer", "turn-2"),
    ]
    monkeypatch.setattr(agent_transcript, "read_events", lambda *_a, **_k: record)
    assert await thread_voice.close_pane(sid)
    assert not thread_voice.holds(sid)
    await _until(lambda: len(chat.store.list_events(sid)) == 4)
    await asyncio.sleep(0.05)
    events = chat.store.list_events(sid)
    # Closing the pane and its process ending both report; the turn is added once.
    assert [e["payload"].get("text") for e in events if "text" in e["payload"]] == [
        "spoken",
        "answer",
    ]
    assert registry.sessions == []


async def test_an_open_thread_sees_added_turns_end(
    chat: AgentChatService, tmp_path: Path
) -> None:
    """The transcript numbers its events itself; those numbers must not reach the socket.

    The socket skips every event at or below the last number it saw, so a usage
    report with the transcript's number hid the turn's end: the thread worked forever.
    """
    sid = _thread(chat, tmp_path)
    record: list[dict[str, Any]] = []
    for asked, turn_id in (("one", "t1"), ("two", "t2")):
        *begun, end = _turn(1000 * (len(record) + 1), asked, "answer", turn_id)
        usage = {**begun[-1], "kind": "usage_delta", "payload": {"turn_id": turn_id, "usage": {}}}
        record += [*begun, usage, end]
    seen = chat.subscribe(sid)
    await chat.record_outside_turns(
        sid, [{**event, "seq": number} for number, event in enumerate(record, start=1)]
    )
    sent = [seen.get_nowait() for _ in range(seen.qsize())]
    assert sent == chat.store.list_events(sid)
    assert [event["seq"] for event in sent] == list(range(1, 9))
    assert [event["kind"] for event in sent].count("turn_finished") == 2


async def test_closing_before_the_cli_is_up_leaves_nothing_behind(
    registry: Registry, voice: None, chat: AgentChatService, tmp_path: Path
) -> None:
    sid = _thread(chat, tmp_path)
    await thread_voice.open_pane(chat, sid)
    assert await thread_voice.close_pane(sid)
    assert not thread_voice.holds(sid)
    await asyncio.sleep(0.2)
    assert registry.sessions == []
    # Closed on purpose: no failure is reported in the thread.
    assert chat.store.list_events(sid) == []


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"computer_id": "vps"}, "remote"),
        ({"account_id": "api-key"}, "signed_out"),
    ],
)
async def test_a_thread_that_cannot_use_it_says_why(
    registry: Registry,
    voice: None,
    chat: AgentChatService,
    tmp_path: Path,
    fields: dict[str, Any],
    code: str,
) -> None:
    sid = _thread(chat, tmp_path, **fields)
    with pytest.raises(thread_voice.VoiceUnavailable) as refused:
        await thread_voice.open_pane(chat, sid)
    assert refused.value.code == code
    assert not thread_voice.holds(sid)
    assert registry.sessions == []


async def test_a_thread_whose_conversation_is_gone_is_not_opened_empty(
    registry: Registry,
    voice: None,
    chat: AgentChatService,
    tmp_path: Path,
) -> None:
    sid = _thread(chat, tmp_path, vendor_session="")
    chat.store.append_event(sid, make_event("user_message", {"text": "hello"}))
    with pytest.raises(thread_voice.VoiceUnavailable) as refused:
        await thread_voice.open_pane(chat, sid)
    assert refused.value.code == "no_conversation"


async def test_a_conversation_the_cli_keeps_elsewhere_is_named_as_such(
    registry: Registry,
    voice: None,
    chat: AgentChatService,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("dodaios.agentic_ide.agent_sessions.has_conversation", lambda *_a: False)
    with pytest.raises(thread_voice.VoiceUnavailable) as refused:
        await thread_voice.open_pane(chat, _thread(chat, tmp_path))
    assert refused.value.code == "not_found"
    assert registry.sessions == []


# ----------------------------------------------------------------- the import


def test_only_turns_the_thread_does_not_have_are_added() -> None:
    ours = _turn(1000, "typed", "a", "t1")
    theirs = [
        *_turn(1001, "typed", "a", "turn-1"),
        *_turn(3000, "spoken", "b", "turn-3"),
    ]
    fresh = thread_voice.missing_turns(theirs, ours, 900)
    assert fresh[-1]["payload"]["duration_ms"] == 3  # From the question on.
    assert [e["ts_ms"] for e in fresh] == [3000, 3001, 3002, 3003]
    assert {e["payload"]["turn_id"] for e in fresh if "turn_id" in e["payload"]} == {"voice-3000"}
    # A second read finds nothing new.
    assert thread_voice.missing_turns(theirs, [*ours, *fresh], 900) == []


def test_an_answer_said_aloud_is_told_from_a_written_one() -> None:
    theirs = _turn(3000, "spoken", "b", "turn-3")

    def ids(fresh: list[dict[str, Any]]) -> set[str]:
        return {e["payload"]["turn_id"] for e in fresh if "turn_id" in e["payload"]}

    fresh = thread_voice.missing_turns(theirs, [], 900, aloud=True)
    assert ids(fresh) == {"call-3000"}
    assert thread_voice.missing_turns(theirs, fresh, 900, aloud=True) == []
    # The rest of a turn keeps the kind it began with, also once the call is over.
    assert ids(thread_voice.missing_turns(theirs, fresh[:2], 900)) == {"call-3000"}


def test_a_turn_grows_in_the_thread_while_the_agent_works() -> None:
    whole = _turn(3000, "spoken", "first", "turn-1")
    asked, started, answer, end = whole
    more = {**answer, "ts_ms": 3010, "payload": {**answer["payload"], "text": "second"}}
    ours: list[dict[str, Any]] = []
    steps = [[asked], [asked, started, answer], whole, [asked, started, answer, more, end]]
    texts = []
    for theirs in steps:
        fresh = thread_voice.missing_turns(theirs, ours, 900)
        ours += fresh
        texts.append([e["payload"].get("text", e["kind"]) for e in fresh])
        assert thread_voice.missing_turns(theirs, ours, 900) == []
    # The last step: an idle terminal read as finished, then the agent went on.
    assert texts == [
        ["spoken"],
        ["turn_started", "first"],
        ["turn_finished"],
        ["second", "turn_finished"],
    ]


CALL = CliVoice(
    mode="conversation",
    start_command="/voice call",
    stop_key="\x18h",
    mute="\x18m",
    on_screen=r"Call · (?P<state>\w+) ·",
    refusal=r"Unknown mode|Voice calls",
    missing=r"Unknown mode",
    instead=replace(TALK, mode="dictation", send_keys=(" ",)),
)


@pytest.mark.parametrize(
    ("answer", "wrote"),
    [
        ('⎿ Unknown mode: "call". Use hold, tap, or off.', KEY),
        ("Call · listening · ctrl+x m to mute", ""),
    ],
)
async def test_the_call_comes_first_and_dictation_stands_in_for_it(
    registry: Registry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: str, wrote: str
) -> None:
    entry = workspace_agents.get_agent("claude")
    assert entry is not None
    monkeypatch.setitem(workspace_agents._AGENTS, "claude", replace(entry, cli_voice=CALL))
    monkeypatch.setattr(pane_voice, "_missing", set())
    term = await _pane(registry, tmp_path)
    asked = []

    async def command(_registry: Any, _term: Any, text: str) -> None:
        asked.append(text)
        term.transcript.feed(f"{answer}\r\n")

    monkeypatch.setattr(pane_voice, "_command", command)
    await pane_voice.start(registry, term.name)
    assert (asked, _typed(registry)) == (["/voice call"], wrote)
    if wrote:
        # The account does not have calls: the next start does not ask again.
        await pane_voice.stop(registry, term.name)
        await pane_voice.start(registry, term.name)
        assert asked == ["/voice call"]


async def test_a_typed_message_reaches_the_agent_during_the_call(
    registry: Registry,
    voice: None,
    chat: AgentChatService,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sid = _thread(chat, tmp_path)
    with pytest.raises(thread_voice.VoiceUnavailable, match="ended"):
        await thread_voice.say(sid, "And the footer")
    await thread_voice.open_pane(chat, sid)
    await _until(lambda: _typed(registry) == KEY and sid not in thread_voice._opening)
    sent: list[Any] = []

    async def send_prompt(wanted: str, text: str, **kwargs: Any) -> None:
        sent.append((text, kwargs["when_busy"]))

    monkeypatch.setattr(registry, "send_prompt", send_prompt)
    await thread_voice.say(sid, "And the footer")
    assert sent == [("And the footer", "steer")]


async def test_a_refusal_the_person_can_act_on_is_not_covered_by_dictation(
    registry: Registry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = workspace_agents.get_agent("claude")
    assert entry is not None
    monkeypatch.setitem(workspace_agents._AGENTS, "claude", replace(entry, cli_voice=CALL))
    monkeypatch.setattr(pane_voice, "_missing", set())
    term = await _pane(registry, tmp_path)

    async def command(*_args: Any) -> None:
        term.transcript.feed("Voice calls need the ALSA sound library\r\n")

    monkeypatch.setattr(pane_voice, "_command", command)
    with pytest.raises(SessionError, match="ALSA"):
        await pane_voice.start(registry, term.name)
    assert _typed(registry) == ""


@pytest.mark.parametrize(
    ("reads", "record", "sent_s_ago", "expected"),
    [
        ("working", "working", 60, True),
        ("stopped", "unknown", 1, True),
        ("unknown", "unknown", 1, True),
        ("stopped", "stopped", 1, False),
        ("unknown", "unknown", 60, False),
        ("waiting", "completed", 1, False),
    ],
)
def test_a_message_counts_as_work_before_the_cli_wrote_of_it(
    monkeypatch: pytest.MonkeyPatch, reads: str, record: str, sent_s_ago: float, expected: bool
) -> None:
    from dodaios.agentic_ide import task_state, voice_call
    from dodaios.agentic_ide.activity import Reading
    from dodaios.agentic_ide.pane_state import Terminal

    term = Terminal("t1", "T1", "claude", "Claude Code", 0, thread_id="abc")
    term.status, term.pty_id = "live", "p"
    term.last_submit_at = time.time() - sent_s_ago
    term.submit_generation = term.process_generation
    monkeypatch.setattr(Terminal, "reading", lambda _self: Reading(reads, 0.0))  # type: ignore[arg-type]
    monkeypatch.setattr(
        task_state, "evidence", lambda _term, now=None: task_state.Evidence(record)
    )
    assert voice_call.working(term) is expected


def test_the_glow_follows_the_clis_own_microphone_meter() -> None:
    from dodaios.agentic_ide import voice_call
    from dodaios.agentic_ide.pane_state import Terminal

    levels = []
    for agent, screen in [
        ("claude", "❯ Clean up▃\r\n────\r\n  ● REC · tap to send"),
        ("claude", "❯ Clean up█\r\n────\r\n  ● REC · tap to send"),
        ("grok-build", "◎ Recording 0:03 ▂▅ [stop]"),
        ("codex", "  voice ● listening  /voice stop"),
    ]:
        term = Terminal("t1", "T1", agent, agent, 0, thread_id="abc")
        term.status, term.pty_id = "live", "p"
        term.transcript.feed(screen)
        call = voice_call.read(term)
        assert call is not None
        levels.append((call["level"], call["heard"]))
    assert levels == [(0.375, "Clean up"), (1, "Clean up"), (0.625, ""), (0, "")]


@pytest.mark.parametrize(
    ("agent", "screen", "phase", "heard"),
    [
        ("claude", "Call · listening · ctrl+x m to mute · ctrl+x h to hang up", "listening", ""),
        ("claude", "Call · speaking · ctrl+x m to mute · ctrl+x h to hang up", "speaking", ""),
        ("codex", "  voice ● heard  /voice mute /voice stop", "working", ""),
        ("codex", "  voice ◌ muted  /voice stop", "muted", ""),
        ("antigravity", "● Live 00:07 · listening · f6 mute", "listening", ""),
        (
            "claude",
            "❯ Clean up the login page and\r\n  then the footer█\r\n────\r\n  ● REC · tap to send",
            "listening",
            "Clean up the login page and then the footer",
        ),
        ("claude", "❯ \r\n────", "off", ""),
    ],
)
def test_the_thread_shows_what_the_cli_shows(
    agent: str, screen: str, phase: str, heard: str
) -> None:
    from dodaios.agentic_ide import voice_call
    from dodaios.agentic_ide.pane_state import Terminal

    term = Terminal("t1", "T1", agent, agent, 0, thread_id="abc")
    term.status, term.pty_id = "live", "p"
    term.transcript.feed(screen)
    call = voice_call.read(term)
    assert call is not None
    assert (call["phase"], call["heard"]) == (phase, heard)
    assert call["can_send"] is bool(heard)


async def test_an_open_thread_follows_its_call(
    registry: Registry,
    voice: None,
    chat: AgentChatService,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(thread_voice, "TICK_S", 0.01)
    monkeypatch.setattr(thread_voice, "READ_EVERY_S", 0.01)
    monkeypatch.setattr(thread_voice, "SAY_AGAIN_S", 0.05)
    record: list[dict[str, Any]] = []
    monkeypatch.setattr(agent_transcript, "read_events", lambda *_a, **_k: list(record))
    monkeypatch.setattr(agent_transcript, "stamp", lambda *_a, **_k: (len(record), 0))
    sid = _thread(chat, tmp_path)
    looked: list[str] = []
    monkeypatch.setattr(
        registry, "_lookup_after_conversation", lambda _owner, term: looked.append(term.agent)
    )
    phases: list[str] = []

    def hear(_sid: str, event: dict[str, Any]) -> None:
        if event["kind"] == "voice_call":
            phases.append(event["payload"].get("phase", "over"))

    chat.add_event_listener(hear)
    await thread_voice.open_pane(chat, sid)
    await _until(lambda: _typed(registry))
    found = thread_voice.pane_of(sid)
    assert found is not None
    record += _turn(found[1].thread_since_ms + 100, "spoken", "answer")[:3]
    # The words are there before the agent is done.
    await _until(lambda: len(chat.store.list_events(sid)) == 3)
    # Reported idle, the open thread would end the turn on screen while the agent works.
    assert chat.reports_running(sid)
    assert not chat.is_running(sid)
    # Said again, for a window that reconnected meanwhile.
    await _until(lambda: phases.count("listening") > 1)
    assert mic_level.watched()
    await thread_voice.close_pane(sid)
    await _until(lambda: sid not in thread_voice._following)
    await _until(lambda: not chat.reports_running(sid))
    assert (phases[0], phases[-1]) == ("starting", "over")
    assert not mic_level.watched()
    assert looked  # A conversation that began by voice has an id to find.


async def test_calling_again_at_once_goes_on_with_the_same_conversation(
    registry: Registry, voice: None, chat: AgentChatService, tmp_path: Path
) -> None:
    sid = _thread(chat, tmp_path)
    phases: list[str] = []

    def hear(_sid: str, event: dict[str, Any]) -> None:
        if event["kind"] == "voice_call":
            phases.append(event["payload"].get("phase", "over"))

    chat.add_event_listener(hear)
    talked_in = []
    for _call in range(2):
        registry._pty.on = False
        await thread_voice.open_pane(chat, sid)
        await _until(lambda: phases[-1:] == ["listening"])
        found = thread_voice.pane_of(sid)
        assert found is not None
        talked_in.append(found[1].resume.id)
        await thread_voice.close_pane(sid)
        phases.append("hung up")
    assert talked_in == ["11111111-1111-4111-8111-111111111111"] * 2
    await _until(lambda: phases[-1] == "over")


async def test_the_calls_other_buttons_press_the_clis_own_keys(
    registry: Registry, chat: AgentChatService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = workspace_agents.get_agent("claude")
    assert entry is not None
    both = replace(TALK, mute="\x18m", send_keys=(" ", "\r"))
    monkeypatch.setitem(workspace_agents._AGENTS, "claude", replace(entry, cli_voice=both))
    sid = _thread(chat, tmp_path)
    with pytest.raises(thread_voice.VoiceUnavailable, match="ended"):
        await thread_voice.press(sid, "mute")
    await thread_voice.open_pane(chat, sid)
    await _until(lambda: _typed(registry) == KEY and sid not in thread_voice._opening)
    await thread_voice.press(sid, "mute")
    await thread_voice.press(sid, "send")
    assert _typed(registry) == f"{KEY}\x18m \r"
    await thread_voice.press(sid, "stop")
    assert _typed(registry).endswith("\x1b")
    # Sent, and nothing on the screen yet: the agent has it.
    found = thread_voice.pane_of(sid)
    assert found is not None
    assert str(found[1].reading().activity) == "working"


def test_the_link_to_the_thread_survives_a_restart() -> None:
    from dodaios.agentic_ide.pane_state import Terminal
    from dodaios.agentic_ide.resume_store import SnapshotTerminal

    term = Terminal("t1", "T1", "claude", "Claude Code", 0, thread_id="abc", thread_since_ms=42)
    back = SnapshotTerminal.from_dict(term.to_snapshot().to_dict())
    assert back is not None
    assert (back.thread_id, back.thread_since_ms) == ("abc", 42)


def test_every_declared_voice_mode_can_be_read_off_the_screen() -> None:
    """A start key is a toggle, so an entry without its screen text could switch voice off."""
    import re

    declared = {a.name: a.cli_voice for a in workspace_agents.list_agents() if a.cli_voice}
    assert set(declared) == {"claude", "codex", "grok-build", "antigravity"}
    for name, entry in declared.items():
        assert (entry.start_key or entry.start_command) and entry.on_screen, name
        re.compile(entry.on_screen)
        re.compile(entry.refusal)
    assert re.search(declared["codex"].on_screen, "  voice ◌ muted  /voice stop")
    assert re.search(declared["grok-build"].on_screen, "◎ Recording 0:03 ▂▃ [stop]")
    call, dictation = declared["claude"].options()
    assert re.search(call.on_screen, "Call · listening · ctrl+x m to mute · ctrl+x h to hang up")
    assert re.search(dictation.on_screen, "manual mode on   ● REC · tap to send")
    assert re.search(declared["antigravity"].on_screen, "● Live 00:07 · listening · f6 mute")


def test_a_framed_prompt_box_counts_as_ready() -> None:
    """Grok Build draws its box with a border; read off 1.0.122."""
    from types import SimpleNamespace

    from dodaios.agentic_ide.fleet_actions import input_line_visible
    from dodaios.agentic_ide.transcript import Transcript

    transcript = Transcript(cols=60, rows=12)
    term = SimpleNamespace(agent="grok-build", status="live", pty_id="p", transcript=transcript)
    transcript.feed("starting")
    assert not input_line_visible(term)
    transcript.feed("\r\n  ╭──────────╮\r\n  │ ❯        │\r\n  ╰──────────╯\r\n  Shift+Tab:mode")
    assert input_line_visible(term)


def test_voice_never_starts_with_wider_access_than_the_thread_has() -> None:
    access = thread_voice._pane_access
    assert access("claude", "plan") == "plan"
    assert access("codex", "full-access") == "full-access"
    # Codex has no plan mode in its terminal; its threads plan read-only too.
    assert access("codex", "plan") == "read-only"
    with pytest.raises(thread_voice.VoiceUnavailable, match="no access mode 'ask'"):
        access("claude", "ask")


def test_every_access_mode_a_thread_offers_has_a_place_in_the_terminal() -> None:
    from dodaios.agent_chat.catalog import PROVIDER_ROWS
    from dodaios.agent_chat.permissions import ladder_key, permission_ids
    from dodaios.workspace.cli_voice import for_agent

    rows = [row for row in PROVIDER_ROWS if row.agent and for_agent(row.agent)]
    assert len(rows) == 4
    for row in rows:
        for mode in permission_ids(ladder_key("agent", row.runner)):
            assert thread_voice._pane_access(row.agent, mode), (row.id, mode)
