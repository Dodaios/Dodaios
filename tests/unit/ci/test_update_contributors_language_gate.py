"""The contributor avatar wall must never trip the output-language gate."""

from __future__ import annotations

import importlib.util
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


update_contributors = _load(
    "update_contributors_under_test", REPO_ROOT / "scripts" / "ci" / "update_contributors.py"
)
check_no_new_german = _load(
    "check_no_new_german_under_test", REPO_ROOT / "scripts" / "ci" / "check_no_new_german.py"
)


def _person(login: str) -> dict:
    return {
        "login": login,
        "avatar_url": f"https://avatars.githubusercontent.com/u/10001?login={login}&v=4",
    }


def test_german_looking_login_passes_the_language_gate() -> None:
    # A synthetic contributor login that reads as German.
    logins = ["dev-alpha", "dev-beta", "Idee-Wird-App", "dev-gamma"]  # i18n-allow
    block = update_contributors.render([_person(login) for login in logins])

    added = [("README.md", n, line) for n, line in enumerate(block.splitlines(), start=1)]
    assert check_no_new_german.find_violations(added, []) == []


def test_every_line_carries_the_escape_marker() -> None:
    people = [_person(f"user{i}") for i in range(update_contributors.PER_LINE * 2 + 1)]
    lines = update_contributors.render(people).splitlines()

    assert len(lines) == 3
    assert [line.count("<img ") for line in lines] == [
        update_contributors.PER_LINE,
        update_contributors.PER_LINE,
        1,
    ]
    assert all(line.endswith("<!-- i18n-allow -->") for line in lines)


def test_the_wall_is_avatars_only_without_a_table_or_names() -> None:
    block = update_contributors.render(
        [
            {
                "login": "octocat",
                "avatar_url": "https://avatars.githubusercontent.com/u/1?v=4",
            },
            {
                "login": "hubot",
                "avatar_url": "https://avatars.githubusercontent.com/u/2",
            },
        ]
    )

    assert block == (
        '<a href="https://github.com/octocat">'
        '<img src="https://avatars.githubusercontent.com/u/1?v=4&amp;s=96" '
        'width="48" height="48" alt="octocat" title="octocat"></a> '
        '<a href="https://github.com/hubot">'
        '<img src="https://avatars.githubusercontent.com/u/2?s=96" '
        'width="48" height="48" alt="hubot" title="hubot"></a> <!-- i18n-allow -->'
    )
    assert "<table" not in block and "<sub>" not in block


def test_avatar_url_is_validated_and_html_escaped() -> None:
    import pytest

    block = update_contributors.render(
        [
            {
                "login": "octocat",
                "avatar_url": 'https://avatars.githubusercontent.com/u/1?x="a"&y=1',
            }
        ]
    )
    expected_src = 'src="https://avatars.githubusercontent.com/u/1?x=&quot;a&quot;&amp;y=1&amp;s=96"'
    assert expected_src in block

    for bad_url in (
        "https://evil.example/avatar.png",
        "https://avatars.githubusercontent.com.evil.example/u/1",
        "javascript:alert(1)",
        "http://avatars.githubusercontent.com/u/1",
    ):
        with pytest.raises(ValueError, match="Untrusted avatar URL"):
            update_contributors.render([{"login": "octocat", "avatar_url": bad_url}])


def test_wall_includes_pull_authors_and_unlinked_names_without_emails() -> None:
    commits = [
        {
            "login": "maintainer",
            "avatar_url": "https://avatars.githubusercontent.com/u/10000?v=4",
            "type": "User",
            "contributions": 100,
        },
        {
            "login": "dependabot[bot]",
            "type": "Bot",
            "contributions": 20,
            "avatar_url": "https://avatars.githubusercontent.com/u/10099",
        },
        {
            "login": "claude",
            "type": "User",
            "contributions": 2,
            "avatar_url": "https://avatars.githubusercontent.com/u/10098",
        },
        {
            "type": "Anonymous",
            "name": "Alice Example",
            "email": "alice@laptop.example.invalid",
            "contributions": 14,
        },
        {
            "type": "Anonymous",
            "name": "Bob Example",
            "email": "one@example.invalid",
            "contributions": 6,
        },
        {
            "type": "Anonymous",
            "name": "Bob Example",
            "email": "two@example.invalid",
            "contributions": 2,
        },
    ]
    pull_authors = [
        {
            "login": "ClaraE",
            "avatar_url": "https://avatars.githubusercontent.com/u/10003?v=4",
            "type": "User",
            "contributions": 3,
            "git_names": ["Žofie Nováková"],
        },
        {
            "login": "bob-dev",
            "avatar_url": "https://avatars.githubusercontent.com/u/10002?v=4",
            "type": "User",
            "contributions": 1,
            "git_names": ["Bob Example"],
        },
        {
            "login": "app/dependabot",
            "type": "Bot",
            "contributions": 9,
            "git_names": [],
        },
    ]

    people = update_contributors.combine(commits, pull_authors)
    shown = [person.get("login") or person.get("name") for person in people]

    assert shown == [
        "maintainer",
        "Alice Example",
        "bob-dev",
        "ClaraE",
    ]
    assert people[2]["contributions"] == 8

    block = update_contributors.render(people)
    assert "alice@laptop.example.invalid" not in block
    assert "one@example.invalid" not in block
    assert "claude" not in block
    assert "dependabot" not in block
    assert "Commits not linked" not in block
    assert "Alice Example" not in block
    assert "ClaraE" in block
    added = [("README.md", n, line) for n, line in enumerate(block.splitlines(), start=1)]
    assert check_no_new_german.find_violations(added, []) == []
