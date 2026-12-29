"""The gate that keeps the documentation in the same pull request as the feature."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from scripts.ci import check_docs_follow_code as gate

PAGE = "docs/product/chats.md"
MANIFEST = {
    "generated_reference_policy": {"paths": ["docs/commands-reference.md"]},
    "pages": [{"file": PAGE, "authoritative_sources": ["dodaios/chats.py", "dodaios/defs/"]}],
}


@pytest.mark.parametrize("path", ["dodaios/chats.py", "dodaios/defs/new.py"])
def test_a_changed_source_needs_its_page(path: str) -> None:
    findings = gate.find_stale({path}, ["fix: x"], MANIFEST)
    assert len(findings) == 1
    assert findings[0].startswith(PAGE)
    assert gate.find_stale({path, PAGE}, ["fix: x"], MANIFEST) == []


def test_a_file_no_page_describes_is_free() -> None:
    changed = {"dodaios/other.py", "dodaios/defs_extra.py"}
    assert gate.find_stale(changed, ["fix: x"], MANIFEST) == []


@pytest.mark.parametrize("subject", ["feat: a", "feat(ide): a", "feat(voice)!: a", "Feat: a"])
def test_a_feature_needs_a_page(subject: str) -> None:
    code = {"dodaios/other.py"}
    assert gate.find_stale(code, [f"{subject}\n\nbody"], MANIFEST) == [
        f"no page under docs/ covers: {subject}"
    ]
    assert gate.find_stale(code | {"docs/other.md"}, [subject], MANIFEST) == []


@pytest.mark.parametrize(
    "path", ["docs/adr/0050-x.md", "docs/i18n/README.es.md", "docs/commands-reference.md"]
)
def test_records_translations_and_generated_pages_do_not_document_a_feature(path: str) -> None:
    assert gate.find_stale({path}, ["feat: a"], MANIFEST)


def test_a_reason_in_any_commit_covers_the_change() -> None:
    reason = "refactor: b\n\nDocs-Unaffected: only the names inside moved\n\nCo-Authored-By: x"
    assert gate.find_stale({"dodaios/chats.py"}, ["feat: a", reason], MANIFEST) == []


@pytest.mark.parametrize(
    "line", ["Docs-Unaffected:", "Docs-Unaffected: n/a", "see Docs-Unaffected: not a line start"]
)
def test_an_empty_reason_does_not_count(line: str) -> None:
    message = f"fix: a\n\n{line}\nCo-Authored-By: someone else entirely"
    assert gate.find_stale({"dodaios/chats.py"}, [message], MANIFEST)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(  # noqa: S603 - test git repo setup
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        check=True,
        capture_output=True,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )


def _commit(repo: Path, message: str) -> None:
    _git(repo, "add", "-A")
    _git(repo, "commit", "--no-gpg-sign", "-m", message)


def test_compares_the_branch_with_its_fork_point(tmp_path: Path) -> None:
    for name in (gate.MANIFEST, PAGE, "dodaios/chats.py"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("one\n", encoding="utf-8")
    (tmp_path / gate.MANIFEST).write_text(yaml.safe_dump(MANIFEST), encoding="utf-8")
    _git(tmp_path, "init", "-b", "main")
    _commit(tmp_path, "chore: start")
    _git(tmp_path, "checkout", "-b", "topic")
    (tmp_path / "dodaios/other.py").write_text("x\n", encoding="utf-8")
    _commit(tmp_path, "fix: unrelated")
    _git(tmp_path, "checkout", "main")
    (tmp_path / "dodaios/chats.py").write_text("two\n", encoding="utf-8")
    _commit(tmp_path, "feat: work of someone else on main")
    _git(tmp_path, "checkout", "topic")
    assert gate.main(["--repo", str(tmp_path), "--base", "main"]) == 0

    _git(tmp_path, "mv", "dodaios/chats.py", "dodaios/talks.py")
    _commit(tmp_path, "refactor: move the chats")
    assert gate.main(["--repo", str(tmp_path), "--base", "main"]) == 1

    (tmp_path / PAGE).write_text("two\n", encoding="utf-8")
    _commit(tmp_path, "docs: follow")
    assert gate.main(["--repo", str(tmp_path), "--base", "main"]) == 0


def test_an_unknown_base_is_an_error_not_a_pass(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-b", "main")
    assert gate.main(["--repo", str(tmp_path), "--base", "nowhere"]) == 2
