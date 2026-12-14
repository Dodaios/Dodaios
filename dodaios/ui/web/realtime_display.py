"""Display labels for the realtime status endpoint."""

import logging

log = logging.getLogger(__name__)


def realtime_provider_display(
    cfg: object, provider_id: str | None
) -> tuple[str | None, str | None, str | None]:
    """Provider label plus model id/label for the resolved realtime provider.

    The label comes from the provider registry; the model is the pin in
    ``[brain.providers.<id>].model``, resolved to the curated catalog's default
    (always FIRST in its list) when unset — the same value an idle realtime
    session would actually connect with. Both are best-effort cosmetics: any
    failure degrades to ``None`` rather than breaking the status endpoint.
    """
    if not provider_id:
        return None, None, None
    label: str | None = None
    try:
        from dodaios.ui.web.provider_spec import get_spec

        spec = get_spec(provider_id)
        label = getattr(spec, "label", None) or None
    except Exception:  # broad-except: optional labels must not break voice status
        log.debug("Realtime provider label unavailable", exc_info=True)
        label = None
    model: str | None = None
    try:
        providers = getattr(getattr(cfg, "brain", None), "providers", None)
        pc = providers.get(provider_id) if isinstance(providers, dict) else None
        model = (getattr(pc, "model", None) or "") if pc is not None else ""
        from dodaios.core.live_config import AUTO_PAIR, LiveConfig

        profile = getattr(cfg, "live", None)
        if isinstance(profile, LiveConfig) and provider_id in (
            "openai-live", "openai-live-subscription"
        ):
            mode = "chatgpt_subscription" if provider_id.endswith("-subscription") else "api_key"
            profile = profile.model_copy(update={"auth_mode": mode})
            if profile.thinking_choice.startswith(AUTO_PAIR):
                from dodaios.i18n.catalog import t

                language = getattr(getattr(cfg, "ui", None), "language", None)
                return label, None, t("live_model.automatic", language)
            model = profile.for_session().model
        if not model:
            from dodaios.brain.model_catalog import REALTIME_MODELS

            entries = REALTIME_MODELS.get(provider_id) or ()
            model = entries[0].id if entries else ""
        model = model or None
    except Exception:  # broad-except: optional labels must not break voice status
        log.debug("Realtime provider model unavailable", exc_info=True)
        model = None
    return label, model, realtime_model_label(provider_id, model)


def realtime_model_label(provider_id: str | None, model: str | None) -> str | None:
    """Return a curated display label while preserving unknown future ids."""
    if not provider_id or not model:
        return None
    try:
        from dodaios.brain.model_catalog import REALTIME_MODELS

        for entry in REALTIME_MODELS.get(provider_id) or ():
            if entry.id == model:
                return entry.label
    except Exception:  # broad-except: optional labels must not break voice status
        log.debug("Realtime model label lookup failed", exc_info=True)
    return model
