"""Wait for internet connectivity and automatically resume coding-agent turns.

When a user's machine loses internet mid-turn (Wi-Fi drop, router reboot,
laptop wake offline), a coding CLI or ACP runtime fails with a transport/DNS
error or exits while the machine is offline. Instead of stopping the turn with
a red error card, this module:

1. Classifies the failure (ignoring deterministic non-network failures such as
   usage limits, auth errors, billing, context overflow, or local providers).
2. Probes outbound connectivity (DNS resolution + TCP:443 to globally reliable
   anycast endpoints) using a shared per-event-loop monitor so multiple
   concurrent coding agents share one polling cadence and all receive the green
   light together the moment internet returns.
3. Emits ``network_waiting`` and ``network_resumed`` thread notices while
   keeping the turn live (and immediately cancellable via ``handle.cancel``).
4. Resumes the agent's native conversation (or continues with the original
   request for stateless CLIs) so every coding runner picks up seamlessly.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
import weakref
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Any, Final

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_cli.cloud import is_cloud_target
from dodaios.agent_chat.runner_cli.drive import _Outcome
from dodaios.agent_chat.turn_errors import is_local_provider

log = logging.getLogger("dodaios.agent_chat.network_resume")

#: Thread notice emitted when a turn pauses to wait for internet connectivity.
NETWORK_WAITING_KIND: Final[str] = "network_waiting"

#: Thread notice emitted when internet returns and the turn resumes.
NETWORK_RESUMED_KIND: Final[str] = "network_resumed"

#: Prompt sent to a resumed coding agent after an internet disconnect.
CONTINUE_PROMPT: Final[str] = (
    "Continue where you left off. Your previous run was interrupted because "
    "the internet connection dropped, and connectivity is now back. Do not "
    "start over and do not repeat what you already wrote or completed. If any "
    "subagents or delegated tasks were interrupted by the disconnect, check "
    "their progress and continue or resume them autonomously until the task "
    "is complete."
)

#: DNS-resolved HTTPS endpoints raced to verify both DNS and outbound routing.
PROBE_ENDPOINTS: Final[tuple[tuple[str, int], ...]] = (
    ("cloudflare.com", 443),
    ("dns.google", 443),
    ("one.one.one.one", 443),
)

#: Per-probe TCP connect timeout in seconds.
PROBE_TIMEOUT_S: Final[float] = 3.0

#: Polling schedule while offline: starts responsive, backs off gently.
INITIAL_POLL_DELAY_S: Final[float] = 3.0
MAX_POLL_DELAY_S: Final[float] = 15.0

#: Short backoff and cap when online but hitting a transient network error.
TRANSIENT_BACKOFF_S: Final[float] = 3.0
MAX_TRANSIENT_RETRIES: Final[int] = 3

#: Maximum distinct offline wait-and-resume episodes within one turn.
MAX_OFFLINE_EPISODES: Final[int] = 20

#: Deterministic non-network failures that must never trigger an offline wait.
_NON_NETWORK_RE: Final = re.compile(
    r"usage[ _]limit|allowance (?:is )?used up|allowance resets|"
    r"rate[ _]limit|too many requests|\b429\b|"
    r"insufficient[ _](?:credits|quota|balance)|out of credits|payment[ _]required|"
    r"billing[ _]not[ _]active|account (?:is )?blocked|"
    r"invalid api key|incorrect api key|authentication failed|not authenticated|"
    r"(?:oauth )?token has expired|please run /login|\b401\b|\b403\b|"
    r"model[ _]not[ _]found|issue with the selected model|not_found_error|"
    r"context[ _](?:window|length)|context overflow|prompt is too long|input is too long|"
    r"user cancelled|cancelled the execution|permission[ _](?:denied|cancelled|rejected)|"
    r"declined this action|the person declined|"
    r"schema version.*doctor --fix|has not completed startup inspection|"
    r"thread-store conflict|already has an active writer|"
    r"no longer exists|is not installed|not on path",
    re.IGNORECASE | re.DOTALL,
)

#: Transport, DNS, socket, TLS and stream-disconnect signatures across CLIs/SDKs.
_NETWORK_ERROR_RE: Final = re.compile(
    r"\b(?:enotfound|eai_again|eai_noname|econnrefused|econnreset|etimedout|"
    r"enetunreach|ehostunreach|enetdown|ehostdown|epipe|econnaborted|"
    r"err_network|err_internet_disconnected|err_name_not_resolved|"
    r"err_connection_reset|err_connection_refused|err_connection_closed|"
    r"err_connection_timed_out|err_timed_out|err_socket_not_connected)\b|"
    r"fetch failed|network error|network is unreachable|network is down|"
    r"no route to host|temporary failure in name resolution|"
    r"name or service not known|nodename nor servname provided|"
    r"getaddrinfo|failed to resolve|could not resolve host|dns lookup failed|dns error|"
    r"connection error|connection reset|connection refused|connection closed|"
    r"connection aborted|connection timed out|connect timeout|"
    r"failed to connect|unable to connect|cannot connect|"
    r"socket hang up|broken pipe|unexpected eof|early eof|"
    r"stream disconnected|transport error|apiconnectionerror|"
    r"readtimeout|apitimeouterror|serverdisconnectederror|connection lost|connection aborted|"
    r"connecterror|connecttimeout|readerror|remoteprotocolerror|clientconnectorerror|"
    r"provider_unreachable|could not be reached|no internet|internet disconnected|"
    r"\boffline\b|tls handshake|ssl handshake",
    re.IGNORECASE,
)


def is_non_network_error(error: str | None) -> bool:
    """Whether ``error`` is a deterministic non-network failure."""
    if not error:
        return False
    return bool(_NON_NETWORK_RE.search(error))


def looks_like_network_error(error: str | None) -> bool:
    """Whether ``error`` indicates a dropped connection, DNS failure, or offline state."""
    if not error or is_non_network_error(error):
        return False
    return bool(_NETWORK_ERROR_RE.search(error))


async def _try_tcp_connect(host: str, port: int, timeout_s: float) -> bool:
    writer: asyncio.StreamWriter | None = None
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout_s)
        return True
    except (OSError, TimeoutError):  # Offline is an expected probe result during recovery.
        return False
    finally:
        if writer is not None:
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), timeout=0.5)
            except (OSError, TimeoutError):
                log.debug("network probe socket close timed out for %s:%d", host, port)


async def _default_probe_internet(timeout_s: float = PROBE_TIMEOUT_S) -> bool:
    """Return True as soon as any well-known DNS-resolved HTTPS endpoint connects."""
    tasks = [
        asyncio.create_task(_try_tcp_connect(host, port, timeout_s))
        for host, port in PROBE_ENDPOINTS
    ]
    pending: set[asyncio.Task[bool]] = set(tasks)
    try:
        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                if not task.cancelled() and task.exception() is None and task.result():
                    return True
        return False
    finally:
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)


#: Monkeypatchable probe entry point.
probe_internet: Callable[..., Awaitable[bool]] = _default_probe_internet


async def check_online(*, probe: Callable[[], Awaitable[bool]] | None = None) -> bool:
    """Check whether outbound internet connectivity is currently available.

    In unrelated pytest runs (where ``probe_internet`` has not been patched and
    no explicit ``probe`` was supplied), returns ``True`` without opening live
    sockets so offline CI sandboxes never stall unit tests.
    """
    if probe is not None:
        return bool(await probe())
    if probe_internet is _default_probe_internet and os.environ.get("PYTEST_CURRENT_TEST"):
        return True
    return bool(await probe_internet())


ProbeProgress = Callable[[int, int], Awaitable[None]]


class _ConnectivityMonitor:
    """Shared per-event-loop polling hook so parallel agents share one probe loop."""

    def __init__(self) -> None:
        self._green_light: asyncio.Event | None = None
        self._task: asyncio.Task[None] | None = None
        self._waiters: int = 0
        self._changed = asyncio.Event()
        self._progress: tuple[int, int] | None = None

    def _publish(self, number: int, delay: float = 0) -> None:
        # The deadline is absolute so late joiners see the same countdown.
        self._progress = (number, int((time.time() + delay) * 1000) if delay else 0)
        self._changed.set()
        self._changed = asyncio.Event()

    async def _report(self, callback: ProbeProgress) -> None:
        # Per waiter: a slow chat must never stall the shared probe or another turn.
        while True:
            changed = self._changed
            if self._progress:
                try:
                    await callback(*self._progress)
                except (OSError, RuntimeError) as exc:
                    log.debug("Network status unavailable: %s", exc)
            await changed.wait()

    async def wait_for_online(
        self,
        cancel: asyncio.Event,
        *,
        initial_delay_s: float | None = None,
        max_delay_s: float | None = None,
        on_probe: ProbeProgress | None = None,
    ) -> float | None:
        """Wait until internet returns (elapsed seconds) or ``cancel`` fires (None)."""
        if cancel.is_set():
            return None
        init_delay = INITIAL_POLL_DELAY_S if initial_delay_s is None else initial_delay_s
        max_delay = MAX_POLL_DELAY_S if max_delay_s is None else max_delay_s
        started = time.monotonic()
        self._waiters += 1
        if self._green_light is None or self._task is None or self._task.done():
            self._progress = None
            self._green_light = asyncio.Event()
            self._task = asyncio.create_task(
                self._poll_loop(self._green_light, init_delay, max_delay),
                name="dodaios-network-monitor",
            )
        green = self._green_light
        try:
            reporter = asyncio.create_task(self._report(on_probe)) if on_probe else None
            green_task = asyncio.create_task(green.wait())
            cancel_task = asyncio.create_task(cancel.wait())
            try:
                done, _ = await asyncio.wait(
                    {green_task, cancel_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if cancel.is_set() or (cancel_task in done and not green.is_set()):
                    return None
                return max(0.0, time.monotonic() - started)
            finally:
                if reporter is not None:
                    reporter.cancel()
                    await asyncio.gather(reporter, return_exceptions=True)
                for task in (green_task, cancel_task):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(green_task, cancel_task, return_exceptions=True)
        finally:
            self._waiters = max(0, self._waiters - 1)
            if self._waiters == 0:
                # Detach before yielding so a new waiter cannot inherit a cancelled poll.
                task, self._task = self._task, None
                self._green_light = None
                if task is not None and not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

    async def _poll_loop(
        self,
        green_light: asyncio.Event,
        initial_delay_s: float,
        max_delay_s: float,
    ) -> None:
        delay = max(0.005, initial_delay_s)
        cap = max(delay, max_delay_s)
        number = 0
        while not green_light.is_set():
            number += 1
            self._publish(number, delay)
            await asyncio.sleep(delay)
            self._publish(number)
            try:
                if await check_online():
                    green_light.set()
                    return
            except (OSError, TimeoutError, RuntimeError) as exc:
                log.debug("network monitor probe failed: %s", exc)
            delay = min(delay * 1.5, cap)


_MONITORS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, _ConnectivityMonitor] = (
    weakref.WeakKeyDictionary()
)


def _loop_monitor() -> _ConnectivityMonitor:
    loop = asyncio.get_running_loop()
    monitor = _MONITORS.get(loop)
    if monitor is None:
        monitor = _ConnectivityMonitor()
        _MONITORS[loop] = monitor
    return monitor


def is_waiting_for_internet() -> bool:
    """Whether any coding agent or subagent on this loop is currently waiting for internet."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        log.debug("Network recovery status requested outside a running event loop")
        return False
    monitor = _MONITORS.get(loop)
    return bool(monitor is not None and monitor._waiters > 0)


async def wait_for_internet(
    cancel: asyncio.Event,
    *,
    probe: Callable[[], Awaitable[bool]] | None = None,
    initial_delay_s: float | None = None,
    max_delay_s: float | None = None,
) -> float | None:
    """Wait until internet connectivity returns, or return ``None`` if cancelled.

    When using the default probe, waits on the shared per-loop monitor so
    concurrent coding agents share one polling cadence and resume together.
    """
    if cancel.is_set():
        return None
    init_delay = INITIAL_POLL_DELAY_S if initial_delay_s is None else initial_delay_s
    max_delay = MAX_POLL_DELAY_S if max_delay_s is None else max_delay_s
    if probe is None:
        return await _loop_monitor().wait_for_online(
            cancel,
            initial_delay_s=init_delay,
            max_delay_s=max_delay,
        )
    started = time.monotonic()
    delay = max(0.005, init_delay)
    cap = max(delay, max_delay)
    while not cancel.is_set():
        with suppress(TimeoutError):
            await asyncio.wait_for(cancel.wait(), timeout=delay)
        if cancel.is_set():
            return None
        try:
            if await probe():
                return max(0.0, time.monotonic() - started)
        except (OSError, TimeoutError, RuntimeError) as exc:
            log.debug("network probe failed: %s", exc)
        delay = min(delay * 1.5, cap)
    return None


def _resume_prompt_for(user_text: str, *, started_work: bool, conversation: str | None) -> str:
    if not started_work:
        return user_text
    if conversation:
        return CONTINUE_PROMPT
    return f"{CONTINUE_PROMPT}\n\nOriginal request:\n{user_text}"


def _cancelled_outcome(outcome: _Outcome, resume: str | None) -> _Outcome:
    return _Outcome(
        "cancelled",
        None,
        outcome.usage,
        outcome.cost_usd,
        resume,
        outcome.limit,
        outcome.tool_error,
    )


def _is_recoverable_network_outcome(outcome: _Outcome) -> bool:
    if outcome.tool_error:
        return False
    if outcome.limit and outcome.limit.hit:
        return False
    return not is_non_network_error(outcome.error)


async def _wait_for_offline_recovery(
    handle: Any, outcome: _Outcome, runner: str, attempt: int
) -> bool:
    """Emit waiting notice, block until internet returns, emit resumed notice."""
    log.info(
        "agent chat %s: %s lost internet (%s); waiting for connectivity to return",
        handle.turn_id,
        runner,
        (outcome.error or "")[:160],
    )
    await handle.emit(
        make_event(
            "notice",
            {
                "kind": NETWORK_WAITING_KIND,
                "turn_id": handle.turn_id,
                "text": "Connection lost — waiting for internet to return before continuing…",
                "runner": runner,
                "attempt": attempt,
            },
        )
    )

    async def progress(number: int, deadline: int) -> None:
        await handle.emit(
            make_event(
                "network_probe",
                {
                    "turn_id": handle.turn_id,
                    "attempt": attempt,
                    "probe": number,
                    "next_check_ms": deadline,
                },
            )
        )

    elapsed = await _loop_monitor().wait_for_online(handle.cancel, on_probe=progress)
    if elapsed is None or handle.cancel.is_set():
        return False
    offline_seconds = max(1, int(round(elapsed)))
    log.info(
        "agent chat %s: internet restored after %d s; resuming %s automatically",
        handle.turn_id,
        offline_seconds,
        runner,
    )
    await handle.emit(
        make_event(
            "notice",
            {
                "kind": NETWORK_RESUMED_KIND,
                "turn_id": handle.turn_id,
                "text": "Internet connection is back — continuing automatically.",
                "runner": runner,
                "offline_seconds": offline_seconds,
            },
        )
    )
    return True


async def _wait_for_transient_retry(
    handle: Any, outcome: _Outcome, runner: str, attempt: int
) -> bool:
    """Pause briefly before retrying a transient network error while online."""
    backoff = TRANSIENT_BACKOFF_S * attempt
    log.info(
        "agent chat %s: %s hit transient network error (%s); retrying in %.0f s (%d/%d)",
        handle.turn_id,
        runner,
        (outcome.error or "")[:160],
        backoff,
        attempt,
        MAX_TRANSIENT_RETRIES,
    )
    with suppress(TimeoutError):
        await asyncio.wait_for(handle.cancel.wait(), timeout=backoff)
    return not handle.cancel.is_set()


async def continue_after_network_drop(
    handle: Any,
    outcome: _Outcome,
    runner: str,
    *,
    started_work: Callable[[], bool],
    run_again: Callable[[str, str | None], Awaitable[_Outcome]],
    user_text: str,
    resume: str | None,
) -> _Outcome:
    """Keep a coding-agent turn alive across internet drops and resume automatically.

    Works uniformly across all CLI runners (native-resume and stateless) and ACP
    runtimes. Local-model providers and remote cloud targets are skipped.
    """
    if outcome.status != "error" or handle.cancel.is_set():
        return outcome
    session = getattr(handle, "session", None)
    computer_id = str(getattr(session, "computer_id", "") or "")
    provider = str(getattr(session, "provider", "") or "")
    if is_cloud_target(computer_id) or is_local_provider(provider):
        return outcome

    current_resume = outcome.vendor_session or resume
    offline_episodes = 0
    transient_retries = 0

    while outcome.status == "error" and not handle.cancel.is_set():
        if not _is_recoverable_network_outcome(outcome):
            break

        looks_network = looks_like_network_error(outcome.error)
        online = await check_online()
        if handle.cancel.is_set():
            return _cancelled_outcome(outcome, current_resume)

        if not online:
            if offline_episodes >= MAX_OFFLINE_EPISODES:
                log.warning(
                    "agent chat %s: %s reached max offline resume episodes (%d)",
                    handle.turn_id,
                    runner,
                    MAX_OFFLINE_EPISODES,
                )
                break
            offline_episodes += 1
            transient_retries = 0
            if not await _wait_for_offline_recovery(handle, outcome, runner, offline_episodes):
                return _cancelled_outcome(outcome, current_resume)
        elif looks_network:
            if transient_retries >= MAX_TRANSIENT_RETRIES:
                log.info(
                    "agent chat %s: %s exhausted transient network retries (%d)",
                    handle.turn_id,
                    runner,
                    MAX_TRANSIENT_RETRIES,
                )
                break
            transient_retries += 1
            if not await _wait_for_transient_retry(handle, outcome, runner, transient_retries):
                return _cancelled_outcome(outcome, current_resume)
        else:
            break

        conversation = outcome.vendor_session or current_resume
        prompt = _resume_prompt_for(
            user_text,
            started_work=started_work(),
            conversation=conversation,
        )
        again = await run_again(prompt, conversation)
        outcome = outcome.merged_with(again)
        current_resume = outcome.vendor_session or current_resume

    return outcome


def brain_network_retry(handle: Any) -> Callable[[Exception, int], Awaitable[bool]]:
    """One chat turn shares its outage count, each model round has its own backoff."""
    episodes = transient = 0

    async def retry(exc: Exception, attempt: int) -> bool:
        nonlocal episodes, transient
        error = f"{type(exc).__name__}: {exc}"
        if not isinstance(exc, (ConnectionError, TimeoutError)) and not looks_like_network_error(
            error
        ):
            return False
        action, episodes, transient = await recover_api_network_error(
            handle,
            error,
            provider=handle.session.provider,
            offline_episodes=episodes,
            transient_retries=transient if attempt else 0,
            runner="brain",
        )
        if action == "cancelled":
            raise asyncio.CancelledError
        return action == "retry"

    return retry


async def recover_api_network_error(
    handle: Any,
    error: str,
    *,
    provider: str,
    offline_episodes: int,
    transient_retries: int,
    runner: str = "api",
) -> tuple[str, int, int]:
    """Handle a provider stream error in ``runner_api`` when offline or on a network blip.

    Returns ``(action, next_offline_episodes, next_transient_retries)`` where
    ``action`` is ``"retry"`` (internet is back / backoff elapsed), ``"cancelled"``
    (user hit Stop while waiting), or ``"fail"`` (not a recoverable network error).
    """
    if handle.cancel.is_set():
        return "cancelled", offline_episodes, transient_retries
    if is_local_provider(provider) or is_non_network_error(error):
        return "fail", offline_episodes, transient_retries

    looks_network = looks_like_network_error(error)
    online = await check_online()
    if handle.cancel.is_set():
        return "cancelled", offline_episodes, transient_retries

    if not online:
        if offline_episodes >= MAX_OFFLINE_EPISODES:
            return "fail", offline_episodes, transient_retries
        next_offline = offline_episodes + 1
        fake_out = _Outcome("error", error, {}, None, None)
        if not await _wait_for_offline_recovery(handle, fake_out, runner, next_offline):
            return "cancelled", next_offline, 0
        return "retry", next_offline, 0

    if looks_network and transient_retries < MAX_TRANSIENT_RETRIES:
        next_transient = transient_retries + 1
        fake_out = _Outcome("error", error, {}, None, None)
        if not await _wait_for_transient_retry(handle, fake_out, runner, next_transient):
            return "cancelled", offline_episodes, next_transient
        return "retry", offline_episodes, next_transient

    return "fail", offline_episodes, transient_retries
