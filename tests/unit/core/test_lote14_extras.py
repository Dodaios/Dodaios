"""Unit tests for Lote 14 extras: product_profile & select_tests."""

from __future__ import annotations

from dodaios.core.config import JarvisConfig
from dodaios.core.product_profile import normalize, resolve, work_surfaces_enabled
from scripts.ci.select_tests import select


def test_product_profile_resolution(monkeypatch) -> None:
    monkeypatch.delenv("JARVIS_PRODUCT_PROFILE", raising=False)
    assert normalize(" Consumer ") == "consumer"
    assert normalize("enterprise") is None
    assert resolve({"product": {"profile": "consumer"}}) == "consumer"
    assert work_surfaces_enabled({"product": {"profile": "consumer"}}) is False
    assert work_surfaces_enabled({"product": {"profile": "work"}}) is True

    cfg = JarvisConfig.model_validate({"product": {"profile": "consumer"}})
    assert work_surfaces_enabled(cfg) is False

    monkeypatch.setenv("JARVIS_PRODUCT_PROFILE", "consumer")
    assert resolve(None) == "consumer"


def test_select_tests_matches_grouped_from_imports() -> None:
    mode, chosen = select(
        ["dodaios/memory/vault/store.py"],
        [
            "tests/unit/test_vault_combo.py",
            "tests/unit/other1.py",
            "tests/unit/other2.py",
            "tests/unit/other3.py",
            "tests/unit/other4.py",
        ],
        {
            "tests/unit/test_vault_combo.py": "from dodaios.memory.vault import models, store\n",
            "tests/unit/other1.py": "import os\n",
            "tests/unit/other2.py": "import sys\n",
            "tests/unit/other3.py": "import json\n",
            "tests/unit/other4.py": "import re\n",
        },
    )
    assert mode == "selected"
    assert "tests/unit/test_vault_combo.py" in chosen
    assert "tests/unit/other1.py" not in chosen
