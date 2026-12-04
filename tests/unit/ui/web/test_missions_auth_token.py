"""Unit tests for process-local authenticated session tokens."""
from __future__ import annotations

from dodaios.ui.web.missions_auth import (
    issue_token,
    register_token,
    reset_tokens,
    revoke_token,
    validate_token,
)


def test_raw_unissued_token_is_rejected_until_registered() -> None:
    reset_tokens()
    raw = "raw-session-token-never-issued-0123456789"
    assert validate_token(raw) is False

    register_token(raw)
    assert validate_token(raw) is True


def test_revoke_token_invalidates_registered_token() -> None:
    reset_tokens()
    raw = "registered-session-that-will-be-revoked"
    register_token(raw)
    revoke_token(raw)
    assert validate_token(raw) is False


def test_issued_tokens_still_validate() -> None:
    reset_tokens()
    tok = issue_token()
    assert validate_token(tok) is True


def test_revoke_grant_invalidates_only_tokens_for_that_grant() -> None:
    from dodaios.ui.web.missions_auth import revoke_grant

    reset_tokens()
    grant_a_1 = issue_token(grant_id="g_alpha")
    grant_a_2 = issue_token(grant_id="g_alpha")
    grant_b = issue_token(grant_id="g_beta")
    unscoped = issue_token()

    removed = revoke_grant("g_alpha")
    assert removed == 2
    assert validate_token(grant_a_1) is False
    assert validate_token(grant_a_2) is False
    assert validate_token(grant_b) is True
    assert validate_token(unscoped) is True


def test_token_store_bounds_cardinality_with_lru_eviction(monkeypatch) -> None:
    from dodaios.ui.web import missions_auth

    reset_tokens()
    monkeypatch.setattr(missions_auth, "_MAX_TOKENS", 3)
    t1 = issue_token()
    t2 = issue_token()
    t3 = issue_token()
    # Touch t1 so t2 becomes least-recently-used.
    assert validate_token(t1) is True
    t4 = issue_token()

    assert validate_token(t2) is False
    assert validate_token(t1) is True
    assert validate_token(t3) is True
    assert validate_token(t4) is True


def test_token_expires_after_ttl(monkeypatch) -> None:
    from dodaios.ui.web import missions_auth

    reset_tokens()
    now = [1000.0]
    monkeypatch.setattr(missions_auth.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(missions_auth, "_TOKEN_TTL_S", 60.0)
    tok = issue_token()
    assert validate_token(tok) is True
    now[0] += 61.0
    assert validate_token(tok) is False
