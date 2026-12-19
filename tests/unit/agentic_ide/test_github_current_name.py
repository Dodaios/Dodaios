"""A folder's GitHub repository is labelled with the name GitHub gives it today.

A repository renamed on GitHub (``Personal-Jarvis`` → ``Dodaios``) keeps working
under its old name: GitHub redirects, so a checkout whose remote still says the
old name never notices. Only the label did — the thread composer showed the old
name for a cloud thread that really ran on the renamed repository.
"""

from __future__ import annotations

import subprocess

import httpx
import pytest

from dodaios.agentic_ide import github_link
from dodaios.core.http_pool import SyncHttpClientPool

#: The real lookup, taken before the suite-wide fixture swaps in an offline one.
_REAL_LOOKUP = github_link._lookup_current_name


@pytest.fixture
def github(monkeypatch):  # noqa: ANN001
    """GitHub answering from ``routes`` (path → (status, json or redirect))."""
    calls: list[str] = []
    routes: dict[str, tuple[int, dict]] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        status, body = routes.get(request.url.path, (404, {"message": "Not Found"}))
        if status == 301:
            return httpx.Response(301, headers={"Location": body["location"]})
        return httpx.Response(status, json=body)

    monkeypatch.setattr(github_link, "_lookup_current_name", _REAL_LOOKUP)
    pool = SyncHttpClientPool(timeout_s=5.0, transport=httpx.MockTransport(handler))
    monkeypatch.setattr(github_link, "_POOL", pool)
    monkeypatch.setattr(github_link, "credential", lambda: None)
    return routes, calls


def test_a_renamed_repository_is_shown_under_its_new_name(github):
    routes, _calls = github
    routes["/repos/octo/Personal-Jarvis"] = (
        301,
        {"location": "https://api.github.com/repositories/42"},
    )
    routes["/repositories/42"] = (200, {"full_name": "Dodaios/Dodaios"})

    assert github_link.current_repository("octo/Personal-Jarvis") == "Dodaios/Dodaios"


def test_the_answer_is_reused_instead_of_asking_github_each_time(github):
    routes, calls = github
    routes["/repos/octo/app"] = (200, {"full_name": "octo/app"})

    assert github_link.current_repository("octo/app") == "octo/app"
    assert github_link.current_repository("Octo/App") == "octo/app"
    assert len(calls) == 1


@pytest.mark.parametrize("status", [404, 403, 500])
def test_without_an_answer_the_name_stays_as_written(github, status):
    routes, _calls = github
    routes["/repos/octo/private"] = (status, {"message": "nope"})

    assert github_link.current_repository("octo/private") == "octo/private"


def test_offline_the_name_stays_as_written(monkeypatch):
    def offline(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(github_link, "_lookup_current_name", _REAL_LOOKUP)
    pool = SyncHttpClientPool(timeout_s=5.0, transport=httpx.MockTransport(offline))
    monkeypatch.setattr(github_link, "_POOL", pool)
    monkeypatch.setattr(github_link, "credential", lambda: None)

    assert github_link.current_repository("octo/app") == "octo/app"


def test_not_a_repository_name_is_never_sent_to_github(github):
    _routes, calls = github
    assert github_link.current_repository("") == ""
    assert github_link.current_repository("not a repo") == "not a repo"
    assert calls == []


def test_a_folder_whose_remote_still_has_the_old_name_shows_the_new_one(
    github, tmp_path, monkeypatch
):
    routes, _calls = github
    routes["/repos/octo/Personal-Jarvis"] = (200, {"full_name": "Dodaios/Dodaios"})
    monkeypatch.setattr(github_link, "_store_path", lambda: tmp_path / "choices.json")
    folder = tmp_path / "Personal Jarvis"
    folder.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=folder, check=True)
    subprocess.run(
        ["git", "remote", "add", "origin", "https://github.com/octo/Personal-Jarvis.git"],
        cwd=folder,
        check=True,
    )

    assert github_link.folder_repository(folder) == "Dodaios/Dodaios"


def test_a_folder_picked_under_the_old_name_shows_the_new_one(github, tmp_path, monkeypatch):
    routes, _calls = github
    routes["/repos/octo/Personal-Jarvis"] = (200, {"full_name": "Dodaios/Dodaios"})
    monkeypatch.setattr(github_link, "_store_path", lambda: tmp_path / "choices.json")
    folder = tmp_path / "work"
    folder.mkdir()
    github_link.bind_repository(folder, "octo/Personal-Jarvis")

    assert github_link.folder_repository(folder) == "Dodaios/Dodaios"


def test_a_folder_without_a_github_repository_has_none(github, tmp_path, monkeypatch):
    monkeypatch.setattr(github_link, "_store_path", lambda: tmp_path / "choices.json")
    assert github_link.folder_repository(tmp_path) == ""
