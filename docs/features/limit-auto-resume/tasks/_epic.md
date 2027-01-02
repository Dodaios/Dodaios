# Epic — limit-auto-resume

Continue a conversation stopped by a spent usage allowance: a persisted
pending resume (default "wait"), one system-authored deferred question card,
and a scheduler that fires a background-result turn at the provider's reset
time — for person-facing sessions and routines alike.

Spec: [../spec.md](../spec.md) · Architecture: [../sad.md](../sad.md) ·
Data: [../data-model.md](../data-model.md) · ADRs: [../adr/](../adr/)

## Dependency note

Cross-brand model options (US-03, T-06) depend on the provider-switch
continuity fixes tracked in T-11
(`docs/features/cross-provider-continuity/phase0-audit.md`, defects D1–D3).
The card, store and scheduler ship independently; until T-11 lands, options
are restricted to runners whose resume path is verified.
