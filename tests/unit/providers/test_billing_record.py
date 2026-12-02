"""Who pays, for every provider and every login state, as it was before the move.

A wrong answer here moves someone from a subscription onto a paid key, or the other way
round. ``callers_record.json`` holds the answer of the billing rule for every provider
and every combination of auth mode, key slot and tier, and the choice every caller below
the UI layer makes from it: the background policy (signed in, signed out, unknown,
remembered), the brain chain, the voice key filter, the judge seats, the self-build
seats, the command registry, the app control tables, the assistant tier and the
dictation probe. Logins, registries and credentials are scripted; no program starts.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from tests.unit.providers import callers, record

_RECORD = record.load("callers_record.json")

#: What each auth mode costs, written out by hand and not taken from the code.
HAND_WRITTEN = {
    "api_key": {0: "api", 1: "api", 2: "api"},
    "codex": {0: "subscription", 1: "subscription_or_api", 2: "subscription_or_api"},
    "antigravity": {0: "subscription", 1: "subscription_or_api", 2: "subscription_or_api"},
    "claude_cli": {0: "subscription", 1: "subscription_or_api", 2: "subscription_or_api"},
    "grok_build": {0: "subscription", 1: "subscription_or_api", 2: "subscription_or_api"},
    "opencode": {0: "subscription", 1: "subscription_or_api", 2: "subscription_or_api"},
    "none": {0: "local", 1: "local", 2: "local"},
}


@pytest.mark.parametrize("name", sorted(callers.OBSERVERS))
def test_the_caller_matches_the_record(name: str) -> None:
    observed = callers.OBSERVERS[name]()
    assert json.loads(json.dumps(observed, ensure_ascii=False)) == _RECORD[name]


def test_the_billing_rule_matches_the_hand_written_table() -> None:
    matrix = _RECORD["billing_rule"]["matrix"]
    assert len(matrix) == 7 * 3 * 5
    for key, billing in matrix.items():
        auth_mode, keys, _tier = key.split("|")
        assert billing == HAND_WRITTEN[auth_mode][int(keys.split()[0])], key


def test_no_key_only_provider_is_billed_as_a_subscription() -> None:
    rule = _RECORD["billing_rule"]
    for provider, billing in rule["by_provider"].items():
        if rule["auth_mode_by_provider"][provider] == "api_key":
            assert billing == "api", provider


def test_a_subscription_provider_with_a_key_slot_can_bill_either_way() -> None:
    rule = _RECORD["billing_rule"]
    either = [p for p, b in rule["by_provider"].items() if b == "subscription_or_api"]
    assert either == ["antigravity", "codex"]
    for provider in either:
        assert rule["secret_keys_by_provider"][provider]


def test_an_unknown_provider_is_billed_as_an_api_key_in_the_background_policy() -> None:
    per_id: dict[str, Any] = _RECORD["background_policy"]["per_id"]
    for odd in callers.ODD:
        if odd not in rule_ids():
            assert per_id[odd] == {
                "billing": "api",
                "subscription_capable": False,
                "keyless_local": False,
            }, odd


def rule_ids() -> set[str]:
    return set(_RECORD["billing_rule"]["by_provider"])


def test_subscription_mode_keeps_only_subscriptions_and_local_brains() -> None:
    scenarios = _RECORD["background_policy"]["scenarios"]
    plain = scenarios["nothing signed in, nothing remembered"]
    assert plain["subscription_mode"] is False
    assert "openai" in plain["allowed"] and "gemini" in plain["allowed"]
    for name, outcome in scenarios.items():
        if outcome["subscription_mode"]:
            for paid in ("gemini", "vertex", "openai", "claude-api", "grok", "openrouter"):
                assert paid not in outcome["allowed"], (name, paid)
