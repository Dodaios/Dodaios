"""Plan Devin ACP turns, local and Cloud, behind the gates each one needs."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlsplit, urlunsplit

from dodaios import __version__, devin_auth
from dodaios.agent_chat import dodaios_harness
from dodaios.agent_chat import runner_cli as _rc
from dodaios.agent_chat.devin_acp import DevinAcpTurn, DevinThreadSettings
from dodaios.agent_chat.devin_gates import (
    DevinFolderGate,
    DevinFolderGateStatus,
    check_devin_cloud_git,
    check_devin_cloud_history,
    check_local_devin_folder,
)
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_cli.base import (
    CLI_BINARIES,
    CliPlan,
    CliUnavailable,
    _behind_shim,
    _identity_message,
)
from dodaios.workspace import devin_cli
from dodaios.workspace.devin_cli import resolve_devin_binary


def devin_argv_prefix() -> list[str]:
    binary = _rc._which(*CLI_BINARIES["devin-cli"])
    if not binary:
        raise CliUnavailable("Devin (devin) is not installed or not on PATH.")
    return _behind_shim(binary, "devin")

_LOCAL: Final[str] = "devin-cli"
_CLOUD: Final[str] = "devin-cloud-cli"
#: The agent runs inside the process Dodaios contains, never in the CLI's shared
#: background daemon, where Stop could not reach it (ADR-0002).
_IN_PROCESS: Final[tuple[str, ...]] = ("--process-model", "in-process")
#: Shell settings that would choose a mode or model before the thread does.
_OWN_CHOICES: Final[tuple[str, ...]] = (
    "DEVIN_PERMISSION_MODE",
    "DEVIN_MODEL",
    "DEVIN_REFUSAL_FALLBACK",
)
_FOLDER_CHANGED = "Devin project settings changed; review them again."

#: Modes whose Devin session gets the full toolset. Ask and Plan sessions are
#: created read-only, and ``session/set_mode`` does not widen them later.
_WORKING_MODES: Final[frozenset[str]] = frozenset({"accept-edits", "smart", "bypass"})


class DevinTurnGuard:
    """Refuse a Devin turn unless its gates hold until the spawn.

    Ask once before planning and once right before the process starts. Any
    other runner is never refused.
    """

    def __init__(self, handle: Any, runner: str) -> None:
        self._handle = handle
        self._runner = runner
        self._passed: DevinFolderGate | None = None
        #: Set when ``conversation`` dropped the resume for a fresh session.
        self.restarted = False

    def _store(self) -> Any:
        return getattr(getattr(self._handle, "control_service", None), "store", None)

    def conversation(self, resume: str | None) -> str | None:
        """The conversation this turn takes up.

        A thread has at most one cloud session: while it may still exist, every
        message goes to it, and once its end is confirmed none is taken up.
        """
        store = self._store()
        if self._runner == _LOCAL:
            if resume and store is not None and self._lacks_working_tools(store):
                # The session's toolset was fixed at creation; a mode switch
                # cannot widen it. A fresh session gets the history in front.
                self.restarted = True
                return None
            return resume
        if self._runner != _CLOUD or store is None:
            return resume
        return _live_cloud_session(store, self._handle.session.session_id) or None

    def _lacks_working_tools(self, store: Any) -> bool:
        """Whether the thread wants tools the stored Devin session never had."""
        wanted = DevinThreadSettings(self._handle).mode()
        if wanted not in _WORKING_MODES:
            return False
        created = store.devin_thread_state(self._handle.session.session_id).session_mode
        return created not in _WORKING_MODES

    async def sign_in_refusal(self) -> str:
        """Why the turn may not go on when Devin says nobody is signed in."""
        if self._runner not in (_LOCAL, _CLOUD):
            return ""
        account = await asyncio.to_thread(devin_cli.auth_status)
        if account is None or account.signed_in:
            return ""  # unknown is not signed out: the CLI itself will say
        message = "Devin needs signing in. Connect Devin, then send your message again."
        await self._handle.emit(
            make_event(
                "notice",
                {
                    "kind": "devin_sign_in_required",
                    "turn_id": self._handle.turn_id,
                    "text": message,
                },
            )
        )
        return message

    def refusal(self) -> str:
        """Why the turn may not go on, or an empty string."""
        if self._runner not in (_LOCAL, _CLOUD):
            return ""
        if getattr(self._handle.session, "surface", "agent") != "agent":
            return "Devin works in coding threads only."
        store = self._store()
        if store is None:
            return "Devin's saved decisions are unavailable, so nothing was sent."
        if self._runner == _CLOUD:
            return self._cloud_refusal(store)
        return self._local_refusal(store)

    def _local_refusal(self, store: Any) -> str:
        gate = check_local_devin_folder(store, self._handle.session.cwd)
        if self._passed is not None and gate != self._passed:
            return _FOLDER_CHANGED
        if gate.status is DevinFolderGateStatus.FOLDER_REQUIRED:
            return "Choose an existing project folder for Devin."
        if gate.status is DevinFolderGateStatus.SETTINGS_UNREADABLE:
            return "Devin project settings cannot be read."
        if gate.status is DevinFolderGateStatus.TRUST_REQUIRED:
            return "Review and trust the current Devin project settings before sending."
        if gate.status is not DevinFolderGateStatus.READY:
            return _FOLDER_CHANGED
        self._passed = gate
        return ""

    def _cloud_refusal(self, store: Any) -> str:
        session_id = self._handle.session.session_id
        if check_devin_cloud_history(store, session_id).needs_choice:
            return "Choose whether this conversation goes to Devin Cloud before sending."
        if _live_cloud_session(store, session_id):
            return ""
        check = check_devin_cloud_git(self._handle.session.cwd)
        accepted = store.devin_thread_state(session_id).cloud_git_consent_digest
        if check.requires_consent and accepted != check.digest:
            return (
                "Devin Cloud works only on what its repository holds. "
                "Confirm before a new cloud session starts."
            )
        return ""


def _live_cloud_session(store: Any, session_id: str) -> str:
    """The thread's cloud session, unless Devin confirmed that it ended."""
    state = store.devin_thread_state(session_id)
    return "" if state.cloud_end_confirmed_ms else state.cloud_session_id


def plan_devin(
    *,
    prompt: str,
    cwd: Path,
    resume: str | None,
    turn_id: str,
    thread: DevinThreadSettings,
    identity: dodaios_harness.Identity | None = None,
    **_: Any,
) -> CliPlan:
    """Describe one local ACP turn without starting the CLI while planning."""
    if prompt.lstrip().split(maxsplit=1)[:1] == ["/handoff"]:
        # It would move local work to the cloud before anyone saw what leaves,
        # and what it transfers has not been verified.
        raise CliUnavailable(
            "Devin's own handoff is not verified yet. Switch this thread to Devin Cloud "
            "to continue there with the conversation so far."
        )
    prompt = _identity_message("devin-cli", prompt, identity, resume)
    acp = DevinAcpTurn(
        turn_id=turn_id,
        cwd=str(cwd),
        prompt_text=prompt,
        resume=resume,
        thread=thread,
        sign_in_hint=devin_auth.NOT_SIGNED_IN,
        client_version=__version__,
    )
    return _plan(["acp"], acp)


def plan_devin_cloud(
    *,
    prompt: str,
    cwd: Path,
    resume: str | None,
    turn_id: str,
    thread: DevinThreadSettings,
    identity: dodaios_harness.Identity | None = None,
    **_: Any,
) -> CliPlan:
    """Describe one turn relayed to a cloud session."""
    folder = getattr(thread, "folder", lambda: "")()
    if resume is None and folder and not prompt.startswith("/"):
        prompt = _repository_note(Path(folder)) + prompt
    prompt = _identity_message("devin-cloud-cli", prompt, identity, resume)
    acp = DevinAcpTurn(
        turn_id=turn_id,
        cwd=str(cwd),
        prompt_text=prompt,
        resume=resume,
        thread=thread,
        cloud=True,
        sign_in_hint=devin_auth.NOT_SIGNED_IN,
        client_version=__version__,
    )
    return _plan(["acp", "--cloud"], acp)


def _plan(arguments: list[str], acp: DevinAcpTurn) -> CliPlan:
    binary = resolve_devin_binary()
    if binary is None:
        raise CliUnavailable("Devin CLI is not installed or not available to Dodaios.")
    return CliPlan(
        argv=[binary, *arguments, *_IN_PROCESS],
        env={name: value for name, value in os.environ.items() if name not in _OWN_CHOICES},
        stdin_text=None,
        shape="acp",
        vendor_session=None,
        keep_stdin=True,
        acp=acp,
    )


def _repository_note(folder: Path) -> str:
    """Which repository and branch a new cloud session is asked to work on."""
    from dodaios.agentic_ide import git_local

    remotes = (git_local.git_out(["remote"], folder) or "").split()
    if not remotes:
        return ""
    remote = "origin" if "origin" in remotes else remotes[0]
    url = (git_local.git_out(["remote", "get-url", remote], folder) or "").strip()
    if not url:
        return ""
    branch = (git_local.git_out(["symbolic-ref", "--short", "-q", "HEAD"], folder) or "").strip()
    lines = [f"Repository: {_without_credentials(url)}"]
    if branch:
        lines.append(f"Branch: {branch}")
    lines.append("Edits made on the person's computer are in this repository only once pushed.")
    body = "\n".join(lines)
    return f"<repository>\n{body}\n</repository>\n\n"


def _without_credentials(url: str) -> str:
    """A remote URL with any user name, password, token or query removed."""
    parts = urlsplit(url)
    if not parts.scheme or not parts.netloc:
        return url  # an scp-style address or a path carries no secret
    host = parts.netloc.rsplit("@", 1)[-1]
    return urlunsplit((parts.scheme, host, parts.path, "", ""))
