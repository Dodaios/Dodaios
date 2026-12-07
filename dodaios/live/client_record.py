"""What was said in a call that Google's client carried, read from the client's own record.

The client shows the conversation only in its terminal. When its voice chat
stops it writes the lines of both sides, in order and with their times, to
``voice_chats/<conversation id>.json`` in its own folder (0.2 s after it
confirmed the stop, measured in December 2026). That file is the exact text of
the call; the drawn screen is not (wrapped, repainted cell by cell, lines twice).

The conversation is found through the folder the call ran in: the app creates
that folder for one call, and the client keeps a map from folder to conversation.

After the call the conversation is removed from the client again. It was made
by this app, not by the person: left behind, every call would show up in their
own client as one more conversation, with clips of their voice beside it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

#: The client's own folder, at the place its documentation names.
_HOME = Path(".gemini") / "antigravity-cli"
_FOLDERS = Path("cache") / "last_conversations.json"
#: How long the record may take after the client confirmed the stop.
_RECORD_WAIT = 1.5
#: The client's own command deletes a conversation in well under a second.
_FORGET_WAIT = 10.0
_USER, _VOICE, _HANDOVER = "ROLE_USER", "ROLE_VOICE", "ROLE_HANDOFF"
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
#: The client joins the pieces of a sentence without the space after a comma.
_TIGHT_COMMA = re.compile(r"(?<=[^\W\d_]),(?=[^\W\d_])")


@dataclass(frozen=True, slots=True)
class Turn:
    """What the person said, and what the voice answered to it."""

    user: str
    voice: str
    #: When the person's words and the last answer were recorded (0 = unknown).
    started_ns: int = 0
    ended_ns: int = 0
    #: The client's thinking model worked on it.
    handed_over: bool = False


def _home() -> Path:
    return Path.home() / _HOME


def _same_folder(path: str) -> str:
    """One spelling per folder: the client writes the path its system gave it
    (``/private/var`` for ``/var`` on a Mac, another case or slash on Windows)."""
    return os.path.normcase(os.path.realpath(path))


def conversation_of(workspace: Path) -> str:
    """The client's conversation that ran in ``workspace``; "" when it kept none."""
    try:
        folders = json.loads((_home() / _FOLDERS).read_bytes())
    except (OSError, ValueError):
        # No map, or one being replaced right now: the call then has no record.
        return ""
    if not isinstance(folders, dict):
        return ""
    wanted = _same_folder(str(workspace))
    for name, found in folders.items():
        if (isinstance(name, str) and isinstance(found, str) and _ID.fullmatch(found)
                and _same_folder(name) == wanted):
            return found
    return ""


def _moment(value: Any) -> int:
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        # A time this reader cannot place: the turn keeps the time it is filed at.
        return 0
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    since = moment - _EPOCH
    # Whole numbers: a float of this size is off by hundreds of nanoseconds.
    return (since.days * 86_400 + since.seconds) * 1_000_000_000 + since.microseconds * 1_000


def _said(line: dict[str, Any]) -> str:
    """One line's words as they were spoken."""
    text = str(line.get("text") or "")
    spoken = line.get("spokenChars")
    cut = isinstance(spoken, int) and not isinstance(spoken, bool) and 0 <= spoken < len(text)
    if cut:
        # The call ended in the middle of this sentence: the rest was never heard.
        text = text[:spoken]
    text = _TIGHT_COMMA.sub(", ", " ".join(text.split()))
    return f"{text}…" if cut and text else text


def turns(record: Any) -> tuple[Turn, ...]:
    """The call as turns: each starts with the person's words.

    What the voice says before the person has spoken is the call's own
    greeting and belongs to no turn. Lines of the voice follow the words they
    answer, so several of them (an announcement, then the answer) are one reply.
    """
    chats = record.get("chats") if isinstance(record, dict) else None
    found: list[Turn] = []
    user: list[str] = []
    voice: list[str] = []
    started = ended = 0
    handed_over = False

    def close() -> None:
        nonlocal started, ended, handed_over
        if user:
            found.append(Turn(" ".join(user), " ".join(voice), started, ended, handed_over))
        user.clear()
        voice.clear()
        started = ended = 0
        handed_over = False

    for chat in chats if isinstance(chats, list) else ():
        lines = chat.get("lines") if isinstance(chat, dict) else None
        for line in lines if isinstance(lines, list) else ():
            if not isinstance(line, dict):
                continue
            role, text, at = line.get("role"), _said(line), _moment(line.get("time"))
            if role == _USER:
                if voice:
                    close()
                if text:
                    user.append(text)
                    started = started or at
                    ended = max(ended, at)
            elif role == _VOICE and user and text:
                voice.append(text)
                ended = max(ended, at)
            elif role == _HANDOVER and user:
                handed_over = True
    close()
    return tuple(found)


def _load(path: Path) -> Any:
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError):
        # Not written yet, or being written: asked again a moment later.
        return None


async def conversation_in(workspace: Path) -> str:
    """:func:`conversation_of`, off the event loop."""
    return await asyncio.to_thread(conversation_of, workspace)


async def read(conversation: str) -> tuple[Turn, ...]:
    """What was said in ``conversation``.

    Call it once the client confirmed that its voice chat stopped. A call the
    client kept no record of gives no turns.
    """
    if not _ID.fullmatch(conversation):
        return ()
    path = _home() / "voice_chats" / f"{conversation}.json"
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _RECORD_WAIT
    while True:
        record = await asyncio.to_thread(_load, path)
        # The client creates the file empty ("{}") when the voice chat starts.
        if isinstance(record, dict) and record.get("chats"):
            return turns(record)
        if loop.time() >= deadline:
            log.info("Google call: the client kept no record of this call")
            return ()
        await asyncio.sleep(0.1)


def _remove_leftovers(conversation: str) -> None:
    home = _home()
    # The client's own command leaves these behind: the working folder with
    # the clips of the person's voice, and the record this module has read.
    shutil.rmtree(home / "brain" / conversation, ignore_errors=True)
    for name in (f"{conversation}.json", f"{conversation}.meta"):
        (home / "voice_chats" / name).unlink(missing_ok=True)


async def _clean(executable: str, conversation: str, env: dict[str, str]) -> None:
    from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

    process = await asyncio.create_subprocess_exec(
        executable, "conversations", "clean", "--yes", conversation,
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT, env=env,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), _FORGET_WAIT)
    except TimeoutError:
        process.kill()
        await process.wait()
        log.warning("Google call: the client did not remove the call's conversation in time")
        return
    if process.returncode:
        said = output.decode("utf-8", "replace").strip().splitlines()
        log.warning(
            "Google call: the client could not remove the call's conversation (%s)",
            said[-1][:200] if said else process.returncode,
        )


async def forget(executable: str, conversation: str, env: dict[str, str]) -> None:
    """Remove one call's conversation from the client, with the client's own command.

    Only after the client's process has ended: it holds the conversation open.
    """
    if not _ID.fullmatch(conversation):
        return
    try:
        await _clean(executable, conversation, env)
    except OSError as exc:
        log.warning("Google call: the call's conversation stays in the client (%s)", exc)
    try:
        # Whatever the client's command did: the clips of the person's voice go.
        await asyncio.to_thread(_remove_leftovers, conversation)
    except OSError as exc:
        log.warning("Google call: files of the call stay in the client's folder (%s)", exc)
