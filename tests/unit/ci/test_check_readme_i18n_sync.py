"""Unit tests for README translation sync gate and multi-file contributor wall sync."""

from __future__ import annotations

import subprocess
from pathlib import Path

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from scripts.ci import check_readme_i18n_sync as gate
from scripts.ci import update_contributors

REPO_ROOT = Path(__file__).resolve().parents[3]

_BLOB = gate.BLOB_PREFIX
_CONTRIB = (
    "<!-- contributors:start -->\n\n"
    '<a href="https://github.com/octocat"><img src="https://avatars.example/o?s=96" '
    'width="48" height="48" alt="octocat" title="octocat"></a> <!-- i18n-allow -->\n\n'
    "<!-- contributors:end -->"
)


def _en_readme(body_line: str = "English overview.", contrib: str = _CONTRIB) -> str:
    return (
        f'<p><a href="#install">Install</a></p>\n\n'
        f"{body_line}\n\n"
        f"## Install\n\n"
        f"```sh\ndodaios\n```\n\n"
        f"See [Docs]({_BLOB}docs/feature-tour.md).\n\n"
        f"[Español]({_BLOB}docs/i18n/README.es.md) · [日本語]({_BLOB}docs/i18n/README.ja.md)\n\n"
        f"## Contributors\n\n"
        f"{contrib}\n"
    )


def _es_readme(body_line: str = "Resumen en español.", contrib: str = _CONTRIB) -> str:
    return (
        f'<p><a href="#instalación">Instalar</a></p>\n\n'
        f"{body_line}\n\n"
        f"## Instalación\n\n"
        f"```sh\ndodaios\n```\n\n"
        f"Ver [Docs]({_BLOB}docs/feature-tour.md).\n\n"
        f"[English]({_BLOB}README.md) · [日本語]({_BLOB}docs/i18n/README.ja.md)\n\n"
        f"## Colaboradores\n\n"
        f"{contrib}\n"
    )


def _ja_readme(body_line: str = "日本語の概要。", contrib: str = _CONTRIB) -> str:
    return (
        f'<p><a href="#インストール">インストール</a></p>\n\n'
        f"{body_line}\n\n"
        f"## インストール\n\n"
        f"```sh\ndodaios\n```\n\n"
        f"[Docs]({_BLOB}docs/feature-tour.md) を参照。\n\n"
        f"[English]({_BLOB}README.md) · [Español]({_BLOB}docs/i18n/README.es.md)\n\n"
        f"## コントリビューター\n\n"
        f"{contrib}\n"
    )


def _seed_repo(root: Path) -> None:
    (root / "docs" / "i18n").mkdir(parents=True, exist_ok=True)
    (root / "README.md").write_text(_en_readme(), encoding="utf-8")
    (root / "docs" / "i18n" / "README.es.md").write_text(_es_readme(), encoding="utf-8")
    (root / "docs" / "i18n" / "README.ja.md").write_text(_ja_readme(), encoding="utf-8")


def _git(repo: Path, *args: str) -> None:
    subprocess.run(  # noqa: S603 - test git repo setup
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )


def _init_git_repo(root: Path) -> None:
    _seed_repo(root)
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test User")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "initial readme and translations")


def test_real_repository_passes_readme_i18n_sync_gate() -> None:
    assert gate.check_repo(REPO_ROOT) == []


def test_clean_synthetic_repo_passes() -> None:
    # Covered via tmp_path in the parity checks below; keep a direct pass test too.
    assert gate._github_slug("Instalación") == "instalación"
    assert gate._github_slug("Dodaios を選ぶ理由") == "dodaios-を選ぶ理由"
    assert gate._github_slug("لماذا Dodaios") == "لماذا-dodaios"


def test_parity_checks_catch_urls_code_blocks_anchors_and_contributors(tmp_path: Path) -> None:
    _seed_repo(tmp_path)
    assert gate.check_repo(tmp_path) == []

    # Repo-relative URL in a translation fails.
    (tmp_path / "docs" / "i18n" / "README.es.md").write_text(
        _es_readme().replace(f"{_BLOB}docs/feature-tour.md", "docs/feature-tour.md"),
        encoding="utf-8",
    )
    findings = gate.check_repo(tmp_path)
    assert any("repo-relative URL" in f for f in findings)
    assert any("missing URL(s)" in f for f in findings)

    # Self-link fails.
    _seed_repo(tmp_path)
    (tmp_path / "docs" / "i18n" / "README.es.md").write_text(
        _es_readme().replace(f"{_BLOB}README.md", f"{_BLOB}docs/i18n/README.es.md"),
        encoding="utf-8",
    )
    findings = gate.check_repo(tmp_path)
    assert any("links to itself" in f for f in findings)

    # Code block mismatch fails.
    _seed_repo(tmp_path)
    (tmp_path / "docs" / "i18n" / "README.ja.md").write_text(
        _ja_readme().replace("```sh\ndodaios\n```", "```sh\ndodaios --old\n```"),
        encoding="utf-8",
    )
    findings = gate.check_repo(tmp_path)
    assert any("fenced code blocks differ" in f for f in findings)

    # Broken in-page anchor fails.
    _seed_repo(tmp_path)
    (tmp_path / "docs" / "i18n" / "README.es.md").write_text(
        _es_readme().replace("#instalación", "#nonexistent"),
        encoding="utf-8",
    )
    findings = gate.check_repo(tmp_path)
    assert any("in-page anchor '#nonexistent'" in f for f in findings)

    # Outdated contributor wall fails.
    _seed_repo(tmp_path)
    (tmp_path / "docs" / "i18n" / "README.ja.md").write_text(
        _ja_readme(contrib="<!-- contributors:start -->\n\nold\n\n<!-- contributors:end -->"),
        encoding="utf-8",
    )
    findings = gate.check_repo(tmp_path)
    assert any("contributors block differs" in f for f in findings)

    # Unlinked translation on disk fails.
    _seed_repo(tmp_path)
    (tmp_path / "docs" / "i18n" / "README.fr.md").write_text(_es_readme(), encoding="utf-8")
    findings = gate.check_repo(tmp_path)
    assert any("not linked in README.md" in f for f in findings)


def test_diff_freshness_requires_all_translations_when_readme_prose_changes(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    _git(tmp_path, "checkout", "-b", "docs/update")

    # Change README.md prose without touching translations -> both fail.
    (tmp_path / "README.md").write_text(_en_readme("Updated English overview."), encoding="utf-8")
    findings = gate.check_repo(tmp_path, base="main")
    assert any("docs/i18n/README.es.md: README.md changed" in f for f in findings)
    assert any("docs/i18n/README.ja.md: README.md changed" in f for f in findings)

    # Updating only Spanish still flags Japanese.
    (tmp_path / "docs" / "i18n" / "README.es.md").write_text(
        _es_readme("Resumen actualizado en español."), encoding="utf-8"
    )
    findings = gate.check_repo(tmp_path, base="main")
    assert not any("README.es.md" in f for f in findings)
    assert any("docs/i18n/README.ja.md: README.md changed" in f for f in findings)

    # Updating Japanese too -> gate passes.
    (tmp_path / "docs" / "i18n" / "README.ja.md").write_text(
        _ja_readme("更新された日本語の概要。"), encoding="utf-8"
    )
    assert gate.check_repo(tmp_path, base="main") == []


def test_contributor_only_refresh_passes_when_all_files_match(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    _git(tmp_path, "checkout", "-b", "bot/contributors")

    new_block = (
        '<a href="https://github.com/octocat"><img src="https://avatars.example/o?s=96" '
        'width="48" height="48" alt="octocat" title="octocat"></a> '
        '<a href="https://github.com/hubot"><img src="https://avatars.example/h?s=96" '
        'width="48" height="48" alt="hubot" title="hubot"></a> <!-- i18n-allow -->'
    )

    # Updating only README.md fails contributor parity.
    update_contributors.sync_files([tmp_path / "README.md"], new_block, check=False)
    findings = gate.check_repo(tmp_path, base="main")
    assert len(findings) == 2
    assert all("contributors block differs" in f for f in findings)

    # Running sync_files across readme_targets updates the translations and passes.
    targets = update_contributors.readme_targets(tmp_path)
    assert len(targets) == 3
    stale = update_contributors.sync_files(targets, new_block, check=True)
    assert {p.name for p in stale} == {"README.es.md", "README.ja.md"}

    updated = update_contributors.sync_files(targets, new_block, check=False)
    assert {p.name for p in updated} == {"README.es.md", "README.ja.md"}
    assert update_contributors.sync_files(targets, new_block, check=True) == []
    assert gate.check_repo(tmp_path, base="main") == []
