"""Unit tests for exact technical identifier recall in MemoryVault."""

from __future__ import annotations

import pytest

from dodaios.memory.vault import MemoryVault
from dodaios.memory.vault import runtime as vault_runtime
from dodaios.memory.vault.identifiers import extract_identifiers


class Clock:
    def __init__(self) -> None:
        self.value = "2026-04-01T10:00:00+00:00"

    def __call__(self) -> str:
        return self.value


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def vault(tmp_path, clock: Clock) -> MemoryVault:
    v = MemoryVault(tmp_path / "vault.db", clock=clock)
    yield v
    v.close()


def test_extract_identifiers_recognizes_all_technical_forms() -> None:
    query = (
        "Investigate PR-123, CVE-2026-1234, SDD-001, "
        "550e8400-e29b-41d4-a716-446655440000, auth_handler, wake-on-lan, "
        "syncServiceWorker, 10.0.42.7:8443, :9090, deadbeef9a01, 0x7f6c05a9, auth.py."
    )
    found = extract_identifiers(query)
    assert found == (
        "PR-123",
        "CVE-2026-1234",
        "SDD-001",
        "550e8400-e29b-41d4-a716-446655440000",
        "auth_handler",
        "wake-on-lan",
        "syncServiceWorker",
        "10.0.42.7:8443",
        ":9090",
        "deadbeef9a01",
        "0x7f6c05a9",
        "auth.py",
    )


def test_extract_identifiers_skips_plain_english_words_and_ordinals() -> None:
    assert extract_identifiers("Meet on the 4th at 10am near the facade cafe decade") == ()


def test_exact_ticket_recall_beats_split_token_decoys_and_fts_cutoff(vault: MemoryVault) -> None:
    # Flood the vault with many memories mentioning "PR", "status", and "123" separately
    # so FTS5's BM25 candidate window is crowded.
    for idx in range(35):
        vault.remember(
            f"PR review status update #{idx}: meeting at 123 Main Street about PR checklist.",
            "project",
        )
    target = vault.remember(
        "Blocked waiting for QA sign-off on PR-123 before release.",
        "project",
    ).memory

    hits = vault.search("what is the status of pr-123?", limit=5)
    assert hits
    assert hits[0].memory.id == target.id


def test_exact_identifier_recall_for_cve_uuid_ip_port_hash_and_code_tokens(
    vault: MemoryVault,
) -> None:
    cve = vault.remember("Patched CVE-2026-1234 in TLS reverse proxy.", "reference").memory
    uuid_mem = vault.remember(
        "Primary workspace tenant UUID is 550e8400-e29b-41d4-a716-446655440000.",
        "reference",
    ).memory
    ip_mem = vault.remember("Staging ingress listens on 10.0.42.7:8443.", "reference").memory
    port_mem = vault.remember("Prometheus exporter binds to :9100 on loopback.", "reference").memory
    code_mem = vault.remember(
        "Crash inside syncServiceWorker when auth_handler hits wake-on-lan timeout.",
        "episode",
    ).memory
    hash_mem = vault.remember("Verified hotfix build at commit deadbeef9a01.", "project").memory

    assert vault.search("cve-2026-1234")[0].memory.id == cve.id
    assert vault.search("550E8400-E29B-41D4-A716-446655440000")[0].memory.id == uuid_mem.id
    assert vault.search("10.0.42.7:8443")[0].memory.id == ip_mem.id
    assert vault.search(":9100")[0].memory.id == port_mem.id
    assert vault.search("syncServiceWorker")[0].memory.id == code_mem.id
    assert vault.search("auth_handler")[0].memory.id == code_mem.id
    assert vault.search("wake-on-lan")[0].memory.id == code_mem.id
    assert vault.search("deadbeef9a01")[0].memory.id == hash_mem.id


def test_exact_identifier_recall_respects_visibility_scope_and_kind_filters(
    vault: MemoryVault,
) -> None:
    closed = vault.remember("Old SDD-001 draft note.", "project").memory
    vault.invalidate(closed.id, reason="superseded")
    private_mem = vault.remember(
        "Private SDD-001 deployment key note.", "reference", scope="private"
    ).memory
    work_mem = vault.remember("Work SDD-001 review schedule.", "project", scope="work").memory

    assert [h.memory.id for h in vault.search("SDD-001", scope="work")] == [work_mem.id]
    assert [h.memory.id for h in vault.search("SDD-001", kinds=["reference"])] == [private_mem.id]
    all_ids = {h.memory.id for h in vault.search("SDD-001", include_closed=True)}
    assert {closed.id, private_mem.id, work_mem.id}.issubset(all_ids)


def test_turn_recall_preserves_technical_identifiers(vault: MemoryVault) -> None:
    # Fill with a short identifier-only query whose tokens would otherwise be dropped.
    target = vault.remember(
        "Issue PR-123 tracks the database lock contention regression.",
        "episode",
    ).memory
    port_target = vault.remember(
        "Local metrics dashboard is exposed on :8443.",
        "episode",
    ).memory

    recalled_pr = vault_runtime.recall_for(vault, "PR-123?")
    assert any(m.id == target.id for m in recalled_pr.chosen)

    recalled_port = vault_runtime.recall_for(vault, ":8443")
    assert any(m.id == port_target.id for m in recalled_port.chosen)
