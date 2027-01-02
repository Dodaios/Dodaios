"""Run an explicitly configured light command before selecting a model seat."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from dodaios.agent_chat.events import make_event
from dodaios.core.home_lights_config import HomeLightsConfig, LightCommand
from dodaios.i18n import t

if TYPE_CHECKING:
    from dodaios.agent_chat.runner_api import TurnHandle
    from dodaios.plugins.tool.home_assistant_rest import HomeAssistantRestTool

log = logging.getLogger(__name__)


class HomeLightShortcuts:
    def __init__(self, config: Callable[[], HomeLightsConfig]) -> None:
        self.config = config
        self._lock = asyncio.Lock()
        self._connection: tuple[str | None, str | None] = (None, None)
        self._tool: HomeAssistantRestTool | None = None

    def match(self, text: str) -> LightCommand | None:
        return self.config().match(text)

    async def _call(self, command: LightCommand) -> dict[str, Any]:
        from dodaios.plugins.tool.home_assistant_rest import (
            HomeAssistantRestTool,
            default_connection,
        )

        self._connection = await asyncio.to_thread(default_connection)
        if not all(self._connection):
            return {"error": "not_connected"}
        if self._tool is None:
            self._tool = HomeAssistantRestTool(connection_provider=lambda: self._connection)
        return await self._tool.call_service(
            domain="light",
            service=f"turn_{command.action}",
            entity_id=command.entity_id,
        )

    async def run(self, handle: TurnHandle, text: str, command: LightCommand) -> None:
        started = time.monotonic()
        lang = handle.output_language
        outcome = "failed"
        async with self._lock:
            if handle.cancel.is_set():
                raise asyncio.CancelledError
            if not await self._authorized(handle, text, command):
                outcome = "blocked"
            else:
                outcome = await self._execute(handle, command)
        reply = t(f"home_lights.{outcome}", lang, entity=command.entity_id)
        await handle.emit(make_event("assistant_text", {"text": reply, "turn_id": handle.turn_id}))
        duration = int((time.monotonic() - started) * 1000)
        log.info(
            "home_light_completed turn_id=%s outcome=%s duration_ms=%d",
            handle.turn_id,
            outcome,
            duration,
        )
        await handle.emit(
            make_event(
                "turn_finished",
                {
                    "turn_id": handle.turn_id,
                    "status": "done" if outcome in ("on", "off", "accepted") else "error",
                    "duration_ms": duration,
                    "usage": {},
                    "cost_usd": 0,
                    "error": None if outcome in ("on", "off", "accepted") else reply,
                },
            )
        )

    async def _authorized(self, handle: TurnHandle, text: str, command: LightCommand) -> bool:
        from dodaios.agent_chat import service
        from dodaios.core.tool_read_only import chat_is_read_only

        current = await asyncio.to_thread(
            handle.control_service.store.get_session,
            handle.session.session_id,
        )
        if current is None or current.permission_mode in ("plan", "read-only"):
            return False
        if current.surface == "society":
            if await service.society_execution_environment(current.session_id) != "local":
                return False
        return self.match(text) == command and not chat_is_read_only(current.session_id)

    async def _execute(self, handle: TurnHandle, command: LightCommand) -> str:
        from httpx import TimeoutException

        call_id = f"{handle.turn_id}-light"
        args = {"entity_id": command.entity_id, "service": f"light.turn_{command.action}"}
        await handle.emit(
            make_event(
                "tool_call",
                {
                    "call_id": call_id,
                    "name": "home_assistant",
                    "input": args,
                },
            )
        )
        try:
            async with asyncio.timeout(4):
                result = await self._call_until_cancelled(handle, command)
            outcome = _outcome(result, command)
        except (TimeoutError, TimeoutException):
            outcome = "timeout"
            log.warning("home_light_timeout turn_id=%s", handle.turn_id)
        except asyncio.CancelledError:
            await handle.emit(
                make_event(
                    "tool_result",
                    {
                        "call_id": call_id,
                        "name": "home_assistant",
                        "output": json.dumps({**args, "outcome": "cancelled_state_unknown"}),
                        "is_error": True,
                    },
                )
            )
            raise
        except Exception as exc:  # noqa: BLE001  # broad-except: plugin boundary; no retry
            outcome = "failed"
            log.warning(
                "home_light_failed turn_id=%s error_type=%s", handle.turn_id, type(exc).__name__
            )
        await handle.emit(
            make_event(
                "tool_result",
                {
                    "call_id": call_id,
                    "name": "home_assistant",
                    "output": json.dumps({**args, "outcome": outcome}),
                    "is_error": outcome not in ("on", "off", "accepted"),
                },
            )
        )
        return outcome

    async def _call_until_cancelled(
        self,
        handle: TurnHandle,
        command: LightCommand,
    ) -> dict[str, Any]:
        request = asyncio.create_task(self._call(command))
        stop = asyncio.create_task(handle.cancel.wait())
        try:
            await asyncio.wait((request, stop), return_when=asyncio.FIRST_COMPLETED)
            if handle.cancel.is_set():
                raise asyncio.CancelledError
            return await request
        finally:
            for task in (request, stop):
                if not task.done():
                    task.cancel()
            await asyncio.gather(request, stop, return_exceptions=True)

    async def close(self) -> None:
        if self._tool is not None:
            await self._tool.aclose()


def _outcome(result: dict[str, Any], command: LightCommand) -> str:
    if result.get("error"):
        return "not_connected" if result["error"] == "not_connected" else "failed"
    if result.get("called") != f"light.turn_{command.action}":
        return "failed"
    for state in result.get("changed", []):
        if state.get("entity_id") == command.entity_id:
            if state.get("state") == command.action:
                return command.action
            return "unconfirmed"
    return "accepted"
