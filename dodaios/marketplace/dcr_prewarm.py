"""Speculative DCR OAuth pre-warming so Connect opens the browser in milliseconds.

When the user hovers or opens a hosted-MCP DCR plugin in the UI, the frontend
calls ``POST /api/marketplace/plugins/{id}/connect/prepare``. This module runs
discovery + Dynamic Client Registration + loopback callback binding ahead of
time and parks the ready ``(spec, handler, session)`` for up to 90 seconds
(bounded to 4 entries, cancelling evicted/expired callback servers cleanly).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

from dodaios.marketplace.auth import HostedMcpDcrHandler

log = logging.getLogger(__name__)

_PREPARED_DCR_TTL_SECONDS = 90.0
_MAX_PREPARED_DCR_FLOWS = 4


class _PreparedDcrEntry:
    __slots__ = ("expires_at", "handler", "session", "spec")

    def __init__(
        self, spec: Any, handler: HostedMcpDcrHandler, session: Any, expires_at: float
    ) -> None:
        self.spec = spec
        self.handler = handler
        self.session = session
        self.expires_at = expires_at


_PREPARED_DCR: dict[str, _PreparedDcrEntry] = {}
_PREPARING_DCR_TASKS: dict[str, asyncio.Task[_PreparedDcrEntry | None]] = {}


async def _cancel_prepared_entry(entry: _PreparedDcrEntry) -> None:
    try:
        await entry.handler.cancel(entry.session)
    except Exception as exc:  # noqa: BLE001  # broad-except: best-effort cleanup of speculative callback server
        log.debug("prepared DCR cleanup failed (%s)", type(exc).__name__)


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
    """Cancel and clear all speculatively prepared DCR flows."""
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
) -> tuple[Any, HostedMcpDcrHandler, Any] | None:
    """Return and consume a ready (or in-flight) prepared DCR flow, if any."""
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
            log.debug("in-flight DCR prepare for %s was cancelled", plugin_id)
            return None
        except Exception as exc:  # noqa: BLE001  # broad-except: fall back to fresh start if speculative prepare failed
            log.debug("in-flight DCR prepare for %s failed (%s)", plugin_id, type(exc).__name__)
            return None
        entry = _PREPARED_DCR.pop(plugin_id, None)
        if entry is not None:
            if entry.expires_at > time.monotonic():
                return entry.spec, entry.handler, entry.session
            await _cancel_prepared_entry(entry)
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


async def prepare_dcr_flow(
    plugin_id: str,
    spec: Any,
    build_handler: Callable[[str, Any], HostedMcpDcrHandler],
) -> bool:
    """Start a background DCR prepare task for ``plugin_id`` if not already ready."""
    await _prune_prepared_dcr()
    existing = _PREPARED_DCR.get(plugin_id)
    if existing is not None and existing.expires_at > time.monotonic():
        return True
    if plugin_id in _PREPARING_DCR_TASKS:
        return True

    dcr_auth = spec.auth

    async def _run() -> _PreparedDcrEntry | None:
        handler = build_handler(plugin_id, dcr_auth)
        try:
            session = await handler.start(spec)
        except Exception as exc:  # noqa: BLE001  # broad-except: speculative hover pre-warm must not fail the UI
            log.debug("plugin %s connect/prepare skipped (%s)", plugin_id, type(exc).__name__)
            return None
        entry = _PreparedDcrEntry(
            spec=spec,
            handler=handler,
            session=session,
            expires_at=time.monotonic() + _PREPARED_DCR_TTL_SECONDS,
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
