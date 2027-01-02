"""One name rule for the listing, the preview and the change view of a remote copy."""

from __future__ import annotations

import subprocess

import pytest

from dodaios.agentic_ide import remote_inspect
from tests.unit.agentic_ide.test_remote_sync import SHELL, LocalPool

SECRETS = [
    ".env/prod", ".ssh/config", ".gnupg/secret", "sub/.ssh/known",
    ".git-credentials", ".envrc", "prod.env", "sub/.env",
    # What a pathspec cannot say: a kept copy, a name in quotes, a word in a data file.
    "server.key.bak", ".env~", "secrets.yml.old", "sch\u00f6n.env.1", "db-password.txt",
]


def git(root, *args):
    subprocess.run(
        ["git", "-c", "user.name=a", "-c", "user.email=a@b", *args],
        cwd=root, check=True, capture_output=True,
    )


@pytest.mark.skipif(SHELL is None, reason="needs a POSIX shell, as every server has one")
async def test_the_change_view_leaves_out_what_the_listing_refuses(tmp_path):
    root = tmp_path / "copy"
    root.mkdir()
    git(root, "init", "-q")
    (root / "a.txt").write_text("one\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "uploaded")
    git(root, "update-ref", "refs/jarvis/uploaded", "HEAD")
    for name in SECRETS:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"CANARY-{name}\n", encoding="utf-8")
    (root / "a.txt").write_text("two\n", encoding="utf-8")
    (root / "credentials").mkdir()
    (root / "credentials" / "list.ts").write_text("shown\n", encoding="utf-8")
    (root / "defaults.env").write_text("DEFAULT=1\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "agent")
    (root / ".env~").write_text("CANARY-edited\n", encoding="utf-8")

    text = (await remote_inspect._changes(LocalPool(tmp_path), root.as_posix(), ""))["text"]

    assert "+two" in text and "+shown" in text and "+DEFAULT=1" in text
    assert "CANARY-edited" not in text and " M .env~" not in text
    assert [name for name in SECRETS if f"CANARY-{name}" in text] == []


@pytest.mark.parametrize("name", [".git-credentials", ".envrc", "prod.env", "credentials"])
def test_credential_files_are_neither_listed_nor_previewed(name):
    assert not remote_inspect._allowed(name)


def test_a_folder_is_judged_by_folder_names_only():
    assert remote_inspect._allowed("credentials", directory=True)
    assert remote_inspect._allowed("src/credentials/list.ts")
    assert not remote_inspect._allowed("sub/.ssh", directory=True)
    assert not remote_inspect._allowed("sub/../a.txt")
