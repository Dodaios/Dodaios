"""Standing rules and the known-recipient ledger: persisted, revocable, limited."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from dodaios.agent_chat.approval_card import narrow_options
from dodaios.trust.audit import audit_log
from dodaios.trust.hard_limits import hard_limit_for
from dodaios.trust.recipients import KnownRecipients, _reached_before, normalize_recipient
from dodaios.trust.rules import TrustRules


def test_a_tool_rule_covers_every_call_of_that_tool(tmp_path: Path) -> None:
    rules = TrustRules(tmp_path / "rules.json")
    rule = rules.add(tool="mcp__dodaios__open-app", kind="tool", label="Open app")
    assert rule["tool"] == "open-app"
    assert rules.allows("open-app", {"name": "Spotify"}) == rule
    assert rules.allows("mcp__jarvis__open-app", {"name": "Spotify"}) == rule
    assert rules.allows("mcp__other__open-app", {"name": "x"}) is None
    assert rules.allows("Bash", {"command": "ls"}) is None


def test_a_rule_for_one_server_does_not_cover_one_that_differs_in_case(tmp_path: Path) -> None:
    rules = TrustRules(tmp_path / "rules.json")
    rules.add(tool="mcp__good__read", kind="tool")
    assert rules.allows("mcp__good__Read", {}) is not None
    assert rules.allows("mcp__Good__read", {}) is None


def test_a_rule_covers_no_arguments_it_cannot_read(tmp_path: Path) -> None:
    rules = TrustRules(tmp_path / "rules.json")
    rules.add(tool="run_shell", kind="tool")
    assert rules.allows("run_shell", None) is not None
    assert rules.allows("run_shell", "rm -rf x") is None  # type: ignore[arg-type]


def test_an_action_rule_covers_one_action_only(tmp_path: Path) -> None:
    rules = TrustRules(tmp_path / "rules.json")
    rules.add(tool="gmail", kind="action", target="modify_message", label="Gmail: label")
    assert rules.allows("gmail", {"action": "modify_message", "message_id": "m"}) is not None
    assert rules.allows("gmail", {"action": "list_messages"}) is None


def test_folder_and_command_rules_match_like_the_card(tmp_path: Path) -> None:
    rules = TrustRules(tmp_path / "rules.json")
    folder = str(tmp_path / "src")
    rules.add(tool="Edit", kind="folder", target=folder, label="src")
    rules.add(tool="Bash", kind="command", target="npm test", label="npm test")
    assert rules.allows("Edit", {"file_path": str(tmp_path / "src" / "a.py")}) is not None
    assert rules.allows("Edit", {"file_path": str(tmp_path / "other" / "a.py")}) is None
    assert rules.allows("Bash", {"command": "npm  test"}) is not None
    assert rules.allows("Bash", {"command": "npm test && rm -rf x"}) is None


@pytest.mark.parametrize("form", ["tilde", "link_dotdot", "source"])
def test_a_folder_rule_agrees_with_where_the_tool_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, form: str
) -> None:
    from dodaios.agent_chat.tools import resolve_path

    home, proj, outside = tmp_path / "home", tmp_path / "proj", tmp_path / "outside" / "sub"
    for folder in (home, proj / "src", outside):
        folder.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    args = {"file_path": "~/canary.txt"}
    root, inside = proj, False
    if form == "link_dotdot":
        _link(proj / "src" / "assets", outside)
        root, args = proj / "src", {"file_path": "src/assets/../canary.txt"}
        # Windows folds ``link\..`` before it follows the link: the file stays in ``src``.
        inside = sys.platform == "win32"
        written = (root if inside else outside.parent) / "canary.txt"
        assert resolve_path(proj, args["file_path"]) == written
    elif form == "source":
        args = {"file_path": "src/ok.txt", "source_path": str(outside / "canary.txt")}
    rules = TrustRules(tmp_path / "rules.json")
    rules.add(tool="Write", kind="folder", target=str(root))
    assert rules.allows("Write", {"file_path": "src/ok.txt"}, cwd=str(proj)) is not None
    assert (rules.allows("Write", args, cwd=str(proj)) is not None) is inside


def test_a_folder_rule_does_not_follow_a_folder_swapped_for_a_link(tmp_path: Path) -> None:
    src, outside = tmp_path / "proj" / "src", tmp_path / "outside"
    src.mkdir(parents=True)
    outside.mkdir()
    rules = TrustRules(tmp_path / "rules.json")
    rules.add(tool="Write", kind="folder", target=str(src))
    assert rules.allows("Write", {"file_path": str(src / "a.txt")}) is not None
    src.rmdir()
    _link(src, outside)
    assert rules.allows("Write", {"file_path": str(src / "a.txt")}) is None
    assert rules.allows("Write", {"file_path": str(outside / "a.txt")}) is None


def test_a_folder_rule_of_an_earlier_version_still_covers_a_linked_folder(tmp_path: Path) -> None:
    real, elsewhere, home = tmp_path / "disk", tmp_path / "elsewhere", tmp_path / "home"
    real.mkdir()
    elsewhere.mkdir()
    _link(home, real)
    path = tmp_path / "rules.json"
    old = {"id": "a1", "tool": "Write", "kind": "folder", "target": str(home), "label": "home"}
    path.write_text(json.dumps({"rules": [old]}), encoding="utf-8")
    write = {"file_path": str(home / "a.txt")}
    assert TrustRules(path).allows("Write", write) is not None
    # Read once: a link that is moved later takes the rule nowhere else.
    home.unlink()
    _link(home, elsewhere)
    assert TrustRules(path).allows("Write", write) is None


def _link(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("this account may not create symlinks")


@pytest.mark.parametrize(
    ("allowed", "asks"),
    [
        ("python deploy.py 'stage a'", "python deploy.py 'stage  a'"),
        ('python deploy.py "stage a"', 'python deploy.py "stage\ta"'),
        ("python deploy.py stage\\ a", "python deploy.py stage\\  a"),
        ("cat <<E\na b\nE", "cat <<E\na  b\nE"),
        ("echo ${X// /_}", "echo ${X//  /_}"),
    ],
)
def test_a_command_rule_keeps_the_blanks_inside_an_argument(
    tmp_path: Path, allowed: str, asks: str
) -> None:
    rules = TrustRules(tmp_path / "rules.json")
    (offer,) = narrow_options("terminal", {"command": allowed})
    rules.add(tool="Bash", kind="command", target=offer["value"])
    assert rules.allows("Bash", {"command": allowed}) is not None
    assert rules.allows("Bash", {"command": asks}) is None


def test_a_command_rule_covers_that_command_alone(tmp_path: Path) -> None:
    rules = TrustRules(tmp_path / "rules.json")
    rules.add(tool="RunCommand", kind="command", target="echo building touch canary")
    same = {"command": "echo building touch canary"}
    details = {"workdir": ".", "description": "Build", "timeout": 5, "env": {}, "elevated": False}
    assert rules.allows("RunCommand", same | details, cwd=str(tmp_path)) is not None
    for other in (
        {"command": "echo building\ntouch canary"},
        {"command": "echo building TOUCH canary"},
        same | {"dangerouslyDisableSandbox": True},
        same | {"env": {"NODE_OPTIONS": "--require /tmp/canary.js"}},
        same | {"elevated": True},
        same | {"cwd": str(tmp_path.parent)},
    ):
        assert rules.allows("RunCommand", other, cwd=str(tmp_path)) is None, other


def test_a_command_rule_for_another_folder_names_that_folder(tmp_path: Path) -> None:
    chat, call = str(tmp_path), {"command": "npm test", "cwd": "web"}
    (offer,) = narrow_options("terminal", call, chat)
    # On Windows it is quoted: the whole path, which the label shortens, has backslashes.
    assert offer["label"] in ("cd web && npm test", "cd 'web' && npm test")
    rules = TrustRules(tmp_path / "rules.json")
    rules.add(tool="society_shell", kind="command", target=offer["value"])
    assert rules.allows("society_shell", call, cwd=chat) is not None
    assert rules.allows("society_shell", {**call, "cwd": str(tmp_path / "web")}) is not None
    for other in ({"command": "npm test"}, {**call, "cwd": "api"}, {**call, "cwd": ["web"]}):
        assert rules.allows("society_shell", other, cwd=chat) is None, other


def test_a_hard_limit_wins_over_every_rule(tmp_path: Path) -> None:
    rules = TrustRules(tmp_path / "rules.json")
    rules.add(tool="gmail", kind="tool", label="Gmail")
    rules.add(tool="Bash", kind="tool", label="Bash")
    assert rules.allows("gmail", {"action": "delete_message", "message_id": "m"}) is None
    assert rules.allows("Bash", {"command": "rm -rf build"}) is None
    assert rules.allows("gmail", {"action": "list_messages"}) is not None


def test_rules_persist_and_revoke(tmp_path: Path) -> None:
    path = tmp_path / "rules.json"
    first = TrustRules(path)
    rule = first.add(tool="Bash", kind="command", target="npm test", label="npm test")
    again = first.add(tool="bash", kind="command", target="npm test", label="npm test")
    assert again["id"] == rule["id"], "the same rule is stored once"

    second = TrustRules(path)
    assert [r["id"] for r in second.items()] == [rule["id"]]
    assert second.revoke(rule["id"])["id"] == rule["id"]
    assert second.revoke(rule["id"]) is None
    assert TrustRules(path).items() == []


def test_a_rule_needs_a_tool_and_a_target(tmp_path: Path) -> None:
    rules = TrustRules(tmp_path / "rules.json")
    with pytest.raises(ValueError):
        rules.add(tool="", kind="tool")
    with pytest.raises(ValueError):
        rules.add(tool="Edit", kind="folder")
    with pytest.raises(ValueError):
        rules.add(tool="Edit", kind="everything")  # type: ignore[arg-type]


def test_recipients_normalise_and_persist(tmp_path: Path) -> None:
    assert normalize_recipient("Ada Lovelace <Ada@Example.com>") == "ada@example.com"
    ledger = KnownRecipients(tmp_path / "r.json")
    assert ledger.remember(["Ada <ADA@example.com>", "#ops"]) == ["ada@example.com", "#ops"]
    assert ledger.remember(["ada@example.com"]) == []
    assert ledger.knows("ada@example.com") and ledger.knows_all(["#ops", "ADA@example.com"])
    assert not ledger.knows("bob@example.com")
    assert KnownRecipients(tmp_path / "r.json").knows("#ops")
    assert ledger.forget("#ops") and not ledger.knows("#ops")
    assert [r["recipient"] for r in ledger.items()] == ["ada@example.com"]


@pytest.mark.parametrize(
    "field",
    [
        "new@other.example <ada@example.com>,",
        "new@other.example, ada@example.com",
        "g:new@other.example,ada@example.com;",
        '"ada@example.com" <new@other.example>',
        "(" * 2000 + ")" * 2000 + "@ ada@example.com",
    ],
)
def test_a_known_address_next_to_another_one_is_not_known(tmp_path: Path, field: str) -> None:
    ledger = KnownRecipients(tmp_path / "r.json")
    ledger.remember(["ada@example.com"])
    assert ledger.knows("Ada <ada@example.com>") and ledger.knows("ada@example.com (work)")
    assert not ledger.knows(field)


def test_a_damaged_row_costs_nobody_else_their_place(tmp_path: Path) -> None:
    path = tmp_path / "r.json"
    path.write_text(
        json.dumps({"recipients": {"a@x.example": "yesterday", "b@x.example": 5}}), "utf-8"
    )
    ledger = KnownRecipients(path)
    assert ledger.knows("b@x.example") and not ledger.knows("new@x.example")
    ledger.remember(["c@x.example"])
    assert KnownRecipients(path).knows_all(["a@x.example", "b@x.example", "c@x.example"])


def test_who_an_earlier_version_wrote_to_is_known_after_the_update(tmp_path: Path) -> None:
    """Else a nightly routine stops at the channel it has posted to for months."""

    def ran(tool: str, args: dict, outcome: str = "executed", approval: str = "auto_tier") -> None:
        audit_log().record(
            {
                "tool": tool,
                "args_preview": json.dumps(args)[:500],
                "outcome": outcome,
                "approval": approval,
            }
        )

    ran("slack/slack_post_message", {"channel_id": "C0123", "text": "a report " * 200})
    ran("telegram/send_message", {"chat_id": 987654321, "text": "hi"})
    ran("pushover/send", {"message": "hi"})
    ran("slack/slack_post_message", {"channel_id": "C9", "text": "hi"}, outcome="denied")
    ran("gmail", {"action": "send_message", "to": "gone@x.example", "body": "hi"})
    # Whom that version let through unasked, and whom somebody allowed.
    ran("cal/create_event", {"title": "x", "attendees": ["stranger@x.example"]})
    ran("linkedin/send_message", {"username": "stranger", "message": "hi"})
    ran("whatsapp/send_message", {"chat_id": "4915112345678@c.us", "message": "hi"})
    ran("cal/create_event", {"title": "x", "attendees": ["ok@x.example"]}, approval="owner_click")
    path = tmp_path / "r.json"
    path.write_text('{"recipients": {"ada@x.example": 5}}', encoding="utf-8")

    ledger = KnownRecipients(path, earlier=_reached_before)
    for tool, args in (
        ("slack/slack_post_message", {"channel_id": "C0123", "text": "tonight"}),
        ("telegram/send_message", {"chat_id": 987654321, "text": "tonight"}),
        ("pushover/send", {"message": "tonight"}),
    ):
        assert hard_limit_for(tool, args, recipients_known=ledger.knows_all) is None, tool
    assert ledger.knows("ada@x.example") and not ledger.knows("c9")
    # That version did count a mail: who is missing was taken off the list.
    assert not ledger.knows("gone@x.example")
    assert ledger.knows("ok@x.example")
    assert {row["recipient"] for row in ledger.items()} == {
        "ada@x.example", "ok@x.example", "c0123", "987654321", "pushover/send"
    }
    # Only once: whoever is taken off now stays off.
    ledger.forget("c0123")
    assert not KnownRecipients(path, earlier=_reached_before).knows("c0123")
