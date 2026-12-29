"""Browser media ownership shared by desktop wake, hotkeys and web controls."""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import AsyncIterator, Callable, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

_active: dict[str, Any] = {}
_owners: dict[str, asyncio.AbstractEventLoop] = {}
_opening: set[tuple[str, int]] = set()
_watchers: set[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = set()
_detached: set[asyncio.Task] = set()
_request_lock = threading.Lock()


@dataclass
class _BrowserStart:
    loop: asyncio.AbstractEventLoop
    changed: asyncio.Event
    session_id: str
    owner_key: str
    failed: bool = False
    registered: bool = False


_pending_browser_starts: dict[str, _BrowserStart] = {}
_browser_call_requests: dict[str, str] = {}


def browser_startup_failed(request_id: str) -> bool:
    """Fail only the still-pending native request named by its browser owner."""
    with _request_lock:
        pending = _pending_browser_starts.get(request_id)
        if (pending is None or _active or pending.loop.is_closed()
                or _browser_call_requests.get(pending.owner_key) != request_id):
            return False
        _pending_browser_starts.pop(request_id, None)
        pending.failed = True
        try:
            pending.loop.call_soon_threadsafe(pending.changed.set)
        except RuntimeError:
            # The owning event loop shut down after the closed check.
            return False
        return True


def retain_work(jobs: Callable[[], Iterable[asyncio.Future]], ledger: Any) -> None:
    """Already-started tools may finish after speech closes; retain their receipts.

    ``jobs`` is read again each time: a job that waits no longer for a slow tool
    leaves the tool itself running.
    """

    async def finish() -> None:
        try:
            while running := [job for job in jobs() if not job.done()]:
                await asyncio.gather(*running, return_exceptions=True)
        finally:
            await asyncio.to_thread(ledger.close)

    task = asyncio.create_task(finish(), name="live-detached-work")
    _detached.add(task)
    task.add_done_callback(_detached.discard)


def _is_active(session: Any) -> bool:
    return session.session_id in _active and _active[session.session_id] is session


def _pop_pending_for_owner(owner_key: str) -> _BrowserStart | None:
    previous_id = _browser_call_requests.get(owner_key)
    if previous_id is None:
        return None
    return _pending_browser_starts.pop(previous_id, None)


def _notify() -> None:
    for loop, event in tuple(_watchers):
        if not loop.is_closed():
            loop.call_soon_threadsafe(event.set)


def claim(session: Any) -> None:
    with _request_lock:
        if _opening or _active:
            raise RuntimeError("A voice session is already active in another window.")
        _opening.add((session.session_id, id(session)))


def register(session: Any) -> None:
    with _request_lock:
        _opening.discard((session.session_id, id(session)))
        _active[session.session_id] = session
        _owners[session.session_id] = asyncio.get_running_loop()
        for request_id, pending in tuple(_pending_browser_starts.items()):
            if not pending.session_id or pending.session_id == session.session_id:
                # Registration and an early disconnect can both happen before
                # the native waiter resumes. Remember the transition instead
                # of waiting for a session which has already come and gone.
                pending.registered = True
                _pending_browser_starts.pop(request_id, None)
    _notify()


def unregister(session_id: str, *, owner: Any = None) -> None:
    with _request_lock:
        if owner is not None:
            # Windows can adopt the same desktop conversation ID. Only the
            # call that acquired the slot can release it during teardown.
            key = (session_id, id(owner))
            if key not in _opening and _active.get(session_id) is not owner:
                return
            _opening.discard(key)
        else:
            _opening.difference_update(key for key in tuple(_opening) if key[0] == session_id)
        _active.pop(session_id, None)
        _owners.pop(session_id, None)
    _notify()


def active() -> tuple[Any, ...]:
    return tuple(_active.values())


async def on_session_loop(session: Any, operation: Any, **kwargs: Any) -> Any:
    """Execute an active browser session operation on its owning event loop."""
    owner = _owners.get(session.session_id)
    if owner is None or not owner.is_running() or owner.is_closed():
        raise RuntimeError("The browser voice session is no longer available.")

    async def invoke() -> Any:
        if _active.get(session.session_id) is not session:
            raise RuntimeError("The browser voice session changed before delivery.")
        return await operation(**kwargs)

    if asyncio.get_running_loop() is owner:
        return await invoke()
    future = asyncio.run_coroutine_threadsafe(invoke(), owner)
    return await asyncio.wrap_future(future)


async def record_and_publish_shown_content(
    session_id: str,
    *,
    ledger: Any,
    bus: Any,
    title: str,
    markdown: str,
    source_layer: str,
    delivery_id: str = "",
) -> None:
    """Keep shown content in the call's ledger and broadcast ``VoiceContentShown``."""
    from dodaios.core.events import VoiceContentShown
    from dodaios.live.state import TranscriptFragment

    if ledger is not None:
        # Every live engine keeps its own clock; the record is the common one.
        said = await asyncio.to_thread(ledger.transcript, session_id)
        at = max((int(row["end_ms"]) for row in said), default=-1) + 1
        body = f"**{title}**\n\n{markdown}" if title else markdown
        fragment = TranscriptFragment(
            session_id, f"shown-{uuid4().hex}", "assistant", f"\n\n{body}\n\n", at, at
        )
        await asyncio.to_thread(ledger.transcript_snapshot, fragment)
    if bus is not None:
        await bus.publish(
            VoiceContentShown(
                source_layer=source_layer,
                session_id=session_id,
                title=title,
                markdown=markdown,
                delivery_id=delivery_id,
            )
        )


async def show_content(
    session_id: str, *, title: str, markdown: str, delivery_id: str = ""
) -> bool:
    """Show content in the live call ``session_id``; False when it is not running."""
    session = _active.get(session_id)
    show = getattr(session, "show_content", None)
    if session is None or show is None:
        return False
    kwargs: dict[str, Any] = {"title": title, "markdown": markdown}
    if delivery_id:
        kwargs["delivery_id"] = delivery_id
    try:
        await on_session_loop(session, show, **kwargs)
    except RuntimeError as exc:
        # The call ended between the lookup and the delivery. The caller shows
        # the content without a call record instead.
        import logging

        logging.getLogger(__name__).info("Live call %s could not show content: %s", session_id, exc)
        return False
    return True


def owns_microphone(*, except_session_id: str | None = None) -> bool:
    """A pending or active browser call must not be replaced by a wake start."""
    with _request_lock:
        return any(sid != except_session_id for sid, _ in _opening) or any(
            sid != except_session_id for sid in _active
        )


async def close_all(reason: str = "hotkey") -> None:
    await asyncio.gather(
        *(on_session_loop(session, session.end, reason=reason) for session in active())
    )


@asynccontextmanager
async def _handoff_deadline(timeout_s: float | None, cfg: Any) -> AsyncIterator[None]:
    """Let media open while a provider-specific timeout is being resolved."""
    if timeout_s is not None:
        async with asyncio.timeout(timeout_s):
            yield
        return

    from dodaios.core.voice_startup import run_startup_io
    from dodaios.realtime.factory import realtime_handshake_budget_s

    start = asyncio.get_running_loop().time()
    async with asyncio.timeout_at(start + 45.0) as deadline:
        async def extend() -> None:
            try:
                budget = await run_startup_io(realtime_handshake_budget_s, cfg)
            except Exception:  # broad-except: a plugin's budget probe must not end a valid call
                logging.getLogger(__name__).warning("Voice deadline probe failed", exc_info=True)
                return
            if budget + 5.0 > 45.0 and not deadline.expired():
                deadline.reschedule(start + budget + 5.0)

        task = asyncio.create_task(extend(), name="voice-handoff-deadline")
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def run_browser_call(
    bus: Any,
    hangup: asyncio.Event,
    *,
    timeout_s: float | None = 45.0,
    input_buffer: Any = None,
    session_id: str = "",
    outcome: dict[str, str] | None = None,
    ringback_volume: float = 0.0,
    cfg: Any = None,
    brain: Any = None,
) -> str:
    """Wake hands media to the WebView; the desktop never feeds speaker echo back.

    ``outcome["cause"]`` tells a start that failed apart for the caller:
    ``"timeout"`` when no window took the call in time, ``"page_failed"`` when
    the window reported that it could not start.
    """
    from dodaios.core.events import BrowserVoiceRequested
    from dodaios.live import prestage, startup

    changed = asyncio.Event()
    watcher = (asyncio.get_running_loop(), changed)
    _watchers.add(watcher)
    request_id = str(uuid4())
    owner_key = session_id or request_id
    pending = _BrowserStart(watcher[0], changed, session_id, owner_key)
    with _request_lock:
        previous = _pop_pending_for_owner(owner_key)
        _browser_call_requests[owner_key] = request_id
        _pending_browser_starts[request_id] = pending
        if previous is not None:
            previous.failed = True
    _notify()

    def owns_request() -> bool:
        with _request_lock:
            return _browser_call_requests.get(owner_key) == request_id

    def own_sessions() -> tuple[Any, ...]:
        return tuple(session for session in active()
                     if not session_id or session.session_id == session_id)

    async def wait_change() -> None:
        tasks = [asyncio.create_task(changed.wait()), asyncio.create_task(hangup.wait())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        changed.clear()

    try:
        if hangup.is_set():
            return "hotkey"
        if input_buffer is not None and session_id:
            startup.offer(session_id, input_buffer)
        prestage.start(session_id, cfg=cfg, brain=brain)
        await bus.publish(BrowserVoiceRequested(
            action="start", request_id=request_id, ringback_volume=ringback_volume,
        ))
        # UI permission and device setup can take time. No idle billed connection.
        async with _handoff_deadline(timeout_s, cfg):
            while (not pending.registered and not own_sessions()
                   and not hangup.is_set() and owns_request()):
                if pending.failed or (session_id and active()):
                    if outcome is not None:
                        outcome["cause"] = "page_failed"
                    return "error"
                await wait_change()
        if pending.failed:
            if outcome is not None:
                outcome["cause"] = "page_failed"
            return "error"
        while own_sessions() and not hangup.is_set() and owns_request():
            await wait_change()
    except TimeoutError:
        # The caller receives an explicit error outcome for this bounded wait.
        if outcome is not None:
            outcome["cause"] = "timeout"
        return "error"
    finally:
        with _request_lock:
            _pending_browser_starts.pop(request_id, None)
            still_owned = _browser_call_requests.get(owner_key) == request_id
            if still_owned:
                sessions_to_close = own_sessions()
                startup.discard(session_id)
                prestage.discard(session_id)
                _browser_call_requests.pop(owner_key, None)
        _watchers.discard(watcher)
        if still_owned:
            # Correlated retraction cannot stop a newer browser request. Only
            # close this native session; unrelated browser calls remain owned.
            await bus.publish(BrowserVoiceRequested(action="stop", request_id=request_id))
            await asyncio.gather(*(
                on_session_loop(session, session.end, reason="hotkey")
                for session in sessions_to_close
                if _is_active(session)
            ))
    return "hotkey" if hangup.is_set() else "client_stop"
