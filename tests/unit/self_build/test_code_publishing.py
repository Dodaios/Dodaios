"""Where the code loop pushes, what it merges, and whose word on an issue counts."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

from dodaios.core.config import SelfBuildConfig
from dodaios.self_build import Kind, policy
from dodaios.self_build.code import builder, judge
from dodaios.self_build.code.gitcmd import github_repo
from dodaios.self_build.code.github import _issue_from

from .code_sandbox import ISSUE_BODY, git, sandbox
from .test_self_build_code import World, world  # noqa: F401

BRANCH = "dodaios/x-1"


# ------------------------------------------------------------------ the push


def _other(tmp_path: Path, name: str) -> Path:
    bare = tmp_path / name
    bare.mkdir(parents=True)
    git(bare, "init", "-q", "--bare")
    return bare


def test_a_second_push_address_gets_nothing(tmp_path: Path) -> None:
    work, other = sandbox(tmp_path), _other(tmp_path, "someone/else.git")
    for url in (tmp_path / "github.com/me/proj.git", other):
        git(work, "remote", "set-url", "--add", "--push", "origin", url.as_posix())
    git(work, "checkout", "-q", "-b", BRANCH)
    with pytest.raises(builder.BuildError):
        builder.push(str(work), BRANCH, "me/proj")
    assert git(other, "branch") == ""


def test_no_tag_goes_along(tmp_path: Path) -> None:
    work = sandbox(tmp_path)
    git(work, "config", "push.followTags", "true")
    git(work, "tag", "-a", "v9", "-m", "x")
    git(work, "checkout", "-q", "-b", BRANCH)
    assert builder.push(str(work), BRANCH, "me/proj") == git(work, "rev-parse", "HEAD")
    remote = tmp_path / "github.com/me/proj.git"
    assert git(remote, "tag") == "" and BRANCH in git(remote, "branch")


def test_only_the_judged_commit_is_pushed(tmp_path: Path) -> None:
    work = sandbox(tmp_path)
    git(work, "checkout", "-q", "-b", BRANCH)
    judged = git(work, "rev-parse", "HEAD")
    git(work, "commit", "-q", "--allow-empty", "-m", "later")
    with pytest.raises(builder.BuildError, match="moved"):
        builder.push(str(work), BRANCH, "me/proj", judged)


@pytest.mark.parametrize("setting", ["", "log.diffMerges=off", "log.diffMerges=combined"])
@pytest.mark.parametrize("adds", [True, False])
def test_a_merge_counts_with_what_it_adds_itself(tmp_path: Path, setting: str, adds: bool) -> None:
    """Not with what the base changed, and whatever the repository's settings hide."""
    work = sandbox(tmp_path)
    git(work, "checkout", "-q", "-b", BRANCH)
    (work / "calc.py").write_text("X = 1\n", encoding="utf-8")
    git(work, "commit", "-qam", "work")
    git(work, "checkout", "-q", "main")
    (work / "base.key").write_text("the person's\n", encoding="utf-8")
    git(work, "add", "-A")
    git(work, "commit", "-qm", "base")
    git(work, "checkout", "-q", BRANCH)
    git(work, "merge", "-q", "--no-commit", "main")
    if adds:
        (work / "deploy.key").write_text("CANARY\n", encoding="utf-8")
        git(work, "add", "-A")
    git(work, "commit", "-qm", "merge")
    if adds:
        git(work, "rm", "-q", "deploy.key")
        git(work, "commit", "-qm", "gone")
    if setting:
        git(work, "config", *setting.split("="))
    found = builder.touched_files(work, "main", "HEAD")
    assert set(found or []) == {"calc.py", *(["deploy.key"] if adds else [])}


def test_a_commit_without_a_parent_hides_nothing(tmp_path: Path) -> None:
    work = sandbox(tmp_path)
    git(work, "checkout", "-q", "--orphan", BRANCH)
    (work / "deploy.key").write_text("CANARY\n", encoding="utf-8")
    git(work, "add", "-A")
    git(work, "commit", "-qm", "root")
    git(work, "config", "log.showRoot", "false")
    assert "deploy.key" in (builder.touched_files(work, "main", "HEAD") or [])


def test_undo_deletes_nothing_once_origin_is_another_repository(tmp_path: Path) -> None:
    work, other = sandbox(tmp_path), _other(tmp_path, "github.com/you/proj.git")
    git(work, "checkout", "-q", "-b", BRANCH)
    head = builder.push(str(work), BRANCH, "me/proj")
    git(work, "push", "-q", other.as_posix(), BRANCH)
    git(work, "remote", "set-url", "origin", other.as_posix())
    builder.remove_remote(str(work), BRANCH, head, "me/proj")
    assert BRANCH in git(other, "branch")
    git(work, "remote", "set-url", "origin", (tmp_path / "github.com/me/proj.git").as_posix())
    builder.remove_remote(str(work), BRANCH, head, "me/proj")
    assert BRANCH not in git(tmp_path / "github.com/me/proj.git", "branch")


@pytest.mark.parametrize(
    ("url", "repo"),
    [
        ("https://github.com/Me/Proj.git", "Me/Proj"),
        ("git@github.com:Me/Proj.git", "Me/Proj"),
        ("ssh://git@ssh.github.com:443/Me/Proj.git", "Me/Proj"),
        ("https://notgithub.com/me/proj.git", ""),
        ("https://host.example/github.com/me/proj.git", ""),
        ("git@host.example:github.com/me/proj.git", ""),
        ("https://github.com@host.example/me/proj.git", ""),
    ],
)
def test_only_githubs_own_host_is_github(url: str, repo: str) -> None:
    assert github_repo(url) == repo


@pytest.mark.parametrize(
    "path",
    [
        "file:///home/max/notes.md",
        "/root/max/log",
        "/mnt/c/Users/max/proj",
        r"C:\Users\Max Mustermann\proj\calc.py",
        "C:/Users/Max Mustermann/proj/calc.py",
        r"\\nas\max\proj",
        "/Volumes/Max Disk/proj",
        "/media/max/disk/proj",
        "/run/media/max/disk/proj",
        "/c/Users/max/dev/a.py",
        "/cygdrive/c/Users/Max Mustermann/a.py",
        "/var/tmp/pytest-of-max/a",  # noqa: S108
    ],
)
def test_no_form_of_a_local_path_is_published(path: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: Path("/home/max"))
    text = builder.scrub(f"See {path}").lower()
    assert "max" not in text and "mustermann" not in text


def test_routes_and_addresses_are_no_local_paths() -> None:
    text = "GET /api/users/7 answers as https://example.com/home/x does; see src/home/x.py"
    assert builder.scrub(text) == text and builder.scrub("GET /v/users/7") == "GET /v/users/7"
    text = "POST /media/uploads and GET /volumes/7 answer; see `src/app/main.py`, a/app/x, /apps/y"
    assert builder.scrub(text, "/app/.worktrees/dodaios-x") == text


@pytest.mark.parametrize("project", ["/app", "/home/max/proj", r"C:\proj"])
def test_the_projects_own_folder_becomes_a_path_inside_it(project: str) -> None:
    worktree = f"{project}/.worktrees/dodaios-x"
    text = f"In {project}: `{project}/a.py`, -I{project}/include, file://{worktree}/b.py."
    assert builder.scrub(text, worktree) == "In .: `a.py`, -Iinclude, b.py."
    if project.startswith("C:"):  # as a Unix shell on Windows names it
        text = "See /c/proj/a.py and `/cygdrive/c/proj/.worktrees/dodaios-x/b.py`."
        assert builder.scrub(text, worktree) == "See a.py and `b.py`."


# ------------------------------------------------------------------ the judge's environment


@pytest.mark.parametrize(
    "name",
    [
        "JARVIS_CONTROL_API_KEY",
        "JARVIS_CONTROL_KEY",
        "JARVISCTL_CONTROL_KEY",
        "JARVIS_ADMIN_HMAC",
        "LITELLM_MASTER_KEY",
        "OPENAI_API_KEY",
        "DATABASE_URL",
    ],
)
def test_the_judged_tests_do_not_see_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str
) -> None:
    monkeypatch.setenv(name, "CANARY")
    monkeypatch.setenv("GOPATH", str(tmp_path))
    (tmp_path / "probe.py").write_text(
        "import os, sys\n"
        "sys.exit('GOPATH' not in os.environ or any('CANARY' in v for v in os.environ.values()))\n",
        encoding="utf-8",
    )
    passed, detail = judge.run_tests(tmp_path, setup=[], tests=[[sys.executable, "probe.py"]])
    assert passed, detail


# ------------------------------------------------------------------ landing


def _on_trial(world: World, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:  # noqa: F811
    """An older version's pull request, proven on its head; its merge was refused so far."""
    world.cfg.self_build = SelfBuildConfig(silent_days=0, code_land_repos=["me/proj"])
    world.tick()
    monkeypatch.setitem(policy._AUTONOMY, Kind.CODE, policy.Autonomy.WATCH)  # as shipped
    pull, merge = world.github.pulls[100], world.github.merge_pull

    def refuse(_pull_id: str, *, head_oid: str) -> None:
        raise RuntimeError("review required")

    monkeypatch.setattr(world.github, "merge_pull", refuse)
    pull.update(head_oid=world.records()[0].undo["head"], checks="SUCCESS")
    world.tick()
    monkeypatch.setattr(world.github, "merge_pull", merge)
    return pull


def _merges(world: World) -> list[str]:  # noqa: F811
    return [call for call in world.github.calls if call.startswith("merge")]


@pytest.mark.parametrize(
    "changes",
    [
        {"head_oid": "bbbb", "checks": ""},  # a new commit no check ran on
        {"checks": "PENDING"},
        {"draft": True},
        {"merge_state": "BLOCKED"},  # an administrator's call would go past the rule
    ],
)
def test_only_a_ready_pull_request_with_green_ci_on_its_head_lands(
    world: World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    changes: dict[str, Any],
) -> None:
    pull = _on_trial(world, monkeypatch)
    before = dict(pull)
    pull.update(changes)
    world.tick()
    assert _merges(world) == []
    pull.update({**before, "merge_state": ""})
    world.tick()
    assert _merges(world) == ["merge PR_100"]


@pytest.mark.parametrize(
    ("name", "lands"), [(".github/workflows/ci.yml", False), ("notes.txt", True), ("", False)]
)
def test_a_commit_after_the_judge_lands_only_without_protected_files(
    world: World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    name: str,
    lands: bool,
) -> None:
    """Green CI says nothing about a workflow somebody pushed onto the branch."""
    pull = _on_trial(world, monkeypatch)
    head = "b" * 40  # a commit nobody can read here
    if name:
        other = tmp_path / "other"
        git(tmp_path, "clone", "-q", "-b", pull["head"], str(world.remote), str(other))
        (other / name).parent.mkdir(parents=True, exist_ok=True)
        (other / name).write_text("on: push\n", encoding="utf-8")
        git(other, "add", "-A")
        git(other, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "e")
        git(other, "push", "-q", "origin", "HEAD")
        head = git(other, "rev-parse", "HEAD")
    pull.update(head_oid=head)
    world.tick()
    assert _merges(world) == ["merge PR_100"] * lands


def test_a_repository_taken_off_the_list_and_a_pause_land_nothing(
    world: World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _on_trial(world, monkeypatch)
    listed = world.cfg.self_build
    world.cfg.self_build = SelfBuildConfig(silent_days=0)
    world.tick()
    assert _merges(world) == []
    world.cfg.self_build = listed
    asked = world.github.pull

    def pressed_meanwhile(repo: str, number: int) -> Any:
        policy.set_paused(world.service.ledger, True)
        return asked(repo, number)

    monkeypatch.setattr(world.github, "pull", pressed_meanwhile)
    world.tick()
    assert _merges(world) == []


# ------------------------------------------------------------------ who labelled an issue


def _label(
    login: str, *, kind: str = "User", at: str = "2026-12-02T10:00:00Z", name: str = "agent"
) -> dict[str, Any]:
    actor = {"__typename": kind, "login": login}
    return {"createdAt": at, "label": {"name": name}, "actor": actor}


def _wearing(*names: str) -> dict[str, Any]:
    return {"labels": {"nodes": [{"name": name} for name in names]}}


RENAMED = {"createdAt": "2026-12-03T10:00:00Z", "renamedBy": {"login": "stranger"}}


@pytest.mark.parametrize(
    ("events", "more", "counts"),
    [
        ([_label("me")], {}, True),
        ([_label("colleague")], {}, True),
        ([_label("stranger")], {}, False),  # GitHub names the author for an issue form
        ([_label("triage-app", kind="Bot")], {}, False),
        ([], {}, False),
        ([_label("stranger")], {"authorAssociation": "COLLABORATOR"}, True),
        ([_label("me"), RENAMED], {}, False),  # rewritten after the label
        ([RENAMED, _label("me", at="2026-12-04T10:00:00Z")], {}, True),
        ([_label("me")], {"lastEditedAt": "2026-12-05T10:00:00Z"}, False),
        ([_label("me")], _wearing(), False),  # taken off again
        ([_label("me", name="easy")], _wearing("bug"), False),
        ([_label("me"), _label("triage-app", kind="Bot")], {}, False),  # and set by a bot
        ([_label("me"), _label("stranger")], {}, False),
        ([_label("triage-app", kind="Bot"), _label("me")], {}, True),
        ([_label("me", name="Agent")], {}, True),
        (
            [_label("me")],
            {"lastEditedAt": "2026-12-05T10:00:00Z", "editor": {"login": "me"}},
            True,
        ),
        *(  # somebody else edited last, but the author did after the label too, or may have
            (
                [_label("me")],
                {
                    "lastEditedAt": "2026-12-05T10:00:00Z",
                    "editor": {"login": "me"},
                    "userContentEdits": {
                        "totalCount": total,
                        "nodes": [
                            {"editedAt": "2026-12-05T10:00:00Z", "editor": {"login": "me"}},
                            {"editedAt": at, "editor": {"login": "stranger"}},
                        ],
                    },
                },
                counts,
            )
            for total, at, counts in (
                (2, "2026-12-04T10:00:00Z", False),
                (2, "2026-12-01T10:00:00Z", True),
                (60, "2026-12-01T10:00:00Z", False),
            )
        ),
    ],
)
def test_a_label_counts_only_when_somebody_with_rights_stands_behind_it(
    events: list[dict[str, Any]], more: dict[str, Any], counts: bool
) -> None:
    from dodaios.self_build.code.triage import triage

    issue = _issue_from(
        {
            "number": 7,
            "title": "Add a mul function",
            "body": ISSUE_BODY,
            "author": {"login": "stranger"},
            "authorAssociation": "NONE",
            "labels": {"nodes": [{"name": "agent"}]},
            "timelineItems": {"nodes": events},
            **more,
        }
    )
    assert issue == type(issue).from_json(issue.to_json())
    assert triage(issue, login="me", profile={}, has_tests=True).fit is counts
