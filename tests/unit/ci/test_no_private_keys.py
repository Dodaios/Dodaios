"""The private-key guard and the credential gate see a file whatever its name is."""

from __future__ import annotations

import io
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
GUARD = ROOT / "scripts" / "ci" / "check_no_private_keys.py"
sys.path.insert(0, str(ROOT / "scripts" / "ci"))
import privacy_pre_push as gate  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")

# Put together here so that this file holds no key block itself.
KIND = "PRIVATE KEY-----"
PEM = "\n".join(["-----BEGIN " + KIND, "A" * 64, "-----END " + KIND, ""])
NAMES = ["plain.txt", "cl\u00e9.txt", "cl\u00e9.key", "tab\there.txt"]


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True)
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    for key, value in (("user.email", "t@example.invalid"), ("user.name", "T")):
        _git(tmp_path, "config", key, value)
    _git(tmp_path, "commit", "-q", "--no-verify", "--allow-empty", "-m", "base")
    return tmp_path


def _guard(repo: Path, *args: str) -> int:
    return subprocess.run(
        [sys.executable, str(GUARD), *args], cwd=repo, capture_output=True, check=False
    ).returncode


def _add(repo: Path, name: str) -> None:
    if sys.platform == "win32" and "\t" in name:
        pytest.skip("Windows allows no tab in a file name")
    (repo / name).write_text(PEM, encoding="utf-8")
    _git(repo, "add", "-f", "--", name)


@pytest.mark.parametrize("name", NAMES)
def test_a_key_is_blocked_whatever_the_file_is_called(repo: Path, name: str) -> None:
    _add(repo, name)
    assert _guard(repo, "--staged") == 1
    _git(repo, "commit", "-q", "--no-verify", "-m", "add")
    assert _guard(repo) == 1


@pytest.mark.parametrize("name", NAMES)
def test_the_credential_gate_reads_a_file_whatever_it_is_called(
    repo: Path, name: str, monkeypatch
) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    _add(repo, name)
    _git(repo, "commit", "-q", "--no-verify", "-m", "add")
    monkeypatch.setattr(gate, "_repo_root", lambda: repo)
    files = gate.pushed_text_files(base, "HEAD")
    patterns = {"key": re.compile("-----BEGIN " + KIND)}
    assert any(gate.scan_text_for_secrets(rel, text, patterns, set()) for rel, text in files)


def test_a_key_deleted_again_before_the_push_is_still_seen(repo: Path, monkeypatch) -> None:
    """A push publishes every commit, not only the last tree."""
    base = _git(repo, "rev-parse", "HEAD")
    _add(repo, "plain.txt")
    _git(repo, "commit", "-q", "--no-verify", "-m", "add")
    _git(repo, "rm", "-q", "plain.txt")
    _git(repo, "commit", "-q", "--no-verify", "-m", "remove")
    head = _git(repo, "rev-parse", "HEAD")
    monkeypatch.setattr(gate, "_repo_root", lambda: repo)
    monkeypatch.setattr(gate, "load_private_emails", lambda: {"nobody@example.invalid"})
    refs = io.StringIO(f"refs/heads/x {head} refs/heads/x {base}\n")
    assert gate.main(["hook", "origin", "file:///x"], refs) == 1
