"""One Devin turn over ACP: the thread's mode and model, applied before the task.

Devin's own modes decide what it may do without asking, so the task is only
sent once the session is known to be in the mode the person picked. When that
cannot be guaranteed, nothing is sent.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Final

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.permissions import normalize_permission
from dodaios.agent_runtimes.acp import AcpIO, AcpTurn

_SAFEST_MODE: Final[str] = "ask"
_NO_SAFE_MODE: Final[str] = "Devin offered no mode Dodaios can apply, so nothing was sent."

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
        return str(self._session().model or "")

    def remember_mode(self, mode: str) -> None:
        store = getattr(self._handle.control_service, "store", None)
        if store is not None:
            store.save_devin_thread_state(self._handle.session.session_id, mode=mode)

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
    _control: _ModeControl | None = field(default=None, init=False)
    #: The last mode sent because the person picked it.
    _applied_mode: str = field(default="", init=False)

    async def session_setup(self, result: dict[str, Any], io: AcpIO) -> list[_Request]:
        thread = self.thread
        if thread is None:
            return []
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
        requests.extend(await self._model_requests(thread, result, io))
        return requests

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
        if option is None or wanted not in _option_values(option):
            await thread.forget_model()
            await self._notice(
                io,
                "devin_model_fallback",
                "Your Devin account no longer offers that model, so Devin's default is used.",
                model=wanted,
            )
            return []
        if wanted == option.get("currentValue"):
            return []
        params = {"configId": str(option.get("id") or ""), "value": wanted}
        return [("session/set_config_option", params)]

    async def _notice(self, io: AcpIO, kind: str, text: str, **detail: str) -> None:
        payload = {"kind": kind, "turn_id": self.turn_id, "text": text, **detail}
        await io.emit(make_event("notice", payload))
