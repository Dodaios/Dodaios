"""A rig that drives ``AgentChatService.send`` with every outside effect replaced.

No provider, model, CLI, login probe, browser, vault or network is reached: the runners, the
seat probe, the surface kits, the society binding and the other collaborators of ``send``
are scripted fakes that write into one ``journal``. The journal is how the tests see the
exact order of stored events, runner starts, hooks and cleanup.
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat import service as svc_mod
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatSession, AgentChatStore
from dodaios.agent_chat.surface_kits import SurfaceKit


def tag(event: dict[str, Any]) -> str:
    """A short name for a stored event: its kind, and the status of a finished turn."""
    payload = event.get("payload") or {}
    if event["kind"] == "turn_finished":
        return f"turn_finished:{payload.get('status')}"
    return str(event["kind"])


class FakeControls:
    """Stands in for ``ChatControls``: records every call, can fail on demand."""

    def __init__(self, rig: Rig) -> None:
        self.rig = rig
        self.goal: Any = None
        self.revision: int | None = 7
        self.on_user_message: Callable[[], Awaitable[None]] | None = None
        self.reject_error: BaseException | None = None
        self.completed_error: BaseException | None = None

    def state(self, sid: str) -> Any:
        return SimpleNamespace(goal=self.goal)

    async def user_message(self, sid: str, text: str) -> int | None:
        self.rig.mark(
            "controls.user_message",
            sid,
            text,
            sorted(self.rig.svc._preparing),
            sorted(self.rig.svc._running),
        )
        if self.on_user_message is not None:
            await self.on_user_message()
        return self.revision

    async def message_rejected(self, sid: str, text: str, revision: int) -> None:
        self.rig.mark("controls.message_rejected", sid, text, revision)
        await self.rig.point("controls_rejected")
        if self.reject_error is not None:
            raise self.reject_error

    async def turn_completed(
        self, sid: str, turn_id: str, text: str, direct_user: bool, read_only: bool
    ) -> None:
        self.rig.mark(
            "controls.turn_completed",
            sid,
            turn_id == self.rig.last_turn,
            text,
            direct_user,
            read_only,
        )
        await self.rig.point("controls_done")
        if self.completed_error is not None:
            raise self.completed_error


class Rig:
    def __init__(self, mp: pytest.MonkeyPatch, tmp_path: Path) -> None:
        self.mp = mp
        self.cwd = str(tmp_path)
        self.journal: list[tuple[Any, ...]] = []
        self.calls: list[dict[str, Any]] = []
        self.sids: list[str] = []
        self.store = AgentChatStore(":memory:")
        self.svc = AgentChatService(self.store, assistant_name=lambda: "Testo")
        self.cli_installed = False
        self.seat: tuple[str, str] | None = None
        self.vendor: str | None = "vendor-1"
        self.environment: str | None = "local"
        self.hold: asyncio.Event | None = None
        self.on_run: Callable[[SimpleNamespace], Awaitable[None]] | None = None
        self.run_error: BaseException | None = None
        self.finish_status: str | None = "done"
        self.last_turn = ""
        self.history_start = 0
        self.speaks_lead = True
        self.screen_block = ""
        self.owners: dict[str, str | None] = {}
        self.images: list[Path] = []
        self.kit_done_error: BaseException | None = None
        self.plain_error: BaseException | None = None
        self.reached: dict[str, asyncio.Event] = {}
        self.skip: dict[str, int] = {}
        self.fail: dict[str, BaseException] = {}
        self.completions: list[Any] = []
        self.next_prompts: list[str | None] = []
        self.completion_cost: float | None = None
        self.bound: Callable[[int], Any] | None = None
        self.binds = 0
        self.language = "xx"
        self.release = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._install()
        self.svc.add_event_listener(lambda sid, ev: self.journal.append(("event", sid, tag(ev))))

    # ------------------------------------------------------------------ journal

    def mark(self, *entry: Any) -> None:
        self.journal.append(tuple(entry))

    def kinds(self, sid: str | None = None) -> list[str]:
        return [e[2] for e in self.journal if e[0] == "event" and (sid is None or e[1] == sid)]

    def stored(self, sid: str) -> list[dict[str, Any]]:
        return self.store.list_events(sid)

    def marks(self, name: str) -> list[tuple[Any, ...]]:
        return [e for e in self.journal if e[0] == name]

    # ------------------------------------------------------------------ install

    def _install(self) -> None:
        mp = self.mp
        self.kits = {
            "agent": SurfaceKit(
                surface="agent", turn_prompts=True, turn_completed=self._kit_done("agent")
            ),
            "jarvis": SurfaceKit(
                surface="jarvis",
                brain_runner=True,
                cli_seats=True,
                ladder="jarvis",
                uses_stance=True,
                turn_completed=self._kit_done("jarvis"),
                history_start=lambda session: self.history_start,
            ),
            "society": SurfaceKit(
                surface="society",
                brain_runner=True,
                cli_seats=True,
                ladder="society",
                uses_stance=True,
                turn_completed=self._kit_done("society"),
                history_start=lambda session: self.history_start,
            ),
            "side": SurfaceKit(
                surface="side",
                cli_seats=True,
                plain_chat=self._plain_chat,
                turn_completed=self._kit_done("side"),
            ),
            "local-models": SurfaceKit(
                surface="local-models", brain_runner=True, cli_seats=False, uses_stance=True
            ),
        }
        mp.setattr(
            svc_mod, "kit_for", lambda surface: self.kits.get(surface or "", self.kits["agent"])
        )
        mp.setattr(svc_mod, "run_brain_turn", self._brain)
        mp.setattr(svc_mod, "run_cli_turn", self._cli)
        mp.setattr(svc_mod, "run_api_turn", self._api)
        mp.setattr(svc_mod, "_claude_cli_installed", lambda: self.cli_installed)
        mp.setattr(svc_mod, "society_execution_environment", self._environment)
        mp.setattr(svc_mod.lead_compaction, "schedule_after_turn", self._compaction)
        mp.setattr(svc_mod.token_efficiency, "note_turn_start", self._note_turn_start)
        mp.setattr(svc_mod.seat_outcomes, "observe_turn_finished", lambda *a, **k: None)
        mp.setattr("dodaios.brain.task_seats.subscription_seat_off_loop", self._seat)
        mp.setattr("dodaios.orchestrator.verification.workdir.away", lambda folder: False)
        mp.setattr("dodaios.orchestrator.verification.workdir.restore", lambda folder: False)
        mp.setattr("dodaios.orchestrator.traces.open_turn", self._open_trace)
        mp.setattr("dodaios.orchestrator.traces.close_turn", lambda *a, **k: None)
        mp.setattr("dodaios.society.browser.tool.stop_chat_browser", self._stop_browser)
        mp.setattr("dodaios.society.chat_binding.bind_society_session", self._bind)
        mp.setattr(
            "dodaios.society.chat_binding.direct_chat_owner", lambda sid: self.owners.get(sid)
        )
        mp.setattr(
            "dodaios.agent_chat.side_threads.speaks_as_lead", lambda svc, sid: self.speaks_lead
        )
        mp.setattr("dodaios.agent_chat.screen_reference.screen_context_block", self._screen)
        mp.setattr("dodaios.agent_chat.thread_commands.handles", lambda *a, **k: False)
        mp.setattr("dodaios.agent_chat.plain_chat.image_paths", self._image_paths)
        mp.setattr(
            "dodaios.agent_chat.runner_brain.brain_manager",
            lambda: SimpleNamespace(reply_language="auto"),
        )
        mp.setattr("dodaios.agent_chat.lead_turn_contract.prepare", self._lead_prepare)
        mp.setattr("dodaios.rsi.repo_cards.cli_note", lambda sid, text: "REPO-NOTE")
        mp.setattr(self.svc, "_vault_owner", lambda sid: None)
        mp.setattr(self.svc, "_language_of_the_person", self._person_language)
        mp.setattr(self.svc, "_refresh_picture_handoffs", self._refresh_handoffs)
        mp.setattr("dodaios.agent_chat.lead_turn_contract.resolve_language", self._resolve_language)
        mp.setattr("dodaios.agent_chat.turn_completion.TurnCompletion", self._completion_class())
        from dodaios.core import tool_read_only

        real = tool_read_only.set_chat_read_only

        def set_read_only(session_id: str, enabled: bool) -> None:
            self.mark("read_only", session_id, enabled)
            real(session_id, enabled)

        mp.setattr(tool_read_only, "set_chat_read_only", set_read_only)
        mp.setattr(self.svc, "_open_turn_prompts", self._open_prompts)

    # ------------------------------------------------------------------ fakes

    def _kit_done(self, surface: str) -> Callable[[Any, Any], Awaitable[None]]:
        async def done(session: Any, completion: Any) -> None:
            kinds = [e["kind"] for e in json.loads(completion.events_json)]
            self.mark(
                "kit.turn_completed", surface, completion.turn.turn_id == self.last_turn, kinds
            )
            await self.point("kit_done")
            if self.kit_done_error is not None:
                raise self.kit_done_error

        return done

    async def _plain_chat(self, session: Any, text: str, assistant: str) -> str:
        self.mark("kit.plain_chat", text, assistant)
        await self.point("plain_chat")
        if self.plain_error is not None:
            raise self.plain_error
        return "PLAIN-SYSTEM"

    async def _run(self, kind: str, handle: Any, prompt: str, extra: dict[str, Any]) -> None:
        self.last_turn = handle.turn_id
        record = {"kind": kind, "handle": handle, "prompt": prompt, **extra}
        self.calls.append(record)
        sid = handle.session.session_id
        self.mark(
            "run",
            kind,
            extra.get("runner"),
            "preparing" if sid in self.svc._preparing else "-",
            "running" if sid in self.svc._running else "-",
        )
        if self.on_run is not None:
            await self.on_run(SimpleNamespace(handle=handle, prompt=prompt, rig=self, **extra))
        await self.point("run")
        if self.hold is not None:
            await self.hold.wait()
        if self.run_error is not None:
            raise self.run_error
        if self.finish_status is not None:
            await handle.emit(
                make_event(
                    "turn_finished",
                    {
                        "turn_id": handle.turn_id,
                        "status": self.finish_status,
                        "duration_ms": 1,
                        "usage": {},
                        "error": None,
                    },
                )
            )

    async def _brain(self, handle: Any, prompt: str, **kw: Any) -> None:
        await self._run("brain", handle, prompt, kw)

    async def _cli(self, handle: Any, prompt: str, runner: str, **kw: Any) -> str | None:
        await self._run("cli", handle, prompt, {"runner": runner, **kw})
        return self.vendor

    async def _api(self, handle: Any, prompt: str) -> None:
        await self._run("api", handle, prompt, {})

    async def _environment(self, session_id: str) -> str | None:
        self.mark("environment", session_id)
        return self.environment

    def _compaction(self, svc: Any, session: Any) -> None:
        self.mark("compaction", session.session_id)

    def _note_turn_start(self, turn_id: str, history: list[Any], **kw: Any) -> None:
        self.mark("note_turn_start", len(history), kw)
        self.block_thread("note_turn_start")

    async def _seat(self, provider: str) -> tuple[str, str] | None:
        self.mark("seat", provider)
        await self.point("seat")
        return self.seat

    def _open_trace(self, origin: Any, **kw: Any) -> None:
        self.mark(
            "trace",
            origin.session_id,
            origin.origin,
            origin.direct_user,
            origin.user_text,
            kw,
            origin.parent_span_id,
        )

    async def _stop_browser(self, session_id: str) -> None:
        self.mark("stop_browser", session_id)
        await self.point("stop_browser")

    async def _bind(self, svc: Any, session_id: str, *, routine_run: bool = False) -> Any:
        self.binds += 1
        self.mark("bind", session_id, routine_run)
        await self.point("bind")
        if self.bound is not None:
            return self.bound(self.binds)
        return self.store.get_session(session_id)

    async def _screen(self, text: str, **kw: Any) -> str:
        self.mark("screen", text, kw["session_id"], kw["locale"])
        await self.point("screen")
        return self.screen_block

    def _image_paths(self, cwd: Any, attached: Any, **kw: Any) -> list[Path]:
        self.mark("image_paths", str(cwd) == self.cwd, len(attached), kw)
        self.block_thread("image_paths")
        return list(self.images)

    async def _lead_prepare(self, text: str, *, carries_recall: bool) -> Any:
        self.mark("lead_prepare", text, carries_recall)
        await self.point("lead_prepare")
        return SimpleNamespace(apply=lambda prompt: "PRE|" + prompt)

    async def _person_language(self, session_id: str, author: dict[str, str]) -> str:
        self.mark("person_language", session_id, dict(author))
        await self.point("person_language")
        return "de"

    def _refresh_handoffs(self, session: Any) -> None:
        self.mark("refresh_handoffs", session.session_id)
        self.block_thread("refresh_handoffs")

    def _resolve_language(self, text: str, history: list[Any], pin: object = "auto") -> str:
        self.mark("resolve_language", text, len(history), pin)
        return self.language

    def _completion_class(self) -> type:
        rig = self

        class Completion:
            def __init__(
                self,
                service: Any,
                handle: Any,
                request: str,
                *,
                allow_correction: bool,
                context: str | None = None,
                lead: bool = False,
            ) -> None:
                rig.completions.append(self)
                self.handle = handle
                self.args = (request, allow_correction, context, lead)
                self.usage: dict[str, Any] = {"input_tokens": 3}
                self.cost = rig.completion_cost
                rig.mark("completion.new", *self.args)

            async def emit(self, event: dict[str, Any]) -> None:
                rig.mark("completion.emit", event["kind"])
                await self.handle.emit(event)

            async def ask(self, *args: Any) -> str:
                rig.mark("completion.ask")
                return await self.handle.request_approval(*args)

            async def next_prompt(self) -> str | None:
                rig.mark("completion.next_prompt")
                await rig.point("next_prompt")
                return rig.next_prompts.pop(0) if rig.next_prompts else None

            async def publish(self) -> None:
                rig.mark("completion.publish")

        return Completion

    async def _open_prompts(self, session_id: str, turn_id: str, runner: str) -> None:
        self.mark("open_turn_prompts", session_id, runner)
        await self.point("open_prompts")

    # ------------------------------------------------------------- blocking

    async def point(self, name: str) -> None:
        """A cancellation point: raises, or blocks forever, when the test armed it."""
        if name in self.fail:
            raise self.fail[name]
        event = self.reached.get(name)
        if event is not None and not event.is_set():
            if self.skip.get(name, 0) > 0:
                self.skip[name] -= 1
                return
            event.set()
            await asyncio.Event().wait()

    def block_thread(self, name: str) -> None:
        """Like :meth:`point` for code that runs on a worker thread."""
        if name in self.fail:
            raise self.fail[name]
        event = self.reached.get(name)
        if event is not None and not event.is_set() and self._loop is not None:
            if self.skip.get(name, 0) > 0:
                self.skip[name] -= 1
                return
            self._loop.call_soon_threadsafe(event.set)
            self.release.wait(timeout=10)

    def arm(self, name: str, skip: int = 0) -> asyncio.Event:
        self._loop = asyncio.get_running_loop()
        self.reached[name] = asyncio.Event()
        self.skip[name] = skip
        return self.reached[name]

    def hook_async(self, name: str, result: Any = None) -> Callable[..., Awaitable[Any]]:
        async def hook(*args: Any, **kw: Any) -> Any:
            await self.point(name)
            return result

        return hook

    def hook_thread(self, name: str, result: Any = None) -> Callable[..., Any]:
        def hook(*args: Any, **kw: Any) -> Any:
            self.block_thread(name)
            return result

        return hook

    def hook_emit(self, kind: str, name: str) -> None:
        real = self.svc._emit

        async def emit(session_id: str, event: dict[str, Any]) -> None:
            if event["kind"] == kind:
                await self.point(name)
            await real(session_id, event)

        self.mp.setattr(self.svc, "_emit", emit)

    # ------------------------------------------------------------- helpers

    def session(
        self, surface: str = "agent", provider: str = "claude-api", **kw: Any
    ) -> AgentChatSession:
        kw.setdefault("permission_mode", "ask")
        vendor = kw.pop("vendor_session", "")
        made = self.store.create_session(
            provider=provider, model="m", effort="high", cwd=self.cwd, surface=surface, **kw
        )
        if vendor:
            self.store.keep_vendor_session(made, vendor)
            made = self.store.get_session(made.session_id)
        self.sids.append(made.session_id)
        return made

    def controls(self) -> FakeControls:
        controls = FakeControls(self)
        setattr(self.svc, "_controls", controls)  # noqa: B010 - the service sets it from outside
        return controls

    async def turn(self, session: AgentChatSession, text: str = "hello", **kw: Any) -> str:
        """Send and wait for the turn task to end; returns the turn id."""
        sid = session.session_id
        turn_id = await self.svc.send(sid, text, **kw)
        run = self.svc._running.get(sid)
        if run is not None and run.task is not None:
            await run.task
        return turn_id

    def close(self) -> None:
        from dodaios.core.tool_read_only import set_chat_read_only

        self.release.set()
        for sid in self.sids:
            set_chat_read_only(sid, False)
        self.store.close()
