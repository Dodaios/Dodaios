"""One Devin turn over ACP: the thread's mode and model, applied before the task.

Devin's own modes decide what it may do without asking, so the task is only
sent once the session is known to be in the mode the person picked. When that
cannot be guaranteed, nothing is sent.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Final
from urllib.parse import urlsplit

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.permissions import normalize_permission
from dodaios.agent_runtimes.acp import (
    RESUME_LOST_ERROR,
    SESSION_REQUEST_ID,
    AcpIO,
    AcpTurn,
)
from dodaios.workspace import devin_cli

_SAFEST_MODE: Final[str] = "ask"
_NO_SAFE_MODE: Final[str] = "Devin offered no mode Dodaios can apply, so nothing was sent."

#: Where a cloud session's page may live. Anything else is never opened.
_LINK_HOSTS: Final[tuple[str, ...]] = ("app.devin.ai",)
_LINK_SUFFIXES: Final[tuple[str, ...]] = (".devinenterprise.com",)
#: Words in Devin's refusal that mean the account cannot start or go on.
_ACCOUNT_LIMIT: Final[tuple[str, ...]] = (
    "credit",
    "payment",
    "billing",
    "quota",
    "usage limit",
    "rate limit",
    "subscription",
    "cloud access",
    "upgrade your plan",
)

#: Words in a refused reload that mean Devin no longer has the session.
_SESSION_GONE: Final[tuple[str, ...]] = (
    "not found",
    "no longer exists",
    "does not exist",
    "has ended",
    "terminated",
    "archived",
)
_ENDED: Final[str] = (
    "Devin reports this cloud session ended. Send your message again to start a new one."
)

_Request = tuple[str, dict[str, Any]]


class DevinThreadSettings:
    """The thread settings one Devin turn reads and corrects."""

    def __init__(self, handle: Any) -> None:
        self._handle = handle

    def _session(self) -> Any:
        """The thread as stored now: the person may change it during a turn."""
        store = getattr(self._handle.control_service, "store", None)
        stored = store.get_session(self._handle.session.session_id) if store else None
        return stored or self._handle.session

    def mode(self) -> str:
        if getattr(self._handle, "tools_disabled", False):
            return _SAFEST_MODE
        return normalize_permission("devin-cli", self._session().permission_mode)

    def model(self) -> str:
        # Prefer the turn handle's model so an in-memory fallback retry picks
        # its target model before the switch is persisted on success.
        return str(getattr(self._handle.session, "model", "") or self._session().model or "")

    def effort(self) -> str:
        return str(getattr(self._session(), "effort", "") or "")

    def speed(self) -> str:
        return str(getattr(self._session(), "speed", "") or "")

    def folder(self) -> str:
        return str(getattr(self._handle.session, "cwd", "") or "")

    def stop_requested(self) -> bool:
        return bool(self._handle.cancel.is_set())

    def shown_answers(self) -> list[str]:
        """Every answer the thread has stored, cleared ones included."""
        store = getattr(self._handle.control_service, "store", None)
        if store is None:
            return []
        events = store.list_events(self._handle.session.session_id, include_cleared=True)
        return [
            str(event["payload"].get("text") or "")
            for event in events
            if event["kind"] == "assistant_text"
        ]

    def cloud_session_ended(self) -> tuple[str, str]:
        """Record Devin's own report of the end; returns the session and its page."""
        store = getattr(self._handle.control_service, "store", None)
        if store is None:
            return "", ""
        session_id = self._handle.session.session_id
        store.confirm_devin_cloud_end(session_id)
        state = store.devin_thread_state(session_id)
        return state.cloud_session_id, state.cloud_url

    def cloud_session_opened(self, cloud_session_id: str, url: str) -> None:
        """Keep the thread's cloud session; a new one has no confirmed end yet."""
        store = getattr(self._handle.control_service, "store", None)
        if store is None:
            return
        session_id = self._handle.session.session_id
        if store.devin_thread_state(session_id).cloud_session_id != cloud_session_id:
            # The Git answer was for starting this session, not the next one.
            store.save_devin_thread_state(
                session_id,
                cloud_session_id=cloud_session_id,
                cloud_url=url,
                cloud_end_confirmed_ms=0,
                cloud_git_consent_digest="",
            )
        elif url:
            store.save_devin_thread_state(session_id, cloud_url=url)

    def remember_mode(self, mode: str) -> None:
        store = getattr(self._handle.control_service, "store", None)
        if store is not None:
            store.save_devin_thread_state(self._handle.session.session_id, mode=mode)

    def remember_session_mode(self, mode: str) -> None:
        """The mode a brand-new Devin session started under; its toolset is fixed then."""
        store = getattr(self._handle.control_service, "store", None)
        if store is not None:
            store.save_devin_thread_state(
                self._handle.session.session_id, session_mode=mode
            )

    async def fall_back_to_ask(self) -> None:
        await self._change(permission_mode=_SAFEST_MODE)
        self.remember_mode(_SAFEST_MODE)

    async def forget_model(self) -> None:
        await self._change(model="")

    async def _change(self, **fields: str) -> None:
        store = getattr(self._handle.control_service, "store", None)
        if store is None:
            return
        store.update_session(self._handle.session.session_id, **fields)
        await self._handle.emit(make_event("session_updated", dict(fields)))


@dataclass(frozen=True, slots=True)
class _ModeControl:
    """How this session takes a mode: a config option or ``session/set_mode``."""

    offered: tuple[str, ...]
    current: str
    config_id: str = ""

    def request(self, mode: str) -> _Request:
        if self.config_id:
            return "session/set_config_option", {"configId": self.config_id, "value": mode}
        return "session/set_mode", {"modeId": mode}


def _safe_link(value: str) -> bool:
    """A credential-free Devin session page, never an API attachment URL."""
    try:
        parts = urlsplit(value)
        host = parts.hostname or ""
        port = parts.port
    except ValueError:  # not a URL at all: nothing to open
        return False
    if (
        parts.scheme != "https"
        or port not in {None, 443}
        or "@" in parts.netloc
        or parts.query
        or parts.fragment
        or not parts.path.startswith("/sessions/")
        or len(parts.path) <= len("/sessions/")
    ):
        return False
    return host in _LINK_HOSTS or host.endswith(_LINK_SUFFIXES)


def _find_link(value: Any) -> str:
    if isinstance(value, str):
        return value if _safe_link(value) else ""
    if isinstance(value, dict):
        value = list(value.values())
    if not isinstance(value, list):
        return ""
    return next((found for item in value if (found := _find_link(item))), "")


def _object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _session_link(message: dict[str, Any]) -> str:
    """The session page Devin names in a message's metadata, never in its text."""
    result = _object(message.get("result"))
    params = _object(message.get("params"))
    update = _object(params.get("update"))
    sources = [result.get("_meta"), params.get("_meta"), update.get("_meta")]
    if update.get("sessionUpdate") == "session_info_update":
        sources.append(update)
    return _find_link(sources)


def _config_option(result: dict[str, Any], category: str) -> dict[str, Any] | None:
    for option in result.get("configOptions") or []:
        if not isinstance(option, dict) or option.get("type", "select") != "select":
            continue
        if option.get("category") == category or option.get("id") == category:
            return option
    return None


def _option_values(option: dict[str, Any]) -> tuple[str, ...]:
    """The values of a select option, listed flat or in groups."""
    values: list[str] = []
    for row in option.get("options") or []:
        if not isinstance(row, dict):
            continue
        members = row.get("options") if "group" in row else [row]
        values.extend(
            str(member["value"])
            for member in members or []
            if isinstance(member, dict) and member.get("value")
        )
    return tuple(values)


def _mode_control(result: dict[str, Any]) -> _ModeControl | None:
    option = _config_option(result, "mode")
    if option is not None:
        return _ModeControl(
            _option_values(option),
            str(option.get("currentValue") or ""),
            str(option.get("id") or ""),
        )
    modes = result.get("modes")
    if not isinstance(modes, dict):
        return None
    offered = tuple(
        str(mode["id"])
        for mode in modes.get("availableModes") or []
        if isinstance(mode, dict) and mode.get("id")
    )
    return _ModeControl(offered, str(modes.get("currentModeId") or ""))


@dataclass(slots=True)
class DevinAcpTurn(AcpTurn):
    """An ACP turn that holds Devin to the thread's mode and model."""

    thread: DevinThreadSettings | None = None
    #: A cloud session waits on its own machine while a request goes unanswered.
    cloud: bool = False
    #: A thinking agent is never stopped for silence once its session is open.
    idle_limit: bool = False
    _control: _ModeControl | None = field(default=None, init=False)
    #: The last mode sent because the person picked it.
    _applied_mode: str = field(default="", init=False)
    _link: str = field(default="", init=False)
    #: ``(cloud session, link)`` as last saved on the thread.
    _recorded: tuple[str, str] = field(default=("", ""), init=False)
    #: When the last message was handled, and how many are being handled.
    _last_news: float = field(default_factory=time.monotonic, init=False)
    _handling: int = field(default=0, init=False)
    #: Answers a reloaded cloud session replays, one string per message.
    _replayed: list[str] = field(default_factory=lambda: [""], init=False)

    @property
    def link(self) -> str:
        return self._link

    def quiet_for(self) -> float:
        """Seconds without news since the task went out; 0 while handling one."""
        if not self._prompted or self._handling or self.saw_result:
            return 0.0
        return time.monotonic() - self._last_news

    def tool_running(self) -> bool:
        # A cloud session sets its own pace: silence is never a stall.
        if self.cloud and self.acp_session:
            return True
        return AcpTurn.tool_running(self)

    def cancel_frame(self) -> dict[str, Any] | None:
        # Closing the relay must leave the cloud reply running: only Stop cancels it.
        if self.cloud and not (self.thread and self.thread.stop_requested()):
            return None
        return AcpTurn.cancel_frame(self)

    async def on_message(self, obj: dict[str, Any], io: AcpIO) -> None:
        if not self.cloud:
            await AcpTurn.on_message(self, obj, io)
            if (self.error or "").startswith(RESUME_LOST_ERROR):
                # The runner starts a fresh conversation with the history in front.
                await self._notice(
                    io,
                    "devin_conversation_lost",
                    "Devin no longer has this conversation, so a new one starts "
                    "with the conversation so far.",
                )
            return
        self._link = _session_link(obj) or self._link
        self._handling += 1
        try:
            gone = self._says_session_is_gone(obj)
            await AcpTurn.on_message(self, obj, io)
            if gone:
                await self._confirm_end(io)
            await self._record_cloud(io)
            await self._show_account_limit(io)
        finally:
            self._handling -= 1
            self._last_news = time.monotonic()

    def _says_session_is_gone(self, obj: dict[str, Any]) -> bool:
        """Only an explicit answer counts: a network or sign-in failure does not."""
        if not self.resume or obj.get("id") != SESSION_REQUEST_ID or "method" in obj:
            return False
        error = obj.get("error")
        if not isinstance(error, dict):
            return False
        said = f"{error.get('message')} {error.get('data')}".lower()
        return any(words in said for words in _SESSION_GONE)

    async def _confirm_end(self, io: AcpIO) -> None:
        if self.thread is None:
            return
        # Saved before it is told, so a repeat or a crash cannot lose the end.
        cloud_session_id, url = self.thread.cloud_session_ended()
        await self._notice(
            io,
            "devin_cloud_end_confirmed",
            "Devin reports this cloud session ended.",
            cloud_session_id=cloud_session_id,
            cloud_url=url,
        )
        self.error = _ENDED

    async def on_replayed(self, params: dict[str, Any], io: AcpIO) -> None:
        if not self.cloud:
            return
        update = _object(params.get("update"))
        if update.get("sessionUpdate") != "agent_message_chunk":
            self._replayed.append("")
            return
        self._replayed[-1] += str(_object(update.get("content")).get("text") or "")

    async def _show_missed(self, io: AcpIO) -> None:
        """Answers the session gave while no relay was reading it."""
        replayed, self._replayed = self._replayed, [""]
        if self.thread is None or not any(text.strip() for text in replayed):
            return
        shown = self.thread.shown_answers()
        for text in replayed:
            if not text.strip() or any(text.strip() in old for old in shown):
                continue
            payload = {
                "turn_id": self.turn_id,
                "message_id": f"acp-{self.turn_id}-{uuid.uuid4().hex[:8]}",
                "text": text,
            }
            await io.emit(make_event("assistant_text", payload))

    async def session_setup(self, result: dict[str, Any], io: AcpIO) -> list[_Request]:
        thread = self.thread
        if thread is None:
            return []
        if self.cloud:
            # Saved before the task goes out: a crash must not lose the session.
            await self._record_cloud(io)
            await self._show_missed(io)
            return await self._cloud_setup(thread, result, io)
        self._control = _mode_control(result)
        mode = await self._usable_mode(thread, thread.mode(), io)
        if self._control is None or not mode:
            self._fail(_NO_SAFE_MODE)
            return []
        requests: list[_Request] = []
        if mode != self._control.current:
            requests.append(self._control.request(mode))
        self._applied_mode = mode
        thread.remember_mode(mode)
        if not self.resume:
            # A session/load keeps the toolset it was created with; only a
            # session/new fixes one, so only it may claim the creation mode.
            thread.remember_session_mode(mode)
        requests.extend(await self._model_requests(thread, result, io))
        return requests

    async def _cloud_setup(
        self, thread: DevinThreadSettings, result: dict[str, Any], io: AcpIO
    ) -> list[_Request]:
        """The mode, when the cloud takes one; else its own account settings apply."""
        self._control = _mode_control(result)
        mode = await self._usable_mode(thread, thread.mode(), io)
        if self._control is None or not mode:
            await self._account_approvals(io)
            return []
        self._applied_mode = mode
        thread.remember_mode(mode)
        return [] if mode == self._control.current else [self._control.request(mode)]

    async def _account_approvals(self, io: AcpIO) -> None:
        self._control = None
        await self._notice(
            io,
            "devin_cloud_account_approvals",
            "Devin Cloud took no mode: its approvals follow your account's cloud settings.",
        )

    async def _on_setting_response(self, obj: dict[str, Any], io: AcpIO) -> None:
        if not self.cloud or not isinstance(obj.get("error"), dict):
            await AcpTurn._on_setting_response(self, obj, io)
            return
        await self._account_approvals(io)
        if not self._prompted:
            await self._send_next(io)

    async def _record_cloud(self, io: AcpIO) -> None:
        opened = (self.acp_session, self._link)
        if self.thread is None or not self.acp_session or opened == self._recorded:
            return
        self.thread.cloud_session_opened(*opened)
        if self._link and self._link != self._recorded[1]:
            await self._notice(
                io,
                "devin_cloud_session",
                "This task runs in a Devin Cloud session.",
                cloud_url=self._link,
            )
        self._recorded = opened

    async def _show_account_limit(self, io: AcpIO) -> None:
        """An account that cannot go on is a limit to read, not a failed turn."""
        reason = self.error or ""
        if self.status != "error" or not any(word in reason.lower() for word in _ACCOUNT_LIMIT):
            return
        self.status, self.error = "done", None
        await self._notice(io, "devin_account_limit", reason)

    async def sync(self, io: AcpIO) -> None:
        """Send a mode the person picked while Devin works."""
        thread, control = self.thread, self._control
        if thread is None or control is None or not self._applied_mode or self.saw_result:
            return
        wanted = thread.mode()
        if wanted == self._applied_mode:
            return
        mode = await self._usable_mode(thread, wanted, io)
        if not mode:
            await self.cancel(io)
            self._fail(_NO_SAFE_MODE)
            return
        self._applied_mode = mode
        thread.remember_mode(mode)
        await self.send_setting(io, *control.request(mode))

    async def awaiting_person(self, call_id: str, io: AcpIO) -> None:
        if not self.cloud:
            return
        await self._notice(
            io,
            "devin_cloud_approval_waiting",
            "Devin Cloud is waiting for your approval.",
            call_id=call_id,
        )

    async def _usable_mode(self, thread: DevinThreadSettings, wanted: str, io: AcpIO) -> str:
        """``wanted`` if Devin offers it, else Ask with a notice, else nothing."""
        control = self._control
        if control is None:
            return ""
        if wanted in control.offered:
            return wanted
        if _SAFEST_MODE not in control.offered:
            return ""
        await thread.fall_back_to_ask()
        await self._notice(
            io,
            "devin_mode_fallback",
            "Devin no longer offers that mode, so this thread is back in Ask.",
            mode=wanted,
        )
        return _SAFEST_MODE

    async def _model_requests(
        self, thread: DevinThreadSettings, result: dict[str, Any], io: AcpIO
    ) -> list[_Request]:
        wanted = thread.model()
        if not wanted:
            return []
        option = _config_option(result, "model")
        # The picker offers a family plus optional effort & speed tier; resolve
        # the exact ACP variant offered by this session.
        values = _option_values(option) if option else ()
        current = str(option.get("currentValue") or "") if option else ""
        chosen = await asyncio.to_thread(
            devin_cli.resolve_model_variant,
            wanted,
            values,
            effort=thread.effort(),
            speed=thread.speed(),
            current=current,
        )
        if option is None or not chosen:
            await thread.forget_model()
            await self._notice(
                io,
                "devin_model_fallback",
                "Your Devin account no longer offers that model, so Devin's default is used.",
                model=wanted,
            )
            return []
        if chosen == current:
            return []
        params = {"configId": str(option.get("id") or ""), "value": chosen}
        return [("session/set_config_option", params)]

    async def _notice(self, io: AcpIO, kind: str, text: str, **detail: str) -> None:
        payload = {"kind": kind, "turn_id": self.turn_id, "text": text, **detail}
        await io.emit(make_event("notice", payload))
