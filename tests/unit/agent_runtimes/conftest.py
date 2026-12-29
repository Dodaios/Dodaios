"""Every ACP test runs against a private user-data folder."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _private_user_data(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> Path:
    from dodaios.core import paths

    root = tmp_path_factory.mktemp("jarvis-user-data")
    monkeypatch.setattr(paths, "user_data_dir", lambda: root)
    return root
