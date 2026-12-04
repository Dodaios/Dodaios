"""GDPR Art. 15/17/20/32 and security hardening tests for board-backend."""
from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from board_backend.background import StoriesCleanup
from board_backend.config import Settings
from board_backend.crypto import canonical_json, generate_keypair, sign, signed_audience
from board_backend.main import create_app
from board_backend.models import ActivityItem, Friend, Identity, PairToken, PushLog, Reaction
from board_backend.rate_limit import RateLimiter
from fastapi.testclient import TestClient


def _now_ms() -> int:
    return int(time.time() * 1000)


def _register(client: TestClient, pub: str, name: str = "Alice") -> int:
    resp = client.post(
        "/api/v1/identity/register",
        json={"pubkey": pub, "display_name": name},
        headers={"X-Admin-Token": "test-admin"},
    )
    return resp.status_code


def _signed(
    method: str,
    client: TestClient,
    path: str,
    *,
    priv: str,
    pub: str,
    payload: dict | None = None,
    header_pub: str | None = None,
):
    body_dict = {"aud": signed_audience(method, path), **(payload or {"ts_ms": _now_ms()})}
    raw = canonical_json(body_dict)
    sig = sign(body_dict, privkey_hex=priv)
    return client.request(
        method,
        path,
        content=raw,
        headers={
            "X-Pubkey": header_pub or pub,
            "X-Jarvis-Sig": sig,
            "Content-Type": "application/json",
        },
    )


# ----------------------------------------------------------------------
# Uppercase hex pubkey normalization (auth.py + forget_me.py)
# ----------------------------------------------------------------------

def test_uppercase_pubkey_header_works_for_signed_owner_and_forget_me(
    client: TestClient,
) -> None:
    owner_priv, owner_pub = generate_keypair()
    friend_priv, friend_pub = generate_keypair()
    assert _register(client, owner_pub, "Alice") == 200

    # Signed owner request with uppercase X-Pubkey succeeds.
    me_resp = _signed(
        "GET", client, "/api/v1/me",
        priv=owner_priv, pub=owner_pub, header_pub=owner_pub.upper(),
    )
    assert me_resp.status_code == 200
    assert me_resp.json()["pubkey"] == owner_pub

    # Create activity + friend + reactions stored under lowercase pubkey.
    act = _signed(
        "POST", client, "/api/v1/activities",
        priv=owner_priv, pub=owner_pub,
        payload={"ts_ms": _now_ms(), "kind": "milestone", "payload": {}, "visibility": "friends"},
    )
    assert act.status_code == 200
    item_id = act.json()["id"]

    factory = client.app.state.session_factory
    with factory() as session:
        session.add(Friend(
            owner_pubkey=owner_pub,
            friend_pubkey=friend_pub,
            friend_url="https://friend.example",
            friend_display_name="Bob",
            paired_at=datetime.now(UTC),
        ))
        session.add(Reaction(item_id=item_id, reactor_pubkey=friend_pub, reaction="rocket"))
        session.add(Reaction(item_id=item_id, reactor_pubkey=friend_pub, reaction="fire"))
        session.commit()

    # Friend invokes forget_me using UPPERCASE X-Pubkey and UPPERCASE path pubkey.
    upper_path = f"/api/v1/federation/identity/{friend_pub.upper()}"
    resp = _signed(
        "DELETE", client, upper_path,
        priv=friend_priv, pub=friend_pub, header_pub=friend_pub.upper(),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["deleted_friendship"] is True
    assert body["deleted_reactions"] == 2

    with factory() as session:
        assert session.get(Friend, (owner_pub, friend_pub)) is None
        assert session.query(Reaction).filter(Reaction.reactor_pubkey == friend_pub).count() == 0


# ----------------------------------------------------------------------
# Single-tenant 409 Conflict on second distinct pubkey
# ----------------------------------------------------------------------

def test_register_second_distinct_pubkey_returns_409(client: TestClient) -> None:
    _, pub1 = generate_keypair()
    _, pub2 = generate_keypair()

    assert _register(client, pub1, "Alice") == 200
    # Re-registering the SAME pubkey updates display_name idempotently.
    assert _register(client, pub1, "Alice Updated") == 200
    # Registering a SECOND distinct pubkey is rejected with 409 Conflict.
    assert _register(client, pub2, "Intruder") == 409

    with client.app.state.session_factory() as session:
        rows = session.query(Identity).all()
        assert len(rows) == 1
        assert rows[0].pubkey == pub1
        assert rows[0].display_name == "Alice Updated"


# ----------------------------------------------------------------------
# GDPR Art. 15/20 GET /api/v1/me/export and Art. 17 DELETE /api/v1/identity
# ----------------------------------------------------------------------

def test_me_export_and_owner_cascading_erasure(client: TestClient) -> None:
    owner_priv, owner_pub = generate_keypair()
    _, friend_pub = generate_keypair()
    assert _register(client, owner_pub, "Alice") == 200

    # Populate push_log, friend, pair_token, activity, and reaction.
    sync_resp = _signed(
        "POST", client, "/api/v1/sync",
        priv=owner_priv, pub=owner_pub,
        payload={
            "ts_ms": _now_ms(),
            "display_name": "Alice",
            "daily_stats": [],
            "achievements": [],
            "bio": "Builder",
        },
    )
    assert sync_resp.status_code == 200

    act_resp = _signed(
        "POST", client, "/api/v1/activities",
        priv=owner_priv, pub=owner_pub,
        payload={
            "ts_ms": _now_ms(),
            "kind": "milestone",
            "payload": {"title": "Shipped"},
            "visibility": "friends",
        },
    )
    assert act_resp.status_code == 200
    item_id = act_resp.json()["id"]

    factory = client.app.state.session_factory
    with factory() as session:
        session.add(Friend(
            owner_pubkey=owner_pub,
            friend_pubkey=friend_pub,
            friend_url="https://friend.example",
            friend_display_name="Bob",
            paired_at=datetime.now(UTC),
        ))
        session.add(PairToken(
            token="a" * 48,
            owner_pubkey=owner_pub,
            created_at=datetime.now(UTC),
            expires_at=datetime.now(UTC) + timedelta(minutes=10),
        ))
        session.add(Reaction(item_id=item_id, reactor_pubkey=friend_pub, reaction="rocket"))
        session.commit()

    # Art. 15 / 20 export.
    exp = _signed("GET", client, "/api/v1/me/export", priv=owner_priv, pub=owner_pub)
    assert exp.status_code == 200, exp.text
    data = exp.json()
    assert data["identity"]["pubkey"] == owner_pub
    assert data["identity"]["bio"] == "Builder"
    assert len(data["push_log"]) == 1
    assert len(data["friends"]) == 1
    assert data["friends"][0]["pubkey"] == friend_pub
    assert len(data["activities"]) == 1
    assert data["activities"][0]["payload"] == {"title": "Shipped"}
    assert len(data["reactions"]) == 1
    assert data["reactions"][0]["reaction"] == "rocket"

    # Art. 17 full owner erasure.
    del_resp = _signed("DELETE", client, "/api/v1/identity", priv=owner_priv, pub=owner_pub)
    assert del_resp.status_code == 200, del_resp.text
    ack = del_resp.json()
    assert ack["deleted"] is True
    assert ack["pubkey"] == owner_pub
    assert ack["deleted_push_logs"] == 1
    assert ack["deleted_friends"] == 1
    assert ack["deleted_pair_tokens"] == 1
    assert ack["deleted_activities"] == 1
    assert ack["deleted_reactions"] == 1

    # Verify DB is completely emptied.
    with factory() as session:
        assert session.query(Identity).count() == 0
        assert session.query(PushLog).count() == 0
        assert session.query(Friend).count() == 0
        assert session.query(PairToken).count() == 0
        assert session.query(ActivityItem).count() == 0
        assert session.query(Reaction).count() == 0

    # Subsequent signed requests are rejected with 401.
    after = _signed("GET", client, "/api/v1/me", priv=owner_priv, pub=owner_pub)
    assert after.status_code == 401


# ----------------------------------------------------------------------
# Pydantic v2 422 never echoes rejected PII/secrets
# ----------------------------------------------------------------------

def test_validation_errors_never_echo_rejected_input(client: TestClient) -> None:
    owner_priv, owner_pub = generate_keypair()
    friend_priv, friend_pub = generate_keypair()
    assert _register(client, owner_pub, "Alice") == 200
    sentinel = "SUPER_SECRET_HUNTER2_PII_TOKEN"

    # /sync
    r_sync = _signed(
        "POST", client, "/api/v1/sync",
        priv=owner_priv, pub=owner_pub,
        payload={
            "ts_ms": _now_ms(),
            "display_name": "Alice",
            "daily_stats": [],
            "achievements": [],
            "voice_transcript": sentinel,
        },
    )
    assert r_sync.status_code == 422
    assert sentinel not in r_sync.text

    # /activities
    r_act = _signed(
        "POST", client, "/api/v1/activities",
        priv=owner_priv, pub=owner_pub,
        payload={
            "ts_ms": _now_ms(),
            "kind": "milestone",
            "payload": {},
            "visibility": "friends",
            "raw_transcript": sentinel,
        },
    )
    assert r_act.status_code == 422
    assert sentinel not in r_act.text

    # /stories
    r_story = _signed(
        "POST", client, "/api/v1/stories",
        priv=owner_priv, pub=owner_pub,
        payload={
            "ts_ms": _now_ms(),
            "text": "ok",
            "visibility": "friends",
            "secret_field": sentinel,
        },
    )
    assert r_story.status_code == 422
    assert sentinel not in r_story.text

    # /reactions
    r_react = _signed(
        "POST", client, "/api/v1/reactions",
        priv=owner_priv, pub=owner_pub,
        payload={
            "ts_ms": _now_ms(),
            "item_id": "item1234",
            "reaction": "rocket",
            "author_pubkey": owner_pub,
            "leaked_secret": sentinel,
        },
    )
    assert r_react.status_code == 422
    assert sentinel not in r_react.text

    # /federation/reactions/inbound
    r_inb = _signed(
        "POST", client, "/api/v1/federation/reactions/inbound",
        priv=friend_priv, pub=friend_pub,
        payload={
            "ts_ms": _now_ms(),
            "item_id": "item1234",
            "reaction": "rocket",
            "author_pubkey": owner_pub,
            "leaked_secret": sentinel,
        },
    )
    assert r_inb.status_code == 422
    assert sentinel not in r_inb.text


# ----------------------------------------------------------------------
# ActivityCreateRequest.payload max JSON size (16 KiB)
# ----------------------------------------------------------------------

def test_activity_payload_size_limit(client: TestClient) -> None:
    owner_priv, owner_pub = generate_keypair()
    assert _register(client, owner_pub, "Alice") == 200

    oversized_secret = "X" * 20_000
    resp = _signed(
        "POST", client, "/api/v1/activities",
        priv=owner_priv, pub=owner_pub,
        payload={
            "ts_ms": _now_ms(),
            "kind": "milestone",
            "payload": {"blob": oversized_secret},
            "visibility": "friends",
        },
    )
    assert resp.status_code == 422
    assert oversized_secret not in resp.text

    ok_resp = _signed(
        "POST", client, "/api/v1/activities",
        priv=owner_priv, pub=owner_pub,
        payload={
            "ts_ms": _now_ms(),
            "kind": "milestone",
            "payload": {"blob": "Y" * 1024},
            "visibility": "friends",
        },
    )
    assert ok_resp.status_code == 200


# ----------------------------------------------------------------------
# Docs disabled by default + security headers middleware
# ----------------------------------------------------------------------

def test_docs_disabled_by_default_and_security_headers_present(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    health = client.get("/healthz")
    assert health.status_code == 200
    assert health.headers["x-content-type-options"] == "nosniff"
    assert health.headers["referrer-policy"] == "no-referrer"
    assert health.headers["x-frame-options"] == "DENY"

    assert client.get("/api/docs").status_code == 404
    assert client.get("/api/openapi.json").status_code == 404

    monkeypatch.setenv("JARVIS_BOARD_ENABLE_DOCS", "true")
    app_with_docs = create_app(
        settings=Settings(admin_token="test-admin", db_path=tmp_path / "docs.db")  # noqa: S106
    )
    app_with_docs.state.disable_background = True
    with TestClient(app_with_docs) as c:
        assert c.get("/api/openapi.json").status_code == 200
        assert c.get("/api/docs").status_code == 200


# ----------------------------------------------------------------------
# Bounded RateLimiter._buckets
# ----------------------------------------------------------------------

def test_rate_limiter_bounds_bucket_count_and_evicts_expired(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [1000.0]
    monkeypatch.setattr("board_backend.rate_limit.time.monotonic", lambda: now[0])

    rl = RateLimiter(max_per_minute=2, max_keys=5)
    for i in range(20):
        assert rl.allow(f"10.0.0.{i}") is True
        assert len(rl._buckets) <= 5

    # Advance past the 60s window — expired keys are evicted cleanly.
    now[0] += 120.0
    assert rl.allow("10.0.1.1") is True
    assert len(rl._buckets) <= 5


# ----------------------------------------------------------------------
# Background retention pruning (PushLog >30d, PairToken >24h)
# ----------------------------------------------------------------------

def test_stories_cleanup_prunes_old_push_logs_and_pair_tokens(client: TestClient) -> None:
    _, owner_pub = generate_keypair()
    assert _register(client, owner_pub, "Alice") == 200

    now = datetime.now(UTC)
    factory = client.app.state.session_factory
    with factory() as session:
        session.add(PushLog(
            pubkey=owner_pub,
            received_at=now - timedelta(days=35),
            daily_stats_count=1,
            achievements_count=0,
            payload_ts_ms=_now_ms(),
        ))
        session.add(PushLog(
            pubkey=owner_pub,
            received_at=now - timedelta(days=2),
            daily_stats_count=1,
            achievements_count=0,
            payload_ts_ms=_now_ms(),
        ))
        # Expired > 24h ago -> pruned
        session.add(PairToken(
            token="1" * 48,
            owner_pubkey=owner_pub,
            created_at=now - timedelta(hours=30),
            expires_at=now - timedelta(hours=25),
        ))
        # Used > 24h ago -> pruned
        session.add(PairToken(
            token="2" * 48,
            owner_pubkey=owner_pub,
            created_at=now - timedelta(hours=30),
            expires_at=now + timedelta(hours=1),
            used_at=now - timedelta(hours=25),
        ))
        # Fresh unexpired token -> kept
        session.add(PairToken(
            token="3" * 48,
            owner_pubkey=owner_pub,
            created_at=now,
            expires_at=now + timedelta(minutes=10),
        ))
        session.commit()

    deleted = StoriesCleanup(session_factory=factory).run_once()
    assert deleted == 3

    with factory() as session:
        assert session.query(PushLog).count() == 1
        remaining_tokens = [t.token for t in session.query(PairToken).all()]
        assert remaining_tokens == ["3" * 48]
