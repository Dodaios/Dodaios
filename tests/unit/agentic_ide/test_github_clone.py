"""A GitHub repository picked in the thread composer lands on this computer once."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.agentic_ide import git_ops, github_clone, github_link, library
from dodaios.agentic_ide.git_ops import GitError

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")

#: The real one, kept before the fixture below replaces it for every test.
_REAL_CLONE_HOME = github_clone.clone_home


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True, encoding="utf-8"
    ).stdout.strip()


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.invalid")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Test")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.invalid")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setattr(github_clone, "clone_home", lambda: tmp_path / "home")
    # No connected folders unless a test names some: never the real ones.
    monkeypatch.setattr(library, "list_projects", lambda include_archived=False: [])


@pytest.fixture
def upstream(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repository with one commit that stands in for the one on GitHub."""
    source = tmp_path / "upstream"
    source.mkdir()
    _git(source, "init", "-q", "-b", "main")
    (source / "readme.txt").write_text("hello", encoding="utf-8")
    _git(source, "add", "readme.txt")
    _git(source, "commit", "-q", "-m", "first")
    monkeypatch.setattr(github_clone, "_clone_url", lambda repo: str(source))
    return source


def test_a_repository_is_cloned_into_the_clone_home(upstream: Path, tmp_path: Path) -> None:
    cloned = github_clone.clone_repository("octo/notes", None)
    assert cloned.created is True
    assert cloned.folder == tmp_path / "home" / "notes"
    assert (cloned.folder / "readme.txt").read_text(encoding="utf-8") == "hello"
    assert cloned.to_dict() == {"folder": str(cloned.folder), "repo": "octo/notes", "created": True}


def test_a_repository_that_is_already_there_is_reused(upstream: Path) -> None:
    first = github_clone.clone_repository("octo/notes", None)
    _git(first.folder, "remote", "set-url", "origin", "https://github.com/Octo/notes.git")
    (first.folder / "local.txt").write_text("mine", encoding="utf-8")
    again = github_clone.clone_repository("octo/notes", None)
    assert again.created is False
    assert again.folder == first.folder
    assert (first.folder / "local.txt").exists()


def test_a_folder_that_holds_something_else_is_left_alone(upstream: Path, tmp_path: Path) -> None:
    taken = tmp_path / "home" / "notes"
    taken.mkdir(parents=True)
    (taken / "diary.txt").write_text("private", encoding="utf-8")
    cloned = github_clone.clone_repository("octo/notes", None)
    assert cloned.folder == tmp_path / "home" / "notes-octo"
    assert (taken / "diary.txt").read_text(encoding="utf-8") == "private"
    # Both names taken by other things: nothing is cloned and nothing is touched.
    _git(cloned.folder, "remote", "set-url", "origin", "https://github.com/else/where.git")
    with pytest.raises(GitError) as exc:
        github_clone.clone_repository("octo/notes", None)
    assert exc.value.code == "exists"


def test_the_clone_home_moves_beside_a_dodaios_folder_that_is_a_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert _REAL_CLONE_HOME() == tmp_path / "Dodaios"
    (tmp_path / "Dodaios").mkdir()
    assert _REAL_CLONE_HOME() == tmp_path / "Dodaios"
    # Someone keeps the app's own source in ~/Dodaios: clones would be
    # untracked folders in that checkout.
    _git(tmp_path / "Dodaios", "init", "-q", "-b", "main")
    assert _REAL_CLONE_HOME() == tmp_path / "Dodaios-repos"


def test_a_repository_that_is_a_connected_folder_is_never_downloaded_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "work" / "notes"
    project.mkdir(parents=True)
    projects = [SimpleNamespace(id="p1", path=str(project), scratch=False, last_opened_at=1.0)]
    monkeypatch.setattr(library, "list_projects", lambda include_archived=False: projects)
    monkeypatch.setattr(github_link, "bound_repository", lambda folder: "Octo/Notes")

    def no_git(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("nothing may be downloaded")

    monkeypatch.setattr(git_ops, "_run", no_git)
    cloned = github_clone.clone_repository("octo/notes", None)
    assert cloned == github_clone.Cloned(folder=project, repo="octo/notes", created=False)
    assert not (tmp_path / "home").exists()


def test_a_plain_folder_inside_a_checkout_of_the_same_repository_is_not_taken_for_a_clone(
    upstream: Path, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    _git(home, "init", "-q", "-b", "main")
    _git(home, "remote", "add", "origin", "https://github.com/octo/notes.git")
    (home / "notes").mkdir()
    (home / "notes" / "part.txt").write_text("of the checkout", encoding="utf-8")
    cloned = github_clone.clone_repository("octo/notes", None)
    assert cloned.created is True
    assert cloned.folder == home / "notes-octo"
    assert (home / "notes" / "part.txt").read_text(encoding="utf-8") == "of the checkout"


@pytest.mark.parametrize("repo", ["notes", "octo/..", "octo/.", "../octo/notes", "octo/a b", ""])
def test_only_an_owner_and_a_name_are_accepted(repo: str, tmp_path: Path) -> None:
    with pytest.raises(GitError) as exc:
        github_clone.clone_repository(repo, None)
    assert exc.value.code == "bad_repo"
    assert not (tmp_path / "home").exists()


def test_a_failed_clone_leaves_no_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(github_clone, "_clone_url", lambda repo: str(tmp_path / "missing"))
    with pytest.raises(GitError) as exc:
        github_clone.clone_repository("octo/notes", None)
    assert exc.value.code == "clone_failed"
    assert "octo/notes" in str(exc.value)
    assert not (tmp_path / "home" / "notes").exists()


def test_the_login_travels_in_the_environment_and_a_refusal_retries_without_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[list[str], dict[str, str]]] = []

    def fake_run(args: list[str], cwd: Path, *, timeout: float, extra_env: dict[str, str]):
        calls.append((args, extra_env))
        refused = bool(extra_env)
        return SimpleNamespace(returncode=1 if refused else 0, stdout="", stderr="fatal: refused")

    monkeypatch.setattr(git_ops, "_run", fake_run)
    login = "ghx-login-value"
    cred = github_link.Credential(login, "app")
    cloned = github_clone.clone_repository("octo/notes", cred)
    assert cloned.created is True
    assert len(calls) == 2
    first_args, first_env = calls[0]
    assert login not in " ".join(first_args)
    assert first_env["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraheader"
    assert first_env["GIT_CONFIG_VALUE_0"].startswith("AUTHORIZATION: basic ")
    assert login not in first_env["GIT_CONFIG_VALUE_0"]
    assert first_args[-2] == "https://github.com/octo/notes.git"
    assert calls[1][1] == {}


def test_connected_folders_name_their_github_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    on_github = tmp_path / "app"
    on_github.mkdir()
    _git(on_github, "init", "-q", "-b", "main")
    _git(on_github, "remote", "add", "origin", "git@github.com:octo/app.git")
    plain = tmp_path / "plain"
    plain.mkdir()
    projects = [
        SimpleNamespace(id="p1", path=str(on_github), scratch=False),
        SimpleNamespace(id="p2", path=str(plain), scratch=False),
        SimpleNamespace(id="p3", path=str(tmp_path / "gone"), scratch=False),
        SimpleNamespace(id="p4", path=str(on_github), scratch=True),
    ]
    monkeypatch.setattr(library, "list_projects", lambda include_archived=False: projects)
    monkeypatch.setattr(github_link, "bound_repository", lambda folder: "")
    assert github_clone.linked_repositories() == {"p1": "octo/app"}
    assert github_clone.linked_folders() == {"octo/app": str(on_github)}


def test_the_folder_of_a_repository_is_the_one_opened_last(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.ui.web import agentic_ide_git_routes as routes

    main = tmp_path / "app"
    worktree = tmp_path / "app-feature"
    for folder in (main, worktree):
        folder.mkdir()
    projects = [
        SimpleNamespace(id="p1", path=str(main), scratch=False, last_opened_at=10.0),
        SimpleNamespace(id="p2", path=str(worktree), scratch=False, last_opened_at=20.0),
    ]
    monkeypatch.setattr(library, "list_projects", lambda include_archived=False: projects)
    monkeypatch.setattr(github_link, "bound_repository", lambda folder: "Octo/App")
    assert routes.linked_github_repositories() == {
        "linked": {"p1": "Octo/App", "p2": "Octo/App"},
        "folders": {"octo/app": str(worktree)},
    }


def test_the_clone_route_answers_with_the_folder_or_the_reason(
    upstream: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi import HTTPException

    from dodaios.ui.web import agentic_ide_git_routes as routes

    monkeypatch.setattr(github_link, "credential", lambda: None)
    body = routes.clone_github_repository(routes.CloneRequest(repo="octo/notes"))
    assert body["created"] is True and Path(body["folder"]).is_dir()
    with pytest.raises(HTTPException) as exc:
        routes.clone_github_repository(routes.CloneRequest(repo="octo/.."))
    assert exc.value.status_code == 422
    assert exc.value.detail["code"] == "bad_repo"


def test_new_project_initializes_once() -> None:
    target = github_clone.start_project(" My project ", remote=False)
    assert target == github_clone.clone_home() / "My project"
    assert _git(target, "branch", "--show-current") == "main"
    (target / "notes").write_text("keep")
    with pytest.raises(GitError) as error:
        github_clone.start_project("My project", remote=False)
    assert error.value.code == "exists"
    assert (target / "notes").read_text() == "keep"


@pytest.mark.parametrize("value", ["..", ".git", "../outside", "C:outside", "a/b", " "])
def test_new_project_requires_one_name(value: str) -> None:
    with pytest.raises(GitError):
        github_clone.start_project(value, remote=False)


@pytest.mark.parametrize(
    "value",
    [
        "file:///tmp/project",
        "https://127.0.0.1/project",
        "https://user@example.com/project",
        "https://example.com/a/../project",
        "https://example.com/repo?token=bad",
    ],
)
def test_clone_rejects_non_public_sources(value: str) -> None:
    with pytest.raises(GitError) as error:
        github_clone.start_project(value, remote=True)
    assert error.value.code == "bad_url"


def test_public_clone_reserves_folder_and_cleans_failed_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = "https://example.org/group/repo.git"
    target = github_clone.clone_home() / "repo"
    monkeypatch.setattr(
        github_clone.socket, "getaddrinfo", lambda *a, **kw: [(2, 1, 6, "", ("8.8.8.8", 443))]
    )
    results = iter([1, 0])

    def run(args: list[str], cwd: Path, **kwargs: object) -> SimpleNamespace:
        assert target.is_dir()
        assert cwd == target.parent
        assert args[-4:] == ["clone", "--", url, str(target)]
        assert "http.curloptResolve=example.org:443:8.8.8.8" in args
        assert "http.followRedirects=false" in args
        return SimpleNamespace(returncode=next(results))

    monkeypatch.setattr(git_ops, "_run", run)
    with pytest.raises(GitError):
        github_clone.start_project(url, remote=True)
    assert not target.exists()
    assert github_clone.start_project(url, remote=True) == target


def test_project_source_route_returns_folder_or_validation_error() -> None:
    from fastapi import HTTPException

    from dodaios.ui.web import agentic_ide_git_routes as routes

    body = routes.start_project(routes.ProjectSourceRequest(source="new", value="demo"))
    assert Path(body["folder"]) == github_clone.clone_home() / "demo"
    with pytest.raises(HTTPException) as exc:
        routes.start_project(routes.ProjectSourceRequest(source="url", value="file:///demo"))
    assert exc.value.status_code == 422
    assert exc.value.detail["code"] == "bad_url"


def test_project_picker_reads_beyond_cached_recent_repositories(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.ui.web import agentic_ide_git_routes as routes

    cred = github_link.Credential("fixture", "app")
    monkeypatch.setattr(github_link, "credential", lambda: cred)
    monkeypatch.setattr(github_link, "_repos_cache", {})
    calls = []

    def page(token: str, query: str, variables: dict) -> dict:
        start = int(variables["after"] or 0)
        calls.append(start)
        return {
            "data": {
                "viewer": {
                    "login": "octo",
                    "repositories": {
                        "nodes": [
                            {"nameWithOwner": f"team/repo-{i}", "isPrivate": True}
                            for i in range(start, min(start + 100, 321))
                        ],
                        "pageInfo": {"hasNextPage": start < 300, "endCursor": str(start + 100)},
                    },
                }
            }
        }

    monkeypatch.setattr(github_link, "graphql", page)
    assert len(routes.github_repositories(refresh=False)["repos"]) == 300
    result = routes.github_repositories(refresh=False, complete=True)
    assert len(result["repos"]) == 321
    assert result["repos"][-1]["name"] == "team/repo-320"
    assert result["repos"][-1]["private"]
    assert calls == [0, 100, 200, 0, 100, 200, 300]
    assert routes.github_repositories(refresh=False, complete=True) == result
    assert len(calls) == 7


def test_repeated_repository_cursor_stops_pagination(monkeypatch: pytest.MonkeyPatch) -> None:
    page = {"pageInfo": {"hasNextPage": True, "endCursor": "same"}, "nodes": []}
    monkeypatch.setattr(
        github_link, "graphql", lambda *_: {"data": {"viewer": {"repositories": page}}}
    )
    with pytest.raises(github_link.GitHubError, match="next page"):
        github_link.list_repositories(
            github_link.Credential("fixture", "app"), complete=True, refresh=True
        )
