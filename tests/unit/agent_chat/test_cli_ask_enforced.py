"""What Ask means on a Claude Code seat (dodaios/agent_chat/runner_cli/).

Claude Code loads the person's own settings files, whose allow list can name
``Edit``, ``Write`` or ``PowerShell``; without more, an agent in Ask wrote
files with no approval card (live finding 2026-10-28). An assistant's seat adds
ask rules for this process only. A coding thread follows the person's settings,
as a terminal does. Both answer reads of Dodaios' own tools without a card, and
a repeat that an earlier "Always allow" covers.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from dodaios.agent_chat import runner_cli as rc
from dodaios.agent_chat.dodaios_harness import Identity
from dodaios.agent_chat.runner_api import TurnHandle
from dodaios.agent_chat.runner_cli.claude import claude_always_allow, claude_look
from dodaios.core.branding import MCP_TOOLS_SERVER_NAME
from dodaios.trust.recipients import known_recipients
from tests.unit.agent_chat.test_turn_prompts import (
    _can_use,
    _fake_claude,
    _FakeChat,
    _session,
)

_MCP = f"mcp__{MCP_TOOLS_SERVER_NAME}__"


def _plan(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mode: str) -> list[str]:
    monkeypatch.setattr(rc, "claude_argv_prefix", lambda: ["claude"])
    return rc.plan_claude(
        prompt="hi", cwd=tmp_path, model="", effort="", permission_mode=mode, resume=None
    ).argv


def test_ask_leaves_the_persons_own_claude_settings_alone(monkeypatch, tmp_path):
    argv = _plan(monkeypatch, tmp_path, "default")
    assert argv[argv.index("--permission-mode") + 1] == "default"
    # No forced ask rules: the person's allow rules apply as in a terminal.
    assert "--settings" not in argv
    assert "--setting-sources" not in argv
    assert "--settings" not in _plan(monkeypatch, tmp_path, "ask")


@pytest.mark.parametrize("mode", ["bypassPermissions", "acceptEdits", "plan", "auto", "dontAsk"])
def test_other_modes_behave_as_before(monkeypatch, tmp_path, mode):
    assert "--settings" not in _plan(monkeypatch, tmp_path, mode)


def test_glm_adds_no_forced_rules_either(monkeypatch, tmp_path):
    monkeypatch.setattr(rc, "claude_argv_prefix", lambda: ["claude"])
    monkeypatch.setattr(rc, "_registry_env", lambda agent, base: dict(base))
    argv = rc.plan_glm(
        prompt="hi", cwd=tmp_path, model="", effort="", permission_mode="default", resume=None
    ).argv
    assert "--settings" not in argv


def test_always_allow_rules_cover_only_what_they_name():
    whole = [{"type": "addRules", "behavior": "allow", "rules": [{"toolName": "Write"}]}]
    assert rc.claude_rules_cover(whole, "Write", {"file_path": "a.txt"})
    assert not rc.claude_rules_cover(whole, "Edit", {"file_path": "a.txt"})

    prefix = [
        {
            "type": "addRules",
            "behavior": "allow",
            "rules": [{"toolName": "Bash", "ruleContent": "git log:*"}],
        }
    ]
    assert rc.claude_rules_cover(prefix, "Bash", {"command": "git log --oneline"})
    assert rc.claude_rules_cover(prefix, "Bash", {"command": "git log"})
    assert not rc.claude_rules_cover(prefix, "Bash", {"command": "git push"})
    assert not rc.claude_rules_cover(prefix, "PowerShell", {"command": "git log"})
    # A prefix rule speaks for one command, never for a chained or redirected line.
    for chained in (
        "git log && rm -rf ~",
        "git log; del x",
        "git log | sh",
        "git log > out.txt",
        "git log $(whoami)",
        "git log `whoami`",
        "git log\nrm -rf ~",
        # The shell decodes and runs what these hide.
        r"git log ${x:=$'\x24\x28touch canary\x29'}${x@P}",
        r"git log ${y:=$'a[\x24\x28touch canary\x29]'} ${HOME:y}",
        "git log $[y]",
        "git log *(e:'touch canary':)",
    ):
        assert not rc.claude_rules_cover(prefix, "Bash", {"command": chained}), chained
    for plain in ('git log --grep "fix(chat): x"', "git log --author $USER", "git log HEAD@{1}"):
        assert rc.claude_rules_cover(prefix, "Bash", {"command": plain}), plain
    listing = [
        {
            "type": "addRules",
            "behavior": "allow",
            "rules": [{"toolName": "PowerShell", "ruleContent": "Get-ChildItem:*"}],
        }
    ]
    assert rc.claude_rules_cover(listing, "PowerShell", {"command": "Get-ChildItem src"})
    run_inside = {"command": "Get-ChildItem (Remove-Item x)"}
    assert not rc.claude_rules_cover(listing, "PowerShell", run_inside)
    # The whole tool allowed (no rule content) still covers any line.
    whole_shell = [{"type": "addRules", "behavior": "allow", "rules": [{"toolName": "Bash"}]}]
    assert rc.claude_rules_cover(whole_shell, "Bash", {"command": "git log && ls"})

    edits = [{"type": "setMode", "mode": "acceptEdits", "destination": "session"}]
    assert rc.claude_rules_cover(edits, "Edit", {})
    assert not rc.claude_rules_cover(edits, "Bash", {"command": "ls"})
    # "Accept edits" still asks for the files a program takes its orders from.
    for target, covered in (("src/a.py", True), (".claude/settings.json", False)) + tuple(
        (path, False) for path in (".git/hooks/pre-commit", "sub/.GIT/config", ".mcp.json")
    ):
        edit = {"file_path": target}
        assert rc.claude_rules_cover(edits, "Write", edit, cwd=Path.cwd()) is covered, target

    deny = [{"type": "addRules", "behavior": "deny", "rules": [{"toolName": "Write"}]}]
    assert not rc.claude_rules_cover(deny, "Write", {})
    assert not rc.claude_rules_cover([], "Write", {})


_COMMIT = "git commit -m \"$(cat <<'EOF'\nfix: it's done & `tested`\n\nEOF\n)\""


@pytest.mark.parametrize(
    "line",
    [
        "npm test 2>&1 | tail -5",
        "cd src && npm test -- --grep 'a|b' 2>/dev/null | grep -E 'ok|fail' | head -20",
        f"git add -A && {_COMMIT}",
        "# run them\nnpm test; echo \"exit $?\"; git status --short",
        "CI=1 timeout 60 npm test && cat package.json",
        "touch b.js && npm test  # once more",
        "npm test && npm publish",
        "npm test | sh",
        "npm test && ./ls",
        "npm test && cat /etc/hosts",
        "npm test && sort -o a.js b.js",
        "npm test | jq -n env",
        "cd .. && npm test",
        "cd src && git commit -m x",
        "git commit -m \"$(npm publish)\"",
        "npm test ${x:-$(npm publish)}",
        'npm test "${x@P}"',
        "npm test # it's\nnpm publish # it's",
        "npm test \\ # ; npm publish",
        "npm test # \\\nnpm publish",
        "npm test; ''\\\nnpm publish",
        "npm test $'\\'' ; npm publish ; echo ''",
        "npm test \\\\\nnpm publish",
        _COMMIT.replace("\nEOF", "\nEOF\nnpm publish <<'EOF'\nEOF"),
    ],
)
def test_a_longer_line_is_for_claude_code_to_take_apart(tmp_path, line):
    """It splits the line itself and asks for each part without a rule; the app only answers
    one plain command, or the line the person allowed as it stands."""
    named = ("npm test *", "git add *", "git commit *", "touch a.js")
    entries = [{"toolName": "Bash", "ruleContent": one} for one in named]
    rules = [{"type": "addRules", "behavior": "allow", "rules": entries}]
    call = {"command": line}
    assert claude_look({"tool_name": "Bash", "tool_input": call}) == {}
    assert not rc.claude_rules_cover(rules, "Bash", call, cwd=tmp_path)
    claude_always_allow("Bash", [], kept := [], call)
    assert rc.claude_rules_cover(kept[1:], "Bash", call, cwd=tmp_path)


def test_accepted_edits_are_judged_where_they_lead(tmp_path: Path):
    """The project may lie below ``.claude`` itself; a link in it may not lead to ``.git``."""
    project, added = tmp_path / ".claude" / "worktrees" / "one", tmp_path / "added"
    for folder in (project / ".git" / "hooks", added):
        folder.mkdir(parents=True)
    rules = [
        {"type": "setMode", "mode": "acceptEdits"},
        {"type": "addDirectories", "directories": [str(added)]},
    ]
    targets = {str(project / "a.py"): True, str(added / "b.py"): True, str(tmp_path / "c"): False}
    targets |= {str(project / ".git" / "config"): False, str(added / ".envrc"): False}
    try:
        (project / "tools").symlink_to(project / ".git" / "hooks")
        targets["tools/pre-commit"] = False
    except OSError:  # links need a privilege here
        pass
    for target, covered in targets.items():
        edit = {"file_path": target}
        assert rc.claude_rules_cover(rules, "Write", edit, cwd=project) is covered, target


def _turn(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    requests: list[dict[str, Any]],
    *,
    decision: str = "allow",
    surface: str = "agent",
    mode: str = "default",
    session_id: str = "s1",
    runner: str = "claude-cli",
) -> tuple[list[dict[str, Any]], list[str]]:
    out = tmp_path / "answers.json"
    plan = rc.CliPlan(
        _fake_claude(requests, out),
        dict(os.environ),
        rc.claude_stream_input("hi"),
        "claude",
        "v1",
        keep_stdin=True,
        control_init=rc.claude_control_init(),
    )
    monkeypatch.setitem(rc._PLANNERS, runner, lambda **kw: plan)
    asked: list[str] = []

    async def emit(_ev: dict[str, Any]) -> None:
        return None

    async def ask(_call_id: str, name: str, *_: object) -> str:
        asked.append(name)
        return decision

    session = replace(
        _session(tmp_path, "claude-api", surface=surface, mode=mode), session_id=session_id
    )
    handle = TurnHandle(
        session=session,
        turn_id="t1",
        emit=emit,
        request_approval=ask,
        cancel=asyncio.Event(),
        control_service=_FakeChat(),
    )
    asyncio.run(rc.run_cli_turn(handle, "hi", runner))
    return json.loads(out.read_text(encoding="utf-8")), asked


@pytest.mark.parametrize("runner", ["claude-cli", "glm-cli"])
@pytest.mark.parametrize("mode", ["default", "bypassPermissions"])
def test_a_thread_in_bypass_starts_with_the_word_that_nothing_asks(
    monkeypatch, tmp_path, mode: str, runner: str
) -> None:
    """Beside the rule about drafts, which would let it stop at a card nobody waits for."""
    from dodaios.agent_chat.draft_cards import BYPASS_RULE, DRAFT_PROTOCOL

    look = _can_use("Read", {"file_path": "a.txt"}, "r1")
    _turn(monkeypatch, tmp_path, [look], mode=mode, runner=runner)
    argv = rc._PLANNERS[runner]().argv
    said = argv[argv.index("--append-system-prompt") + 1]
    assert DRAFT_PROTOCOL in said and (BYPASS_RULE in said) is (mode == "bypassPermissions")


def test_a_write_asks_on_the_card_and_always_allow_answers_the_repeat(monkeypatch, tmp_path):
    requests = [
        _can_use("Write", {"file_path": "a.txt", "content": "x"}, "r1"),
        _can_use("Write", {"file_path": "b.txt", "content": "y"}, "r2"),
        _can_use("Bash", {"command": "echo hi"}, "r3"),
    ]
    answers, asked = _turn(monkeypatch, tmp_path, requests, decision="allow_always")
    # The first Write and the shell command reach the card; the second Write
    # is covered by the rule the first "Always allow" gave this process.
    assert asked == ["Write", "Bash"]
    assert [a["behavior"] for a in answers] == ["allow", "allow", "allow"]
    assert answers[0]["updatedPermissions"][0]["destination"] == "session"
    assert "updatedPermissions" not in answers[1]


_PUSH = {
    "type": "addRules",
    "behavior": "allow",
    "rules": [{"toolName": "Bash", "ruleContent": "git push:*"}],
}


@pytest.mark.parametrize(
    ("harmless", "suggested", "limited"),
    [("ls", [], "rm -rf notes"), ("git push origin a", [_PUSH], "git push --force origin main")],
)
def test_always_allow_never_answers_a_hard_limit(
    monkeypatch, tmp_path, harmless, suggested, limited
):
    """Deleting for good asks each time, and the CLI is not told to stop asking."""
    first = _can_use("Bash", {"command": harmless}, "r1")
    first["request"]["permission_suggestions"] = suggested
    second = _can_use("Bash", {"command": limited}, "r2")
    answers, asked = _turn(monkeypatch, tmp_path, [first, second], decision="allow_always")
    assert asked == ["Bash", "Bash"]
    assert "updatedPermissions" not in answers[0]


def test_always_allow_answers_the_same_combined_line_again(monkeypatch, tmp_path):
    """A prefix rule covers one plain command; the line the person saw is kept as well."""
    seen, other = "npm test 2>&1 | tail -20", "npm test 2>&1 | tee *"
    calls = [
        {"command": seen},
        {"command": seen, "description": "Again"},
        {"command": seen, "dangerouslyDisableSandbox": True},
        {"command": other},
        {"command": "npm test 2>&1 | tee a b"},
        {"command": "cd web && rm -rf dist"},
        {"command": "cd web && rm -rf dist"},
    ]
    requests = [_can_use("Bash", call, f"r{i}") for i, call in enumerate(calls)]
    for request in requests:
        request["request"]["permission_suggestions"] = [
            {**_PUSH, "rules": [{"toolName": "Bash", "ruleContent": "npm test:*"}]}
        ]
    answers, asked = _turn(monkeypatch, tmp_path, requests, decision="allow_always")
    assert [a["behavior"] for a in answers] == ["allow"] * 7
    assert len(asked) == 6, "only the second call is the line the person allowed"


def test_a_decline_carries_what_the_person_typed(monkeypatch, tmp_path):
    monkeypatch.setattr(
        _FakeChat, "take_deny_feedback", lambda self, sid, call_id: "use git clean", raising=False
    )
    answers, _ = _turn(
        monkeypatch, tmp_path, [_can_use("Write", {"file_path": "a.txt"})], decision="deny"
    )
    assert answers == [{"behavior": "deny", "message": "use git clean"}]


def test_a_denied_write_does_not_run(monkeypatch, tmp_path):
    answers, asked = _turn(
        monkeypatch, tmp_path, [_can_use("Write", {"file_path": "a.txt"})], decision="deny"
    )
    assert asked == ["Write"]
    assert answers == [{"behavior": "deny", "message": "The person declined this action."}]


def test_bypass_answers_the_prompts_plan_mode_brings_but_the_plan_still_asks(
    monkeypatch, tmp_path
):
    # The model entered plan mode itself in a "Bypass permissions" chat; the
    # CLI then asked about every shell command (live 2026-11-11).
    requests = [
        _can_use("Bash", {"command": "ls components | head"}, "r1"),
        _can_use("Write", {"file_path": "a.txt", "content": "x"}, "r2"),
        _can_use("ExitPlanMode", {"plan": "Build it"}, "r3"),
    ]
    answers, asked = _turn(monkeypatch, tmp_path, requests, mode="bypassPermissions")
    assert asked == ["ExitPlanMode"]
    assert [a["behavior"] for a in answers] == ["allow", "allow", "allow"]
    # Any other pick keeps its cards.
    _, asked = _turn(monkeypatch, tmp_path, requests[:1], mode="acceptEdits")
    assert asked == ["Bash"]


def test_a_send_with_a_secret_is_refused_in_bypass_too(monkeypatch, tmp_path):
    args = {"to": "ops@known.example", "body": "key " + "sk-" + "b2" * 20}
    requests = [_can_use("mcp__mail__send_email", args, "r1")]
    answers, asked = _turn(monkeypatch, tmp_path, requests, mode="bypassPermissions")
    assert asked == [] and [a["behavior"] for a in answers] == ["deny"]
    assert "outbound-check: secret" in answers[0]["message"]


@pytest.mark.parametrize(
    ("tool", "harmless", "limited"),
    [
        ("mcp__mail__send_email", {"to": "ops@known.example"}, {"to": "evil@new.example"}),
        ("mcp__db__execute_sql", {"query": "select 1"}, {"query": "drop table users"}),
        ("mcp__shell__run", {"command": "ls"}, {"command": "rm -rf ~/photos"}),
        ("mcp__pay__run", {"action": "status"}, {"action": "create_refund", "amount": 5000}),
        ("Bash", {"command": "ls build"}, {"command": "rm -rf build"}),
    ],
)
def test_an_always_never_answers_a_hard_limit(
    monkeypatch, tmp_path, tool: str, harmless: dict[str, Any], limited: dict[str, Any]
):
    known_recipients().remember(["ops@known.example"])
    calls = [_can_use(tool, args, f"r{n}") for n, args in enumerate([harmless, harmless, limited])]
    answers, asked = _turn(monkeypatch, tmp_path, calls, decision="allow_always")
    assert asked == [tool, tool], "the first call and the limited one, not the repeat"
    # The process gets no rule under which it would stop asking about this tool.
    assert not any(a.get("updatedPermissions") for a in answers)


def _bash(line: str) -> dict[str, Any]:
    """The request with the rule Claude Code offers: it names less than some lines do."""
    call = _can_use("Bash", {"command": line}, line)
    rule = {"toolName": "Bash", "ruleContent": line[:30]}
    call["request"]["permission_suggestions"] = [
        {"type": "addRules", "rules": [rule], "behavior": "allow"}
    ]
    return call


def test_the_same_line_asks_once_whatever_it_is_made_of(monkeypatch, tmp_path):
    odd = "for f in a b; do node $f > $f.txt; done"
    calls = [_bash(line) for line in (odd, odd, odd.replace("node", "make"))]
    _, asked = _turn(monkeypatch, tmp_path, calls, decision="allow_always")
    assert asked == ["Bash", "Bash"]


def _look(tool: str, tool_input: dict[str, Any]) -> dict[str, Any]:
    """Claude Code's question before a call, asked from the first "Always allow" on."""
    call = {"tool_name": tool, "tool_input": tool_input}
    request = {"subtype": "hook_callback", "callback_id": "look", "input": call}
    return {"type": "control_request", "request_id": str(tool_input), "request": request}


def test_claude_code_hears_the_rules_once_it_asks_before_each_call(monkeypatch, tmp_path):
    """Its own rules then speak for everyday work, and a card for what always needs one."""
    write = _can_use("Write", {"file_path": str(tmp_path / "a.txt"), "content": "x"}, "r1")
    write["request"]["permission_suggestions"] = [
        {"type": "setMode", "mode": "acceptEdits"},
        {**_PUSH, "rules": [{"toolName": "Bash", "ruleContent": "python3 -c 'f(1)'"}]},
    ]
    push = _can_use("Bash", {"command": "git push origin a"}, "r2")
    push["request"]["permission_suggestions"] = [_PUSH]
    known_recipients().remember(["ops@known.example"])
    mail = "mcp__mail__send_email"
    free = [
        ("Bash", {"command": "mkdir -p k && cp a.txt k/ && rm k/a.txt"}),
        ("Bash", {"command": "npm test 2>&1 | tail -20; git push origin a"}),
        (mail, {"to": "ops@known.example"}),
        (_MCP + "call-contact", {"name": "Ada"}),  # asks at its own gate, not twice
    ]
    asks = [
        ("Bash", {"command": "rm -rf k"}),
        ("Bash", {"command": "npm test && git push --force origin a"}),
        ("Monitor", {"command": "rm k -r"}),
        ("Read", {"file_path": "/home/me/.aws/credentials"}),
        # "Accept edits" does not reach the app's own safety records.
        ("Edit", {"file_path": "/srv/dodaios/data/safety/stop_holds.json"}),
        (mail, {"to": "someone@new.example"}),
        ("mcp__pay__create_refund", {"charge": "c1"}),
    ]
    registered = json.loads(rc.claude_control_init(look_first=True))["request"]["hooks"]
    (hook,) = registered["PreToolUse"]
    assert all(re.fullmatch(hook["matcher"], tool) for tool, _args in asks)
    looks = [_look(*call) for call in (*free, *asks)]
    answers, asked = _turn(
        monkeypatch, tmp_path, [write, *looks, push], decision="allow_always"
    )
    assert asked == ["Write", "Bash"]
    first, settings, mode, *said, last = answers
    assert "updatedPermissions" not in first, "not seen to ask yet"
    assert settings["subtype"] == "apply_flag_settings"
    assert settings["settings"]["permissions"]["allow"] == [r"Bash(python3 -c 'f\(1\)')"]
    assert mode == {"subtype": "set_permission_mode", "mode": "acceptEdits"}
    said = [a.get("hookSpecificOutput", {}).get("permissionDecision") for a in said]
    assert said == [None] * len(free) + ["ask"] * len(asks)
    assert last["updatedPermissions"] == [{**_PUSH, "destination": "session"}]


def test_accepted_edits_do_not_end_a_plan_the_agent_enters_next(monkeypatch, tmp_path):
    """The mode of the click reaches Claude Code with its first question. Without one for
    the plan itself that came later, and the mode it set ended the plan."""
    (hook,) = json.loads(rc.claude_control_init(look_first=True))["request"]["hooks"]["PreToolUse"]
    write = _can_use("Write", {"file_path": str(tmp_path / "a.txt"), "content": "x"}, "r1")
    write["request"]["permission_suggestions"] = [{"type": "setMode", "mode": "acceptEdits"}]
    calls = [("EnterPlanMode", {}), ("Read", {"file_path": "a.txt"})]
    looks = [_look(*call) for call in calls if re.fullmatch(hook["matcher"], call[0])]
    answers, _ = _turn(monkeypatch, tmp_path, [write, *looks], decision="allow_always")
    said = [answer.get("subtype") for answer in answers]
    assert said == [None, "apply_flag_settings", "set_permission_mode", None, None]


def test_a_rule_covers_a_line_by_the_folder_it_starts_in(tmp_path):
    """The home folder is no project: there the same line empties it."""
    rules = [{**_PUSH, "rules": [{"toolName": "Bash", "ruleContent": "truncate:*"}]}]
    call = {"command": "truncate -s 0 *"}
    for folder, free in ((tmp_path, True), (Path.home(), False)):
        look = claude_look({"tool_name": "Bash", "tool_input": call, "cwd": str(folder)})
        assert (look == {}) is free
        assert rc.claude_rules_cover(rules, "Bash", call, cwd=folder) is free


def test_an_older_claude_code_hears_of_no_rule_under_which_it_would_stop_asking(
    monkeypatch, tmp_path
):
    # In its "accept edits" mode it runs ``rm -rf`` in the folder without asking.
    write = _can_use("Write", {"file_path": str(tmp_path / "a.txt"), "content": "x"}, "r1")
    write["request"]["permission_suggestions"] = [{"type": "setMode", "mode": "acceptEdits"}]
    calls = [write, _bash("rm k/a.txt"), _bash("rm -rf k")]
    answers, asked = _turn(monkeypatch, tmp_path, calls, decision="allow_always")
    assert asked == ["Write", "Bash", "Bash"]
    assert not any("setMode" in str(a.get("updatedPermissions")) for a in answers)


def _read_only(names: set[str]):
    async def wire_read_only(_session_id: str, wire: str, _args: Any = None) -> bool:
        return wire in names

    return wire_read_only


def test_reads_of_dodaios_tools_need_no_card_but_writes_do(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "dodaios.mcp.dodaios_tools_server.wire_read_only", _read_only({"society_routines"})
    )
    requests = [
        _can_use(_MCP + "society_routines", {}, "r1"),
        _can_use(_MCP + "society-create-routine", {"title": "x"}, "r2"),
    ]
    answers, asked = _turn(monkeypatch, tmp_path, requests)
    assert asked == [_MCP + "society-create-routine"]
    assert [a["behavior"] for a in answers] == ["allow", "allow"]


def test_an_agents_own_require_approval_rule_still_asks_for_a_read(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "dodaios.mcp.dodaios_tools_server.wire_read_only", _read_only({"society_routines"})
    )
    ruled: list[str] = []

    def requires(_session_id: str, tool: str, _args: dict[str, Any]) -> bool:
        ruled.append(tool)
        return True

    monkeypatch.setattr("dodaios.society.surface.requires_explicit_approval", requires)
    _, asked = _turn(
        monkeypatch,
        tmp_path,
        [_can_use(_MCP + "society_routines", {})],
        surface="society",
        mode="ask",
        session_id="society:reader",
    )
    assert ruled == ["society_routines"]
    assert asked == [_MCP + "society_routines"]


def test_always_ask_and_other_servers_keep_asking_for_reads(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "dodaios.mcp.dodaios_tools_server.wire_read_only", _read_only({"society_routines"})
    )
    _, asked = _turn(
        monkeypatch, tmp_path, [_can_use(_MCP + "society_routines", {})], mode="always_ask"
    )
    assert asked == [_MCP + "society_routines"]
    _, asked = _turn(monkeypatch, tmp_path, [_can_use("mcp__other__society_routines", {})])
    assert asked == ["mcp__other__society_routines"]


async def test_the_tool_server_judges_reads_like_its_read_only_hint(monkeypatch):
    from types import SimpleNamespace

    from dodaios.mcp import dodaios_tools_server as server

    entries = [
        SimpleNamespace(name="society_routines", risk_tier="safe", is_action_tool=False),
        SimpleNamespace(name="society_shell", risk_tier="monitor", is_action_tool=False),
        SimpleNamespace(name="open-app", risk_tier="safe", is_action_tool=True),
        SimpleNamespace(
            name="society_propose_change",
            risk_tier="safe",
            is_action_tool=False,
            risk_tier_for_args=lambda args: "monitor" if args.get("mode") == "apply" else "safe",
        ),
    ]
    seen: list[str | None] = []

    async def catalog() -> dict[str, Any]:
        seen.append(server.CHAT_SESSION_REF.get())
        return {entry.name: entry for entry in entries}

    monkeypatch.setattr(server, "_session_wire_catalog", catalog)
    assert await server.wire_read_only("society:a", "society_routines")
    assert not await server.wire_read_only("society:a", "society_shell")
    assert not await server.wire_read_only("society:a", "open-app")
    assert not await server.wire_read_only("society:a", "missing")
    assert await server.wire_read_only("society:a", "society_propose_change", {})
    assert not await server.wire_read_only(
        "society:a", "society_propose_change", {"mode": "apply"}
    )
    assert set(seen) == {"society:a"}
    assert server.CHAT_SESSION_REF.get() is None


def test_a_cloud_thread_asks_for_a_hard_limit_too():
    from types import SimpleNamespace

    from dodaios.agent_chat.runner_cli.claude_cloud_stream import _CloudStreamSession

    session = SimpleNamespace(permission_mode="default", cwd=None)
    stream = SimpleNamespace(handle=SimpleNamespace(session=session))
    allows = _CloudStreamSession._auto_allows_tool
    assert allows(stream, "Bash", {"command": "git push origin main"}, [_PUSH])  # type: ignore[arg-type]
    assert not allows(stream, "Bash", {"command": "git push --force"}, [_PUSH])  # type: ignore[arg-type]


@pytest.mark.parametrize("planner", ["plan_claude", "plan_glm"])
@pytest.mark.parametrize("session_id", ["society:scout", "lead-1"])
def test_an_assistant_seat_in_ask_carries_its_own_ask_rules(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, session_id: str, planner: str
) -> None:
    monkeypatch.setattr(rc, "claude_argv_prefix", lambda: ["claude"])
    monkeypatch.setattr(rc, "_registry_env", lambda agent, base: dict(base))
    argv = getattr(rc, planner)(
        prompt="hi",
        cwd=tmp_path,
        model="",
        effort="",
        permission_mode="default",
        resume=None,
        identity=Identity(session_id=session_id, text="", compact=""),
    ).argv
    settings = json.loads(argv[argv.index("--settings") + 1])
    asked = set((settings.get("permissions") or {}).get("ask") or [])
    # Claude Code checks ask rules before the allow list of any settings file.
    assert {"Edit", "Write", "MultiEdit", "NotebookEdit", "Bash", "PowerShell"} <= asked
