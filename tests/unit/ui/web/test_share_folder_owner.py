"""The share folder belongs to this account, or nothing is staged in it or served from it."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

from dodaios.ui import native_share
from dodaios.ui.web import artifact_share

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Windows has a temp folder per account")


@pytest.fixture
def foreign_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The share folder, already made by an account that is not this process's own."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    other = os.getuid() + 1
    monkeypatch.setattr(os, "getuid", lambda: other)
    monkeypatch.setattr(os, "geteuid", lambda: other)
    folder = tmp_path / f"dodaios-share-{other}"
    folder.mkdir(mode=0o700)
    return folder


def test_a_share_is_never_staged_in_a_folder_another_account_made(
    tmp_path: Path, foreign_folder: Path
) -> None:
    source = tmp_path / "index.html"
    source.write_text("CANARY", encoding="utf-8")
    try:
        artifact_share.stage_copy(source, "Report")
    except OSError:  # refusing is as good as staging somewhere private
        pass
    assert not list(foreign_folder.rglob("*.html"))


def test_a_file_another_account_planted_is_never_served(foreign_folder: Path) -> None:
    planted = foreign_folder / ("a" * 32) / "Invoice.html"
    planted.parent.mkdir()
    planted.write_text("PLANTED", encoding="utf-8")
    assert artifact_share.staged_file("a" * 32, planted.name) is None
    assert native_share.allowed_files([str(planted)], artifact_share.share_folder()) == []


def test_a_share_folder_that_is_a_link_is_not_followed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    old = tmp_path / "home" / "Documents"
    old.mkdir(parents=True)
    os.utime(old, (1, 1))
    artifact_share.share_folder().symlink_to(tmp_path / "home")
    try:
        artifact_share.new_stage_dir()
    except OSError:  # refusing the link is what is wanted
        pass
    assert old.is_dir(), "clearing out old shares deleted a folder behind the link"
    assert [entry.name for entry in (tmp_path / "home").iterdir()] == ["Documents"]
