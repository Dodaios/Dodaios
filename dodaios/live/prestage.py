"""Non-billed local pre-staging during browser microphone & WebRTC setup.

When the desktop hands a call to the browser window, the browser spends
150-500 ms opening the microphone (``getUserMedia``), loading the AudioWorklet,
creating a WebRTC offer, and opening ``/ws/audio``. Previously the backend sat
idle during that window and only began reading SQLite history, standing
identity/memory files, and opening ``live.sqlite3`` after ``audio_start``
arrived.

This module prepares ONLY non-billed, memory/local-disk context keyed by
``session_id`` while the browser prepares audio. No provider API request,
WebSocket upgrade, auth mutation, or one-shot history seed consumption ever
happens here. If the browser denies permission, times out, or hangs up before
claiming the staged context, :func:`discard` cancels preparation and closes any
opened local handles cleanly.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dodaios.core.tcp_prestage import (
    close_socket_quietly,
    has_proxy_env,
    open_tcp_socket_sync,
)
from dodaios.core.voice_startup import run_startup_io

log = logging.getLogger(__name__)


@dataclass(slots=True)
class StagedContext:
    """Local-only artifacts prepared ahead of ``audio_start`` for one call."""

    session_id: str
    ledger: Any = None
    ledger_path: Path | None = None
    initial_seed: list[dict[str, Any]] | None = None
    identity_with_memory: str | None = None
    identity_without_memory: str | None = None
    memory: str | None = None
    wishes: str | None = None
    tcp_host: str = ""
    tcp_port: int = 443
    tcp_socket: Any = None
    closed: bool = False

    def close_unused(self) -> None:
        if self.closed:
            return
        self.closed = True
        ledger, self.ledger = self.ledger, None
        if ledger is not None:
            try:
                ledger.close()
            except Exception:  # broad-except: teardown cleanup must never propagate
                log.debug("live prestage: ledger close failed", exc_info=True)
        sock, self.tcp_socket = self.tcp_socket, None
        close_socket_quietly(sock)


@dataclass(slots=True)
class _Entry:
    loop: asyncio.AbstractEventLoop
    task: asyncio.Task[StagedContext]
    tcp_host: str = ""
    tcp_port: int = 443
    tcp_task: asyncio.Task[Any] | None = None
    cancelled: bool = False
    cancelled_flag: list[bool] | None = None


_lock = threading.Lock()
_entries: dict[str, _Entry] = {}


def _tcp_prestage_target(cfg: Any) -> tuple[str, int] | None:
    """Bare TCP target (zero bytes sent) for providers whose handshake opens a direct WS."""
    realtime = getattr(getattr(cfg, "brain", None), "realtime", None)
    provider_id = str(getattr(realtime, "provider", "") or "").strip()
    if provider_id == "grok-realtime":
        return ("api.x.ai", 443)
    return None


def _reap_tcp_task(task: asyncio.Task[Any]) -> None:
    if task.cancelled():
        return
    try:
        exc = task.exception()
    except asyncio.CancelledError:  # cancelled concurrently; nothing to close
        return
    if exc is not None:
        return
    close_socket_quietly(task.result())


def _prepare_sync(session_id: str, cfg: Any, brain: Any) -> StagedContext:
    from dodaios.core.brief_wishes import wishes_rule
    from dodaios.core.paths import user_data_dir
    from dodaios.core.runtime_refs import get_brain_manager
    from dodaios.live.history import call_history
    from dodaios.live.identity import identity_parts
    from dodaios.live.state import LiveLedger

    ctx = StagedContext(session_id=session_id)
    try:
        root = user_data_dir()
        root.mkdir(parents=True, exist_ok=True)
        ledger_path = root / "live.sqlite3"
        ctx.ledger = LiveLedger(ledger_path)
        ctx.ledger_path = ledger_path
    except Exception:  # broad-except: prestage is speculative; session start falls back cleanly
        log.debug("live prestage: ledger open skipped", exc_info=True)

    try:
        with_mem, without_mem, mem = identity_parts(cfg)
        ctx.identity_with_memory = with_mem
        ctx.identity_without_memory = without_mem
        ctx.memory = mem
    except Exception:  # broad-except: prestage is speculative; session start falls back cleanly
        log.debug("live prestage: identity load skipped", exc_info=True)

    try:
        ctx.wishes = wishes_rule()
    except Exception:  # broad-except: prestage is speculative; session start falls back cleanly
        log.debug("live prestage: wishes load skipped", exc_info=True)

    try:
        target_brain = brain if brain is not None else get_brain_manager()
        # Never pop a one-shot explicit seed during speculative pre-staging:
        # if the browser cancels before claiming, that seed must stay intact.
        has_oneshot = (
            target_brain is not None
            and "_voice_history_seed" in getattr(target_brain, "__dict__", {})
        )
        if target_brain is not None and not has_oneshot:
            ctx.initial_seed = call_history(target_brain)
    except Exception:  # broad-except: prestage is speculative; session start falls back cleanly
        log.debug("live prestage: history load skipped", exc_info=True)

    return ctx


async def _run_prestage(
    session_id: str, cfg: Any, brain: Any, cancelled: list[bool],
) -> StagedContext:
    ctx = await run_startup_io(_prepare_sync, session_id, cfg, brain)
    if cancelled[0]:
        await run_startup_io(ctx.close_unused)
    return ctx


def _reap_unclaimed(task: asyncio.Task[StagedContext]) -> None:
    if task.cancelled():
        return
    try:
        exc = task.exception()
    except asyncio.CancelledError:  # cancelled concurrently; nothing to reap
        return
    if exc is not None:
        log.debug("live prestage failed (%s)", type(exc).__name__)
        return
    task.result().close_unused()


def start(session_id: str, *, cfg: Any = None, brain: Any = None) -> None:
    """Begin non-billed local preparation for ``session_id`` on the running loop."""
    if not session_id or cfg is None:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:  # synchronous caller with no event loop; skip prestage
        return
    # The speech pipeline can start this before announcing capture. The
    # subsequent browser handoff must reuse the same session's work.
    with _lock:
        if session_id in _entries:
            return
    cancelled = [False]
    task = loop.create_task(
        _run_prestage(session_id, cfg, brain, cancelled), name=f"live-prestage-{session_id}"
    )
    tcp_host = ""
    tcp_port = 443
    tcp_task: asyncio.Task[Any] | None = None
    target = _tcp_prestage_target(cfg)
    if target is not None and not has_proxy_env():
        tcp_host, tcp_port = target
        tcp_task = loop.create_task(
            asyncio.to_thread(open_tcp_socket_sync, tcp_host, tcp_port, 2.0),
            name=f"live-prestage-tcp-{session_id}",
        )
    entry = _Entry(
        loop=loop,
        task=task,
        tcp_host=tcp_host,
        tcp_port=tcp_port,
        tcp_task=tcp_task,
        cancelled_flag=cancelled,
    )
    with _lock:
        _entries[session_id] = entry


def _take_ready_tcp_socket(entry: _Entry) -> Any:
    tcp_task = entry.tcp_task
    entry.tcp_task = None
    if tcp_task is None:
        return None
    if tcp_task.done():
        if tcp_task.cancelled():
            return None
        try:
            return tcp_task.result()
        except OSError:  # background TCP connect failed; provider opens normally
            return None

    def _cancel_tcp() -> None:
        if tcp_task.done():
            _reap_tcp_task(tcp_task)
        else:
            tcp_task.add_done_callback(_reap_tcp_task)
            tcp_task.cancel()

    if not entry.loop.is_closed():
        try:
            entry.loop.call_soon_threadsafe(_cancel_tcp)
        except RuntimeError:  # owner loop closed after check; OS reaps socket
            pass
    return None


async def claim(
    session_id: str,
    *,
    expected_ledger_path: Path | None = None,
) -> StagedContext | None:
    """Take ownership of pre-staged context for ``session_id``, if any exists."""
    if not session_id:
        return None
    with _lock:
        entry = _entries.pop(session_id, None)
    if entry is None or entry.cancelled:
        return None
    try:
        current_loop = asyncio.get_running_loop()
        if entry.loop is current_loop:
            ctx = await asyncio.shield(entry.task)
        else:
            # Session WebSocket runs on the web loop while prestage started on
            # the speech loop: wrap a threadsafe bridge so we never block.
            fut: asyncio.Future[StagedContext] = current_loop.create_future()

            def _deliver(done_task: asyncio.Task[StagedContext]) -> None:
                if fut.done():
                    return
                if done_task.cancelled():
                    fut.cancel()
                    return
                exc = done_task.exception()
                if exc is not None:
                    fut.set_exception(exc)
                else:
                    fut.set_result(done_task.result())

            def _bridge(done_task: asyncio.Task[StagedContext]) -> None:
                if not current_loop.is_closed():
                    current_loop.call_soon_threadsafe(_deliver, done_task)

            def _attach() -> None:
                if entry.task.done():
                    _bridge(entry.task)
                else:
                    entry.task.add_done_callback(_bridge)

            entry.loop.call_soon_threadsafe(_attach)
            ctx = await fut
    except asyncio.CancelledError:
        _retire(entry)
        raise
    except Exception:  # broad-except: fall back to cold load
        log.debug("live prestage: claim fell back to cold load", exc_info=True)
        _take_ready_tcp_socket(entry)
        return None

    ready_sock = _take_ready_tcp_socket(entry)
    if ctx.closed:
        close_socket_quietly(ready_sock)
        return None
    if ready_sock is not None:
        ctx.tcp_host = entry.tcp_host
        ctx.tcp_port = entry.tcp_port
        ctx.tcp_socket = ready_sock
    if (
        expected_ledger_path is not None
        and ctx.ledger is not None
        and ctx.ledger_path != expected_ledger_path
    ):
        ledger, ctx.ledger = ctx.ledger, None
        await asyncio.to_thread(ledger.close)
    return ctx


def discard(session_id: str) -> None:
    """Cancel any unclaimed pre-staging for ``session_id`` and close its handles."""
    if not session_id:
        return
    with _lock:
        entry = _entries.pop(session_id, None)
        if entry is not None:
            entry.cancelled = True
            if entry.cancelled_flag is not None:
                entry.cancelled_flag[0] = True
    if entry is None:
        return
    _retire(entry)


def _retire(entry: _Entry) -> None:
    """An in-flight worker still owns its ledger until it returns."""

    def _cancel_on_owner() -> None:
        if entry.task.done():
            _reap_unclaimed(entry.task)
        else:
            entry.task.add_done_callback(_reap_unclaimed)
        tcp_task = entry.tcp_task
        entry.tcp_task = None
        if tcp_task is not None:
            if tcp_task.done():
                _reap_tcp_task(tcp_task)
            else:
                tcp_task.add_done_callback(_reap_tcp_task)
                tcp_task.cancel()

    if not entry.loop.is_closed():
        try:
            entry.loop.call_soon_threadsafe(_cancel_on_owner)
        except RuntimeError:  # owner loop closed after check; cleanup is moot
            pass


async def open_or_claim_ledger(
    session: Any,
    staged: StagedContext | None,
    root: Path,
    ledger_path: Path,
    ledger_cls: Any,
    real_ledger_cls: Any,
) -> Any:
    """Transfer a pre-staged LiveLedger or open one off-loop for ``session``."""
    if staged is not None and staged.ledger is not None and ledger_cls is real_ledger_cls:
        ledger, staged.ledger = staged.ledger, None
        session._ledger = ledger
        return ledger
    await run_startup_io(root.mkdir, parents=True, exist_ok=True)
    ledger = await run_startup_io(ledger_cls, ledger_path)
    if session._closing:
        await asyncio.to_thread(ledger.close)
        return ledger
    session._ledger = ledger
    return ledger


async def load_or_claim_context(
    session: Any,
    staged: StagedContext | None,
    base_cls: type,
) -> list[dict[str, Any]]:
    """Use pre-staged conversation history or read it off-loop."""
    if (
        staged is not None
        and staged.initial_seed is not None
        and getattr(type(session), "_take_initial_context", None)
        is getattr(base_cls, "_take_initial_context", None)
    ):
        return staged.initial_seed
    return await run_startup_io(session._take_initial_context)


async def take_connection_permit() -> None:
    """Acquire the shared outbound Live connection permit."""
    from dodaios.live.recovery import connection_permit

    await connection_permit()


async def load_or_claim_identity(
    staged: StagedContext | None,
    config: Any,
    identity_fn: Callable[..., str],
    real_identity_fn: Callable[..., str],
) -> str:
    """Use pre-staged standing identity+memory or load off-loop."""
    if (
        staged is not None
        and staged.identity_with_memory is not None
        and identity_fn is real_identity_fn
    ):
        return staged.identity_with_memory
    return await run_startup_io(identity_fn, config)


async def load_or_claim_native_prompts(
    staged: StagedContext | None,
    config: Any,
    identity_fn: Callable[..., str],
    real_identity_fn: Callable[..., str],
    memory_fn: Callable[[], str],
    real_memory_fn: Callable[[], str],
    wishes_fn: Callable[[], str],
    real_wishes_fn: Callable[[], str],
) -> tuple[str, str, str]:
    """Use pre-staged split identity/memory/wishes or load them off-loop."""
    if (
        staged is not None
        and staged.identity_without_memory is not None
        and staged.memory is not None
        and staged.wishes is not None
        and identity_fn is real_identity_fn
        and memory_fn is real_memory_fn
        and wishes_fn is real_wishes_fn
    ):
        return staged.identity_without_memory, staged.memory, staged.wishes
    return await run_startup_io(
        lambda: (identity_fn(config, include_memory=False), memory_fn(), wishes_fn())
    )


async def prepare_live_session(
    session: Any,
    root: Path,
    ledger_cls: Any,
    real_ledger_cls: Any,
    identity_fn: Callable[..., str],
    real_identity_fn: Callable[..., str],
    base_cls: type,
) -> tuple[Any, str, list[dict[str, Any]]]:
    """Claim or concurrently load ledger, permit, identity and history for LiveVoiceSession."""
    ledger_path = root / "live.sqlite3"
    staged = (
        await claim(session.session_id, expected_ledger_path=ledger_path)
        if session._shares_desktop_voice
        else None
    )
    try:
        ledger, _, identity_text, initial_seed = await asyncio.gather(
            open_or_claim_ledger(session, staged, root, ledger_path, ledger_cls, real_ledger_cls),
            take_connection_permit(),
            load_or_claim_identity(staged, session._config, identity_fn, real_identity_fn),
            load_or_claim_context(session, staged, base_cls),
        )
    finally:
        if staged is not None:
            staged.close_unused()
    return ledger, identity_text, initial_seed

