"""A coding thread moving between this computer, a connected one and a provider cloud.

The machine picker under a thread's composer moves the thread
(``PATCH /sessions/{id}`` with ``computer_id``). Three things are decided here:

* **What a move changes** (:func:`move_fields`). Between two machines (this
  computer and a connected one, or two connected ones) a CLI whose
  conversation is a file (:data:`CONVERSATION_FILES`) keeps it: the
  conversation id stays, and ``conversation_on`` names the machine that still
  holds the file. The next turn copies it to where it runs and resumes it
  there (:func:`carry_for_turn`), the way a grid pane's move does
  (``dodaios.agentic_ide.remote``). A provider cloud session whose CLI can
  bring it to this computer (``CloudCapability.continues_locally``) is
  teleported by the next turn here (:data:`TELEPORT_PREFIX`): the CLI checks
  out the session's branch and goes on with its conversation. Every other
  move starts a new conversation of the CLI, which the context handover
  fills in (``dodaios.agent_chat.context_handover``).
* **When it happens.** A move asked for while a turn runs waits in
  ``pending_move`` and is made when that turn ends
  (:func:`apply_pending_move`), so the step in flight is never cut off.
* **What the next turn does about it** (:func:`carry_for_turn`): the copy,
  and a fresh conversation with the thread's context when the copy fails.

Every move leaves one ``thread_moved`` notice in the thread
(:data:`MOVED_NOTICE_KIND`); the frontend words it in the reader's language
from its data and shows ``text`` only to an older build.
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from typing import Any, Final

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_cli.cloud import cloud_capability, is_cloud_target

log = logging.getLogger(__name__)

#: ``pending_move`` / ``conversation_on`` value for this computer (an empty
#: ``computer_id`` means this computer, but an empty field means "nothing").
HERE: Final[str] = "here"

#: ``vendor_session`` of a thread whose next turn brings a provider cloud
#: session to this computer: ``teleport:<cloud session id>``.
TELEPORT_PREFIX: Final[str] = "teleport:"

#: Runner -> the agent name ``dodaios.agentic_ide.remote`` copies conversations
#: of. These CLIs keep a conversation as one file under their home and resume
#: it by id. Other runners start fresh on the new machine with the context
#: handover: their conversations are not a file the app can carry.
CONVERSATION_FILES: Final[dict[str, str]] = {"claude-cli": "claude", "codex-cli": "codex"}

#: Account platform of each runner in :data:`CONVERSATION_FILES` (the seat
#: whose CLI home the conversation lives in on this computer).
_PLATFORMS: Final[dict[str, str]] = {"claude-cli": "claude", "codex-cli": "codex"}

#: ``notice.kind`` of the line a move leaves in the thread.
MOVED_NOTICE_KIND: Final[str] = "thread_moved"

#: A conversation id the remote helpers accept (``remote.find_local_transcript``).
_PLAIN_ID: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9._-]{1,200}")


def place_of(computer_id: str | None) -> str:
    """The ``pending_move`` / ``conversation_on`` value for ``computer_id``."""
    return (computer_id or "").strip() or HERE


def target_of(place: str) -> str:
    """The ``computer_id`` a ``pending_move`` value names."""
    return "" if place == HERE else place


def cloud_session_id(vendor: str) -> str:
    """The provider's session id in a cloud thread's ``vendor_session``.

    The CLI may hand back a portal URL instead of the bare id; its last path
    segment is the id. Anything else answers ``""``.
    """
    raw = (vendor or "").strip()
    if raw.startswith(("https://", "http://")):
        raw = raw.rstrip("/").rsplit("/", 1)[-1]
    return raw if _PLAIN_ID.fullmatch(raw) else ""


def teleport_session(vendor: str | None) -> str:
    """The cloud session a ``teleport:<id>`` resume brings here, else ``""``."""
    raw = (vendor or "").strip()
    if not raw.startswith(TELEPORT_PREFIX):
        return ""
    return cloud_session_id(raw[len(TELEPORT_PREFIX) :])


def _continues_locally(runner: str) -> bool:
    cap = cloud_capability(runner)
    return bool(cap is not None and cap.continues_locally)


def move_fields(current: Any, target: str, runner: str) -> dict[str, str]:
    """The session fields that move ``current`` to ``target`` (a ``computer_id``).

    ``target`` is already validated. Moving to where the thread is answers
    only the dropped ``pending_move``, if one waited.
    """
    here_now = str(getattr(current, "computer_id", "") or "")
    if target == here_now:
        return {"pending_move": ""} if getattr(current, "pending_move", "") else {}
    fields = {"computer_id": target, "pending_move": "", "conversation_on": ""}
    vendor = str(getattr(current, "vendor_session", "") or "").strip()
    from_cloud = is_cloud_target(here_now)
    to_cloud = is_cloud_target(target)
    teleport = teleport_session(vendor)
    if teleport and to_cloud:
        # Back to the cloud before the teleport ran: the same cloud session.
        fields["vendor_session"] = teleport
    elif (
        vendor
        and not from_cloud
        and not to_cloud
        and runner in CONVERSATION_FILES
        and _PLAIN_ID.fullmatch(vendor)
    ):
        # The id stays; the file follows at the next turn. Moved back to the
        # machine that holds it before any turn ran, nothing has to travel.
        held = str(getattr(current, "conversation_on", "") or "") or place_of(here_now)
        fields["conversation_on"] = "" if held == place_of(target) else held
    elif vendor and from_cloud and not target and _continues_locally(runner):
        session = cloud_session_id(vendor)
        fields["vendor_session"] = TELEPORT_PREFIX + session if session else ""
    else:
        # A new conversation there; the context handover brings the thread's.
        fields["vendor_session"] = ""
    return fields


def moved_notice(
    session: Any, *, to: str, conversation: str, runner: str = "", turn_id: str = ""
) -> dict[str, Any]:
    """The ``thread_moved`` notice for a move that was made.

    ``conversation``: ``kept`` (the CLI resumes its own conversation there),
    ``teleport`` (the next turn brings the cloud session here) or ``fresh``
    (a new conversation with the thread's context).
    """
    to_kind, to_name = _describe(to, runner)
    english = {
        "kept": "The agent keeps its conversation.",
        "teleport": "The next message brings the cloud session here: its branch is checked out "
        "and its conversation goes on.",
        "fresh": "The agent starts a new conversation there and gets this thread's context.",
    }[conversation]
    where = to_name or "this computer"
    return make_event(
        "notice",
        {
            "kind": MOVED_NOTICE_KIND,
            "phase": "moved",
            "to_kind": to_kind,
            "to_name": to_name,
            "conversation": conversation,
            **({"turn_id": turn_id} if turn_id else {}),
            "text": f"Moved to {where}. {english}",
        },
    )


def _describe(computer_id: str, runner: str = "") -> tuple[str, str]:
    """``(kind, name)`` of a placement for the notice: here, a computer or a cloud.

    A cloud is named by its runner's capability (``Claude Cloud``); a computer
    by the name the person gave it.
    """
    if not computer_id:
        return "here", ""
    if is_cloud_target(computer_id):
        cap = cloud_capability(runner)
        return "cloud", cap.label if cap is not None else ""
    from dodaios.computers.service import ComputerError, get_service

    try:
        return "computer", str(get_service().get(computer_id).name)
    except (ComputerError, OSError) as exc:  # a removed computer still needs a word
        log.info("thread move: no name for computer %s (%s)", computer_id, exc)
        return "computer", ""


def conversation_after(fields: dict[str, str], current: Any) -> str:
    """``kept``, ``teleport`` or ``fresh``: what :func:`move_fields` did to the conversation."""
    if "vendor_session" not in fields:
        return "kept" if getattr(current, "vendor_session", "") else "fresh"
    vendor = fields["vendor_session"]
    if teleport_session(vendor):
        return "teleport"
    return "kept" if vendor else "fresh"


def _target_problem(target: str, session: Any, runner: str) -> str:
    """Why a waiting move cannot be made any more, or ``""``."""
    if not target:
        return ""
    if is_cloud_target(target):
        from dodaios.agent_chat.runner_cli.cloud import validate_cloud_target

        try:
            validate_cloud_target(target, str(getattr(session, "surface", "")), runner)
        except ValueError as exc:
            log.info("thread move: cloud target %s no longer fits (%s)", target, exc)
            return str(exc)
        return ""
    from dodaios.agent_chat.runner_cli.plans import supports_cli_runner
    from dodaios.computers.service import ComputerError, get_service

    if not supports_cli_runner(runner):
        return "Select a coding CLI to run on another computer."
    try:
        computer = get_service().get(target)
        if not computer.enabled:
            return "That computer is switched off."
        if computer.health.status == "provisioning":
            return "That computer is still being prepared."
    except (ComputerError, OSError) as exc:  # the computer is gone or unreadable
        log.info("thread move: computer %s unavailable (%s)", target, exc)
        return "That computer is no longer connected."
    return ""


def session_updated_payload(session: Any, fields: dict[str, Any]) -> dict[str, Any]:
    """The ``session_updated`` payload for ``fields`` written to ``session``."""
    changed = {key: getattr(session, key) for key in fields if key != "vendor_session"}
    if "vendor_session" in fields:
        changed["vendor_session"] = session.vendor_session or ""
    return changed


async def apply_pending_move(service: Any, session_id: str) -> Any:
    """Make the move that waited for the thread's turn; returns the session.

    Called as a turn ends and before a turn starts (a restart between the two
    leaves a waiting move behind). Nothing waits: the session as stored.
    """
    session = service.store.get_session(session_id)
    if session is None or not getattr(session, "pending_move", ""):
        return session
    from dodaios.agent_chat.service import resolve_runner

    target = target_of(session.pending_move)
    runner = resolve_runner(
        session.provider,
        surface=session.surface,
        runtime=str(getattr(session, "runtime", "") or ""),
        account_id=str(getattr(session, "account_id", "") or ""),
    )
    problem = _target_problem(target, session, runner)
    if problem:
        fields: dict[str, str] = {"pending_move": ""}
        notice = None
    else:
        fields = move_fields(session, target, runner)
        notice = moved_notice(
            session,
            to=target,
            conversation=conversation_after(fields, session),
            runner=runner,
        )
    updated = service.store.update_session(session_id, **fields)
    if updated is None:
        return session
    updated_event = make_event("session_updated", session_updated_payload(updated, fields))
    await service._emit(session_id, updated_event)  # noqa: SLF001 - the service's own event path
    if notice is not None:
        await service._emit(session_id, notice)  # noqa: SLF001 - the service's own event path
    else:
        to_kind, to_name = _describe(target, runner)
        await service._emit(  # noqa: SLF001 - the service's own event path
            session_id,
            make_event(
                "notice",
                {
                    "kind": MOVED_NOTICE_KIND,
                    "phase": "dropped",
                    "to_kind": to_kind,
                    "to_name": to_name,
                    "reason": problem,
                    "text": f"The thread stays where it is: {problem}",
                },
            ),
        )
    log.info(
        "agent chat %s: waiting move to %s %s",
        session_id,
        target or "this computer",
        "dropped" if problem else "made",
    )
    return updated


# ---------------------------------------------------------------------------
# the next turn
# ---------------------------------------------------------------------------


def _local_home(runner: str, account_id: str) -> Path | None:
    """The CLI home on this computer of the thread's seat, where its conversations live.

    Read from the account list alone: asking the turn's seat environment would
    count this computer's seat as busy for a turn that runs elsewhere.
    """
    platform = _PLATFORMS.get(runner, "")
    try:
        from dodaios import agent_accounts
        from dodaios.agent_chat.runner_cli.base import _login_id

        account = agent_accounts.resolve(_login_id(account_id) or None)
        if account is None or account.platform != platform:
            account = agent_accounts.active_account(platform)
        return Path(account.config_dir).expanduser()
    except (OSError, ValueError, KeyError) as exc:  # the CLI's default home is the fallback
        log.debug("thread move: no seat home for %s (%s)", runner, exc)
        return None


async def _bring_here(
    runner: str, conversation: str, source: str, cwd: Path, home: Path | None
) -> bool:
    """Copy the conversation from computer ``source`` into ``home`` on this computer."""
    from dodaios.agentic_ide import remote
    from dodaios.computers.remote_terminal import pool_for

    return await remote.pull_conversation(
        pool_for(source), CONVERSATION_FILES[runner], conversation, cwd, home
    )


async def _send_there(
    runner: str, conversation: str, target: str, cwd: Path, home: Path | None, thread_id: str
) -> bool:
    """Copy the conversation from ``home`` on this computer to computer ``target``."""
    from dodaios.agentic_ide import remote
    from dodaios.computers.remote_terminal import pool_for

    pool = pool_for(target)
    folder = await remote.remote_folder_of(pool, cwd, thread_id=thread_id)
    return await remote.push_conversation(
        pool, CONVERSATION_FILES[runner], conversation, folder, home
    )


async def carry_for_turn(
    handle: Any,
    runner: str,
    resume: str | None,
    *,
    cwd: Path | str | None = None,
) -> str | None:
    """Bring the thread's conversation to the machine this turn runs on.

    Returns the conversation to resume: ``resume`` itself when it is where the
    turn runs (or got there now), ``None`` when the copy failed — the turn
    then opens a new conversation and the context handover carries the
    thread. ``cwd`` is the thread's folder, the session's own when omitted.
    """
    session = handle.session
    source = str(getattr(session, "conversation_on", "") or "")
    if not source or getattr(session, "surface", "") != "agent":
        return resume
    here_now = str(getattr(session, "computer_id", "") or "")
    target = place_of(here_now)
    if (
        not resume
        or source == target
        or runner not in CONVERSATION_FILES
        or is_cloud_target(here_now)
    ):
        # Nothing to carry: no conversation any more (a provider change, a
        # /clear), or another CLI that starts its own.
        _settle(handle, here_now)
        return resume
    from dodaios.agent_chat.runner_cli.base import _CARRIED_HOMES, _resolved_cwd

    folder = _resolved_cwd(cwd if cwd is not None else getattr(session, "cwd", None))
    home = _local_home(runner, str(getattr(session, "account_id", "") or ""))
    try:
        if source != HERE:
            if not await _bring_here(runner, resume, source, folder, home):
                raise LookupError(f"no conversation {resume} on that computer")
            # The seat may have been carried to before the thread left; the
            # copy that came back is newer than that.
            _CARRIED_HOMES.pop((runner, resume), None)
        if target != HERE:
            from dodaios.agent_chat.runner_cli.base import _carry_thread_conversation

            # The newest copy across this computer's seats goes up.
            seat_env = {_seat_variable(runner): str(home)} if home is not None else {}
            await asyncio.to_thread(_carry_thread_conversation, runner, resume, seat_env)
            if not await _send_there(runner, resume, target, folder, home, session.session_id):
                raise LookupError(f"no conversation {resume} on this computer")
    except Exception as exc:  # noqa: BLE001  # broad-except: SSH, SFTP and file errors all start fresh
        log.warning(
            "agent chat %s: conversation %s could not come from %s: %s",
            getattr(session, "session_id", ""),
            resume,
            source,
            exc,
        )
        from_kind, from_name = _describe(target_of(source))
        await handle.emit(
            make_event(
                "notice",
                {
                    "kind": MOVED_NOTICE_KIND,
                    "phase": "carry_failed",
                    "turn_id": getattr(handle, "turn_id", ""),
                    "from_kind": from_kind,
                    "from_name": from_name,
                    "text": "The conversation could not be brought over, so the agent starts "
                    "a new one with this thread's context.",
                },
            )
        )
        _settle(handle, here_now)
        return None
    _settle(handle, here_now)
    log.info(
        "agent chat %s: conversation %s came from %s",
        getattr(session, "session_id", ""),
        resume,
        source,
    )
    return resume


def _seat_variable(runner: str) -> str:
    """The variable that names a seat's CLI home (``CLAUDE_CONFIG_DIR``, ``CODEX_HOME``)."""
    try:
        from dodaios import agent_accounts

        return agent_accounts.env_var(_PLATFORMS[runner]) or ""
    except (KeyError, ValueError) as exc:  # without it the native home is searched
        log.debug("thread move: no seat variable for %s (%s)", runner, exc)
        return ""


def _settle(handle: Any, computer_id: str) -> None:
    """Note that the conversation is where the thread runs now.

    Only while the thread is still placed where this turn runs: a move made
    meanwhile wrote its own ``conversation_on``.
    """
    store = getattr(getattr(handle, "control_service", None), "store", None)
    if store is None or not hasattr(store, "update_session"):
        return
    session_id = handle.session.session_id
    current = store.get_session(session_id)
    if current is None or current.computer_id != computer_id or not current.conversation_on:
        return
    store.update_session(session_id, conversation_on="")
