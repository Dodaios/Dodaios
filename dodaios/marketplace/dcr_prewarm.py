"""Speculative browser-auth pre-warming so Connect opens the browser in milliseconds.

When the user hovers/focuses a Connect control or opens a plugin detail page,
the frontend calls ``POST /api/marketplace/plugins/{id}/connect/prepare``.
For disconnected built-in (``source == "seed"``) plugins whose start needs a
remote round-trip (DCR loopback discovery/registration or device-code request),
this module runs ``handler.start(spec)`` ahead of time under bounded
concurrency and parks the ready ``(spec, handler, session)`` for up to 90 seconds
(bounded to 8 entries, with automatic TTL expiry timers and shutdown cleanup).

Hosted/VPS deployments with ``[marketplace].public_callback_base_url`` skip
speculative DCR registration so the user's private callback domain is never
disclosed to third-party servers before an explicit Connect click.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any
from weakref import WeakKeyDictionary

from dodaios.marketplace.auth import DeviceFlowConfig, DeviceFlowHandler
from dodaios.marketplace.catalog import HostedMcpOAuthDcrAuth, OAuthDeviceFlowAuth

log = logging.getLogger(__name__)

_PREPARED_DCR_TTL_SECONDS = 90.0
_MAX_PREPARED_DCR_FLOWS = 8
_MAX_PENDING_PREPARE_TASKS = 8
_PREPARE_CONCURRENCY = 4
_SESSION_EXPIRY_MARGIN_SECONDS = 60.0
_LOOP_SEMAPHORES: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    WeakKeyDictionary()
)


def _prepare_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _LOOP_SEMAPHORES.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(_PREPARE_CONCURRENCY)
        _LOOP_SEMAPHORES[loop] = sem
    return sem


def _freshness_key(spec: Any) -> tuple[Any, ...]:
    """Snapshot the secret/spec version so changed OAuth clients invalidate pre-warms."""
    from dodaios.core.config import secret_generation

    auth = getattr(spec, "auth", None)
    auth_dump = (
        auth.model_dump(mode="json")
        if auth is not None and hasattr(auth, "model_dump")
        else repr(auth)
    )
    return (secret_generation(), getattr(spec, "source", None), auth_dump)


class _PreparedDcrEntry:
    __slots__ = ("expires_at", "freshness_key", "handler", "session", "spec", "timer")

    def __init__(
        self,
        spec: Any,
        handler: Any,
        session: Any,
        expires_at: float,
        freshness_key: tuple[Any, ...] | None = None,
    ) -> None:
        self.spec = spec
        self.handler = handler
        self.session = session
        self.expires_at = expires_at
        self.freshness_key = freshness_key
        self.timer: asyncio.TimerHandle | None = None

    def cancel_timer(self) -> None:
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None


_PREPARED_DCR: dict[str, _PreparedDcrEntry] = {}
_PREPARING_DCR_TASKS: dict[str, asyncio.Task[_PreparedDcrEntry | None]] = {}
_ACTIVE_PREPARE_IDS: set[str] = set()
_CLEANUP_TASKS: set[asyncio.Task[None]] = set()


async def _cancel_prepared_entry(entry: _PreparedDcrEntry) -> None:
    entry.cancel_timer()
    cancel = getattr(entry.handler, "cancel", None)
    if not callable(cancel):
        return
    try:
        res = cancel(entry.session)
        if asyncio.iscoroutine(res):
            await res
    except Exception as exc:  # noqa: BLE001  # broad-except: best-effort cleanup of speculative session
        log.debug("prepared auth cleanup failed (%s)", type(exc).__name__)


def _schedule_expire_entry(plugin_id: str, entry: _PreparedDcrEntry) -> None:
    """Auto-expire a parked entry at TTL so idle loopback sockets never linger."""
    if _PREPARED_DCR.get(plugin_id) is not entry:
        return
    _PREPARED_DCR.pop(plugin_id, None)
    entry.cancel_timer()
    try:
        task = asyncio.create_task(
            _cancel_prepared_entry(entry), name=f"oauth-expire:{plugin_id}"
        )
    except RuntimeError:
        log.debug("prepared auth expiry skipped for %s: event loop closed", plugin_id)
        return
    _CLEANUP_TASKS.add(task)
    task.add_done_callback(_CLEANUP_TASKS.discard)


async def _prune_prepared_dcr() -> None:
    now = time.monotonic()
    stale = [pid for pid, entry in _PREPARED_DCR.items() if entry.expires_at <= now]
    for pid in stale:
        entry = _PREPARED_DCR.pop(pid, None)
        if entry is not None:
            await _cancel_prepared_entry(entry)
    while len(_PREPARED_DCR) > _MAX_PREPARED_DCR_FLOWS:
        oldest_pid = next(iter(_PREPARED_DCR))
        entry = _PREPARED_DCR.pop(oldest_pid, None)
        if entry is not None:
            await _cancel_prepared_entry(entry)


async def invalidate_prepared_flow(plugin_id: str) -> None:
    """Cancel and discard any prepared or in-flight flow for ``plugin_id``."""
    task = _PREPARING_DCR_TASKS.pop(plugin_id, None)
    if task is not None:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    entry = _PREPARED_DCR.pop(plugin_id, None)
    if entry is not None:
        await _cancel_prepared_entry(entry)


async def cancel_plugin_flows(registry: Any, plugin_id: str) -> None:
    """Cancel any prior pending ``FlowRegistry`` slots for ``plugin_id``."""
    drop_for_plugin = getattr(registry, "drop_for_plugin", None)
    if not callable(drop_for_plugin):
        return
    for old_slot in drop_for_plugin(plugin_id):
        cancel = getattr(old_slot.handler, "cancel", None)
        if not callable(cancel):
            continue
        try:
            res = cancel(old_slot.session)
            if asyncio.iscoroutine(res):
                await res
        except Exception as exc:  # noqa: BLE001  # broad-except: best-effort cleanup of superseded flow
            log.debug("prior flow cleanup failed for %s (%s)", plugin_id, type(exc).__name__)


async def clear_prepared_dcr_flows() -> None:
    """Cancel and clear all speculatively prepared browser-auth flows."""
    tasks = list(_PREPARING_DCR_TASKS.values())
    _PREPARING_DCR_TASKS.clear()
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    _ACTIVE_PREPARE_IDS.clear()
    entries = list(_PREPARED_DCR.values())
    _PREPARED_DCR.clear()
    for entry in entries:
        await _cancel_prepared_entry(entry)
    if _CLEANUP_TASKS:
        await asyncio.gather(*list(_CLEANUP_TASKS), return_exceptions=True)


def _entry_usable(
    entry: _PreparedDcrEntry, expected_key: tuple[Any, ...] | None
) -> bool:
    if entry.expires_at <= time.monotonic():
        return False
    return expected_key is None or entry.freshness_key == expected_key


async def take_prepared_dcr_flow(
    plugin_id: str, *, spec: Any = None, has_body: bool = False
) -> tuple[Any, Any, Any] | None:
    """Return and consume a ready (or in-flight) prepared flow, if fresh."""
    if has_body:
        return None
    expected_key = _freshness_key(spec) if spec is not None else None
    entry = _PREPARED_DCR.pop(plugin_id, None)
    if entry is not None:
        entry.cancel_timer()
        if _entry_usable(entry, expected_key):
            return entry.spec, entry.handler, entry.session
        await _cancel_prepared_entry(entry)

    inflight = _PREPARING_DCR_TASKS.get(plugin_id)
    if inflight is not None:
        # Avoid head-of-line blocking: if the speculative task is still waiting
        # behind unrelated prepares on the semaphore, cancel it so the explicit
        # Connect click runs immediately.
        if plugin_id not in _ACTIVE_PREPARE_IDS and not inflight.done():
            _PREPARING_DCR_TASKS.pop(plugin_id, None)
            inflight.cancel()
            await asyncio.gather(inflight, return_exceptions=True)
            return None
        try:
            await asyncio.shield(inflight)
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if inflight.cancelled() and (current is None or current.cancelling() == 0):
                log.debug("in-flight auth prepare for %s was cancelled", plugin_id)
                return None
            raise
        except Exception as exc:  # noqa: BLE001  # broad-except: fall back to fresh start if speculative prepare failed
            log.debug("in-flight auth prepare for %s failed (%s)", plugin_id, type(exc).__name__)
            return None
        entry = _PREPARED_DCR.pop(plugin_id, None)
        if entry is not None:
            entry.cancel_timer()
            if _entry_usable(entry, expected_key):
                return entry.spec, entry.handler, entry.session
            await _cancel_prepared_entry(entry)
    return None


def build_device_flow_handler(
    plugin_id: str,
    auth: OAuthDeviceFlowAuth,
    *,
    device_handler_cls: Any = DeviceFlowHandler,
) -> Any | None:
    """Build a ``DeviceFlowHandler`` for ``auth`` if a non-placeholder client exists."""
    from dodaios.marketplace.connect_helpers import is_placeholder_client_id
    from dodaios.marketplace.publisher_clients import resolve_publisher_client

    client_id, _, _ = resolve_publisher_client(plugin_id, auth.client_id, None)
    if is_placeholder_client_id(client_id):
        return None
    return device_handler_cls(
        DeviceFlowConfig(
            plugin_id=plugin_id,
            device_url=auth.device_url,
            verify_url=auth.verify_url,
            token_url=auth.token_url,
            client_id=client_id,
            scopes=list(auth.scopes),
        )
    )


def build_prewarm_handler(
    plugin_id: str,
    spec: Any,
    build_dcr_handler: Callable[[str, Any], Any],
    *,
    device_handler_cls: Any = DeviceFlowHandler,
) -> Any | None:
    """Build the auth handler to speculatively pre-warm, or ``None`` if ineligible."""
    # Never speculatively contact untrusted community, uploaded, or custom-connector origins.
    if getattr(spec, "source", None) != "seed":
        return None
    # Skip plugins that are already healthy/connected; reconnect (needs_reauth) stays eligible.
    from dodaios.marketplace.plugin_status import plugin_status_meta
    from dodaios.marketplace.token_store import TokenStore

    if plugin_status_meta(plugin_id, TokenStore()).status == "connected":
        return None

    auth = getattr(spec, "auth", None)
    if isinstance(auth, HostedMcpOAuthDcrAuth):
        # On hosted/VPS installs, DCR registration sends the user's private
        # callback hostname to the third-party server; wait for an explicit click.
        from dodaios.marketplace.hosted_callback import get_public_callback_base_url

        if get_public_callback_base_url():
            return None
        return build_dcr_handler(plugin_id, auth)
    if isinstance(auth, OAuthDeviceFlowAuth):
        return build_device_flow_handler(
            plugin_id, auth, device_handler_cls=device_handler_cls
        )
    return None


def placeholder_client_detail(plugin_id: str, spec: Any, *, own_client_hint: bool) -> str:
    """Human-readable 409 detail when a browser plugin has no provisioned client yet."""
    from dodaios.marketplace.catalog import PatPasteAuth

    detail = (
        f"oauth client not configured for plugin {plugin_id!r}: no "
        "publisher-provisioned shared client is installed yet and "
        "the shipped catalog carries only a placeholder client_id. "
        "This is a provisioning task for the project, not setup "
        "work for you — see the plugin's audit entry."
    )
    if own_client_hint:
        detail += (
            " Experts can still use the dialog's 'Use your own OAuth client' "
            "section with a self-registered app, then retry."
        )
    if isinstance(getattr(spec, "fallback_auth", None), PatPasteAuth):
        detail += (
            " Meanwhile you can connect with a provider-issued token "
            "via the dialog's token fallback."
        )
    return detail


def _prepared_ttl(session: Any) -> float:
    ttl = _PREPARED_DCR_TTL_SECONDS
    expires_at_ms = getattr(session, "expires_at_ms", None)
    if isinstance(expires_at_ms, (int, float)):
        remaining = (expires_at_ms / 1000.0) - time.time() - _SESSION_EXPIRY_MARGIN_SECONDS
        ttl = min(ttl, remaining)
    return ttl


async def prepare_dcr_flow(
    plugin_id: str,
    spec: Any,
    build_handler: Callable[[str, Any], Any],
) -> bool:
    """Start a background prepare task for ``plugin_id`` if not already ready."""
    await _prune_prepared_dcr()
    freshness = _freshness_key(spec)
    existing = _PREPARED_DCR.get(plugin_id)
    if existing is not None:
        if _entry_usable(existing, freshness):
            return True
        _PREPARED_DCR.pop(plugin_id, None)
        await _cancel_prepared_entry(existing)
    if plugin_id in _PREPARING_DCR_TASKS:
        return True
    if len(_PREPARING_DCR_TASKS) >= _MAX_PENDING_PREPARE_TASKS:
        return False

    auth = spec.auth

    async def _run() -> _PreparedDcrEntry | None:
        session: Any = None
        handler: Any = None
        try:
            async with _prepare_semaphore():
                _ACTIVE_PREPARE_IDS.add(plugin_id)
                try:
                    handler = build_handler(plugin_id, auth)
                    if handler is None:
                        return None
                    try:
                        session = await handler.start(spec)
                    except Exception as exc:  # noqa: BLE001  # broad-except: speculative pre-warm must not fail the UI
                        log.debug(
                            "plugin %s connect/prepare skipped (%s)",
                            plugin_id,
                            type(exc).__name__,
                        )
                        return None
                finally:
                    _ACTIVE_PREPARE_IDS.discard(plugin_id)
            ttl = _prepared_ttl(session)
            if ttl <= 0:
                await _cancel_prepared_entry(
                    _PreparedDcrEntry(spec, handler, session, 0.0, freshness)
                )
                session = None
                return None
            entry = _PreparedDcrEntry(
                spec=spec,
                handler=handler,
                session=session,
                expires_at=time.monotonic() + ttl,
                freshness_key=freshness,
            )
            loop = asyncio.get_running_loop()
            entry.timer = loop.call_later(ttl, _schedule_expire_entry, plugin_id, entry)
            old = _PREPARED_DCR.pop(plugin_id, None)
            _PREPARED_DCR[plugin_id] = entry
            session = None  # ownership transferred to _PREPARED_DCR
            if old is not None:
                await _cancel_prepared_entry(old)
            await _prune_prepared_dcr()
            return entry
        except BaseException:  # broad-except: clean up unowned session before re-raising
            if session is not None and handler is not None:
                await _cancel_prepared_entry(
                    _PreparedDcrEntry(spec, handler, session, 0.0, freshness)
                )
            raise

    def _on_prepare_done(_task: asyncio.Task[_PreparedDcrEntry | None]) -> None:
        if _PREPARING_DCR_TASKS.get(plugin_id) is _task:
            _PREPARING_DCR_TASKS.pop(plugin_id, None)

    task = asyncio.create_task(_run(), name=f"oauth-prepare:{plugin_id}")
    _PREPARING_DCR_TASKS[plugin_id] = task
    task.add_done_callback(_on_prepare_done)
    return True

