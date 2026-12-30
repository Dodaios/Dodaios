"""The bar a choice rule must clear, and the proof that the bar can be cleared.

Two baselines run on the same worlds as Folio's own rule (same seeds, same
luck per cell): a uniform lot over everything Folio may start, and the rule as
it stood on ``main`` when the harness was written (:func:`.policies.frozen_main`).
A new rule must beat the better of the two by :data:`.worlds.MARGIN` on every
seed of :data:`.worlds.BASELINE_SEEDS`.

The reference rule (:func:`.policies.reference`) reads nothing but Folio's
record and clears the bar and the #2346 claims. It is the witness that the bar
and the claims are in reach; it is not Folio's rule.
"""

from __future__ import annotations

from tests.folio_world import claims, worlds


def _competence(policy: str, seed: int) -> float:
    return worlds.run("mixed", seed, policy).mean_competence()


def _bar(seed: int) -> float:
    return max(_competence("uniform", seed), _competence("frozen", seed)) + worlds.MARGIN


def test_the_reference_rule_clears_the_bar_on_every_seed() -> None:
    short = {
        seed: round(_competence("reference", seed) - _bar(seed), 4)
        for seed in worlds.BASELINE_SEEDS
        if _competence("reference", seed) < _bar(seed)
    }
    assert short == {}, f"the reference rule fell short of the bar by {short}"


def test_the_reference_rule_meets_the_choice_claims() -> None:
    """Each claim #2346 must meet is met by a rule that only reads Folio's record."""
    for seed in worlds.BASELINE_SEEDS:
        assert claims.decay_returned_to(worlds.run("mixed", seed, "reference")) == []
        assert claims.learnable_over_noise(worlds.run("learn_or_noise", seed, "reference")) == []


def test_the_baselines_differ_from_each_other() -> None:
    """The lot and the frozen rule start different work: two baselines, not one twice."""
    seed = worlds.BASELINE_SEEDS[0]
    lot = [s.proposal for s in worlds.run("mixed", seed, "uniform").starts]
    frozen = [s.proposal for s in worlds.run("mixed", seed, "frozen").starts]
    assert lot != frozen


def test_folio_beats_both_baselines_by_the_margin() -> None:
    """#2346. Folio's own rule clears the bar on every seed. The rule of December 2026 did
    worse than the lot: it let decaying work rot and fed the coin flips."""
    short = {
        seed: round(_competence("production", seed) - _bar(seed), 4)
        for seed in worlds.BASELINE_SEEDS
        if _competence("production", seed) < _bar(seed)
    }
    assert short == {}, f"Folio's rule fell short of the bar by {short}"
