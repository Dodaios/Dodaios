"""Speculative browser-auth pre-warming so Connect opens the browser in milliseconds.

When the user opens Plugins, hovers/focuses a plugin, or sees a Connect card,
the frontend calls ``POST /api/marketplace/plugins/connect/prepare-batch`` or
``POST /api/marketplace/plugins/{id}/connect/prepare``. This module runs remote
start work (DCR discovery + registration + loopback bind, or device-code
request) ahead of time under bounded concurrency and parks the ready
``(spec, handler, session)`` for up to 90 seconds (bounded to 16 entries,
cancelling evicted/expired sessions cleanly).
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
_MAX_PREPARED_DCR_FLOWS = 16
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


class _PreparedDcrEntry:
    __slots__ = ("expires_at", "handler", "session", "spec")

    def __init__(self, spec: Any, handler: Any, session: Any, expires_at: float) -> None:
        self.spec = spec
        self.handler = handler
        self.session = session
        self.expires_at = expires_at


_PREPARED_DCR: dict[str, _PreparedDcrEntry] = {}
_PREPARING_DCR_TASKS: dict[str, asyncio.Task[_PreparedDcrEntry | None]] = {}


async def _cancel_prepared_entry(entry: _PreparedDcrEntry) -> None:
    cancel = getattr(entry.handler, "cancel", None)
    if not callable(cancel):
        return
    try:
        await cancel(entry.session)
    except Exception as exc:  # noqa: BLE001  # broad-except: best-effort cleanup of speculative session
        log.debug("prepared auth cleanup failed (%s)", type(exc).__name__)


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


async def clear_prepared_dcr_flows() -> None:
    """Cancel and clear all speculatively prepared browser-auth flows."""
    tasks = list(_PREPARING_DCR_TASKS.values())
    _PREPARING_DCR_TASKS.clear()
    for task in tasks:
        task.cancel()
    entries = list(_PREPARED_DCR.values())
    _PREPARED_DCR.clear()
    for entry in entries:
        await _cancel_prepared_entry(entry)


async def take_prepared_dcr_flow(
    plugin_id: str, *, has_body: bool = False
) -> tuple[Any, Any, Any] | None:
    """Return and consume a ready (or in-flight) prepared flow, if any."""
    if has_body:
        return None
    now = time.monotonic()
    entry = _PREPARED_DCR.pop(plugin_id, None)
    if entry is not None:
        if entry.expires_at > now:
            return entry.spec, entry.handler, entry.session
        await _cancel_prepared_entry(entry)
    inflight = _PREPARING_DCR_TASKS.get(plugin_id)
    if inflight is not None:
        try:
            await inflight
        except asyncio.CancelledError:
            log.debug("in-flight auth prepare for %s was cancelled", plugin_id)
            return None
        except Exception as exc:  # noqa: BLE001  # broad-except: fall back to fresh start if speculative prepare failed
            log.debug("in-flight auth prepare for %s failed (%s)", plugin_id, type(exc).__name__)
            return None
        entry = _PREPARED_DCR.pop(plugin_id, None)
        if entry is not None:
            if entry.expires_at > time.monotonic():
                return entry.spec, entry.handler, entry.session
            await _cancel_prepared_entry(entry)
    return None


def build_prewarm_handler(
    plugin_id: str,
    spec: Any,
    build_dcr_handler: Callable[[str, Any], Any],
    *,
    device_handler_cls: Any = DeviceFlowHandler,
) -> Any | None:
    """Build the auth handler to pre-warm for ``spec``, or ``None`` if instant/unsupported."""
    auth = getattr(spec, "auth", None)
    if isinstance(auth, HostedMcpOAuthDcrAuth):
        return build_dcr_handler(plugin_id, auth)
    if isinstance(auth, OAuthDeviceFlowAuth):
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
    existing = _PREPARED_DCR.get(plugin_id)
    if existing is not None and existing.expires_at > time.monotonic():
        return True
    if plugin_id in _PREPARING_DCR_TASKS:
        return True

    auth = spec.auth

    async def _run() -> _PreparedDcrEntry | None:
        async with _prepare_semaphore():
            handler = build_handler(plugin_id, auth)
            if handler is None:
                return None
            try:
                session = await handler.start(spec)
            except Exception as exc:  # noqa: BLE001  # broad-except: speculative pre-warm must not fail the UI
                log.debug("plugin %s connect/prepare skipped (%s)", plugin_id, type(exc).__name__)
                return None
        ttl = _prepared_ttl(session)
        if ttl <= 0:
            await _cancel_prepared_entry(_PreparedDcrEntry(spec, handler, session, 0.0))
            return None
        entry = _PreparedDcrEntry(
            spec=spec,
            handler=handler,
            session=session,
            expires_at=time.monotonic() + ttl,
        )
        old = _PREPARED_DCR.pop(plugin_id, None)
        if old is not None:
            await _cancel_prepared_entry(old)
        _PREPARED_DCR[plugin_id] = entry
        await _prune_prepared_dcr()
        return entry

    def _on_prepare_done(_task: asyncio.Task[_PreparedDcrEntry | None]) -> None:
        _PREPARING_DCR_TASKS.pop(plugin_id, None)

    task = asyncio.create_task(_run(), name=f"oauth-prepare:{plugin_id}")
    _PREPARING_DCR_TASKS[plugin_id] = task
    task.add_done_callback(_on_prepare_done)
    return True


async def prepare_batch_flows(
    plugin_ids: list[str],
    catalog: Any,
    build_dcr_handler: Callable[[str, Any], Any],
    *,
    device_handler_cls: Any = DeviceFlowHandler,
    max_batch: int = 24,
) -> int:
    """Queue speculative pre-warms for a batch of plugin ids, returning count queued."""
    queued = 0
    seen: set[str] = set()
    for raw_id in plugin_ids[:max_batch]:
        plugin_id = str(raw_id).strip()
        if not plugin_id or plugin_id in seen:
            continue
        seen.add(plugin_id)
        spec = catalog.by_id(plugin_id)
        if spec is None:
            continue
        handler = build_prewarm_handler(
            plugin_id, spec, build_dcr_handler, device_handler_cls=device_handler_cls
        )
        if handler is None:
            continue
        await prepare_dcr_flow(
            plugin_id,
            spec,
            lambda _pid, _auth, bound=handler: bound,
        )
        queued += 1
    return queued
