"""Turn-scoped control requests for individual background tasks."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from dodaios.agent_chat.runner_api import TurnHandle
from dodaios.agent_chat.runner_cli.base import CliPlan, log
from dodaios.agent_chat.runner_cli.claude_stream import _ClaudeState


class ActivityStops:
    """Bind control to the active CLI and correlate replies without closing its stdin."""

    def __init__(
        self, handle: TurnHandle, state: Any, proc: Any, write: Callable[[str], Awaitable[bool]]
    ) -> None:
        self.handle = handle
        self.state = state
        self.proc = proc
        self.write = write
        self.replies: dict[str, asyncio.Future[bool]] = {}
        self.stopping: set[str] = set()
        self.bound = False

    def bind(self, plan: CliPlan, placement: Any, stdin_outlives_result: bool) -> None:
        if (
            self.handle.on_activity_stop is not None
            and placement is None
            and stdin_outlives_result
            and plan.control_init is not None
            and isinstance(self.state, _ClaudeState)
            and not self.state.grok
            and self.proc.stdin is not None
        ):
            self.bound = True
            self.handle.on_activity_stop(self.stop)

    def consume(self, obj: Any, replay: bool) -> bool:
        """A reattached CLI replays the handshake, never authorizing an old stop reply."""
        if not self.bound or not isinstance(obj, dict) or obj.get("type") != "control_response":
            return False
        reply = obj.get("response")
        if not isinstance(reply, dict):
            return False
        response_id = str(reply.get("request_id") or "")
        success = reply.get("subtype") == "success"
        if response_id == "jarvis-init":
            self.state.can_stop_tasks = success
            return False
        if replay or not response_id.startswith("stop-"):
            return False
        pending = self.replies.get(response_id)
        if pending is not None and not pending.done():
            pending.set_result(success)
        return True

    async def stop(self, task_id: str) -> bool:
        # Only the current top-level snapshot grants control. The provider owns
        # task ids, which never become local process ids or executable text.
        stdout = self.proc.stdout
        if (
            not self.bound or not self.state.can_stop_tasks
            or task_id not in self.state.task_kinds or task_id in self.stopping
            or self.handle.cancel.is_set() or self.proc.returncode is not None
            or getattr(self.proc, "handed_over", False)
            or getattr(stdout, "last_seq", 0) < getattr(stdout, "replay_upto", 0)
        ):
            return False
        request_id = "stop-" + uuid.uuid4().hex
        frame = {
            "type": "control_request",
            "request_id": request_id,
            "request": {"subtype": "stop_task", "task_id": task_id},
        }
        self.stopping.add(task_id)
        reply = self.replies[request_id] = asyncio.get_running_loop().create_future()
        try:
            async with asyncio.timeout(5):
                if not await self.write(json.dumps(frame) + "\n"):
                    return False
                # Acknowledgement accepts the request. Only the task stream
                # can mark a task finished or remove it from the live list.
                return await reply
        except TimeoutError:
            log.debug("agent chat %s: activity stop not acknowledged", self.handle.turn_id)
            return False
        finally:
            self.stopping.discard(task_id)
            self.replies.pop(request_id, None)

    def close(self) -> None:
        if self.bound and self.handle.on_activity_stop is not None:
            self.bound = False
            self.state.can_stop_tasks = False
            self.handle.on_activity_stop(None)
            for pending in self.replies.values():
                if not pending.done():
                    pending.set_result(False)
