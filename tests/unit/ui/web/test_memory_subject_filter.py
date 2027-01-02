"""The owner's memory view by speaker (BL-010 T07, SCR-09, AC-07).

``GET /api/memory/vault/items`` gains an optional ``subject``: nothing keeps
today's answer (the owner's own memories), ``everyone`` lists every row, and a
member reference lists that member's rows. ``/subjects`` says who has rows.
Deleting a member's row leaves everybody else's alone.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.memory.vault import runtime as vault_runtime
from dodaios.memory.vault.models import Subject
from dodaios.memory.vault.store import MemoryVault
from dodaios.ui.web.personal_memory_routes import router

ANA = Subject.member("subj_a1b2c3d4")
BIA = Subject.member("subj_ffffffff")


@pytest.fixture
def vault(tmp_path):
    v = MemoryVault(tmp_path / "vault.db")
    vault_runtime.set_active(v)
    v.remember("The owner likes strong coffee", "preference")
    v.remember("Ana likes oat milk", "preference", subject=ANA)
    v.remember("Ana lives near the park", "profile", subject=ANA)
    v.remember("Bia likes green tea", "preference", subject=BIA)
    yield v
    vault_runtime.set_active(None)


@pytest.fixture
def client(vault) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def texts(client: TestClient, query: str = "") -> list[str]:
    response = client.get(f"/api/memory/vault/items{query}")
    assert response.status_code == 200
    return sorted(item["text"] for item in response.json()["items"])


def test_without_a_subject_the_view_is_the_owners_as_before(client) -> None:
    assert texts(client) == ["The owner likes strong coffee"]


def test_owner_names_the_owners_rows_explicitly(client) -> None:
    assert texts(client, "?subject=owner") == ["The owner likes strong coffee"]


def test_a_member_reference_lists_only_that_members_memories(client) -> None:
    assert texts(client, f"?subject={ANA.ref}") == ["Ana likes oat milk", "Ana lives near the park"]
    assert texts(client, f"?subject={BIA.ref}") == ["Bia likes green tea"]


def test_everyone_lists_every_row_and_each_row_names_its_speaker(client) -> None:
    response = client.get("/api/memory/vault/items?subject=everyone").json()

    assert response["total"] == 4
    by_text = {item["text"]: item["subject_ref"] for item in response["items"]}
    assert by_text["The owner likes strong coffee"] is None
    assert by_text["Bia likes green tea"] == BIA.ref


def test_the_filter_works_with_search_and_kind(client) -> None:
    assert texts(client, f"?subject={ANA.ref}&q=oat") == ["Ana likes oat milk"]
    assert texts(client, f"?subject={ANA.ref}&kind=profile") == ["Ana lives near the park"]
    assert texts(client, f"?subject={BIA.ref}&q=oat") == []


def test_an_unknown_member_has_nothing_and_a_bad_reference_is_refused(client) -> None:
    assert texts(client, "?subject=subj_nobody") == []
    assert client.get("/api/memory/vault/items?subject=" + "x" * 65).status_code == 422


def test_subjects_counts_current_rows_per_speaker(client) -> None:
    body = client.get("/api/memory/vault/subjects").json()

    assert body["owner"] == 1
    assert {m["ref"]: m["count"] for m in body["members"]} == {ANA.ref: 2, BIA.ref: 1}


def test_forgetting_a_members_row_leaves_everyone_elses(client) -> None:
    rows = client.get(f"/api/memory/vault/items?subject={ANA.ref}").json()["items"]

    forgotten = client.post("/api/memory/vault/forget", json={"ids": [r["id"] for r in rows]})

    assert forgotten.status_code == 200 and forgotten.json()["forgotten"] == 2
    assert texts(client, f"?subject={ANA.ref}") == []
    assert texts(client, f"?subject={BIA.ref}") == ["Bia likes green tea"]
    assert texts(client) == ["The owner likes strong coffee"]
    assert client.get("/api/memory/vault/subjects").json()["members"] == [
        {"ref": BIA.ref, "count": 1}
    ]
