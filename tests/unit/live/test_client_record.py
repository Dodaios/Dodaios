"""What was said in a call on the Google subscription, read from the client's own record."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

import pytest

from dodaios.live import client_record
from dodaios.live.client_record import Turn

CALL = "18c6b2e9-9b3a-4c47-b249-4190992a2c74"
OTHER = "c209776d-e668-41ab-a228-45d5e8f5ff7a"


@pytest.fixture
def home(monkeypatch, tmp_path) -> Path:
    """The client's own folder, in a place of the test's."""
    folder = tmp_path / ".gemini" / "antigravity-cli"
    (folder / "cache").mkdir(parents=True)
    (folder / "voice_chats").mkdir()
    (folder / "brain").mkdir()
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    return folder


def line(role: str, text: str | None, time: str = "2026-12-04T09:58:14.215Z", **more: Any) -> dict:
    return {"role": role, "text": text, "time": time, **more}


def record(*lines: dict) -> dict:
    return {"chats": [{"startedAt": "2026-12-04T09:58:00Z", "lines": list(lines)}]}


def test_a_call_becomes_turns_that_start_with_the_persons_words():
    """Measured shape: the greeting first, an announcement before a hand-over."""
    said = client_record.turns(record(
        line("ROLE_VOICE", "Hallo, hier ist Nova. Was kann ich für dich tun?",  # i18n-allow
             "2026-12-04T09:58:04.695Z"),
        line("ROLE_USER", "Wie spät ist es gerade?", "2026-12-04T09:58:29.468Z"),  # i18n-allow
        line("ROLE_VOICE", "Ich schaue kurz auf die Uhr.",  # i18n-allow
             "2026-12-04T09:58:29.468Z"),
        line("ROLE_HANDOFF", None, "2026-12-04T09:58:29.829Z"),
        line("ROLE_VOICE", "Es ist 10:58 Uhr.", "2026-12-04T09:58:50.801Z"),  # i18n-allow
        line("ROLE_USER", "Danke.", "2026-12-04T09:59:00.714Z"),
        line("ROLE_VOICE", "Gern.", "2026-12-04T09:59:01.000Z"),
    ))

    # The greeting answers nobody: it belongs to no turn.
    assert [turn.user for turn in said] == ["Wie spät ist es gerade?", "Danke."]  # i18n-allow
    # An announcement and the answer after it are one reply.
    assert said[0].voice == "Ich schaue kurz auf die Uhr. Es ist 10:58 Uhr."  # i18n-allow
    assert said[0].handed_over is True
    assert said[1] == Turn("Danke.", "Gern.", 1796378340714000000, 1796378341000000000)
    # Filed at the client's own times: the turn begins with the person's words
    # and ends with the last of the answer.
    assert said[0].started_ns < said[0].ended_ns < said[1].started_ns


def test_words_the_hang_up_cut_off_are_kept_only_as_far_as_they_were_spoken():
    said = client_record.turns(record(
        line("ROLE_USER", "Count to twenty."),
        line("ROLE_VOICE", "One, two, three, four, five, six, seven", spokenChars=15),
    ))
    assert said[0].voice == "One, two, three…"
    # A count that makes no sense leaves the sentence as the client wrote it.
    for odd in (True, -3, 500, "7", None):
        whole = client_record.turns(record(
            line("ROLE_USER", "Go on."), line("ROLE_VOICE", "One, two.", spokenChars=odd),
        ))
        assert whole[0].voice == "One, two."


def test_the_clients_joined_pieces_read_like_a_sentence():
    said = client_record.turns(record(
        line("ROLE_USER", "  Tell\nme   more. "),
        line("ROLE_VOICE", "First this,then that. It costs 1,5 euros."),
    ))
    assert said[0].user == "Tell me more."
    # A comma between letters gets its space back; one between digits is a number.
    assert said[0].voice == "First this, then that. It costs 1,5 euros."


def test_a_person_who_goes_on_talking_stays_in_one_turn():
    said = client_record.turns(record(
        line("ROLE_USER", "Wait."),
        line("ROLE_USER", "One more thing."),
        line("ROLE_VOICE", "Yes?"),
        line("ROLE_USER", "Never mind."),
    ))
    assert [(turn.user, turn.voice) for turn in said] == [
        ("Wait. One more thing.", "Yes?"),
        # Hung up before any answer: the words are still theirs.
        ("Never mind.", ""),
    ]


@pytest.mark.parametrize(
    "broken",
    [
        None, [], "text", {}, {"chats": "none"}, {"chats": [None, {"lines": "none"}]},
        {"chats": [{"lines": [None, 7, {"role": "ROLE_USER"}]}]},
        {"chats": [{"lines": [{"role": "ROLE_VOICE", "text": "Hi"}]}]},
    ],
)
def test_a_record_this_reader_does_not_know_gives_no_turns(broken):
    assert client_record.turns(broken) == ()


def test_a_time_that_cannot_be_read_leaves_the_turn_without_one():
    said = client_record.turns(record(
        line("ROLE_USER", "Hello.", "yesterday"), line("ROLE_VOICE", "Hello.", ""),
    ))
    assert (said[0].started_ns, said[0].ended_ns) == (0, 0)


def test_the_conversation_is_found_through_the_folder_the_call_ran_in(home, tmp_path):
    workspace = tmp_path / "call" / "conversation"
    workspace.mkdir(parents=True)
    assert client_record.conversation_of(workspace) == ""  # the client kept no map yet
    folders = home / "cache" / "last_conversations.json"
    folders.write_text("{ not json", encoding="utf-8")
    assert client_record.conversation_of(workspace) == ""  # being replaced right now
    folders.write_text(json.dumps([str(workspace.resolve())]), encoding="utf-8")
    assert client_record.conversation_of(workspace) == ""
    folders.write_text(json.dumps({str(workspace.resolve()): CALL, "/else": OTHER}), "utf-8")
    assert client_record.conversation_of(workspace) == CALL
    # Never a name that is not a conversation of the client: it ends up in a path.
    folders.write_text(json.dumps({str(workspace.resolve()): "../../etc"}), encoding="utf-8")
    assert client_record.conversation_of(workspace) == ""


def test_the_folder_is_found_however_the_client_spells_its_path(home, tmp_path, monkeypatch):
    """The client writes the path its system gave it: resolved through links on
    a Mac (``/private/var`` for ``/var``), another case or slash on Windows."""
    real = tmp_path / "real" / "conversation"
    real.mkdir(parents=True)
    link = tmp_path / "link"
    try:
        link.symlink_to(tmp_path / "real", target_is_directory=True)
    except OSError:
        pytest.skip("this system does not let the test make a link")
    folders = home / "cache" / "last_conversations.json"
    # The call knows the folder through the link, the client through the real path,
    folders.write_text(json.dumps({7: OTHER, str(real): CALL, "/else": OTHER}), "utf-8")
    assert client_record.conversation_of(link / "conversation") == CALL
    # and the other way round.
    folders.write_text(json.dumps({str(link / "conversation"): CALL}), encoding="utf-8")
    assert client_record.conversation_of(real) == CALL
    # Another spelling of the same folder, as a Windows client writes it.
    monkeypatch.setattr(client_record.os.path, "normcase", lambda path: path.lower())
    folders.write_text(json.dumps({str(real).upper(): CALL}), encoding="utf-8")
    assert client_record.conversation_of(real) == CALL


async def test_the_record_is_read_as_soon_as_the_client_has_written_it(home, monkeypatch):
    """The client writes it a moment after it confirmed the hang-up."""
    monkeypatch.setattr(client_record, "_RECORD_WAIT", 3.0)
    path = home / "voice_chats" / f"{CALL}.json"
    path.write_text("{}", encoding="utf-8")  # as the client creates it when voice starts
    reading = asyncio.create_task(client_record.read(CALL))
    await asyncio.sleep(0.25)
    assert not reading.done()
    path.write_text(json.dumps(record(
        line("ROLE_USER", "Hello."), line("ROLE_VOICE", "Hello.")
    )), encoding="utf-8")
    assert [turn.user for turn in await asyncio.wait_for(reading, 2)] == ["Hello."]


async def test_a_call_the_client_kept_no_record_of_gives_no_turns(home, monkeypatch, caplog):
    monkeypatch.setattr(client_record, "_RECORD_WAIT", 0.2)
    with caplog.at_level(logging.INFO, logger=client_record.__name__):
        assert await client_record.read(CALL) == ()
    assert "kept no record" in caplog.text
    # A name that is no conversation is not even looked for.
    assert await client_record.read("../settings") == ()


class _Process:
    def __init__(self, code: int, output: bytes = b"", hangs: bool = False) -> None:
        self.returncode: int | None = None if hangs else code
        self._output, self._hangs, self.killed = output, hangs, False

    async def communicate(self) -> tuple[bytes, None]:
        if self._hangs:
            await asyncio.Event().wait()
        return self._output, None

    def kill(self) -> None:
        self.killed = True

    async def wait(self) -> int:
        return -9


def _leftovers(home: Path, conversation: str) -> list[Path]:
    folder = home / "brain" / conversation / ".user_uploaded"
    folder.mkdir(parents=True)
    paths = [folder / "uploaded_media_1.wav", home / "voice_chats" / f"{conversation}.json",
             home / "voice_chats" / f"{conversation}.meta"]
    for path in paths:
        path.write_bytes(b"x")
    return paths


async def test_a_calls_conversation_is_removed_with_the_clients_own_command(home, monkeypatch):
    """Left behind, every call is one more conversation in the person's client,
    with clips of their voice beside it."""
    started: list[tuple[tuple[str, ...], dict[str, Any]]] = []

    async def spawn(*argv: str, **options: Any) -> _Process:
        started.append((argv, options))
        return _Process(0)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    ours, theirs = _leftovers(home, CALL), _leftovers(home, OTHER)

    await client_record.forget("/usr/bin/agy", CALL, {"PATH": "/usr/bin"})

    assert started[0][0] == ("/usr/bin/agy", "conversations", "clean", "--yes", CALL)
    # Never a window on Windows, and only the environment this call's client had.
    from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

    assert started[0][1]["creationflags"] == NO_WINDOW_CREATIONFLAGS
    assert started[0][1]["env"] == {"PATH": "/usr/bin"}
    # What the client's command leaves behind goes too; nothing of another conversation does.
    assert not any(path.exists() for path in ours)
    assert not (home / "brain" / CALL).exists()
    assert all(path.exists() for path in theirs)


@pytest.mark.parametrize(
    ("process", "said"),
    [
        # Not ASCII: the client's words are read as UTF-8 on every system.
        (_Process(1, "one\nnot found: \u2717\n".encode()), "not found: \u2717"),
        (_Process(0, hangs=True), "in time"),
        (None, "stays in the client"),
    ],
)
async def test_a_client_that_cannot_remove_it_is_named_and_the_voice_clips_still_go(
    home, monkeypatch, caplog, process, said,
):
    async def spawn(*_argv: str, **_options: Any) -> _Process:
        if process is None:
            raise FileNotFoundError("agy")
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(client_record, "_FORGET_WAIT", 0.1)
    ours = _leftovers(home, CALL)

    with caplog.at_level(logging.WARNING, logger=client_record.__name__):
        await client_record.forget("agy", CALL, {})

    assert said in caplog.text
    assert not any(path.exists() for path in ours)
    if process is not None and process._hangs:
        assert process.killed


async def test_only_a_conversation_of_the_client_is_ever_removed(home, monkeypatch):
    async def spawn(*_argv: str, **_options: Any) -> _Process:
        pytest.fail("started the client for a name that is no conversation")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    kept = home / "settings.json"
    kept.write_text("{}", encoding="utf-8")
    for name in ("", "..", "../settings", "settings.json", CALL.upper(), CALL + "/.."):
        await client_record.forget("agy", name, {})
    assert kept.exists()
