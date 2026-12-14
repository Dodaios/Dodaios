"""Unit tests for governed expiry review of temporary/ephemeral memories."""

from __future__ import annotations

import inspect

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.memory.vault import MemoryVault
from dodaios.memory.vault import runtime as vault_runtime
from dodaios.ui.web import personal_memory_routes as routes


class Clock:
    def __init__(self, initial: str = "2026-05-01T12:00:00+00:00") -> None:
        self.value = initial

    def __call__(self) -> str:
        return self.value


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def vault(tmp_path, clock: Clock) -> MemoryVault:
    v = MemoryVault(tmp_path / "vault.db", clock=clock)
    vault_runtime.set_active(v)
    yield v
    vault_runtime.set_active(None)


@pytest.fixture
def client(vault: MemoryVault) -> TestClient:
    app = FastAPI()
    app.include_router(routes.router)
    return TestClient(app)


def test_list_expiring_filters_window_and_orders_soonest_first(
    vault: MemoryVault, clock: Clock
) -> None:
    soon = vault.remember(
        "Temporary staging code expires tonight.",
        "ephemeral",
        valid_to="2026-05-01T20:00:00+00:00",
    ).memory
    medium = vault.remember(
        "Hotel reservation valid until Sunday.",
        "ephemeral",
        valid_to="2026-05-03T10:00:00+00:00",
    ).memory
    far = vault.remember(
        "Conference badge valid next week.",
        "ephemeral",
        valid_to="2026-05-10T12:00:00+00:00",
    ).memory
    already_expired = vault.remember(
        "Expired token reminder.",
        "ephemeral",
        valid_to="2026-05-01T11:00:00+00:00",
    ).memory
    durable = vault.remember("Lives in Lisbon.", "profile").memory

    expiring_48h = vault.list_expiring(within_hours=48.0)
    assert [m.id for m in expiring_48h] == [soon.id, medium.id]

    expiring_12h = vault.list_expiring(within_hours=12.0)
    assert [m.id for m in expiring_12h] == [soon.id]

    # Runtime convenience helper mirrors MemoryVault.list_expiring.
    assert [m.id for m in vault_runtime.expiring(within_hours=48.0)] == [soon.id, medium.id]

    # Excluded items never appear in the 48h window.
    ids_48h = {m.id for m in expiring_48h}
    assert far.id not in ids_48h
    assert already_expired.id not in ids_48h
    assert durable.id not in ids_48h

    with pytest.raises(ValueError, match="non-negative"):
        vault.list_expiring(within_hours=-1.0)


def test_extend_validity_updates_expiry_and_writes_audit(
    vault: MemoryVault, clock: Clock
) -> None:
    mem = vault.remember(
        "Temporary VPN bypass expires soon.",
        "ephemeral",
        valid_to="2026-05-02T00:00:00+00:00",
    ).memory

    updated = vault.extend_validity(mem.id, "2026-05-10T18:00:00Z")
    assert updated.valid_to == "2026-05-10T18:00:00+00:00"
    assert vault.list_expiring(within_hours=48.0) == []

    # Survives past the original expiry timestamp.
    clock.value = "2026-05-05T12:00:00+00:00"
    assert vault.get(mem.id).is_current(vault.now())

    audit = [row for row in vault.audit_log() if row["action"] == "extend_validity"]
    assert len(audit) == 1
    assert audit[0]["memory_id"] == mem.id
    assert audit[0]["detail"] == {
        "previous_valid_to": "2026-05-02T00:00:00+00:00",
        "new_valid_to": "2026-05-10T18:00:00+00:00",
    }

    with pytest.raises(KeyError):
        vault.extend_validity("mem_missing", "2026-05-20T00:00:00+00:00")
    with pytest.raises(ValueError, match="future"):
        vault.extend_validity(mem.id, "2026-05-05T12:00:00+00:00")
    with pytest.raises(ValueError, match="invalid ISO"):
        vault.extend_validity(mem.id, "not-a-timestamp")


def test_promote_to_durable_supersedes_preserves_history_and_audits(
    vault: MemoryVault, clock: Clock
) -> None:
    ephemeral = vault.remember(
        "Backup mirror sits at /mnt/nas-archive.",
        "ephemeral",
        entities=["nas-archive"],
        valid_to="2026-05-02T00:00:00+00:00",
    ).memory

    res = vault.promote_to_durable(ephemeral.id, kind="reference")
    assert res.action == "promoted"
    promoted = res.memory
    assert promoted is not None
    assert promoted.kind == "reference"
    assert promoted.valid_to is None
    assert promoted.supersedes_id == ephemeral.id
    assert promoted.entities == ("nas-archive",)
    assert promoted.source["promoted_from"] == ephemeral.id
    assert promoted.source["previous_kind"] == "ephemeral"

    # History preserves both versions; old ephemeral row is closed.
    old_row = vault.get(ephemeral.id)
    assert old_row is not None and old_row.expired_at is not None
    assert [m.id for m in vault.history(promoted.id)] == [ephemeral.id, promoted.id]
    assert vault.list_expiring(within_hours=48.0) == []

    # Survives indefinitely past the original expiry.
    clock.value = "2026-08-01T12:00:00+00:00"
    assert [m.id for m in vault.list()] == [promoted.id]

    # Promoting an already-durable memory of the same kind is a clean no-op.
    again = vault.promote_to_durable(promoted.id, kind="reference")
    assert again.action == "existing" and again.memory.id == promoted.id

    audit = [row for row in vault.audit_log() if row["action"] == "promote_to_durable"]
    assert len(audit) == 1
    assert audit[0]["memory_id"] == promoted.id
    assert audit[0]["detail"]["from_id"] == ephemeral.id
    assert audit[0]["detail"]["to_kind"] == "reference"

    with pytest.raises(ValueError, match="ephemeral"):
        vault.promote_to_durable(promoted.id, kind="ephemeral")
    with pytest.raises(ValueError, match="unknown kind"):
        vault.promote_to_durable(promoted.id, kind="bogus")
    with pytest.raises(KeyError):
        vault.promote_to_durable("mem_missing")


def test_expiry_review_rest_endpoints_and_sync_handlers(
    client: TestClient, vault: MemoryVault, clock: Clock
) -> None:
    # Handlers must be synchronous def (no async def without await).
    assert not inspect.iscoroutinefunction(routes.expiring)
    assert not inspect.iscoroutinefunction(routes.extend_validity)
    assert not inspect.iscoroutinefunction(routes.promote_to_durable)

    created = client.post(
        "/api/memory/vault/items",
        json={
            "text": "Temporary deploy freeze until tomorrow evening.",
            "kind": "ephemeral",
            "valid_to": "2026-05-02T18:00:00+00:00",
        },
    )
    assert created.status_code == 200
    mem_id = created.json()["item"]["id"]

    # GET /expiring returns the temporary item.
    exp = client.get("/api/memory/vault/expiring", params={"within_hours": 48})
    assert exp.status_code == 200
    body = exp.json()
    assert body["count"] == 1
    assert body["items"][0]["id"] == mem_id

    # POST /{memory_id}/extend pushes validity outside the 48h window.
    ext = client.post(
        f"/api/memory/vault/{mem_id}/extend",
        json={"new_valid_to": "2026-05-15T12:00:00+00:00"},
    )
    assert ext.status_code == 200
    assert ext.json()["ok"] is True
    assert ext.json()["item"]["valid_to"] == "2026-05-15T12:00:00+00:00"
    assert client.get("/api/memory/vault/expiring").json()["count"] == 0

    # Validation errors on extend.
    assert (
        client.post(
            f"/api/memory/vault/{mem_id}/extend",
            json={"new_valid_to": "2020-01-01T00:00:00+00:00"},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/memory/vault/mem_missing/extend",
            json={"new_valid_to": "2026-06-01T00:00:00+00:00"},
        ).status_code
        == 404
    )

    # POST /{memory_id}/promote converts it to a durable project memory.
    prom = client.post(
        f"/api/memory/vault/{mem_id}/promote",
        json={"kind": "project"},
    )
    assert prom.status_code == 200
    prom_body = prom.json()
    assert prom_body["action"] == "promoted"
    assert prom_body["item"]["kind"] == "project"
    assert prom_body["item"]["valid_to"] is None
    promoted_id = prom_body["item"]["id"]

    # Promoting the already-closed old id fails with 409 Conflict.
    assert client.post(f"/api/memory/vault/{mem_id}/promote", json={}).status_code == 409
    assert (
        client.post(
            f"/api/memory/vault/{promoted_id}/promote", json={"kind": "ephemeral"}
        ).status_code
        == 422
    )
    assert client.post("/api/memory/vault/mem_missing/promote", json={}).status_code == 404


@pytest.mark.no_auto_web_auth
def test_expiry_review_endpoints_enforced_by_surface_security(
    vault: MemoryVault,
) -> None:
    from dodaios.ui.web.surface_security import SurfaceSecurity, set_browser_login_required

    origin = "http://127.0.0.1:49111"
    token = "expiry-review-test-token"  # noqa: S105
    mem = vault.remember(
        "Temporary deploy note.",
        "ephemeral",
        valid_to="2026-05-02T12:00:00+00:00",
    ).memory

    set_browser_login_required(True)
    app = FastAPI()
    app.include_router(routes.router)
    secured = SurfaceSecurity(app, control_key_validator=lambda value: value == token)
    sec_client = TestClient(secured, base_url=origin, client=("127.0.0.1", 41011))
    try:
        # Unauthenticated requests are rejected with 401.
        assert sec_client.get("/api/memory/vault/expiring").status_code == 401
        assert (
            sec_client.post(
                f"/api/memory/vault/{mem.id}/extend",
                json={"new_valid_to": "2026-06-01T00:00:00+00:00"},
                headers={"Origin": origin},
            ).status_code
            == 401
        )
        assert (
            sec_client.post(
                f"/api/memory/vault/{mem.id}/promote",
                json={"kind": "reference"},
                headers={"Origin": origin},
            ).status_code
            == 401
        )

        # Authenticated requests with the control key succeed.
        auth_headers = {"Authorization": f"Bearer {token}", "Origin": origin}
        ok_exp = sec_client.get("/api/memory/vault/expiring", headers=auth_headers)
        assert ok_exp.status_code == 200
        assert ok_exp.json()["count"] == 1
    finally:
        set_browser_login_required(False)
