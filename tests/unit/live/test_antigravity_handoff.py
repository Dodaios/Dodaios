from __future__ import annotations

import asyncio
import json
from pathlib import Path

import anyio
import pytest

from dodaios.core.google_access import ACCOUNT_DEFAULT, CallOptions, clean_call_options
from dodaios.live import antigravity_handoff as handoff
from dodaios.live import client_record
from dodaios.live.antigravity_handoff import run_voice_client
from tests.fakes.fake_pty_manager import FakePtyManager

TID = "fake-pty-1"
HANG_UP = "\x1b[18~"
LEAVE = "/exit\r"
DISMISS = "\x1b"
CALL = "18c6b2e9-9b3a-4c47-b249-4190992a2c74"
#: Where the state word starts in the status row (after "● Live 00:03 · ").
STATE_COLUMN = 16


@pytest.fixture(autouse=True)
def _short_waits(monkeypatch):
    # The stand-in terminal never confirms a hang-up and never leaves by
    # itself; the tests below that need it make it do so.
    monkeypatch.setattr(handoff, "_HANG_UP_WAIT", 0.05)
    monkeypatch.setattr(handoff, "_LEAVE_WAIT", 0.05)
    monkeypatch.setattr(handoff, "_DISMISS_WAIT", 0.0)
    monkeypatch.setattr(handoff, "_GREETING_START", 0.0)
    monkeypatch.setattr(client_record, "_RECORD_WAIT", 0.05)


@pytest.fixture(autouse=True)
def cleaned(monkeypatch, tmp_path) -> list[tuple[str, str]]:
    """The client's own folder in a place of the test's; its command is never run."""
    asked: list[tuple[str, str]] = []

    async def clean(executable: str, conversation: str, _env: dict[str, str]) -> None:
        asked.append((executable, conversation))

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(client_record, "_clean", clean)
    return asked


def keep(tmp_path: Path, fake, *lines: tuple[str, str]) -> None:
    """What the client keeps of this call: the folder's conversation and its record."""
    home = tmp_path / ".gemini" / "antigravity-cli"
    (home / "cache").mkdir(parents=True, exist_ok=True)
    (home / "voice_chats").mkdir(exist_ok=True)
    workspace = Path(fake.spawns[0]["cwd"]).resolve()
    (home / "cache" / "last_conversations.json").write_text(
        json.dumps({str(workspace): CALL}), encoding="utf-8",
    )
    said = [{"role": role, "text": text, "time": "2026-12-04T09:58:14Z"} for role, text in lines]
    (home / "voice_chats" / f"{CALL}.json").write_text(
        json.dumps({"chats": [{"lines": said}]}), encoding="utf-8",
    )


def row(state: str, clock: str = "00:03") -> str:
    """The client's status row, drawn at its own place like a full repaint."""
    return f"\x1b[12;1H\x1b[2K● Live {clock} · {state} · f6 mute · esc hang up"


def repaint(text: str) -> str:
    """Only the cells from the state word on, as the client repaints them."""
    return f"\x1b[12;{STATE_COLUMN}H{text}"


async def wait_for(check):
    async with asyncio.timeout(4):
        while not check():  # noqa: ASYNC110 - the shared fake records writes in a list
            await asyncio.sleep(0.01)


async def start(fake, statuses, **options):
    async def report(state):
        statuses.append(state)

    task = asyncio.create_task(run_voice_client(fake, "agy", report, **options))
    await wait_for(lambda: fake.spawns or task.done())
    return task


def publish(fake, tier, remaining=1, model=""):
    path = Path(fake.spawns[0]["cwd"]).parent / "account.json"
    path.write_text(
        json.dumps(
            {
                "plan_tier": tier,
                "model": {"display_name": model},
                "agent_state": "idle",
                "quota": {"gemini-5h": {"remaining_fraction": remaining}},
            }
        ),
        encoding="utf-8",
    )


async def settings_of(fake) -> dict:
    argv = fake.spawns[0]["argv"]
    return json.loads(await anyio.Path(argv[argv.index("--settings") + 1]).read_text("utf-8"))


async def open_line(fake, states, **options):
    """A call up to the moment the client hears the person."""
    task = await start(fake, states, **options)
    publish(fake, "Google AI Pro")
    await wait_for(lambda: fake.typed[-2:] == ["/voice live", "\r"])
    await fake.emit(TID, "Started voice chat")
    await fake.emit(TID, row("listening"))
    await wait_for(lambda: "active" in states)
    return task


async def hang_up(task):
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.parametrize("tier", ["Google AI Ultra", "Pro", "Google AI Plus"])
async def test_entitled_client_starts_only_after_its_own_plan_report(monkeypatch, tier):
    monkeypatch.setenv("GEMINI_API_KEY", "excluded-test-value")
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    fake = FakePtyManager()
    states = []
    task = await start(fake, states)
    spawn = fake.spawns[0]
    assert "GEMINI_API_KEY" not in spawn["env"]
    assert "GOOGLE_GENAI_USE_VERTEXAI" not in spawn["env"]
    settings = await settings_of(fake)
    assert settings["useG1Credits"] is False
    assert settings["modelProvider"] == ""
    # Trusted for this session only: answering the client's question made it
    # save one dead folder per call in the person's own settings.
    assert settings["trustedWorkspaces"] == [str(await anyio.Path(spawn["cwd"]).resolve())]
    await fake.emit(TID, "Signed in with Google")
    assert not fake.writes
    publish(fake, tier)
    await wait_for(lambda: any("/voice live" in data for _, data in fake.writes))
    await wait_for(lambda: any(data == "\r" for _, data in fake.writes))
    assert "active" not in states
    await fake.emit(TID, "Started voice chat")
    await fake.emit(TID, row("listening"))
    await wait_for(lambda: "active" in states)
    await hang_up(task)
    assert fake.closed
    assert not await anyio.Path(spawn["cwd"]).exists()


async def test_the_call_opens_when_the_client_listens_not_when_it_says_started():
    """The client prints "Started voice chat" seconds before it hears anything.

    Reported as open at that line, a call lost the person's first words: the
    assistant stayed silent and the call looked dead.
    """
    fake = FakePtyManager()
    states = []
    task = await start(fake, states)
    publish(fake, "Google AI Pro")
    await wait_for(lambda: "\r" in fake.typed)
    await fake.emit(TID, "Started voice chat")
    await asyncio.sleep(0.2)
    assert states == []
    await fake.emit(TID, row("starting", "00:01"))
    await asyncio.sleep(0.2)
    assert states == []
    await fake.emit(TID, row("listening", "00:04"))
    await wait_for(lambda: states == ["active"])
    await hang_up(task)


async def test_the_spoken_greeting_is_over_before_the_call_opens(monkeypatch):
    """The microphone is muted while the client speaks; words said then are lost."""
    monkeypatch.setattr(handoff, "_GREETING_SETTLE", 60.0)
    fake = FakePtyManager()
    states = []
    task = await start(fake, states)
    publish(fake, "Google AI Pro")
    await wait_for(lambda: "\r" in fake.typed)
    await fake.emit(TID, "Started voice chat")
    # The row says "listening", but the thinking model still writes the greeting.
    await fake.emit(TID, row("listening", "00:04") + "\x1b[5;1H⠋ Working")
    await asyncio.sleep(0.3)
    assert states == []
    await fake.emit(TID, repaint("speaking · f6 mute · esc hang up\x1b[K"))
    # However long the model has been quiet: a client that speaks does not listen.
    monkeypatch.setattr(handoff, "_GREETING_SETTLE", 0.0)
    await asyncio.sleep(0.3)
    assert states == []
    await fake.emit(TID, row("listening", "00:07"))
    await wait_for(lambda: states == ["active"])
    await hang_up(task)


async def test_a_client_whose_status_row_cannot_be_read_still_opens(monkeypatch):
    monkeypatch.setattr(handoff, "_UNREAD_LINE_GRACE", 0.2)
    fake = FakePtyManager()
    states = []
    task = await start(fake, states)
    publish(fake, "Google AI Pro")
    await wait_for(lambda: "\r" in fake.typed)
    await fake.emit(TID, "Started voice chat")
    assert states == []
    await wait_for(lambda: states == ["active"])
    await hang_up(task)


async def test_a_client_that_never_listens_ends_the_call(monkeypatch):
    monkeypatch.setattr(handoff, "_LINE_TIMEOUT", 0.3)
    fake = FakePtyManager()
    states = []
    task = await start(fake, states)
    publish(fake, "Google AI Pro")
    await wait_for(lambda: "\r" in fake.typed)
    await fake.emit(TID, "Started voice chat")
    await fake.emit(TID, row("starting", "00:01"))
    await asyncio.wait_for(task, 4)
    assert states == ["unavailable"]
    assert fake.typed[-3:] == [HANG_UP, DISMISS, LEAVE]
    assert fake.closed


async def test_phases_are_read_from_the_drawn_screen(monkeypatch):
    """The client repaints only changed cells; one chunk rarely holds the row."""
    fake = FakePtyManager()
    states, phases = [], []

    async def phase(state):
        phases.append(state)

    task = await open_line(fake, states, phase=phase)
    await wait_for(lambda: phases == ["listening"])
    await fake.emit(TID, repaint("thinking · f6 mute · esc hang up\x1b[K"))
    await wait_for(lambda: phases[-1] == "thinking")
    # "thinking" becomes "speaking": four letters are all the client sends.
    await fake.emit(TID, repaint("spea"))
    await wait_for(lambda: phases[-1] == "speaking")
    # The person's own words stand in the row while they talk.
    await fake.emit(TID, repaint("You: what time is it · f6 mute · esc hang up\x1b[K"))
    await wait_for(lambda: phases[-1] == "listening")
    # Back on "listening", but the thinking model's spinner still moves.
    monkeypatch.setattr(handoff, "_BUSY_HOLD", 60.0)
    await fake.emit(TID, repaint("listening · f6 mute · esc hang up\x1b[K") + "\x1b[5;1H⠙")
    await wait_for(lambda: phases[-1] == "thinking")
    monkeypatch.setattr(handoff, "_BUSY_HOLD", 0.0)
    await wait_for(lambda: phases[-1] == "listening")
    assert phases == ["listening", "thinking", "speaking", "listening", "thinking", "listening"]
    await hang_up(task)


async def test_a_stale_copy_of_the_status_row_does_not_win():
    """A redraw can leave an old row behind; the row whose clock ticks is live."""
    fake = FakePtyManager()
    states, phases = [], []

    async def phase(state):
        phases.append(state)

    task = await open_line(fake, states, phase=phase)
    await wait_for(lambda: phases == ["listening"])
    # The live row moves one line up; the old copy stays below it.
    await fake.emit(TID, "\x1b[11;1H\x1b[2K● Live 00:05 · speaking · f6 mute · esc hang up")
    await wait_for(lambda: phases[-1] == "speaking")
    await fake.emit(TID, "\x1b[11;1H\x1b[2K● Live 00:06 · thinking · f6 mute · esc hang up")
    await wait_for(lambda: phases[-1] == "thinking")
    await hang_up(task)


async def test_hanging_up_uses_the_clients_own_key_and_waits_for_it(monkeypatch):
    """Closing the terminal alone left the client's record of the call empty."""
    monkeypatch.setattr(handoff, "_HANG_UP_WAIT", 3.0)
    fake = FakePtyManager()
    states = []
    task = await open_line(fake, states)
    task.cancel()
    await wait_for(lambda: fake.typed[-1] == HANG_UP)
    await asyncio.sleep(0.1)
    assert not fake.closed
    await fake.emit(TID, "Stopped voice chat")
    with pytest.raises(asyncio.CancelledError):
        await task
    assert fake.closed == [TID]
    assert states == ["active"]


async def test_the_persons_choices_start_the_client():
    fake = FakePtyManager()
    states = []
    chosen = clean_call_options("Cleo", True, 1.25, "gemini-4-neon-high")
    task = await start(fake, states, call=chosen)
    argv = fake.spawns[0]["argv"]
    assert argv[argv.index("--model") + 1] == "gemini-4-neon-high"
    settings = await settings_of(fake)
    assert settings["voice"] == {"fullDuplex": True, "playbackSpeed": 1.25, "voice": "Cleo"}
    await hang_up(task)
    assert HANG_UP not in fake.typed  # no call was open yet
    # Nor had the client reached its prompt: whatever it showed instead, a
    # typed command would have been an answer to it.
    assert fake.typed == []


async def test_account_default_follows_the_signed_in_client_at_each_launch():
    from dodaios.speech.google_call_standby import ReadyClient, Terms

    options = clean_call_options(thinking_model=ACCOUNT_DEFAULT)
    terms = Terms("en", "chosen", options)

    async def launch(reported: str) -> None:
        fake = FakePtyManager()
        client = handoff.VoiceClient("agy", manager=fake, call=options)
        starting = asyncio.create_task(client.start())
        await wait_for(lambda: fake.spawns or starting.done())
        publish(fake, "Google AI Pro", model=reported)
        try:
            assert await starting == "eligible"
            assert "--model" not in fake.spawns[0]["argv"]
            assert (await settings_of(fake))["useG1Credits"] is False
            assert client.model == reported
            ready = ReadyClient(terms)
            ready.client = client
            assert ready.fits(terms)
            assert not ready.fits(Terms("en", "chosen", CallOptions()))
            assert not ready.fits(Terms("en", "chosen", CallOptions(thinking_model="fixed")))
        finally:
            await client.close()

    await launch("Gemini 4 Hydrogen")
    await launch("Gemini 4 Neon")


async def test_without_a_choice_the_call_uses_the_quick_model_and_googles_voice():
    fake = FakePtyManager()
    states = []
    task = await start(fake, states, call=CallOptions())
    argv = fake.spawns[0]["argv"]
    assert argv[argv.index("--model") + 1] == "gemini-4-hydrogen-low"
    assert (await settings_of(fake))["voice"] == {"fullDuplex": False, "playbackSpeed": 1.0}
    await hang_up(task)


@pytest.mark.parametrize(("volume", "percent"), [(1.0, 100), (0.35, 35), (0.0, 0), (7, 100)])
async def test_every_call_starts_at_the_apps_own_volume(volume, percent):
    """The client keeps a typed volume: a call after a muted one stayed silent."""
    fake = FakePtyManager()
    states = []
    task = await start(fake, states, call=CallOptions(), volume=volume)
    assert (await settings_of(fake))["voice"]["volume"] == percent
    await hang_up(task)


async def test_a_volume_changed_in_the_call_is_put_back_after_the_hang_up(monkeypatch):
    """The client saves a typed volume for the person's own conversations too."""
    monkeypatch.setattr(handoff, "_HANG_UP_WAIT", 3.0)
    monkeypatch.setattr(handoff, "_VOLUME_SAVE_WAIT", 0.0)
    monkeypatch.setattr(handoff, "_client_volume", lambda: 60)
    fake = FakePtyManager()
    states, handles = [], []
    task = await open_line(fake, states, controls=handles.append)
    handles[0].volume(0.0)
    handles[0].volume(0.8)
    assert fake.typed[-2:] == ["/voice volume 0\r", "/voice volume 80\r"]
    task.cancel()
    await wait_for(lambda: fake.typed[-1] == HANG_UP)
    # The call is still open for the client: nothing becomes audible again.
    await asyncio.sleep(0.1)
    assert fake.typed[-1] == HANG_UP
    await fake.emit(TID, "Stopped voice chat")
    with pytest.raises(asyncio.CancelledError):
        await task
    assert fake.typed[-4:] == [HANG_UP, DISMISS, "/voice volume 60\r", LEAVE]
    assert handles == [handles[0], None]
    assert fake.closed == [TID]


async def test_a_call_that_left_the_volume_alone_types_nothing_after_the_hang_up(monkeypatch):
    monkeypatch.setattr(handoff, "_client_volume", lambda: 60)
    fake = FakePtyManager()
    states, handles = [], []
    task = await open_line(fake, states, controls=handles.append)
    handles[0].mic(True)
    await hang_up(task)
    assert fake.typed[-3:] == [HANG_UP, DISMISS, LEAVE]
    assert not any("volume" in text for text in fake.typed)


@pytest.mark.parametrize(
    ("saved", "percent"),
    [
        ('{"voice": {"volume": 35}}', 35),
        ('{"voice": {"volume": 0}}', 0),
        ('{"trustedWorkspaces": []}', 100),
        ('{"voice": {"volume": 400}}', 100),
        ('{"voice": {"volume": true}}', 100),
        ('{"voice": "loud"}', 100),
        ("not json", 100),
        (None, 100),
    ],
)
def test_the_clients_own_volume_is_read_from_its_settings(monkeypatch, tmp_path, saved, percent):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    if saved is not None:
        folder = tmp_path / ".gemini" / "antigravity-cli"
        folder.mkdir(parents=True)
        (folder / "settings.json").write_text(saved, encoding="utf-8")
    assert handoff._client_volume() == percent


async def test_the_plan_check_starts_no_model_and_no_voice():
    fake = FakePtyManager()
    states = []
    task = await start(fake, states, call=CallOptions(), check_only=True)
    assert "--model" not in fake.spawns[0]["argv"]
    publish(fake, "Google AI Pro")
    await asyncio.wait_for(task, 4)
    assert states == ["eligible"]
    # Nothing but the client's own command for leaving: a client whose terminal
    # is simply closed leaves the marker of a running process in its folder.
    assert fake.typed == [DISMISS, LEAVE]


class _Harness:
    """Stands in for the call's tool server."""

    def __init__(self) -> None:
        self.events: list[str] = []

    def configure(self, workspace, options) -> None:
        self.events.append("configure")
        options["agentMode"] = ""

    async def admit(self, workspace) -> None:
        self.events.append("admit")

    def opening(self) -> str:
        return "Setup for this call:\n you are Nova.\x1b[201~\tSay hello."

    def revoke(self) -> None:
        self.events.append("revoke")


async def test_the_opening_message_goes_in_as_one_paste_before_voice_starts():
    """The voice only knows the conversation: its name and language go in first."""
    fake = FakePtyManager()
    states = []
    harness = _Harness()
    task = await start(fake, states, harness=harness)
    assert (await settings_of(fake))["agentMode"] == ""
    assert harness.events == ["configure"]
    publish(fake, "Google AI Pro")
    await wait_for(lambda: fake.typed[-2:] == ["/voice live", "\r"])
    assert harness.events == ["configure", "admit"]
    # One line of printable text: nothing in it ends the paste or acts as a key.
    assert fake.typed == [
        "\x1b[200~Setup for this call: you are Nova.[201~ Say hello.\x1b[201~",
        "\r",
        "/voice live",
        "\r",
    ]
    await hang_up(task)
    assert harness.events == ["configure", "admit", "revoke"]


@pytest.mark.parametrize("fresh", [True, False])
async def test_opening_requires_new_activity_even_with_a_coarse_clock(monkeypatch, fresh):
    from types import SimpleNamespace

    now = 100.0
    monkeypatch.setattr(handoff, "time", SimpleNamespace(monotonic=lambda: now))
    screen = handoff._Screen()
    await screen.output(TID, "\u28fe")
    waiting = asyncio.create_task(handoff._answered(screen))
    await asyncio.sleep(0)
    if fresh:
        # A reply can arrive in the same Windows clock tick as the opening.
        await screen.output(TID, "\u28ff")
    now += handoff._LINE_TIMEOUT + 1
    assert await asyncio.wait_for(waiting, timeout=2) is fresh


async def _prepared(monkeypatch, fake, harness):
    """A client started and told who it is, before anybody calls."""
    monkeypatch.setattr(handoff, "_ANSWERED_QUIET", 0.1)
    client = handoff.VoiceClient("agy", manager=fake, harness=harness)
    starting = asyncio.create_task(client.start())
    await wait_for(lambda: fake.spawns)
    publish(fake, "Google AI Pro")
    assert await starting == "eligible"
    preparing = asyncio.create_task(client.prepare())
    await wait_for(lambda: len(fake.typed) >= 2)
    # The thinking model answers the opening: its spinner moves, then stands still.
    await fake.emit(TID, "\u28fe")
    assert await preparing is True
    return client


async def test_a_client_held_ready_only_starts_its_voice_when_the_call_comes(monkeypatch):
    """Starting, signing in and answering the opening took nine to ten seconds of
    every call; a client held ready has done all of it before anybody calls."""
    fake = FakePtyManager()
    harness = _Harness()
    client = await _prepared(monkeypatch, fake, harness)
    assert fake.typed[-1] == "\r" and "/voice live" not in fake.typed
    assert harness.events == ["configure", "admit"]
    states: list[str] = []

    async def report(state):
        states.append(state)

    task = asyncio.create_task(handoff.run_voice_client(fake, "agy", report, client=client))
    await wait_for(lambda: fake.typed[-2:] == ["/voice live", "\r"])
    # The opening is not sent a second time.
    assert sum("Setup for this call" in typed for typed in fake.typed) == 1
    await fake.emit(TID, "Started voice chat")
    # Shown open at once: the person may speak while the voice starts.
    await wait_for(lambda: states == ["early"])
    await fake.emit(TID, row("listening"))
    await wait_for(lambda: states == ["early", "active"])
    await hang_up(task)
    assert harness.events == ["configure", "admit", "revoke"]


async def test_a_client_held_ready_that_does_not_start_its_voice_gives_way(monkeypatch):
    """A client that died or hangs is given up before the call shows anything."""
    monkeypatch.setattr(handoff, "_READY_START", 0.2)
    fake = FakePtyManager()
    client = await _prepared(monkeypatch, fake, _Harness())
    states: list[str] = []

    async def report(state):
        states.append(state)

    await asyncio.wait_for(handoff.run_voice_client(fake, "agy", report, client=client), 3)
    assert states == ["stale"]


@pytest.mark.parametrize(
    ("tier", "remaining", "reason"),
    [
        ("Free", 1, "plan_required"),
        ("Enterprise", 1, "plan_required"),
        ("Google AI Pro", 0, "quota_exhausted"),
    ],
)
async def test_ineligible_client_never_starts_audio_or_fallback(tier, remaining, reason):
    fake = FakePtyManager()
    states = []
    task = await start(fake, states)
    publish(fake, tier, remaining)
    await asyncio.wait_for(task, 4)
    assert states[-1] == reason
    assert fake.writes == []
    assert len(fake.spawns) == 1
    assert fake.closed


async def test_expired_login_stops_before_requesting_audio():
    fake = FakePtyManager()
    states = []
    task = await start(fake, states)
    await fake.emit(TID, "Your session has expired. Sign in again.")
    await asyncio.wait_for(task, 4)
    assert states[-1] == "sign_in"
    assert fake.writes == []
    assert len(fake.spawns) == 1
    assert fake.closed


async def test_provider_rejection_after_local_start_still_ends_without_fallback():
    fake = FakePtyManager()
    states = []
    task = await open_line(fake, states)
    await fake.emit(TID, "Error: Your session has expired. Sign in again.")
    await asyncio.wait_for(task, 4)
    assert states[-1] == "sign_in"
    assert fake.typed.count("/voice live") == 1
    assert len(fake.spawns) == 1
    assert fake.closed


async def test_a_refusal_before_the_line_opens_is_reported_without_opening():
    fake = FakePtyManager()
    states = []
    task = await start(fake, states)
    publish(fake, "Google AI Pro")
    await wait_for(lambda: "\r" in fake.typed)
    await fake.emit(TID, "Started voice chat")
    await fake.emit(TID, row("starting", "00:01"))
    await fake.emit(TID, "Error: usage limit reached")
    await asyncio.wait_for(task, 4)
    assert states == ["quota_exhausted"]


class _Offered:
    """The app's own microphone and speaker, as the hand-over sees them."""

    address = "127.0.0.1:50123"

    def __init__(self, taken: bool) -> None:
        self.taken = asyncio.Event()
        if taken:
            self.taken.set()
        self.owner: int | None = None
        #: Seconds since the client last sent a piece of its voice.
        self.quiet = float("inf")

    def owned_by(self, pid: int) -> None:
        self.owner = pid

    async def settled(self) -> bool:
        return self.taken.is_set()

    def voice_quiet_for(self) -> float:
        return self.quiet


async def test_the_client_takes_microphone_and_speaker_from_the_app(monkeypatch):
    """Its own recording reached Google as sound without words on one Mac."""
    monkeypatch.delenv("ANTIGRAVITY_MIC", raising=False)
    monkeypatch.setattr(handoff, "_client_volume", lambda: 60)
    fake = FakePtyManager()
    states, handles = [], []
    offered = _Offered(taken=True)
    task = await open_line(fake, states, audio=offered, controls=handles.append)

    # The client looks for a microphone server exactly there,
    assert fake.spawns[0]["env"]["ANTIGRAVITY_MIC"] == "127.0.0.1:50123"
    # and only its own process may connect to it.
    assert offered.owner == 4242
    assert handles[0].own_audio is True
    # Mute and volume work on the app's devices: no key, and no command the
    # client would save for the person's own conversations.
    typed = len(fake.typed)
    handles[0].mic(True)
    handles[0].volume(0.0)
    assert len(fake.typed) == typed
    await hang_up(task)
    assert fake.typed[-3:] == [HANG_UP, DISMISS, LEAVE]
    assert not any("volume" in text for text in fake.typed)


async def test_a_client_that_does_not_take_the_apps_audio_keeps_its_own_controls(monkeypatch):
    monkeypatch.delenv("ANTIGRAVITY_MIC", raising=False)
    monkeypatch.setattr(handoff, "_VOLUME_SAVE_WAIT", 0.0)
    fake = FakePtyManager()
    states, handles = [], []
    offered = _Offered(taken=False)
    task = await open_line(fake, states, audio=offered, controls=handles.append)

    assert handles[0].own_audio is False
    handles[0].mic(True)
    handles[0].volume(0.4)
    assert fake.typed[-2:] == ["\x1b[17;2~", "/voice volume 40\r"]
    await hang_up(task)


async def _greeted_call(fake, states, phases, offered, *, talk_over: bool):
    """A call with an opening message, up to the moment the voice chat has started."""

    async def phase(state):
        phases.append(state)

    task = await start(
        fake, states, harness=_Harness(), audio=offered, controls=lambda _handle: None,
        phase=phase, call=clean_call_options("", talk_over, 1.0, ""),
    )
    publish(fake, "Google AI Pro")
    await wait_for(lambda: fake.typed[-2:] == ["/voice live", "\r"])
    await fake.emit(TID, "Started voice chat")
    return task


async def test_a_call_opens_under_the_greeting_nobody_hears(monkeypatch):
    """The app does not play the answer to the opening, and the person may talk
    over the voice: waiting for those words to end was three to four seconds of
    every call's start."""
    monkeypatch.delenv("ANTIGRAVITY_MIC", raising=False)
    fake = FakePtyManager()
    states, phases = [], []
    offered = _Offered(taken=True)
    task = await _greeted_call(fake, states, phases, offered, talk_over=True)

    # The voice reads the greeting; its pieces reach the app's speaker side.
    offered.quiet = 0.1
    await fake.emit(TID, row("speaking", "00:04"))
    await wait_for(lambda: states == ["active"])
    # For the person the call listens: nothing of those words is heard.
    await wait_for(lambda: phases == ["listening"])
    await asyncio.sleep(0.3)
    assert phases == ["listening"]

    # The greeting is over. What the voice says from now on is an answer.
    await fake.emit(TID, row("listening", "00:07"))
    await asyncio.sleep(0.25)
    await fake.emit(TID, row("speaking", "00:10"))
    await wait_for(lambda: phases[-1] == "speaking")
    assert phases == ["listening", "speaking"]
    await hang_up(task)


@pytest.mark.parametrize(
    ("talk_over", "taken", "quiet"),
    [
        # The client closes its ear while it speaks: words said then are lost.
        (False, True, 0.1),
        # The client plays by itself: the greeting is heard, and so is its end.
        (True, False, float("inf")),
        # The row says "speaking", but no piece of the voice has reached the
        # app: it would play the greeting from its first word.
        (True, True, float("inf")),
    ],
)
async def test_a_greeting_that_is_heard_or_closes_the_ear_is_over_before_the_call_opens(
    monkeypatch, talk_over, taken, quiet,
):
    monkeypatch.delenv("ANTIGRAVITY_MIC", raising=False)
    fake = FakePtyManager()
    states, phases = [], []
    offered = _Offered(taken=taken)
    task = await _greeted_call(fake, states, phases, offered, talk_over=talk_over)

    offered.quiet = quiet
    await fake.emit(TID, row("speaking", "00:04"))
    await asyncio.sleep(0.4)
    assert states == []
    await fake.emit(TID, row("listening", "00:07"))
    await wait_for(lambda: states == ["active"])
    await hang_up(task)


async def test_a_call_waits_a_moment_for_a_greeting_that_has_not_started(monkeypatch):
    """The voice starts to read the answer about a second after the voice chat
    is up. Opened at once, the greeting came into the open line: heard after
    the listening cue, and with a closed ear on top where talking over is off."""
    monkeypatch.setattr(handoff, "_GREETING_START", 0.8)
    monkeypatch.delenv("ANTIGRAVITY_MIC", raising=False)
    fake = FakePtyManager()
    states, phases = [], []
    offered = _Offered(taken=True)
    task = await _greeted_call(fake, states, phases, offered, talk_over=True)

    # The thinking model answered long ago and the client already listens.
    await fake.emit(TID, row("listening", "00:04"))
    await asyncio.sleep(0.4)
    assert states == []
    # No greeting came: the call opens after the moment it would have needed.
    await wait_for(lambda: states == ["active"])
    await hang_up(task)


async def test_a_client_that_says_it_speaks_but_sends_no_voice_is_listening(monkeypatch):
    """In one call the client's row stayed on "speaking" for 100 s after its
    last answer: the person waited for an assistant that had long finished."""
    monkeypatch.delenv("ANTIGRAVITY_MIC", raising=False)
    fake = FakePtyManager()
    states, phases, handles = [], [], []

    async def phase(state):
        phases.append(state)

    offered = _Offered(taken=True)
    task = await open_line(fake, states, audio=offered, controls=handles.append, phase=phase)
    await wait_for(lambda: phases == ["listening"])
    offered.quiet = 0.2
    await fake.emit(TID, repaint("speaking · f6 mute · esc hang up\x1b[K"))
    await wait_for(lambda: phases[-1] == "speaking")
    # The row keeps its word; the voice has stopped.
    offered.quiet = handoff._SILENT_SPEAKING + 0.5
    await wait_for(lambda: phases[-1] == "listening")
    # The next answer is an answer again.
    offered.quiet = 0.1
    await wait_for(lambda: phases[-1] == "speaking")
    assert phases == ["listening", "speaking", "listening", "speaking"]
    await hang_up(task)


async def test_a_client_on_its_own_devices_is_taken_at_its_word(monkeypatch):
    """The app does not carry its voice, so it cannot know better."""
    monkeypatch.delenv("ANTIGRAVITY_MIC", raising=False)
    fake = FakePtyManager()
    states, phases, handles = [], [], []

    async def phase(state):
        phases.append(state)

    offered = _Offered(taken=False)
    task = await open_line(fake, states, audio=offered, controls=handles.append, phase=phase)
    await fake.emit(TID, repaint("speaking · f6 mute · esc hang up\x1b[K"))
    await wait_for(lambda: phases[-1] == "speaking")
    await asyncio.sleep(0.3)
    assert phases == ["listening", "speaking"]
    await hang_up(task)


@pytest.mark.parametrize(
    ("own", "offered", "expected"),
    [
        # A microphone server the app itself was started with stays in charge.
        ("127.0.0.1:4713", "127.0.0.1:50123", "127.0.0.1:4713"),
        ("localhost:4713", "", "localhost:4713"),
        ("", "127.0.0.1:50123", "127.0.0.1:50123"),
        ("", "", None),
        # Never another computer: the audio of a call stays on this one.
        ("192.168.1.20:4713", "", None),
        ("192.168.1.20:4713", "127.0.0.1:50123", "127.0.0.1:50123"),
        ("", "example.org:4713", None),
    ],
)
def test_the_client_only_ever_gets_an_audio_address_on_this_computer(
    monkeypatch, own, offered, expected,
):
    if own:
        monkeypatch.setenv("ANTIGRAVITY_MIC", own)
    else:
        monkeypatch.delenv("ANTIGRAVITY_MIC", raising=False)

    assert handoff._client_env(offered).get("ANTIGRAVITY_MIC") == expected
    assert handoff.environment_bridge() == (own if own and expected == own else "")


async def test_the_calls_text_is_handed_on_as_soon_as_the_client_wrote_it_down(
    monkeypatch, tmp_path, cleaned,
):
    """The person's call must not wait for the rest of the client's goodbye."""
    monkeypatch.setattr(handoff, "_HANG_UP_WAIT", 3.0)
    monkeypatch.setattr(handoff, "_LEAVE_WAIT", 3.0)
    fake = FakePtyManager()
    states, records = [], []
    task = await open_line(fake, states, record=records.append)
    keep(tmp_path, fake, ("ROLE_USER", "Hello."), ("ROLE_VOICE", "Hello, this is Nova."))

    task.cancel()
    await wait_for(lambda: fake.typed[-1] == HANG_UP)
    await asyncio.sleep(0.1)
    # The client writes its record only once it has confirmed the hang-up.
    assert records == []
    await fake.emit(TID, "Stopped voice chat")
    await wait_for(lambda: fake.typed[-1] == LEAVE)
    assert [(turn.user, turn.voice) for turn in records[0]] == [
        ("Hello.", "Hello, this is Nova."),
    ]
    # It is still leaving: its terminal stays, and so does its conversation.
    assert fake.closed == [] and cleaned == []

    await fake.die(TID, 0)
    with pytest.raises(asyncio.CancelledError):
        await task
    assert fake.closed == [TID]
    # The conversation was this call's own: it does not stay in the person's client.
    assert cleaned == [("agy", CALL)]
    assert len(records) == 1


async def test_a_conversation_the_client_files_only_when_it_leaves_is_found_then(
    monkeypatch, tmp_path, cleaned,
):
    """The client files a conversation under its folder with the first typed
    message; without one the folder was unknown at the hang-up and the call
    stayed in the client, with nothing of it in the chat."""
    monkeypatch.setattr(handoff, "_HANG_UP_WAIT", 3.0)
    monkeypatch.setattr(handoff, "_LEAVE_WAIT", 3.0)
    fake = FakePtyManager()
    states, records = [], []
    task = await open_line(fake, states, record=records.append)

    task.cancel()
    await wait_for(lambda: fake.typed[-1] == HANG_UP)
    await fake.emit(TID, "Stopped voice chat")
    await wait_for(lambda: fake.typed[-1] == LEAVE)
    assert records == []
    keep(tmp_path, fake, ("ROLE_USER", "What time is it?"), ("ROLE_VOICE", "Three."))
    await fake.die(TID, 0)
    with pytest.raises(asyncio.CancelledError):
        await task

    assert [[(turn.user, turn.voice) for turn in said] for said in records] == [
        [("What time is it?", "Three.")],
    ]
    assert cleaned == [("agy", CALL)]


async def test_hanging_up_never_answers_a_question_of_the_client_with_yes(monkeypatch):
    """The commands after a call end with Enter. In front of a question the
    client shows instead of its prompt (a tool it wants to run), that Enter
    would be the answer."""
    monkeypatch.setattr(handoff, "_VOLUME_SAVE_WAIT", 0.0)
    monkeypatch.setattr(handoff, "_client_volume", lambda: 60)
    fake = FakePtyManager()
    states, handles = [], []
    task = await open_line(fake, states, controls=handles.append)
    handles[0].volume(0.3)
    typed = len(fake.typed)
    await hang_up(task)

    after = fake.typed[typed:]
    # Esc first: it dismisses a question, stops work nobody listens to, and
    # does nothing at an empty prompt.
    assert after == [HANG_UP, DISMISS, "/voice volume 60\r", LEAVE]
    first_enter = next(index for index, keys in enumerate(after) if keys.endswith("\r"))
    assert DISMISS in after[:first_enter]


async def test_a_call_the_client_kept_nothing_of_says_so_once(cleaned, caplog):
    import logging

    fake = FakePtyManager()
    states, records = [], []
    task = await open_line(fake, states, record=records.append)
    with caplog.at_level(logging.WARNING, logger=handoff.__name__):
        await hang_up(task)
    assert records == [()]
    # No conversation is known: none is removed, whatever else the client holds.
    assert cleaned == []
    # A call whose text is lost says so in the log.
    assert "names no conversation for this call's folder" in caplog.text


async def test_a_call_that_ended_before_the_line_opened_still_leaves_nothing_behind(
    monkeypatch, tmp_path, cleaned,
):
    """The opening message alone made a conversation in the person's client."""
    monkeypatch.setattr(handoff, "_LINE_TIMEOUT", 0.3)
    fake = FakePtyManager()
    states, records = [], []
    task = await start(fake, states, record=records.append)
    publish(fake, "Google AI Pro")
    await wait_for(lambda: "\r" in fake.typed)
    keep(tmp_path, fake, ("ROLE_USER", "Never heard."))
    await fake.emit(TID, "Started voice chat")
    await fake.emit(TID, row("starting", "00:01"))
    await asyncio.wait_for(task, 4)

    assert states == ["unavailable"]
    assert cleaned == [("agy", CALL)]
    assert len(records) == 1


async def test_what_the_client_draws_of_the_conversation_is_passed_on():
    """The client gives its record only at the end; its screen shows both sides
    while they are said (rows as the real client draws them, December 2026)."""
    fake = FakePtyManager()
    states: list[str] = []
    drawn: list[tuple[str, str, str]] = []

    async def words(*seen: str) -> None:
        drawn.append(seen)

    task = await open_line(fake, states, words=words)
    screen = (
        "\x1b[2J\x1b[1;1H"
        "> Setup for this live voice call\r\n"
        "  Hallo, ich bin Nova.\r\n"
        "  ⎿  🎤 Started voice chat · 3:51PM\r\n"
        "     Talk to the agent; typed prompts still work.\r\n"
        + "─" * 60 + "\r\n"
        "> Tell me about Berlin in three sentences.\r\n"
        "  Berlin is the capital\r\n"
        "  of Germany.\r\n"
        "⣾  Thinking about the census\r\n"
        "└ Tip: Use /diff to view changes.\r\n"
        + "─" * 118 + "\r\n"
        ">\r\n"
        + "─" * 118 + "\r\n"
    ) + row("speaking", "00:23")
    await fake.emit(TID, screen)
    await wait_for(lambda: drawn and drawn[-1][2])
    assert drawn[-1] == (
        "", "Tell me about Berlin in three sentences.",
        "Berlin is the capital of Germany.",
    )
    await hang_up(task)


async def test_a_client_taken_over_while_its_opening_is_answered_starts_like_a_fresh_one():
    """It is not told who it is a second time, and its voice starts once the
    answer is there; the call opens when the client hears, after the greeting."""
    fake = FakePtyManager()
    harness = _Harness()
    client = handoff.VoiceClient("agy", manager=fake, harness=harness)
    starting = asyncio.create_task(client.start())
    await wait_for(lambda: fake.spawns)
    publish(fake, "Google AI Pro")
    assert await starting == "eligible"
    preparing = asyncio.create_task(client.prepare())
    await asyncio.wait_for(client.opened.wait(), 2)
    states: list[str] = []

    async def report(state):
        states.append(state)

    task = asyncio.create_task(handoff.run_voice_client(fake, "agy", report, client=client))
    await wait_for(lambda: fake.typed[-2:] == ["/voice live", "\r"])
    assert sum("Setup for this call" in typed for typed in fake.typed) == 1
    await fake.emit(TID, "Started voice chat")
    await fake.emit(TID, row("listening"))
    await wait_for(lambda: "active" in states)
    # No early opening for a client that was not ready yet.
    assert "early" not in states
    await hang_up(task)
    preparing.cancel()


def test_wrapped_user_caption_keeps_its_speaker():
    screen = handoff._Screen()
    screen.reply("\x1b[34;1m> First part\x1b[m\r\n"
                 "  \x1b[34;1mof the question?\x1b[m\r\n"
                 "  First part of the answer.\r\n")
    assert screen.exchange() == ("First part of the question?", "First part of the answer.")


def test_exchange_ignores_old_prompts_and_stops_at_the_current_call():
    screen = handoff._Screen()
    screen.reply("> stale prompt\r\n  stale reply\r\n" * 150 + "Started voice chat\r\n")
    assert screen.exchange() == ("", "")
    screen.reply("> new prompt\r\n  new reply\r\n> \r\n")
    assert screen.exchange() == ("new prompt", "new reply")


async def test_quiet_heartbeat_does_not_reparse_terminal_history(monkeypatch):
    screen = handoff._Screen()
    reads = []
    original = screen.exchange

    def exchange():
        reads.append(1)
        return original()

    async def words(*_args):
        return None

    monkeypatch.setattr(screen, "exchange", exchange)
    follow = asyncio.create_task(handoff._follow(screen, None, words=words))
    try:
        await wait_for(lambda: reads)
        await asyncio.sleep(.24)
        assert len(reads) == 1
        screen.active = True
        screen.reply(row("You: fresh"))
        await screen.output("", "fresh")
        await wait_for(lambda: len(reads) == 2)
    finally:
        await screen.closed("", 0)
        await follow

async def test_partial_words_follow_the_listening_status_on_the_same_row():
    screen = handoff._Screen()
    screen.active = True
    frame = row("listening · You: How many", "00:09")
    screen.reply(frame)
    await screen.output("", frame)
    assert (screen.phase(), screen.heard) == ("listening", "How many")


def test_exchange_deduplicates_thinking_and_voice_duplicate_paragraphs():
    """The thinking model prints a reply and the voice then streams the same
    text again; exchange() must not duplicate it in the live caption."""
    screen = handoff._Screen()
    screen.reply(
        "> Start a Gemini Neon agent.\r\n"
        "  Starting your request now.\r\n"
        "\r\n"
        "  I do not have agent tools in this call, so I cannot spawn it.\r\n"
        "\r\n"
        "  I do not have\r\n"
    )
    assert screen.exchange() == (
        "Start a Gemini Neon agent.",
        "Starting your request now. I do not have agent tools in this call, so I cannot spawn it.",
    )
    screen.reply(
        "  agent tools in this call, so I cannot spawn it.\r\n"
    )
    assert screen.exchange() == (
        "Start a Gemini Neon agent.",
        "Starting your request now. I do not have agent tools in this call, so I cannot spawn it.",
    )
