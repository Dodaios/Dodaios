"""A provider that refused the last call is not the first one tried again."""

from __future__ import annotations

from types import SimpleNamespace

from dodaios.brain import provider_health_ledger as ledger
from dodaios.realtime import factory
from dodaios.speech import provider_refusal as pr


class _Plugin:
    supports_realtime = True
    implicit_usage_fallback_allowed = True
    provider_fallback_allowed = True


def test_configured_order_demotes_a_recently_refused_provider(monkeypatch) -> None:
    plugins = {"dead": _Plugin, "alive": _Plugin}
    monkeypatch.setattr(factory, "list_plugins", lambda _group: list(plugins))
    monkeypatch.setattr(factory, "load", lambda _group, name, protocol=None: plugins[name])
    store = ledger.ProviderHealthLedger(None)
    ledger.set_ledger(store)
    try:
        cfg = SimpleNamespace(brain=SimpleNamespace(realtime=SimpleNamespace(
            provider="dead", fallback_provider="alive", fallback_provider_2=None,
        )))
        assert factory._configured_provider_ids(cfg) == ["dead", "alive"]
        pr.remember("dead", pr.refusal_of_kind(pr.KIND_BUSY))
        assert factory._configured_provider_ids(cfg) == ["alive", "dead"]
        pr.remember("dead", pr.refusal_of_kind(pr.KIND_CREDIT))
        assert factory._configured_provider_ids(cfg) == ["alive"]
    finally:
        ledger.set_ledger(None)


def test_unselected_continuous_conversation_provider_is_never_ambient_fallback(
    monkeypatch,
) -> None:
    class _AmbientPrimary:
        supports_realtime = True
        implicit_usage_fallback_allowed = True
        credential_candidates = (("primary_key", "PRIMARY_KEY"),)

        def __init__(self, *, api_key: str) -> None:
            self.api_key = api_key

    class _ContinuousAdapter:
        supports_realtime = True
        continuous_conversation = True
        handshake_budget_s = 45.0
        credential_candidates = (("continuous_key", "CONTINUOUS_KEY"),)

        def __init__(self, *, api_key: str) -> None:
            self.api_key = api_key

    plugins = {"primary": _AmbientPrimary, "continuous": _ContinuousAdapter}
    monkeypatch.setattr(factory, "list_plugins", lambda _group: list(plugins))
    monkeypatch.setattr(factory, "load", lambda _group, name, protocol=None: plugins[name])
    monkeypatch.setattr(
        factory,
        "get_secret_any",
        lambda candidates: "key" if any(c[0] == "continuous_key" for c in candidates) else None,
    )
    monkeypatch.setattr(factory, "RealtimeProvider", object)

    cfg = SimpleNamespace(
        brain=SimpleNamespace(
            realtime=SimpleNamespace(
                provider="primary", fallback_provider=None, fallback_provider_2=None
            )
        )
    )
    # Primary has no key; continuous adapter has a key, but is NOT explicitly selected.
    assert factory._identified_provider_candidates(cfg) == []
    # Nor does the unselected continuous adapter inflate the handshake budget.
    assert factory.realtime_handshake_budget_s(cfg) < 45.0

    # When explicitly selected, the continuous adapter IS instantiated.
    explicit_cfg = SimpleNamespace(
        brain=SimpleNamespace(
            realtime=SimpleNamespace(
                provider="continuous", fallback_provider=None, fallback_provider_2=None
            )
        )
    )
    candidates = factory._identified_provider_candidates(explicit_cfg)
    assert [pid for pid, _ in candidates] == ["continuous"]
    assert factory.realtime_handshake_budget_s(explicit_cfg) == 45.0
