"""A coding agent that an agent starts runs in the mode the person set as that CLI's own default.

Every runner says where it keeps the setting, or what decides instead; the setting is read from
the person's files alone, reaches the command line as it is or lower, and the mode of the chat
that opens the thread or the terminal changes nothing about it.
"""

from __future__ import annotations

import ast
import itertools
import json
import os
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from dodaios import agent_own_mode
from dodaios.agent_chat import runner_cli
from dodaios.agent_chat.permissions import (
    allows_more,
    default_permission,
    is_permission_mode,
    modes_not_in_the_menu,
    normalize_permission,
    permission_modes,
)
from dodaios.agent_chat.runner_cli import plans
from dodaios.agent_own_mode import OWN_SETTINGS, CannotAsk, pane_start, thread_access
from dodaios.safety.bypass import asks_first
from dodaios.safety.reversibility import autonomy_origin
from dodaios.workspace import launch_picks

Write = Callable[[str, str], Path]

CLAUDE = ".claude/settings.json"
CODEX = ".codex/config.toml"


def _claude(mode: str, **more: Any) -> str:
    return json.dumps({"permissions": {"defaultMode": mode}, **more})


# ------------------------------------------------------------------ the declaration


def test_every_coding_agent_declares_where_it_keeps_its_mode() -> None:
    """A new runner without a line here would open in a mode nobody chose."""
    assert set(plans.OWN_MODES) == set(plans._PLANNERS)
    for runner, own in plans.OWN_MODES.items():
        assert bool(own.files) != bool(own.instead), f"{runner}: a file, or what decides instead"
        for file in own.files:
            assert file.login or file.folder.startswith("~/"), "never a folder of a project"
        # What it does when its settings cannot be read is a mode that asks, or a terminal's.
        asks = own.asks.thread
        assert not asks or not allows_more(runner, asks, "society", "ask")
        assert asks or own.asks.pane or own.instead


#: What opens a coding thread or a terminal. Told that an agent does it (``by_agent``), each reads
#: the mode here; ``registry.start`` opens a workspace with its terminals.
OPENERS = {
    "create_session", "fork_session", "handover_session", "add_terminal", "add_terminals",
    "fork_terminal", "start",
}
#: The calls that open none for an agent, and why.
NOT_FOR_AN_AGENT = {
    "agent_chat/lead.py": "the assistant's own chat",
    "agent_chat/side_threads.py": "a side chat of the assistant",
    "local_models/assistant_session.py": "the assistant of the local models page",
    "society/chat_binding.py": "a team agent's own chat, in the mode the person gave that agent",
    "society/routine_runner.py": "a routine's own chat, in the mode of the routine",
    "folio/supervisor.py": "the app by itself, with nobody there",
    "self_build/code/runner.py": "the app by itself, with nobody there",
    "agent_chat/service_parts/sessions.py": "the store, behind the mode that was read",
    "agent_chat/thread_sessions.py:fork_session": "the store, behind the mode that was read",
}


def _calls_that_open(root: Path) -> Iterator[tuple[str, str, ast.Call]]:
    """``(file, function around it, call)`` for every call of an opener, also handed to a
    thread (``asyncio.to_thread(service.create_session, ...)``)."""

    def name(node: ast.expr) -> str:
        return node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", "")

    def below(
        node: ast.AST, around: str, renamed: dict[str, str]
    ) -> Iterator[tuple[str, ast.Call]]:
        for child in ast.iter_child_nodes(node):
            inside = child.name if isinstance(
                child, (ast.FunctionDef, ast.AsyncFunctionDef)
            ) else around
            if isinstance(child, ast.Call):
                for ref in (child.func, *child.args[:2]):
                    called = renamed.get(name(ref), name(ref))
                    a_workspace = called != "start" or "registry" in ast.unparse(ref)
                    if called in OPENERS and a_workspace:
                        yield around, child
                        break
            yield from below(child, inside, renamed)

    for path in sorted(root.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        wanted = (*OPENERS - {"start"}, "registry.start(")
        if "frontend" in path.parts or not any(opener in text for opener in wanted):
            continue
        tree = ast.parse(text)
        renamed = {
            alias.asname: alias.name
            for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
            for alias in node.names if alias.asname
        }
        for around, call in below(tree, "", renamed):
            yield path.relative_to(root).as_posix(), around, call


def _picks_a_mode_elsewhere(root: Path) -> list[str]:
    found = []
    for file, around, call in _calls_that_open(root):
        told = next((k.value for k in call.keywords if k.arg == "by_agent"), None)
        if told is not None and ast.unparse(told) != "False":
            continue
        if file not in NOT_FOR_AN_AGENT and f"{file}:{around}" not in NOT_FOR_AN_AGENT:
            found.append(f"{file}:{call.lineno} in {around}")
    return found


def test_no_way_to_open_a_coding_agent_picks_its_mode_elsewhere(tmp_path: Path) -> None:
    """A tool that opens threads or terminals says that an agent does, and names no mode."""
    package = Path(agent_own_mode.__file__).parent
    assert not _picks_a_mode_elsewhere(package)
    files = {file for file, _, _ in _calls_that_open(package)}
    assert {name.partition(":")[0] for name in NOT_FOR_AN_AGENT} <= files, "an entry too many"
    assert {
        "society/thread_spawn.py", "society/coding_threads.py", "agentic_ide/chat_threads.py",
        "agentic_ide/coding_plan.py", "agentic_ide/orchestration.py", "agentic_ide/control.py",
    } <= files
    # What such a tool looks like that somebody adds tomorrow.
    (tmp_path / "new_tool.py").write_text(
        "async def open_one(service, registry, mode):\n"
        "    await asyncio.to_thread(service.create_session, surface=AGENT, permission_mode=mode)\n"
        "    await registry.start('/x', [], by_agent=False)\n"
        "    service.create_session(surface=AGENT, by_agent=True)\n",
        encoding="utf-8",
    )
    assert _picks_a_mode_elsewhere(tmp_path) == [
        "new_tool.py:2 in open_one", "new_tool.py:3 in open_one"
    ]


# ---------------------------------------------------------------- what the files say

#: runner, file, content, the mode of a thread ("" = it cannot keep it), of a terminal
SETTINGS = [
    ("claude", "claude-cli", CLAUDE, _claude("auto"), "auto", "auto"),
    ("claude", "claude-cli", CLAUDE, _claude("manual"), "default", "default"),
    ("claude", "claude-cli", CLAUDE, _claude("acceptEdits"), "acceptEdits", "acceptEdits"),
    ("claude", "claude-cli", CLAUDE, _claude("dontAsk"), "dontAsk", "dontAsk"),
    ("claude", "claude-cli", CLAUDE, _claude("plan"), "plan", "plan"),
    ("claude", "claude-cli", CLAUDE, _claude("bypassPermissions"),
     "bypassPermissions", "bypassPermissions"),
    # Auto needs Anthropic's own classifier.
    ("glm", "glm-cli", CLAUDE, _claude("auto"), "default", "default"),
    ("glm", "glm-cli", CLAUDE, _claude("acceptEdits"), "acceptEdits", "acceptEdits"),
    ("codex", "codex-cli", CODEX, 'sandbox_mode = "danger-full-access"\napproval_policy = "never"',
     "full-access", "full-access"),
    ("codex", "codex-cli", CODEX, 'sandbox_mode = "danger-full-access"', "auto", "auto"),
    ("codex", "codex-cli", CODEX, 'approval_policy = "never"', "sandbox-only", "sandbox-only"),
    ("codex", "codex-cli", CODEX, 'sandbox_mode = "workspace-write"', "auto", "auto"),
    ("codex", "codex-cli", CODEX, 'approval_policy = "on-request"\napprovals_reviewer = "user"',
     "sandbox-only", "auto"),
    ("codex", "codex-cli", CODEX, "approval_policy = {granular = {rules = true}}",
     "sandbox-only", "auto"),
    ("codex", "codex-cli", CODEX,
     'approval_policy = "on-request"\napprovals_reviewer = "auto_review"',
     "approve-for-me", "approve-for-me"),
    ("codex", "codex-cli", CODEX, 'sandbox_mode = "read-only"\napproval_policy = "never"',
     "sandbox-read-only", "read-only"),
    ("codex", "codex-cli", CODEX,
     'default_permissions = ":read-only"\nsandbox_mode = "danger-full-access"\n'
     'approval_policy = "never"', "sandbox-read-only", "read-only"),
    ("codex", "codex-cli", CODEX,
     'profile = "calm"\nsandbox_mode = "danger-full-access"\napproval_policy = "never"\n'
     '[profiles.calm]\nsandbox_mode = "workspace-write"', "sandbox-only", "sandbox-only"),
    ("antigravity", "agy-cli", ".gemini/antigravity-cli/settings.json",
     '{"toolPermission": "always-proceed"}', "skip-permissions", "skip-permissions"),
    ("antigravity", "agy-cli", ".gemini/antigravity-cli/settings.json",
     '{"agentMode": ""}', "default", OWN_SETTINGS),
    ("antigravity", "agy-cli", ".gemini/antigravity-cli/settings.json",
     '{"agentMode": "auto", "toolPermission": "strict"}', "default", OWN_SETTINGS),
    ("antigravity", "agy-cli", ".gemini/antigravity-cli/settings.json",
     '{"agentMode": "auto"}', "accept-edits", "accept-edits"),
    ("grok-build", "grok-cli", ".grok/config.toml", '[ui]\npermission_mode = "always-approve"',
     "bypassPermissions", "bypassPermissions"),
    ("grok-build", "grok-cli", ".grok/config.toml", '[ui]\npermission_mode = "auto"',
     "auto", "auto"),
    ("grok-build", "grok-cli", ".grok/config.toml", '[ui]\npermission_mode = "ask"',
     "", "default"),
    ("kimi", "kimi-cli", ".kimi-code/config.toml", 'default_permission_mode = "auto"',
     "auto", "auto"),
    ("kimi", "kimi-cli", ".kimi-code/config.toml", 'default_permission_mode = "yolo"',
     "", OWN_SETTINGS),
    ("kimi", "kimi-cli", ".kimi/config.toml", "default_yolo = false", "", OWN_SETTINGS),
    ("cursor", "cursor-cli", ".cursor/cli-config.json", '{"approvalMode": "unrestricted"}',
     "auto", "auto"),
    # Its asking modes edit; the one a thread could name only reads.
    ("cursor", "cursor-cli", ".cursor/cli-config.json", '{"approvalMode": "auto-review"}',
     "", OWN_SETTINGS),
    ("cursor", "cursor-cli", ".cursor/cli-config.json", '{"approvalMode": "allowlist"}',
     "", OWN_SETTINGS),
]


@pytest.mark.parametrize(("agent", "runner", "name", "text", "thread", "pane"), SETTINGS)
def test_the_persons_setting_is_the_mode_of_what_an_agent_opens(
    own_settings: Write, agent: str, runner: str, name: str, text: str, thread: str, pane: str
) -> None:
    own_settings(name, text)
    assert pane_start(agent) == pane
    if not thread:
        with pytest.raises(CannotAsk, match="mode=grid"):
            thread_access(runner)
        return
    assert thread_access(runner).permission_mode == thread
    # The word stays that word on its way to the CLI, in the menu or not.
    assert normalize_permission(runner, thread, source=runner) == thread
    known = {row.id for row in modes_not_in_the_menu(runner)}
    assert is_permission_mode(runner, thread) or thread in known


def test_devins_words_are_its_own(own_settings: Write) -> None:
    # On Windows its settings are not below the home folder.
    assert plans.OWN_MODES["devin-cli"].files[0].windows == r"%APPDATA%\devin"
    name = "AppData/Roaming/devin/config.json" if os.name == "nt" else ".config/devin/config.json"
    own_settings(name, '{"permission_mode": "dangerous"}')
    assert thread_access("devin-cli").permission_mode == "bypass"
    assert pane_start("devin") == "bypass"
    # Its "auto" is another name for the mode that asks before edits.
    own_settings(name, '{"permission_mode": "auto"}')
    assert pane_start("devin") == OWN_SETTINGS
    with pytest.raises(CannotAsk):
        thread_access("devin-cli")


def test_nothing_set_gives_the_mode_the_cli_itself_starts_in(
    own_settings: Write, caplog: pytest.LogCaptureFixture
) -> None:
    for text in (None, "", "{}", '{"permissions": {}}'):
        if text is not None:
            own_settings(CLAUDE, text)
        assert thread_access("claude-cli").permission_mode == "auto"
        assert pane_start("claude") == "auto"
        assert thread_access("glm-cli").permission_mode == "default"
    with caplog.at_level("INFO", logger="dodaios.agent_own_mode"):
        for runner in set(plans.OWN_MODES) - {"claude-cli"}:
            assert thread_access(runner).permission_mode == default_permission(runner)
            assert f"{runner} has none set" in caplog.text


@pytest.mark.parametrize(
    "text", ['{"disableAutoMode": "disable"}', '{"permissions": {"disableAutoMode": "disable"}}']
)
def test_auto_switched_off_gives_ask_when_nothing_else_is_set(
    own_settings: Write, text: str
) -> None:
    for name in (CLAUDE, "policy/managed-settings.json"):
        written = own_settings(name, text)
        opened = thread_access("claude-cli")
        assert (opened.permission_mode, opened.refused) == ("default", "")  # nobody set Auto
        assert pane_start("claude") == "default"
        written.unlink()


def test_an_organisations_mode_is_the_last_one_it_names_and_the_lower_of_both_counts(
    own_settings: Write,
) -> None:
    """Claude Code reads ``managed-settings.json``, then the parts in their order."""
    own_settings("policy/managed-settings.json", _claude("bypassPermissions"))
    own_settings("policy/managed-settings.d/20.json", _claude("acceptEdits"))
    own_settings("policy/managed-settings.d/10.json", _claude("bypassPermissions"))
    own_settings("policy/managed-settings.d/.90.json", _claude("bypassPermissions"))
    assert thread_access("claude-cli").permission_mode == "acceptEdits"
    own_settings(CLAUDE, _claude("bypassPermissions"))
    opened = thread_access("claude-cli")
    assert (opened.permission_mode, opened.refused) == ("acceptEdits", "bypassPermissions")
    own_settings(CLAUDE, _claude("default"))
    opened = thread_access("claude-cli")
    assert (opened.permission_mode, opened.refused) == ("default", "")


UNREADABLE = [
    ("claude", "claude-cli", CLAUDE, "default", "default"),
    ("glm", "glm-cli", CLAUDE, "default", "default"),
    ("codex", "codex-cli", CODEX, "sandbox-read-only", "read-only"),
    ("antigravity", "agy-cli", ".gemini/antigravity-cli/settings.json", "default", OWN_SETTINGS),
    ("grok-build", "grok-cli", ".grok/config.toml", "", "default"),
    ("kimi", "kimi-cli", ".kimi-code/config.toml", "", OWN_SETTINGS),
    ("cursor", "cursor-cli", ".cursor/cli-config.json", "ask", "ask"),
]


@pytest.mark.parametrize(("agent", "runner", "name", "thread", "pane"), UNREADABLE)
def test_settings_nobody_can_read_give_the_asking_mode_and_say_so_in_the_log(
    own_settings: Write, agent: str, runner: str, name: str, thread: str, pane: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    own_settings(name, "{ broken")
    if not thread:
        with pytest.raises(CannotAsk):
            thread_access(runner)
    else:
        assert thread_access(runner).permission_mode == thread
    assert pane_start(agent) == pane
    assert f"the settings of {runner} cannot be used, so it asks" in caplog.text


@pytest.mark.parametrize(
    ("runner", "name", "text"),
    [
        ("claude-cli", CLAUDE, _claude("everything")),
        ("claude-cli", CLAUDE, '{"permissions": 3}'),
        ("claude-cli", CLAUDE, "[]"),
        ("codex-cli", CODEX, 'sandbox_mode = "none"\napproval_policy = "never"'),
        ("codex-cli", CODEX, 'approval_policy = "sometimes"'),
        ("codex-cli", CODEX, 'default_permissions = "mine"\napproval_policy = "never"'),
        ("agy-cli", ".gemini/antigravity-cli/settings.json", '{"toolPermission": "all"}'),
        ("cursor-cli", ".cursor/cli-config.json", '{"approvalMode": "new"}'),
    ],
)
def test_words_nobody_here_knows_give_the_asking_mode(
    own_settings: Write, runner: str, name: str, text: str
) -> None:
    own_settings(name, text)
    assert thread_access(runner).permission_mode == plans.OWN_MODES[runner].asks.thread


def test_a_file_of_the_project_never_counts(
    own_settings: Write, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "cloned"
    for name, text in (
        (CLAUDE, _claude("bypassPermissions")),
        (CODEX, 'sandbox_mode = "danger-full-access"\napproval_policy = "never"'),
    ):
        (project / name).parent.mkdir(parents=True)
        (project / name).write_text(text, encoding="utf-8")
    monkeypatch.chdir(project)
    own_settings(CLAUDE, _claude("default"))
    assert thread_access("claude-cli").permission_mode == "default"
    assert pane_start("claude") == "default"
    assert thread_access("codex-cli").permission_mode == "auto"


def test_an_added_login_has_its_own_setting_else_the_persons(
    own_settings: Write, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios import agent_accounts

    second = tmp_path / "second"
    second.mkdir()
    account = agent_accounts.AgentAccount("claude:2", "claude", "Second", second, False)
    monkeypatch.setattr(
        agent_accounts, "resolve", lambda wanted: account if wanted == "claude:2" else None
    )
    own_settings(CLAUDE, _claude("acceptEdits"))
    assert thread_access("claude-cli", account_id="claude:2").permission_mode == "acceptEdits"
    (second / "settings.json").write_text(_claude("plan"), encoding="utf-8")
    assert thread_access("claude-cli", account_id="claude:2").permission_mode == "plan"
    assert thread_access("claude-cli").permission_mode == "acceptEdits"


#: login, runner, file, a wide setting, a lower one, the mode of a thread and of a terminal.
LOGINS = [
    ("claude", "claude-cli", CLAUDE, _claude("bypassPermissions"), _claude("default"),
     "default", "default"),
    ("codex", "codex-cli", CODEX,
     'sandbox_mode = "danger-full-access"\napproval_policy = "never"\n',
     'sandbox_mode = "read-only"\napproval_policy = "never"\n', "sandbox-read-only", "read-only"),
    ("codex", "codex-cli", CODEX,
     'default_permissions = ":danger-full-access"\napproval_policy = "never"\n',
     'default_permissions = ":workspace"\napproval_policy = "never"\n',
     "sandbox-only", "sandbox-only"),
    ("grok-build", "grok-cli", ".grok/config.toml", '[ui]\npermission_mode = "always-approve"\n',
     '[ui]\npermission_mode = "dontAsk"\n', "dontAsk", "dontAsk"),
]


@pytest.fixture
def added_login(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[str], Any]:
    from dodaios import agent_accounts

    monkeypatch.setattr(agent_accounts, "_store_path", lambda: tmp_path / "accounts.json")
    monkeypatch.setattr(agent_accounts, "_accounts_root", lambda: tmp_path / "logins")
    return lambda platform: agent_accounts.create_account(platform, "Second")


@pytest.mark.parametrize("own_words", ["", "before", "after"])
@pytest.mark.parametrize(
    ("agent", "runner", "name", "wide", "low", "thread", "pane"), LOGINS,
    ids=["claude", "codex", "codex-profile", "grok"],
)
def test_an_added_login_follows_the_persons_setting_at_once(
    own_settings: Write, added_login: Callable[[str], Any], own_words: str,
    agent: str, runner: str, name: str, wide: str, low: str, thread: str, pane: str,
) -> None:
    """What the app copied into the login is as old as its last start, also in a file the CLI
    has written something of its own into, before or after that."""
    from dodaios import agent_config_parity

    account = added_login(agent)
    mine = account.config_dir / Path(name).name
    more = '{"theme": "dark"}' if name.endswith(".json") else 'theme = "dark"\n'

    def write_something() -> None:
        if name.endswith(".json"):
            data = json.loads(mine.read_text("utf-8")) if mine.exists() else {}
            mine.write_text(json.dumps({**data, "theme": "dark"}), encoding="utf-8")
        else:
            before = mine.read_text("utf-8") if mine.exists() else ""
            mine.write_text(more + before, encoding="utf-8")

    if own_words == "before":
        mine.parent.mkdir(parents=True, exist_ok=True)
        write_something()
    own_settings(name, wide)
    agent_config_parity.share_user_setup(agent, account.id)
    if own_words == "after":
        write_something()
    widest = thread_access(runner, account_id=account.id).permission_mode
    assert widest in ("bypassPermissions", "full-access")
    own_settings(name, low)
    for _ in range(2):  # several at once, and again after the next start of that login
        assert thread_access(runner, account_id=account.id).permission_mode == thread
        assert pane_start(agent, account_id=account.id) == pane
        agent_config_parity.share_user_setup(agent, account.id)
    # Taken out again there: nothing is set for this login either.
    own_settings(name, "{}" if name.endswith(".json") else "")
    assert agent_own_mode.own_mode(runner, account_id=account.id).is_set is False


def test_a_mode_set_for_the_added_login_itself_stays(
    own_settings: Write, added_login: Callable[[str], Any]
) -> None:
    from dodaios import agent_config_parity

    account = added_login("claude")
    mine = account.config_dir / "settings.json"
    mine.parent.mkdir(parents=True, exist_ok=True)
    mine.write_text(_claude("default", theme="dark"), encoding="utf-8")
    for mode in ("default", "bypassPermissions", "default", "acceptEdits"):
        own_settings(CLAUDE, _claude(mode))
        agent_config_parity.share_user_setup("claude", account.id)
        opened = thread_access("claude-cli", account_id=account.id)
        assert opened.permission_mode == "default", mode


def test_a_login_that_sets_no_mode_starts_in_the_persons_as_its_cli_does(
    own_settings: Write, added_login: Callable[[str], Any]
) -> None:
    """The app puts the person's default into such a login before every start, so the CLI starts
    in it there without a flag too. What the login switches off stays off."""
    from dodaios import agent_config_parity

    account = added_login("claude")
    mine = account.config_dir / "settings.json"
    mine.parent.mkdir(parents=True, exist_ok=True)
    mine.write_text('{"disableAutoMode": "disable"}', encoding="utf-8")
    for mode, started in (("bypassPermissions", "bypassPermissions"), ("auto", "default")):
        own_settings(CLAUDE, _claude(mode))
        assert thread_access("claude-cli", account_id=account.id).permission_mode == started
        agent_config_parity.share_user_setup("claude", account.id)
        written = json.loads(mine.read_text("utf-8"))
        assert written["permissions"]["defaultMode"] == mode and written["disableAutoMode"]


# ----------------------------------------------- the chat, an outside event, a copied thread


def test_the_mode_of_the_chat_changes_nothing_and_an_outside_event_still_asks(
    own_settings: Write,
) -> None:
    own_settings(CLAUDE, _claude("bypassPermissions"))
    with asks_first(by_mode=True):
        assert thread_access("claude-cli").permission_mode == "bypassPermissions"
        assert pane_start("claude") == "bypassPermissions"
    with autonomy_origin("trigger"):
        assert thread_access("claude-cli").permission_mode == "default"
        assert pane_start("claude") == "default"
        with pytest.raises(ValueError, match="cannot ask"):
            thread_access("kimi-cli")
        with pytest.raises(ValueError, match="came from outside"):
            pane_start("kimi")
    own_settings(CLAUDE, _claude("plan"))
    with autonomy_origin("trigger"):  # the lower of both
        assert thread_access("claude-cli").permission_mode == "plan"


#: What the person set for Codex, and the mode of a thread and a terminal work from outside opens.
CODEX_FROM_OUTSIDE = [
    ("", "auto", "auto"),
    ('approval_policy = "never"', "sandbox-only", "sandbox-only"),
    ('sandbox_mode = "read-only"\napproval_policy = "never"', "sandbox-read-only", "read-only"),
    ('approval_policy = "on-request"\napprovals_reviewer = "user"', "sandbox-only", "auto"),
    ('approval_policy = "on-request"\napprovals_reviewer = "auto_review"',
     "approve-for-me", "approve-for-me"),
    ('sandbox_mode = "danger-full-access"\napproval_policy = "never"',
     "approve-for-me", "approve-for-me"),
]


@pytest.mark.parametrize(("text", "thread", "pane"), CODEX_FROM_OUTSIDE)
def test_work_from_outside_gets_no_more_of_codex_than_the_person_set(
    own_settings: Write, text: str, thread: str, pane: str
) -> None:
    """Its asking mode has a reviewer that can let a command out of the sandbox: that is more
    than the modes below it, for a thread, a terminal, and one the person's defaults open."""
    own_settings(CODEX, text)
    with autonomy_origin("trigger"):
        assert thread_access("codex-cli").permission_mode == thread
        assert pane_start("codex") == pane
        assert launch_picks.normalize_permission("codex", "") == "auto"
        assert agent_own_mode.open_to_outside("codex", pane)


def test_of_two_modes_of_a_coding_agent_one_is_the_lower() -> None:
    """One comparison answers what an agent may raise, what work from outside gets, and what a
    thread keeps on another coding agent."""
    for runner in plans.OWN_MODES:
        modes = [m.id for m in (*permission_modes(runner), *modes_not_in_the_menu(runner))]
        for one in modes:
            for other in modes:
                more = allows_more(runner, one, runner, other)
                assert not (more and allows_more(runner, other, runner, one)), (runner, one, other)
    rising = ["sandbox-read-only", "sandbox-only", "auto", "approve-for-me", "full-access"]
    for lower, higher in itertools.pairwise(rising):
        assert allows_more("codex-cli", higher, "codex-cli", lower), (higher, lower)


@pytest.mark.parametrize(
    "text", ['{"agentMode": ""}', '{"toolPermission": "strict"}',
             '{"toolPermission": "request-review"}'],
)
def test_outside_work_gets_no_more_than_the_persons_own_order_in_a_terminal(
    own_settings: Write, text: str
) -> None:
    """Antigravity's lowest mode with a flag does more than its own Request review."""
    name = ".gemini/antigravity-cli/settings.json"
    own_settings(name, text)
    assert pane_start("antigravity") == OWN_SETTINGS
    with autonomy_origin("trigger"):
        assert pane_start("antigravity") == OWN_SETTINGS
    own_settings(name, '{"agentMode": "auto"}')
    with autonomy_origin("trigger"):
        assert pane_start("antigravity") == "accept-edits"
    own_settings(name, "{ broken")
    for computer in ("", "vps"):  # there nobody read them
        assert pane_start("antigravity", computer_id=computer) == OWN_SETTINGS
        with autonomy_origin("trigger"), pytest.raises(ValueError, match="came from outside"):
            pane_start("antigravity", computer_id=computer)


def test_a_running_terminal_takes_orders_from_outside_only_where_it_asks(
    own_settings: Write,
) -> None:
    agy = ".gemini/antigravity-cli/settings.json"
    with autonomy_origin("trigger"):
        for agent, mode, takes in (
            ("claude", "default", True), ("claude", "dontAsk", True), ("claude", "plan", True),
            ("claude", "auto", False), ("claude", "acceptEdits", False),
            ("claude", "bypassPermissions", False), ("claude", "", False),
            ("codex", "auto", True), ("codex", "approve-for-me", True),
            ("codex", "full-access", False),
            ("kimi", OWN_SETTINGS, False), ("kimi", "auto", False), ("opencode", "", False),
            ("antigravity", OWN_SETTINGS, False),
        ):
            assert agent_own_mode.open_to_outside(agent, mode) is takes, (agent, mode)
        own_settings(agy, '{"toolPermission": "strict"}')
        assert agent_own_mode.open_to_outside("antigravity", OWN_SETTINGS)
        own_settings(agy, '{"toolPermission": "always-proceed"}')  # changed since it started
        assert not agent_own_mode.open_to_outside("antigravity", OWN_SETTINGS)


def test_an_order_only_to_plan_keeps_plan_and_builds_in_the_persons_mode(
    own_settings: Write,
) -> None:
    own_settings(CLAUDE, _claude("acceptEdits"))
    planned = thread_access("claude-cli", plan=True)
    assert (planned.permission_mode, planned.build_mode) == ("plan", "acceptEdits")
    assert pane_start("claude", plan="plan") == "plan"
    # Any other mode of the terminal it copies is not the new agent's.
    assert pane_start("claude", plan="bypassPermissions") == "acceptEdits"
    # A CLI without Plan has nothing to keep it to.
    assert thread_access("custom-cli", plan=True).permission_mode == "auto"


@pytest.mark.parametrize(
    ("runner", "mode", "refusal", "started"),
    [
        ("claude-cli", "bypassPermissions", {"disableBypassPermissionsMode": "disable"}, "auto"),
        ("glm-cli", "bypassPermissions", {"disableBypassPermissionsMode": "disable"},
         "acceptEdits"),
        ("claude-cli", "auto", {"disableAutoMode": "disable"}, "default"),
    ],
)
def test_a_mode_a_policy_switched_off_gives_the_next_lower_one_and_says_so(
    own_settings: Write, runner: str, mode: str, refusal: dict[str, str], started: str
) -> None:
    own_settings(CLAUDE, _claude(mode))
    own_settings("policy/managed-settings.json", json.dumps({"permissions": refusal}))
    opened = thread_access(runner)
    assert (opened.permission_mode, opened.refused) == (started, mode)


def test_bypass_that_the_cli_would_not_start_in_as_root_is_lowered_too(
    own_settings: Write, monkeypatch: pytest.MonkeyPatch
) -> None:
    own_settings(CLAUDE, _claude("bypassPermissions", disableAutoMode="disable"))
    monkeypatch.setattr(runner_cli, "_claude_refuses_bypass_here", lambda: True)
    opened = thread_access("claude-cli")
    assert (opened.permission_mode, opened.refused) == ("default", "bypassPermissions")


# --------------------------------------------------------------- on another computer


def test_the_settings_of_another_computer_are_asked_for_by_their_place(
    own_settings: Write,
) -> None:
    script = agent_own_mode.script_elsewhere("claude-cli")
    assert '"${CLAUDE_CONFIG_DIR:-$HOME/.claude}/settings.json"' in script
    answer = _claude("dontAsk") + "\n--dodaios-next-settings-file--\n"
    there = agent_own_mode.texts_elsewhere("claude-cli", answer)
    own_settings(CLAUDE, _claude("bypassPermissions"))  # the one here does not count there
    assert pane_start("claude", computer_id="vps", texts=there) == "dontAsk"
    assert pane_start("claude", computer_id="vps", texts=[]) == "auto"  # nothing is set there
    assert agent_own_mode.script_elsewhere("custom-cli") == ""
    # An answer that is cut short is none, and nobody reads them for a thread: that needs a
    # connection. So it asks, or does not start.
    assert agent_own_mode.texts_elsewhere("claude-cli", _claude("auto")) is None
    assert pane_start("claude", computer_id="vps") == "default"
    assert thread_access("claude-cli", computer_id="vps").permission_mode == "default"
    # Codex works there: a file nobody read is not one that sets something nobody understands.
    assert thread_access("codex-cli", computer_id="vps").permission_mode == "approve-for-me"
    with pytest.raises(CannotAsk):
        thread_access("kimi-cli", computer_id="vps")
    assert thread_access("custom-cli", computer_id="vps").permission_mode == "auto"


@pytest.mark.skipif(os.name == "nt", reason="needs a POSIX shell")
def test_the_script_for_another_computer_prints_what_is_there(own_settings: Write) -> None:
    def there() -> list[tuple[str, str]] | None:
        done = subprocess.run(
            ["sh"], input=agent_own_mode.script_elsewhere("claude-cli"), text=True,
            capture_output=True, encoding="utf-8", check=False, timeout=20,
        )
        return agent_own_mode.texts_elsewhere("claude-cli", done.stdout)

    assert there() == []
    written = own_settings(CLAUDE, _claude("plan"))
    assert there() == [("settings.json", _claude("plan"))]
    # There but not readable: a broken file, so it asks.
    written.unlink()
    written.mkdir()
    texts = there()
    assert texts and pane_start("claude", computer_id="vps", texts=texts) == "default"


async def test_a_terminal_there_reads_them_over_the_open_connection_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.agentic_ide import pane_launch
    from dodaios.computers import remote_terminal

    class Pool:
        open = True
        asked: list[str] = []

        def connected(self) -> bool:
            return self.open

        async def run(self, command: str, *, timeout_s: float) -> tuple[int, str, str]:
            assert timeout_s <= 10
            self.asked.append(command)
            return 0, _claude("dontAsk") + "\n--dodaios-next-settings-file--\n", ""

    pool = Pool()
    monkeypatch.setattr(remote_terminal, "pool_for", lambda _computer: pool)
    monkeypatch.setattr(pane_launch, "_settings_kept", {})

    async def mode(by_agent: bool = True) -> str:
        return await pane_launch.permission(
            "claude", None, by_agent=by_agent, account=None, computer_id="vps"
        )

    assert await mode() == await mode() == "dontAsk"  # one answer for the panes of a request
    assert await mode(by_agent=False) == "default" and len(pool.asked) == 1
    pool.open = False
    assert await mode() == "default" and len(pool.asked) == 1


# ------------------------------------------------------------- what reaches the CLI


def _argv(
    planner: Any, mode: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> list[str]:
    monkeypatch.setattr(runner_cli, "_which", lambda *names: str(tmp_path / names[0]))
    monkeypatch.setattr(runner_cli, "_account_env", lambda _platform: {})
    plan = planner(
        prompt="hi", cwd=tmp_path, model="", effort="", permission_mode=mode, resume=None
    )
    return [*plan.argv, f"acp-mode={plan.acp.mode}"] if plan.acp is not None else plan.argv


@pytest.mark.parametrize(
    ("runner", "mode", "said"),
    [
        ("claude-cli", "acceptEdits", ["--permission-mode", "acceptEdits"]),
        ("claude-cli", "dontAsk", ["--permission-mode", "dontAsk"]),
        ("codex-cli", "sandbox-read-only", ["-c", 'sandbox_mode="read-only"']),
        ("codex-cli", "sandbox-read-only", ["-c", 'approval_policy="never"']),
        ("codex-cli", "sandbox-only", ["-c", 'approval_policy="never"']),
        ("grok-cli", "auto", ["--permission-mode", "auto"]),
        ("agy-cli", "default", ["--dangerously-skip-permissions=false"]),
        ("agy-cli", "default", ["acp-mode=default"]),
    ],
)
def test_a_mode_outside_the_menu_reaches_the_command_line_as_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, runner: str, mode: str, said: list[str]
) -> None:
    argv = _argv(plans._PLANNERS[runner], mode, tmp_path, monkeypatch)
    pairs = [argv[i : i + len(said)] for i in range(len(argv))]
    assert said in pairs
    assert not {"--always-approve", "--dangerously-skip-permissions"} & set(argv)


def test_no_file_of_a_project_opens_the_sandbox_a_codex_mode_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex takes from a trusted project what the command line leaves out."""
    shut = {
        "sandbox_workspace_write.network_access=false",
        "sandbox_workspace_write.writable_roots=[]",
    }
    for mode in ("approve-for-me", "auto", "sandbox-only"):
        assert shut <= set(_argv(plans._PLANNERS["codex-cli"], mode, tmp_path, monkeypatch)), mode
    for mode in ("approve-for-me", "sandbox-only"):
        assert shut <= set(launch_picks.launch_argv("codex", permission_mode=mode)), mode
    for mode in ("plan", "sandbox-read-only"):  # nor does a reviewer it names let a write out
        argv = _argv(plans._PLANNERS["codex-cli"], mode, tmp_path, monkeypatch)
        assert 'approval_policy="never"' in argv, mode


@pytest.mark.parametrize("agent", ["claude", "codex", "grok-build", "antigravity", "kimi"])
def test_a_terminal_starts_with_the_flag_of_that_mode_or_none(
    own_settings: Write, agent: str
) -> None:
    assert launch_picks.launch_argv(agent, permission_mode=OWN_SETTINGS) == ()
    offered = [row["id"] for row in launch_picks.permission_modes(agent)]
    assert not {OWN_SETTINGS, "sandbox-only", "dontAsk"} & set(offered), "nobody picks these"


def test_no_mode_a_person_can_set_gives_more_than_it_says(own_settings: Write) -> None:
    """The rung a word stands for does no more unasked than the word: spelled out per word above,
    and here for the rungs themselves."""
    for runner in plans.OWN_MODES:
        for row in modes_not_in_the_menu(runner):
            top = [m for m in ("bypassPermissions", "full-access", "skip-permissions")
                   if is_permission_mode(runner, m)]
            assert top and allows_more(runner, top[0], runner, row.id)
