"""A Google subscription call that is ready before anybody calls.

Every call on the Google subscription started Google's client, waited for it to
sign in and told it who it is, and only then started its voice: ten to twelve
seconds before the person could speak (December 2026). One client is now
started ahead, signed in and told who it is (``VoiceClient.prepare``), and the
next call takes it over: only its voice is left to start.

The client held ready costs one answer of the thinking model to the opening
message, the same one every call needs anyway, and it is made again only when
what it was told no longer holds: another language, other call options. A
client that has died or no longer starts its voice is given up and the call
starts a fresh one, as before.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

log = logging.getLogger(__name__)

#: The first client is started this long after the voice pipeline runs: never
#: on the way to the app being ready.
FIRST_S = 2.0
#: After a call the next client is started this long after the last one left.
AFTER_CALL_S = 0.5
#: How often the client held ready is compared with what a call would need now.
CHECK_EVERY_S = 300.0
#: Retry cadence while waiting for Dodaios tools to finish booting.
TOOLS_RETRY_S = 1.0
#: Coalesce bursts of BrainToolsChanged events (e.g. boot plugin connects) into one refresh.
TOOLS_CHANGE_DEBOUNCE_S = 6.0
#: A client held this long is replaced, whether or not it was used.
MAX_AGE_S = 6 * 3600.0
#: How long a call waits for a client that is being made ready.
_READY_WAIT_S = 45.0


def _notes() -> Path:
    """Where the folders of the clients held ready are noted, per app instance."""
    from dodaios.core.config import DATA_DIR

    return Path(DATA_DIR) / "google-call-ready.json"


def _noted() -> dict[str, str]:
    try:
        data = json.loads(_notes().read_text(encoding="utf-8"))
    except (OSError, ValueError):  # no notes yet, or a damaged file: nothing to remove
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def _note(workspace: Path, executable: str | None) -> None:
    """Note (or with ``None`` strike off) a client's folder, for a hard end of the app."""
    noted = _noted()
    if executable is None:
        noted.pop(str(workspace), None)
    else:
        noted[str(workspace)] = executable
    path = _notes()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(".tmp")
        part.write_text(json.dumps(noted), encoding="utf-8")
        part.replace(path)
    except OSError as exc:
        log.info("Google call: the client held ready is not noted (%s)", exc)


async def _forget_left_behind() -> None:
    """Remove the clients an app ended hard left behind, with their conversations."""
    from dodaios.live.antigravity_handoff import forget_left_behind

    for workspace, executable in _noted().items():
        try:
            await forget_left_behind(executable, Path(workspace))
        except Exception as exc:  # broad-except: one stuck folder must not stop the rest; logged
            log.info("Google call: a client left behind stays (%s)", type(exc).__name__)
        _note(Path(workspace), None)


@dataclass(frozen=True, slots=True)
class Terms:
    """What a client is told before the call: it must hold when the call starts."""

    language: str
    basis: str
    options: Any
    tools_fingerprint: str = ""


async def _drop_voice(_pcm: bytes, _rate: int) -> None:
    """Nobody calls yet: nothing the client sends is played."""


async def _nothing() -> None:
    """Nobody calls yet: there is no answer to finish or clear."""


class ReadyClient:
    """One client, started and told who it is, with its tools and its address."""

    def __init__(self, terms: Terms) -> None:
        self.terms = terms
        self.made_at = time.monotonic()
        self.client: Any = None
        self.harness: Any = None
        self.server: Any = None
        self._stack = AsyncExitStack()
        #: The task that holds the call's tools open; it closes them too.
        self._tools: asyncio.Task[None] | None = None
        self._done = asyncio.Event()
        #: A call took this client over; it is that call's to close.
        self.taken = False

    @property
    def alive(self) -> bool:
        return self.client is not None and self.client.alive

    @property
    def opened(self) -> bool:
        """Started and told who it is; the answer to that may still be on its way."""
        return self.client is not None and self.client.opened.is_set()

    @property
    def has_tools(self) -> bool:
        """Whether this client carries Dodaios tools (never a tool-less boot-race shell)."""
        if self.harness is None:
            return True
        if hasattr(self.harness, "has_tools"):
            return bool(self.harness.has_tools)
        declarations = getattr(self.harness, "declarations", None)
        if declarations is None:
            return True
        return len(declarations) > 0

    def fits(self, terms: Terms) -> bool:
        """Whether this client can carry a call that needs ``terms``."""
        return (
            self.alive
            and self.has_tools
            and self.terms == terms
            and time.monotonic() - self.made_at < MAX_AGE_S
        )

    async def prepare(self, cfg: Any, executable: str) -> bool:
        from dodaios.live.antigravity_handoff import VoiceClient
        from dodaios.live.client_audio import ClientAudio
        from dodaios.speech.google_voice_tools import GoogleVoiceTools, ToolsUnavailableError

        terms = self.terms
        opened: asyncio.Future[Any] = asyncio.get_running_loop().create_future()

        async def hold() -> None:
            # Opened and closed in one task of its own: the tool server's task
            # group must be left in the task that entered it, and the call that
            # takes this client over runs in another.
            try:
                async with GoogleVoiceTools.open(
                    cfg, f"ready-{uuid4()}", terms.language, basis=terms.basis,
                    wait_for_tools_s=0.0,
                ) as harness:
                    opened.set_result(harness)
                    await self._done.wait()
            except BaseException as exc:  # broad-except: handed to the waiting call, re-raised
                if not opened.done():
                    opened.set_exception(exc)
                raise

        self._tools = asyncio.create_task(hold(), name="google-call-ready-tools")
        try:
            self.harness = await opened
        except ToolsUnavailableError:
            log.info("Google call: Dodaios tools are not ready yet; deferring standby client")
            return False
        if not self.has_tools:
            log.warning("Google call: refusing to hold a tool-less standby client")
            return False
        self.server = ClientAudio(_drop_voice, _nothing, _nothing)
        await self.server.start()
        self._stack.push_async_callback(self.server.close)
        # The app's own speaker plays the call: the client sends at full scale.
        self.client = VoiceClient(executable, harness=self.harness, call=terms.options,
                                  volume=1.0, audio=self.server)
        account = await self.client.start()
        if self.client.workspace is not None:
            _note(self.client.workspace, executable)
        if account != "eligible":
            log.info("Google call: no client held ready (%s)", account)
            return False
        return await self.client.prepare()

    def bind(self, call_id: str, used: list[tuple[int, str]]) -> None:
        """Hand the client to the call ``call_id``: its tools act for that call."""
        self.harness.bind(call_id, used)

    def bind_hangup(
        self,
        *,
        hangup: Any,
        on_ask_hangup: Any,
        on_confirm_hangup: Any,
        on_cancel_hangup: Any,
        on_hangup_armed: Any,
        language: str,
    ) -> None:
        """Attach this call's host-owned hang-up controller to the ready client's tools."""
        if self.harness is not None and hasattr(self.harness, "bind"):
            self.harness.bind(
                self.harness.call_id,
                self.harness.used,
                hangup=hangup,
                on_ask_hangup=on_ask_hangup,
                on_confirm_hangup=on_confirm_hangup,
                on_cancel_hangup=on_cancel_hangup,
                on_hangup_armed=on_hangup_armed,
                language=language,
            )

    async def close(self, record: Callable[[tuple[Any, ...]], None] | None = None) -> None:
        try:
            if self.client is not None:
                await self.client.close(record)
                if self.client.workspace is not None:
                    _note(self.client.workspace, None)
            elif record is not None:
                record(())
        finally:
            self._done.set()
            if self._tools is not None:
                await asyncio.gather(self._tools, return_exceptions=True)
            await self._stack.aclose()


class Standby:
    """Keeps one client ready while calls go over the Google subscription."""

    def __init__(self) -> None:
        self._ready: ReadyClient | None = None
        self._making: asyncio.Task[ReadyClient | None] | None = None
        #: The client being made ready right now.
        self._candidate: ReadyClient | None = None
        self._keeper: asyncio.Task[None] | None = None
        self._nudge = asyncio.Event()
        self._immediate = False
        self._closing: set[asyncio.Task[None]] = set()
        #: A call runs: no client is made beside it.
        self.in_call = False
        #: Waiting for Dodaios tools to finish booting before preparing a client.
        self._awaiting_tools = False
        self._tools_wait_logged = False
        self._bus: Any = None
        self._tools_debounce: asyncio.Task[None] | None = None
        self._gateway_listener_registered = False

    def keep(self, pipe: Any) -> None:
        """Keep a client ready for ``pipe``'s calls from now on.

        Cheap when calls do not go over the Google subscription: every few
        minutes a look at the settings, nothing is started.
        """
        if self._keeper is None or self._keeper.done():
            self._keeper = asyncio.create_task(self._keep(pipe), name="google-call-ready")
        self._attach_tool_watchers(pipe)

    def _attach_tool_watchers(self, pipe: Any) -> None:
        if not self._gateway_listener_registered:
            from dodaios.core import runtime_refs

            runtime_refs.add_supervisor_gateway_listener(self._on_gateway_ready)
            self._gateway_listener_registered = True
        bus = getattr(pipe, "_bus", None)
        if bus is not None and bus is not self._bus and callable(getattr(bus, "subscribe", None)):
            self._detach_bus_watcher()
            from dodaios.core.events import BrainToolsChanged

            bus.subscribe(BrainToolsChanged, self._on_tools_changed)
            self._bus = bus

    def _detach_bus_watcher(self) -> None:
        bus, self._bus = self._bus, None
        if bus is not None and callable(getattr(bus, "unsubscribe", None)):
            from dodaios.core.events import BrainToolsChanged

            try:
                bus.unsubscribe(BrainToolsChanged, self._on_tools_changed)
            except Exception as exc:  # broad-except: teardown cleanup never blocks
                log.debug("Google call: tool-change unsubscribe skipped (%s)", type(exc).__name__)

    def _on_gateway_ready(self, _gateway: Any) -> None:
        self.nudge(immediate=True)

    async def _on_tools_changed(self, _event: Any) -> None:
        if self.in_call:
            return
        if self._ready is None and (self._making is None or self._making.done()):
            self.nudge(immediate=True)
            return
        if self._ready is not None:
            from dodaios.speech.google_voice_tools import current_tools_fingerprint

            if self._ready.terms.tools_fingerprint == current_tools_fingerprint():
                return
        self._schedule_tools_refresh()

    def _schedule_tools_refresh(self) -> None:
        if self._tools_debounce is not None and not self._tools_debounce.done():
            self._tools_debounce.cancel()

        async def _debounced() -> None:
            await asyncio.sleep(TOOLS_CHANGE_DEBOUNCE_S)
            if not self.in_call:
                self.nudge(immediate=True)

        self._tools_debounce = asyncio.create_task(
            _debounced(), name="google-call-tools-debounce"
        )

    def after_call(self) -> None:
        """A call is over: make the next client ready soon."""
        self.in_call = False
        self._nudge.set()

    def nudge(self, *, immediate: bool = False) -> None:
        """Wake the standby keeper after a provider switch, option save, or warm kick."""
        if immediate:
            self._immediate = True
        keeper = self._keeper
        if keeper is None or keeper.done():
            return
        try:
            loop = keeper.get_loop()
            if not loop.is_closed():
                loop.call_soon_threadsafe(self._nudge.set)
                return
        except RuntimeError:  # keeper loop closed or unavailable; set event directly
            pass
        self._nudge.set()

    async def take(self, terms: Terms) -> ReadyClient | None:
        """The client held ready, when it fits a call that needs ``terms``."""
        self.in_call = True
        making = self._making
        if making is not None and not making.done():
            # Being made ready: it is taken over as soon as it was told who it
            # is. Waiting for the answer to that too took longer than a fresh
            # client, which starts its voice while that answer comes.
            loop = asyncio.get_running_loop()
            deadline = loop.time() + _READY_WAIT_S
            while not making.done() and loop.time() < deadline:
                candidate = self._candidate
                if candidate is not None:
                    if candidate.terms != terms:
                        making.cancel()
                        break
                    if candidate.opened:
                        if candidate.fits(terms):
                            candidate.taken = True
                            return candidate
                        making.cancel()
                        break
                await asyncio.sleep(0.05)
        ready, self._ready = self._ready, None
        if ready is None:
            return None
        if ready.fits(terms):
            return ready
        log.info("Google call: the client held ready does not fit this call")
        self._close_later(ready)
        return None

    async def close(self) -> None:
        if self._gateway_listener_registered:
            from dodaios.core import runtime_refs

            runtime_refs.remove_supervisor_gateway_listener(self._on_gateway_ready)
            self._gateway_listener_registered = False
        self._detach_bus_watcher()
        debounce, self._tools_debounce = self._tools_debounce, None
        if debounce is not None:
            debounce.cancel()
            await asyncio.gather(debounce, return_exceptions=True)
        keeper, self._keeper = self._keeper, None
        if keeper is not None:
            keeper.cancel()
            await asyncio.gather(keeper, return_exceptions=True)
        making, self._making = self._making, None
        if making is not None:
            making.cancel()
            await asyncio.gather(making, return_exceptions=True)
        ready, self._ready = self._ready, None
        if ready is not None:
            await ready.close()
        await asyncio.gather(*self._closing, return_exceptions=True)

    async def _keep(self, pipe: Any) -> None:
        delay = FIRST_S
        swept = False
        while True:
            try:
                await asyncio.wait_for(self._nudge.wait(), delay)
                self._nudge.clear()
                immediate, self._immediate = self._immediate, False
                if not immediate:
                    await asyncio.sleep(AFTER_CALL_S)
            except TimeoutError:  # the regular look, nobody nudged
                pass
            if not swept:
                swept = True
                try:
                    await _forget_left_behind()
                except Exception as exc:  # broad-except: leftovers only cost space; logged
                    log.info("Google call: clients left behind stay (%s)", type(exc).__name__)
            try:
                await self._refresh(pipe)
            except Exception as exc:  # broad-except: a failed preparation only costs speed; logged
                log.warning("Google call: no client held ready (%s: %s)", type(exc).__name__, exc)
            delay = TOOLS_RETRY_S if self._awaiting_tools else CHECK_EVERY_S

    async def _refresh(self, pipe: Any) -> None:
        from dodaios.core.google_access import client_path, subscription_selected
        from dodaios.live.antigravity_handoff import environment_bridge
        from dodaios.speech.google_subscription_call import call_terms

        if self.in_call:
            return
        executable = client_path()
        if not subscription_selected(pipe._config) or not executable or environment_bridge():
            self._awaiting_tools = False
            self._tools_wait_logged = False
            ready, self._ready = self._ready, None
            if ready is not None:
                await ready.close()
            return
        now = await call_terms(pipe)
        if not now.tools_fingerprint:
            self._awaiting_tools = True
            if not self._tools_wait_logged:
                self._tools_wait_logged = True
                log.info("Google call: waiting for Dodaios tools before holding a client ready")
            ready, self._ready = self._ready, None
            if ready is not None:
                await ready.close()
            return
        self._awaiting_tools = False
        self._tools_wait_logged = False
        if self._ready is not None:
            if self._ready.fits(now):
                return
            if self._ready.terms.tools_fingerprint != now.tools_fingerprint:
                log.info("Google call: Dodaios tools changed; refreshing the client held ready")
            ready, self._ready = self._ready, None
            await ready.close()
        making = asyncio.create_task(self._make(pipe._config, executable, now))
        self._making = making
        try:
            await asyncio.shield(making)
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if making.cancelled() and (current is None or not current.cancelling()):
                return
            raise

    async def _make(self, cfg: Any, executable: str, terms: Terms) -> ReadyClient | None:
        ready = ReadyClient(terms)
        self._candidate = ready
        started = time.monotonic()
        try:
            prepared = await ready.prepare(cfg, executable)
            if ready.taken:
                # A call took it over on the way; it is that call's now.
                log.info("Google call: a call took over the client being made ready")
                return None
            if prepared:
                log.info("Google call: a client is ready for the next call (%.1f s)",
                         time.monotonic() - started)
                # Set before this task ends: a call waiting for it finds it there.
                self._ready = ready
                return ready
        except asyncio.CancelledError:
            if not ready.taken:
                await ready.close()
            raise
        except Exception as exc:  # broad-except: whatever the client did, it is closed; logged
            log.warning("Google call: making a client ready failed (%s: %s)",
                        type(exc).__name__, exc)
            if ready.taken:
                return None
        finally:
            if self._candidate is ready:
                self._candidate = None
        await ready.close()
        return None

    def _close_later(self, ready: ReadyClient) -> None:
        task = asyncio.create_task(ready.close(), name="google-call-ready-close")
        self._closing.add(task)
        task.add_done_callback(self._closing.discard)


#: The one standby of this process.
standby = Standby()
