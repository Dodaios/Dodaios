"""Unit tests for ``dodaios.companies.store`` (Lote 14.1)."""

from __future__ import annotations

from pathlib import Path

import pytest

from dodaios.companies.store import CompanyStore


def test_company_crud_and_slug_deduplication(tmp_path: Path) -> None:
    store = CompanyStore(root=tmp_path)
    first = store.create("Acme Labs", notes="Core AI R&D")
    second = store.create("Acme Labs", notes="Second division")

    assert first.slug == "acme-labs"
    assert second.slug == "acme-labs-2"
    assert [c.id for c in store.list()] == [first.id, second.id]

    updated = store.update(first.id, name="Acme Systems", notes="Updated notes")
    assert updated is not None
    assert updated.name == "Acme Systems"
    assert updated.notes == "Updated notes"

    assert store.delete(second.id) is True
    assert store.delete("missing") is False
    assert [c.id for c in store.list()] == [first.id]

    with pytest.raises(ValueError, match="name"):
        store.create("   ")


def test_company_file_vault_roundtrip_and_traversal_sanitization(tmp_path: Path) -> None:
    store = CompanyStore(root=tmp_path)
    company = store.create("Beta Corp")

    saved = store.save_file(company.id, "../../secret\\budget.csv", b"col1,col2\n1,2\n")
    assert saved["bytes"] == 14
    assert "/" not in saved["name"]
    assert "\\" not in saved["name"]

    listed = store.list_files(company.id)
    assert listed == [{"name": saved["name"], "bytes": 14}]
    assert store.read_file(company.id, saved["name"]) == b"col1,col2\n1,2\n"
    assert store.delete_file(company.id, saved["name"]) is True
    assert store.delete_file(company.id, saved["name"]) is False
    assert store.list_files(company.id) == []

    with pytest.raises(ValueError, match="20 MB"):
        store.save_file(company.id, "huge.bin", b"x" * (20 * 1024 * 1024 + 1))

    with pytest.raises(KeyError):
        store.list_files("nonexistent")
