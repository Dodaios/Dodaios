"""Capability- and credential-aware realtime provider resolution.

Realtime plugins are discovered through the ``jarvis.realtime`` entry-point
group. The configured provider and its explicit fallbacks are tried first,
then every other installed provider with a usable credential when the selected
provider permits implicit usage fallback. No provider name or model id controls
whether the feature is available (AP-21/AP-22).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from dodaios.core import module_health
from dodaios.core.config import get_secret_any
from dodaios.core.google_access import PROVIDER as GOOGLE_LIVE
from dodaios.core.google_access import access_mode as google_access_mode
from dodaios.core.google_access import subscription_selected
from dodaios.core.registry import list_plugins, load
from dodaios.realtime.protocol import PHONE_SURFACE, RealtimeProvider, serves_phone

log = logging.getLogger(__name__)

_GROUP = "jarvis.realtime"


def _explicit_provider_ids(cfg: Any) -> list[str]:
    """Configured primary/fallback ids, without ambient installed plugins."""
    if subscription_selected(cfg):
        return []
    realtime = getattr(getattr(cfg, "brain", None), "realtime", None)
    installed = set(list_plugins(_GROUP))
    primary_id = str(getattr(realtime, "provider", "") or "").strip()
    if primary_id:
        if primary_id not in installed:
            return []
        try:
            primary = load(_GROUP, primary_id, protocol=RealtimeProvider)
        except Exception as exc:  # noqa: BLE001  # broad-except: a broken selection stays unavailable
            log.warning("Realtime primary %s could not load (%s)", primary_id, type(exc).__name__)
            return []
        if not bool(getattr(primary, "provider_fallback_allowed", True)):
            # A pinned subscription owns its access choice even when old API
            # fallback settings remain from the user's previous voice mode.
            return [primary_id]
    ordered: list[str] = []
    for configured in (
        getattr(realtime, "provider", None),
        getattr(realtime, "fallback_provider", None),
        getattr(realtime, "fallback_provider_2", None),
    ):
        provider_id = str(configured or "").strip()
        if provider_id and provider_id in installed and provider_id not in ordered:
            ordered.append(provider_id)
    return ordered


def _configured_provider_ids(cfg: Any) -> list[str]:
    if subscription_selected(cfg):
        return []
    preferred = _explicit_provider_ids(cfg)
    installed = list_plugins(_GROUP)
    allow_ambient = realtime_implicit_usage_fallback_allowed(cfg)
    ordered: list[str] = []
    provider_ids = [*preferred, *(installed if allow_ambient else [])]
    for provider_id in provider_ids:
        value = str(provider_id or "").strip()
        if value == GOOGLE_LIVE and google_access_mode(cfg) == "subscription":
            continue
        if value and value in installed and value not in ordered:
            ordered.append(value)
    # A provider that refused the last call (plan, key, credit, busy) goes
    # last for a while, so the next call opens with one that works instead
    # of failing on the same answer first (dodaios/speech/provider_refusal).
    from dodaios.speech.provider_refusal import order_by_health

    return order_by_health(ordered)


def realtime_implicit_usage_fallback_allowed(cfg: Any) -> bool:
    """Whether the selected primary permits ambient usage-billed fallback.

    This reads a provider capability, never a provider id. An absent selection
    and successfully loaded API-backed providers retain the historical
    permissive behavior. A configured but missing/broken primary is
    fail-closed: it cannot silently spend unrelated ambient credentials.
    """
    if subscription_selected(cfg):
        return False
    realtime = getattr(getattr(cfg, "brain", None), "realtime", None)
    primary_id = str(getattr(realtime, "provider", "") or "").strip()
    if not primary_id:
        return True
    installed = list_plugins(_GROUP)
    if primary_id not in installed:
        return False
    try:
        provider_cls = load(_GROUP, primary_id, protocol=RealtimeProvider)
    except Exception as exc:  # noqa: BLE001  # broad-except: availability still degrades normally
        log.warning("Realtime primary capability probe failed for %s: %s", primary_id, exc)
        return False
    return bool(getattr(provider_cls, "implicit_usage_fallback_allowed", True))


def _provider_with_key(provider_id: str, provider_cls: Any, cfg: Any, key: str) -> Any:
    """Apply a verified native default to this instance only."""
    provider = provider_cls(api_key=key)
    if provider_id == GOOGLE_LIVE and hasattr(provider, "set_verified_live_model"):
        settings = getattr(getattr(cfg, "brain", None), "providers", {}).get(provider_id)
        if not getattr(settings, "model", ""):
            from dodaios.live.google_model_catalog import latest_google_model

            if model := latest_google_model(key):
                provider.set_verified_live_model(model)
    return provider


def _instantiate_realtime_provider(
    provider_id: str,
    provider_cls: Any,
    cfg: Any,
    explicit_ids: set[str],
    *,
    defer_external_login_probe: bool,
) -> Any | None:
    """Build one credential-ready realtime provider, or ``None`` if ineligible."""
    if not bool(getattr(provider_cls, "supports_realtime", False)):
        return None
    # Continuous-conversation adapters own a distinct session contract (and may
    # require a browser WebRTC offer prepared only for explicitly selected
    # providers). When the user has explicitly selected another provider, they
    # must never be entered as an implicit ambient fallback.
    if (
        bool(getattr(provider_cls, "continuous_conversation", False))
        and explicit_ids
        and provider_id not in explicit_ids
    ):
        return None
    credential_candidates = tuple(getattr(provider_cls, "credential_candidates", ()) or ())
    api_key = get_secret_any(credential_candidates) if credential_candidates else None
    external_kind = getattr(provider_cls, "external_credentials_kind", "")
    if external_kind == "chatgpt_oauth":
        if provider_id not in explicit_ids:
            return None
        from dodaios.live.recovery import connection_permit
        from dodaios.live.subscription_auth import SubscriptionAuth

        auth = SubscriptionAuth.from_runtime_config(cfg)
        if not defer_external_login_probe and not auth.status_snapshot()["connected"]:
            return None
        provider = provider_cls(
            credentials=auth.credentials, connection_permit=connection_permit,
        )
        provider.subscription_auth = auth
        return provider
    if api_key:
        return _provider_with_key(provider_id, provider_cls, cfg, api_key)
    external_login_ready = getattr(provider_cls, "external_login_ready", None)
    if not callable(external_login_ready) or provider_id not in explicit_ids:
        return None
    # Session construction can happen on an audio/WebSocket loop. The adapter's
    # async open_session performs the authoritative probe without blocking that
    # loop, but only for providers the user explicitly selected.
    if not defer_external_login_probe:
        try:
            ready = external_login_ready(cfg)
        except TypeError:
            ready = external_login_ready()
        if not bool(ready):
            return None
    from_runtime_config = getattr(provider_cls, "from_runtime_config", None)
    return from_runtime_config(cfg) if callable(from_runtime_config) else provider_cls()


def _identified_provider_candidates(
    cfg: Any,
    *,
    defer_external_login_probe: bool = False,
    limit: int | None = None,
) -> list[tuple[str, Any]]:
    """Instantiate every credential-ready plugin in effective fallback order.

    API providers declare ``credential_candidates`` and receive the resolved
    key. Providers backed by an external application login may instead expose
    a synchronous ``external_login_ready`` capability probe and a no-argument
    constructor. The factory never infers either path from a provider name.

    Each candidate is paired with the entry-point id it was loaded from, which
    a caller cannot recover from the instance: ``name`` is a provider-chosen
    label and may differ from the id the registry knows.

    ``limit`` stops after that many candidates, so a caller that only needs
    the provider a call would open first reads no further credentials.
    """
    candidates: list[tuple[str, Any]] = []
    explicit_ids = set(_explicit_provider_ids(cfg))
    for provider_id in _configured_provider_ids(cfg):
        try:
            provider_cls = load(_GROUP, provider_id, protocol=RealtimeProvider)
            provider = _instantiate_realtime_provider(
                provider_id,
                provider_cls,
                cfg,
                explicit_ids,
                defer_external_login_probe=defer_external_login_probe,
            )
            if provider is None:
                continue
            if not isinstance(provider, RealtimeProvider):
                log.warning(
                    "Realtime plugin %s does not satisfy the provider contract.",
                    provider_id,
                )
                continue
            candidates.append((provider_id, provider))
            if limit is not None and len(candidates) >= limit:
                break
        except Exception as exc:  # noqa: BLE001  # broad-except: broad-except: module boundary — realtime plugin
            log.warning("Realtime plugin %s is unavailable: %s", provider_id, exc)
            module_health.report_failure(f"plugin:realtime:{provider_id}", exc)
    return candidates


def _provider_candidates(
    cfg: Any,
    *,
    defer_external_login_probe: bool = False,
    limit: int | None = None,
) -> list[Any]:
    """Credential-ready provider instances in effective fallback order."""
    return [
        provider
        for _provider_id, provider in _identified_provider_candidates(
            cfg, defer_external_login_probe=defer_external_login_probe, limit=limit
        )
    ]


def _resolve_realtime_provider(cfg: Any) -> Any:
    """Compatibility helper returning the first credential-ready provider."""
    candidates = _provider_candidates(cfg, limit=1)
    return candidates[0] if candidates else None


def realtime_available_provider(cfg: Any) -> str | None:
    """Return the first credential-ready provider id without opening a socket."""
    if subscription_selected(cfg):
        from dodaios.core.google_access import client_path

        return GOOGLE_LIVE if client_path() else None
    provider = _resolve_realtime_provider(cfg)
    return str(getattr(provider, "name", "") or "") or None


def realtime_requires_webrtc_offer(cfg: Any) -> bool:
    """Whether any eligible realtime fallback needs browser SDP signaling.

    This is an adapter capability, never a provider-id check. The offer must be
    prepared before audio starts because an API primary can fail into an
    explicitly configured subscription fallback during the same handshake.
    """
    # Browser SDP preparation is allowed only for an explicitly selected
    # primary/fallback. Installed-but-unselected external-login plugins are
    # neither a billing fallback nor a reason to negotiate WebRTC.
    for provider_id in _explicit_provider_ids(cfg):
        try:
            provider_cls = load(_GROUP, provider_id, protocol=RealtimeProvider)
        except Exception as exc:  # noqa: BLE001  # broad-except: one broken plugin is skipped
            log.warning("Realtime WebRTC capability probe failed for %s: %s", provider_id, exc)
            continue
        if bool(getattr(provider_cls, "supports_realtime", False)) and bool(
            getattr(provider_cls, "requires_webrtc_offer", False)
        ):
            return True
    return False


def realtime_handshake_budget_s(cfg: Any) -> float:
    """Longest handshake any eligible realtime provider declares it needs.

    A capability read, never a provider-id check (AP-21). ``RealtimeVoiceSession``
    stretches its own handshake deadline to the largest declared budget; a
    SURFACE that gives up earlier throws that away, which is exactly what made
    cold subscription calls unreachable from the browser: the transport is
    allowed 45 s and documents 15-25 s cold starts, while the browser client
    called the attempt dead after 20 s.

    Returns the effective ceiling — never below the shared default — so a
    caller can use the value directly as a timeout budget.

    The budget is read off the INSTANCE the factory would actually open with
    whenever there is one, because a provider may declare it as a ``property``
    whose value depends on its own configuration (a self-hosted card asks for
    more time when it is allowed to revive its server). Reading such a
    declaration off the class yields the descriptor object, not a number.
    Every read stays inside the per-provider guard: one plugin that raises
    must cost only its own budget, never the whole probe — a probe that dies
    leaves the surface on its historical floor while the transport is still
    legitimately negotiating.
    """
    declared = [12.0]
    provider_ids = _configured_provider_ids(cfg)
    explicit_ids = set(_explicit_provider_ids(cfg))
    loaded: list[tuple[str, Any]] = []
    property_candidates = False
    for provider_id in provider_ids:
        try:
            provider_cls = load(_GROUP, provider_id, protocol=RealtimeProvider)
            if not bool(getattr(provider_cls, "supports_realtime", False)):
                continue
            # Unselected continuous-conversation adapters are never instantiated
            # as ambient fallbacks when another primary is selected, so their
            # handshake budget does not apply.
            if (
                bool(getattr(provider_cls, "continuous_conversation", False))
                and explicit_ids
                and provider_id not in explicit_ids
            ):
                continue
            loaded.append((provider_id, provider_cls))
            raw_budget = getattr(provider_cls, "handshake_budget_s", 0.0)
            if isinstance(raw_budget, property):
                # Only providers that _identified_provider_candidates could
                # actually instantiate (explicitly selected or keyed) need an
                # instance lookup. Avoids keyring fan-out for unselected local
                # plugins when a cloud live provider is active.
                has_keys = bool(getattr(provider_cls, "credential_candidates", ()) or ())
                if has_keys or provider_id in explicit_ids:
                    property_candidates = True
        except Exception as exc:  # noqa: BLE001  # broad-except: one broken plugin is skipped
            log.warning("Realtime handshake-budget probe failed for %s: %s", provider_id, exc)

    instances: dict[str, Any] = {}
    if property_candidates:
        try:
            instances = dict(
                _identified_provider_candidates(cfg, defer_external_login_probe=True)
            )
        except Exception as exc:  # noqa: BLE001  # broad-except: class-level reads still work
            log.warning("Realtime handshake-budget candidate build failed: %s", exc)

    for provider_id, provider_cls in loaded:
        try:
            source = instances.get(provider_id, provider_cls)
            budget = getattr(source, "handshake_budget_s", 0.0)
            if isinstance(budget, property):
                # A class-level read of a per-instance declaration. The plugin
                # was NOT instantiated above, i.e. it holds no credential and no
                # explicit selection this session could open with — so it has
                # no handshake to stretch the budget for. Skipping is the
                # correct answer, not a failure (live 2026-08-17: the installed
                # but unselected local card logged this ~10x per voice call).
                continue
            declared.append(float(budget or 0.0))
        except Exception as exc:  # noqa: BLE001  # broad-except: one broken plugin is skipped
            log.warning("Realtime handshake-budget probe failed for %s: %s", provider_id, exc)
    return max(declared)


def _warm_session_imports(provider: Any) -> None:
    """Import the selected host adapter without constructing a session.

    Cold orchestration imports can exceed a second. They belong in the gated
    warm worker, not on the audio WebSocket loop after the user says the wake
    word. Credentials, ledgers, tool catalogs and connections stay call-owned.
    """
    import importlib
    import time

    if getattr(provider, "client_managed_delegation", False):
        module = "dodaios.live.subscription"
    elif getattr(provider, "native_tool_orchestration", False):
        module = "dodaios.live.native"
    elif getattr(provider, "continuous_conversation", False):
        module = "dodaios.live.session"
    else:
        return
    started = time.monotonic()
    importlib.import_module(module)
    log.info("Realtime local session imports ready in %.1f ms.",
             (time.monotonic() - started) * 1000)


async def realtime_warm_selected_transports(cfg: Any) -> None:
    """Pre-open the primary transport and only explicitly safe fallbacks.

    A capability probe, never a provider-id check (AP-21): a provider that
    declares no ``warm_transport`` is simply skipped. The primary is always
    eligible. A fallback must additionally declare
    ``eager_warm_as_fallback=True``: preloading multiple native model stacks can
    oversubscribe shared GPU/RAM even though only one call transport is used.
    An installed-but-unselected plugin must never spawn a process or touch a
    credential on its own.

    Warming exists because the Codex subscription adapter otherwise spawns its
    app-server and verifies the account INSIDE the first call's handshake
    (~1.5 s of 3.0 s, measured 2026-08-02). One broken plugin never stops the
    others, and no failure here reaches the caller.
    """
    # Selection itself loads the primary's capability class and may scan entry
    # points. Keep that first import off the shared WebSocket loop as well.
    selected = await asyncio.to_thread(_explicit_provider_ids, cfg)
    for position, provider_id in enumerate(selected):
        try:
            # Importing a provider plugin is synchronous module work (189 ms
            # warm for openai-live, seconds on a cold boot disk); this runs as
            # a boot task on the shared loop, so the import goes to a thread.
            provider_cls = await asyncio.to_thread(
                load, _GROUP, provider_id, protocol=RealtimeProvider
            )
            if position > 0 and not bool(
                getattr(provider_cls, "eager_warm_as_fallback", False)
            ):
                log.debug(
                    "Realtime fallback warm skipped for %s: provider did not "
                    "declare eager_warm_as_fallback.",
                    provider_id,
                )
                continue
            if position == 0:
                await asyncio.to_thread(_warm_session_imports, provider_cls)
            warm = getattr(provider_cls, "warm_transport", None)
            if callable(warm):
                await warm(cfg)
            if position == 0:
                from dodaios.live.model_freshness import warm_models

                await warm_models(cfg, provider_cls)
        except Exception as exc:  # noqa: BLE001  # broad-except: one broken plugin is skipped
            log.warning(
                "Realtime transport warm failed for %s: %s", provider_id, exc
            )


async def realtime_prespawn_transports(cfg: Any) -> None:
    """Prestart the selected primary and only explicitly lightweight fallbacks.

    Runs BEFORE the warm worker's gates on purpose: the transport that
    declares this capability today is the managed local server, whose models
    load 45-90 s in a SEPARATE process — the earlier that spawn fires, the
    earlier the first call can connect, and nothing on the boot path ever
    waits for it. The spawned process still loads models and consumes memory,
    so fallback prestart follows the same opt-in as eager warming. A capability
    probe, never a provider-id check (AP-21); an installed-but-unselected
    plugin must never spawn a process on its own. Best-effort by contract —
    one broken plugin never stops the others and no failure reaches the
    caller.
    """
    for position, provider_id in enumerate(_explicit_provider_ids(cfg)):
        try:
            # Off the loop for the same reason as the warm above.
            provider_cls = await asyncio.to_thread(
                load, _GROUP, provider_id, protocol=RealtimeProvider
            )
            if position > 0 and not bool(
                getattr(provider_cls, "eager_warm_as_fallback", False)
            ):
                continue
            prespawn = getattr(provider_cls, "prespawn_transport", None)
            if callable(prespawn):
                await prespawn(cfg)
        except Exception as exc:  # noqa: BLE001  # broad-except: one broken plugin is skipped
            log.warning(
                "Realtime transport prespawn failed for %s: %s", provider_id, exc
            )


#: The ChatGPT plan is its own quota pool, not metered platform usage. It is a
#: DISTINCT family from ``openai``: a 429 on one says nothing about the other.
_CHATGPT_SUBSCRIPTION_FAMILY = "openai-chatgpt-subscription"


def _provider_family(provider_id: str) -> str:
    """Credential/quota family of a provider id (AP-22 diagnostics only)."""
    pid = (provider_id or "").strip().lower()
    aliases = {
        "codex": "openai",
        "openai-api": "openai",
        "openai-realtime": "openai",
        "antigravity": "gemini",
        "gemini-live": "gemini",
        "google": "gemini",
        "claude-api": "anthropic",
        "claude-code": "anthropic",
    }
    return aliases.get(pid, pid.split("-")[0])


def _brain_credential_family(provider_id: str) -> str:
    """Family a configured BRAIN id will actually bill against.

    ``codex`` is two products behind one id: with an OpenAI API key it is
    metered platform usage (family ``openai``); WITHOUT one it runs on the
    user's ChatGPT plan — the same account and the same quota the subscription
    realtime voice uses. Reporting ``openai`` for both is why a Codex brain
    sitting behind a Codex subscription voice never raised the AP-22 warning,
    even though that is the single configuration where one 429 takes down the
    voice and every action it delegates at the same moment.
    """
    family = _provider_family(provider_id)
    if family != "openai" or (provider_id or "").strip().lower() != "codex":
        return family
    from dodaios.core.config import PROVIDER_SECRET_CANDIDATES  # noqa: PLC0415

    candidates = tuple(PROVIDER_SECRET_CANDIDATES.get("codex", ()) or ())
    if candidates and get_secret_any(candidates):
        return "openai"
    return _CHATGPT_SUBSCRIPTION_FAMILY


def _warn_on_same_family_delegate_chain(
    cfg: Any,
    realtime_provider: str,
    *,
    credential_family: str | None = None,
) -> None:
    """AP-22 visibility: one quota hit must not kill realtime AND the brain.

    When every configured brain provider resolves to the realtime provider's
    own credential family, a single 429/402 after turn one takes down BOTH
    tiers at once — the provider-down half of the Mac 2026-07-18 self-talk
    loop (BUG-089). Log-only by design: chain resolution stays key-aware and
    realtime-scoped (strict mode separation), so the durable fix is a key of
    another family, added in-app.
    """
    try:
        realtime_family = str(credential_family or "").strip().lower()
        if not realtime_family:
            realtime_family = _provider_family(realtime_provider)
        brain_cfg = getattr(cfg, "brain", None)
        chain = [
            entry
            for entry in (
                str(value or "").strip()
                for value in (
                    getattr(brain_cfg, "primary", None),
                    getattr(brain_cfg, "deep_brain", None),
                    getattr(brain_cfg, "routing_provider", None),
                    getattr(brain_cfg, "local_fallback", None),
                )
            )
            if entry
        ]
        if not realtime_family or not chain:
            return
        if all(_brain_credential_family(entry) == realtime_family for entry in chain):
            log.warning(
                "AP-22: the realtime provider %r and EVERY configured brain "
                "provider (%s) share the %r credential family — one quota or "
                "auth failure silences both tiers at once. Add an API key of "
                "a different family in the API-Keys view to give the "
                "delegate chain a cross-family fallback.",
                realtime_provider,
                ", ".join(sorted(set(chain))),
                realtime_family,
            )
    except Exception:  # noqa: BLE001  # broad-except: diagnostics must never block the build
        log.debug("Realtime credential-family diagnostics failed.", exc_info=True)


def realtime_webrtc_start_event_required(cfg: Any) -> bool:
    """Select the media readiness contract without starting a provider session."""
    for provider_id in _explicit_provider_ids(cfg)[:1]:
        try:
            provider = load(_GROUP, provider_id, protocol=RealtimeProvider)
            return bool(getattr(provider, "webrtc_start_event_required", True))
        except Exception:
            log.warning("WebRTC readiness capability unavailable", exc_info=True)
    return True


def _provider_uses_browser_audio(provider: Any, desktop_renderer: str | None) -> bool:
    if not bool(getattr(provider, "browser_audio", False)):
        return False
    renderer = str(desktop_renderer or "").strip()
    unsupported_renderers = getattr(provider, "browser_audio_unsupported_renderers", ())
    return not renderer or renderer not in unsupported_renderers


def realtime_browser_audio(cfg: Any, *, desktop_renderer: str | None = None) -> bool:
    """Whether the engine a call would open needs browser echo-cancelled audio.

    A pinned primary answers for itself. Without a pin the call opens on the
    first credential-ready provider in effective order — the one
    ``build_realtime_session`` builds and ``/api/settings/voice-mode``
    reports as ``active_provider`` — so that provider's capability decides.
    Reading the pin alone answered ``False`` for an automatically chosen
    browser-audio provider such as Gemini Live: the desktop then ran that call
    on the half-duplex native path and every surface reported the wrong
    transport (follow-up to issue #399).

    The unpinned answer reads credentials, so callers keep it off the voice
    and request loops. ``desktop_renderer`` is supplied only by the embedded
    desktop surface; remote browsers leave it unset. Providers may disable
    browser audio for a specific embedded renderer when that renderer cannot
    sustain its browser-audio path.
    """
    if cfg is None:
        return False
    for provider_id in _explicit_provider_ids(cfg)[:1]:
        try:
            provider = load(_GROUP, provider_id, protocol=RealtimeProvider)
            return _provider_uses_browser_audio(provider, desktop_renderer)
        except Exception:
            log.warning("Browser audio capability unavailable", exc_info=True)
            return False
    # The same candidate order the session builder uses, including its refusal
    # to fall back ambiently behind a pin that is missing or does not load.
    candidates = _identified_provider_candidates(cfg, defer_external_login_probe=True, limit=1)
    if not candidates:
        return False
    return _provider_uses_browser_audio(candidates[0][1], desktop_renderer)


def realtime_phone_ready(cfg: Any) -> bool:
    """Whether a phone call could open a realtime session under ``cfg``.

    The same selection ``build_realtime_session`` makes for the phone surface,
    without opening a socket. It reads credentials, so callers keep it off the
    event loop.
    """
    try:
        candidates = _provider_candidates(cfg, defer_external_login_probe=True)
    except Exception:  # noqa: BLE001  # broad-except: a failed probe means no call can open
        log.warning("Realtime phone readiness probe failed", exc_info=True)
        return False
    return any(serves_phone(provider) for provider in candidates)


def build_realtime_session(
    *,
    cfg: Any,
    bus: Any,
    session_id: str,
    send_binary: Any,
    send_json: Any,
    half_duplex: bool = False,
    surface: str = "browser",
    brain: Any = None,
    call_brief: str = "",
):
    """Build a transport-neutral realtime session wrapper.

    Returns ``None`` when no realtime provider can hold this call; the caller
    then ends it with an honest error. Actual socket handshakes happen lazily
    on ``audio_start`` and the wrapper tries every candidate in order before
    failing.

    ``surface="phone"`` keeps only providers that take PCM themselves
    (:func:`serves_phone`). ``call_brief`` is what the model has to know about
    the call it is in (who is on the line, why it was placed); it joins the
    session instructions.
    """
    try:
        if surface == PHONE_SURFACE:
            providers = _provider_candidates(cfg, defer_external_login_probe=True)
            providers = [provider for provider in providers if serves_phone(provider)]
        else:
            # Live sessions (subscription, native, continuous) only ever open
            # providers[0]. Stopping at limit=1 avoids loading fallback plugins
            # and running extra OS keyring probes on the call-connect path.
            providers = _provider_candidates(cfg, defer_external_login_probe=True, limit=1)
        if not providers:
            log.info(
                "Realtime voice has no credential-ready provider for the %s surface.", surface
            )
            return None
        primary_provider = providers[0]
        if getattr(primary_provider, "continuous_conversation", False):
            import copy

            from dodaios.core.live_config import LiveConfig
            from dodaios.live.model_freshness import session_profile

            # Freeze one profile before either transport constructs tools.
            # Provider-only switches must use the corresponding billing mode.
            profile = getattr(cfg, "live", None)
            if isinstance(profile, LiveConfig):
                cfg = copy.copy(cfg)
                managed = getattr(primary_provider, "client_managed_delegation", False)
                mode = "chatgpt_subscription" if managed else "api_key"
                cfg.live = session_profile(
                    profile.model_copy(update={"auth_mode": mode}),
                    key=getattr(primary_provider, "_api_key", ""),
                    auth=getattr(primary_provider, "subscription_auth", None),
                )
        if getattr(primary_provider, "client_managed_delegation", False):
            from dodaios.live.subscription import SubscriptionLiveVoiceSession

            return SubscriptionLiveVoiceSession(
                session_id=session_id, send_binary=send_binary, send_json=send_json,
                providers=providers, config=cfg, bus=bus, brain=brain, surface=surface,
                call_brief=call_brief,
            )
        if getattr(primary_provider, "native_tool_orchestration", False):
            from dodaios.live.native import NativeLiveVoiceSession

            return NativeLiveVoiceSession(
                session_id=session_id, send_binary=send_binary, send_json=send_json,
                providers=providers, config=cfg, bus=bus, brain=brain, surface=surface,
                call_brief=call_brief,
            )
        if getattr(primary_provider, "continuous_conversation", False):
            from dodaios.live.session import LiveVoiceSession

            return LiveVoiceSession(
                session_id=session_id, send_binary=send_binary, send_json=send_json,
                providers=providers, config=cfg, bus=bus, brain=brain, surface=surface,
                call_brief=call_brief,
            )
        if surface != PHONE_SURFACE:
            providers = _provider_candidates(cfg, defer_external_login_probe=True) or providers
            primary_provider = providers[0]
        _warn_on_same_family_delegate_chain(
            cfg,
            str(getattr(primary_provider, "name", "") or ""),
            credential_family=str(
                getattr(primary_provider, "credential_family", "") or ""
            ),
        )

        from dodaios.live.session import LiveVoiceSession

        return LiveVoiceSession(
            session_id=session_id,
            send_binary=send_binary,
            send_json=send_json,
            providers=providers,
            config=cfg,
            bus=bus,
            brain=brain,
            surface=surface,
            call_brief=call_brief,
        )
    except Exception as exc:  # noqa: BLE001  # broad-except: an unbuildable stack ends the call honestly
        log.warning("Realtime session build failed: %s", exc)
        return None


__all__ = [
    "PHONE_SURFACE",
    "build_realtime_session",
    "realtime_available_provider",
    "realtime_handshake_budget_s",
    "realtime_implicit_usage_fallback_allowed",
    "realtime_phone_ready",
    "realtime_prespawn_transports",
    "realtime_requires_webrtc_offer",
    "serves_phone",
]
