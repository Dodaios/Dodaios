"""What the assistant knows and where it goes: one overview for the Privacy page.

Reads what is already configured and connected; decides nothing. Every block
is best effort: a part that cannot be read (no vault, no catalog) is reported
as absent, never as an error, so the page always paints.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

log = logging.getLogger(__name__)

_ACCOUNTS_CACHE_LOCK = threading.Lock()
_ACCOUNTS_CACHE: tuple[tuple[Any, ...], float, list[dict[str, Any]]] | None = None
_ACCOUNTS_TTL_S = 15.0

#: Roles whose provider the overview names, with the config path that holds it.
ROLES: tuple[tuple[str, str], ...] = (
    ("brain", "brain.primary"),
    ("realtime", "brain.realtime.provider"),
    ("tts", "tts.provider"),
    ("stt", "stt.provider"),
    ("learning", "memory.learning.provider"),
)
_FALLBACKS: tuple[str, ...] = ("fallback_provider", "fallback_provider_2")
#: What takes over or takes part in a role by itself; named when it leaves the computer.
_ALSO: dict[str, tuple[str, ...]] = {
    "brain": (
        "brain.deep_brain",
        "brain.tool_model.provider",
        "brain.worker.provider",
        *(f"brain.{t}.{s}" for t in ("router", "tool_model", "worker") for s in _FALLBACKS),
    ),
    "realtime": tuple(f"brain.realtime.{slot}" for slot in _FALLBACKS),
    "tts": ("tts.fallback",),
    "stt": ("stt.fallback",),
}


def _get(obj: Any, dotted: str) -> Any:
    node = obj
    for part in dotted.split("."):
        if node is None:
            return None
        node = getattr(node, part, None)
    return node


def is_local_provider(provider_id: str) -> bool:
    """Whether a provider runs on this machine (spec-derived, plus the obvious names)."""
    pid = (provider_id or "").strip().lower()
    if not pid:
        return False
    try:
        from dodaios.brain.app_control import LOCAL_PROVIDERS

        if pid in LOCAL_PROVIDERS:
            return True
    except Exception:  # noqa: BLE001 — without the catalog the name decides
        log.debug("privacy overview: provider catalog unavailable", exc_info=True)
    return any(
        marker in pid
        for marker in ("local", "ollama", "whisper", "piper", "kokoro", "vosk", "sherpa", "coqui")
    )


def _models_on(cfg: Any, provider_id: str) -> list[str]:
    """Every model the setup names for this provider: its own, and one a tier pins."""
    own = (_get(cfg, "brain.providers") or {}).get(provider_id)
    models = [getattr(own, name, None) for name in ("model", "deep_model", "tool_model")]
    for tier in ("router", "tool_model", "worker"):
        for nth in ("{}", "fallback_{}", "fallback_{}_2"):
            if _get(cfg, f"brain.{tier}.{nth.format('provider')}") == provider_id:
                models.append(_get(cfg, f"brain.{tier}.{nth.format('model')}"))
    if _get(cfg, "brain.local_fallback") == provider_id:
        models.append(_get(cfg, "brain.local_fallback_model"))
    return [model for model in models if isinstance(model, str)]


def _stays_here(cfg: Any, provider_id: str) -> bool:
    """Whether a role on this provider sends nothing to another machine.

    A local kind of provider can be pointed at a server elsewhere, and a local
    server can hand a ``-cloud`` model on. A setup nobody can read counts as
    leaving: the page must not promise more than it knows.
    """
    if not is_local_provider(provider_id):
        return False
    try:
        from dodaios.brain.app_control import get_spec
        from dodaios.brain.ollama_inventory import is_cloud_reference
        from dodaios.brain.ollama_runtime import host_kind
        from dodaios.core.config import resolve_provider_endpoint
        from dodaios.core.ollama_endpoint import default_server_root

        spec = get_spec(provider_id)
        if spec is None or not spec.supports_base_url:
            return True
        default = default_server_root() if provider_id == "ollama" else spec.default_base_url
        endpoint = resolve_provider_endpoint(
            provider_id, vendor_default_base_url=default, config=cfg
        )
        if endpoint.base_url and host_kind(endpoint.base_url) != "local":
            return False
        return not any(map(is_cloud_reference, _models_on(cfg, provider_id)))
    except Exception:  # broad-except: unknown is reported as leaving, never as local
        log.warning("privacy overview: no endpoint for %s", provider_id, exc_info=True)
        return False


def _provider_label(provider_id: str) -> str:
    try:
        from dodaios.brain.app_control import get_spec

        spec = get_spec(provider_id)
        label = getattr(spec, "label", None)
        if isinstance(label, str) and label.strip():
            return label
    except Exception:  # noqa: BLE001 — the id is a fine label
        log.debug("privacy overview: no spec for %s", provider_id, exc_info=True)
    return provider_id


def _row(role: str, provider: str, *, local: bool) -> dict[str, Any]:
    return {
        "role": role,
        "provider": provider,
        "label": _provider_label(provider),
        "local": local,
    }


def _next_in_line(cfg: Any, provider: str) -> list[str]:
    """Who gets the question when a local main brain does not answer."""
    try:
        from dodaios.brain.resolver import fallback_families

        return fallback_families(cfg, provider)
    except Exception:  # broad-except: a half-read setup still lists what it names itself
        log.warning("privacy overview: no fallback chain for %s", provider, exc_info=True)
        return []


def providers_in_use(cfg: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for role, path in ROLES:
        provider = _get(cfg, path)
        if not isinstance(provider, str) or not provider.strip():
            continue
        provider = provider.strip()
        local = _stays_here(cfg, provider)
        out.append(_row(role, provider, local=local))
        named = {"", "auto", provider}  # "auto" never leaves a local one
        spares = [str(_get(cfg, slot) or "").strip() for slot in _ALSO.get(role, ())]
        if role == "brain" and local:
            spares += _next_in_line(cfg, provider)
        for spare in spares:
            if spare not in named and not _stays_here(cfg, spare):
                out.append(_row(role, spare, local=False))
            named.add(spare)
    return out


def connected_accounts() -> list[dict[str, Any]]:
    """Connected connectors (mail, calendar, chat apps) from the marketplace token store."""
    global _ACCOUNTS_CACHE
    try:
        from dodaios.core.config import secret_generation
        from dodaios.marketplace.catalog_data import load_catalog
        from dodaios.marketplace.plugin_status import plugin_status_meta
        from dodaios.marketplace.token_store import TokenStore
    except Exception:  # noqa: BLE001 — no marketplace, no accounts to list
        log.debug("privacy overview: marketplace unavailable", exc_info=True)
        return []
    out: list[dict[str, Any]] = []
    try:
        catalog = load_catalog()
        store = TokenStore()
        cacheable = (
            getattr(TokenStore, "__module__", "") == "dodaios.core.plugin_token_store"
            and getattr(plugin_status_meta, "__module__", "") == "dodaios.marketplace.plugin_status"
            and store.shared_credentials
        )
        cache_key = (secret_generation(), id(catalog)) if cacheable else None
        now = time.monotonic()
        if cache_key is not None:
            with _ACCOUNTS_CACHE_LOCK:
                if (
                    _ACCOUNTS_CACHE is not None
                    and _ACCOUNTS_CACHE[0] == cache_key
                    and now - _ACCOUNTS_CACHE[1] < _ACCOUNTS_TTL_S
                ):
                    return [dict(row) for row in _ACCOUNTS_CACHE[2]]
        for spec in catalog.plugins:
            meta = plugin_status_meta(spec.id, store)
            if meta.status not in ("connected", "needs_reauth"):
                continue
            out.append(
                {
                    "id": spec.id,
                    "label": getattr(spec, "name", None) or spec.id,
                    "category": str(getattr(spec, "category", "") or ""),
                    "status": meta.status,
                }
            )
        if cache_key is not None:
            with _ACCOUNTS_CACHE_LOCK:
                _ACCOUNTS_CACHE = (cache_key, time.monotonic(), [dict(row) for row in out])
    except Exception:  # noqa: BLE001 — a half-read catalog still lists what it read
        log.warning("privacy overview: could not list connected accounts", exc_info=True)
    return out


def memory_state() -> dict[str, Any]:
    try:
        from dodaios.memory.vault.runtime import active

        vault = active()
    except Exception:  # noqa: BLE001 — no vault module, no memory to report
        log.debug("privacy overview: vault unavailable", exc_info=True)
        vault = None
    if vault is None:
        return {"available": False, "count": 0, "learning_paused": False, "paused_until": None}
    count = 0
    try:
        stats = vault.stats()
        raw = stats.get("current") if isinstance(stats, dict) else None
        if raw is None and isinstance(stats, dict):
            raw = stats.get("total") or stats.get("count")
        count = int(raw or 0)
    except Exception:  # noqa: BLE001 — a count is a nicety
        log.debug("privacy overview: vault stats unavailable", exc_info=True)
    until = None
    try:
        until = vault.learning_paused_until()
    except Exception:  # noqa: BLE001 — pause state is a nicety
        log.debug("privacy overview: pause state unavailable", exc_info=True)
    return {
        "available": True,
        "count": count,
        "learning_paused": until is not None,
        "paused_until": until,
    }


def overview(cfg: Any | None = None) -> dict[str, Any]:
    if cfg is None:
        try:
            from dodaios.core.config import load_config

            cfg = load_config()
        except Exception:  # noqa: BLE001 — the page still paints with what it can read
            log.warning("privacy overview: config unavailable", exc_info=True)
            cfg = None
    providers = providers_in_use(cfg) if cfg is not None else []
    channels = []
    for name in ("telegram", "discord", "slack"):
        if bool(_get(cfg, f"integrations.{name}.enabled")):
            channels.append(name)
    return {
        "accounts": connected_accounts(),
        "memory": memory_state(),
        "providers": providers,
        "cloud": [p for p in providers if not p["local"]],
        "channels": channels,
        "screen_context": bool(_get(cfg, "screen_context.enabled")),
        "known_recipients": _known_recipient_count(),
    }


def _known_recipient_count() -> int:
    try:
        from .recipients import known_recipients

        return len(known_recipients().items())
    except Exception:  # noqa: BLE001 — a count is a nicety
        return 0


__all__ = ["ROLES", "connected_accounts", "is_local_provider", "memory_state", "overview"]
