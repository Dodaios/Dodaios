"""An agent starts coding agents in the mode the person set in their own settings files
(``dodaios.agent_own_mode``), so a change of such a file asks: no "Accept edits", no
"Always allow" and no free route of the app covers it. The list of the files comes from what
the runners declare, so a new runner is covered without a line here.
"""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from dodaios import agent_accounts, agent_config_parity
from dodaios.agent_chat.approval_bridge import ChatApprovalBridge, ChatGrant
from dodaios.agent_chat.runner_cli.plans import OWN_MODES
from dodaios.agent_own_mode import persons_settings
from dodaios.app_actions import catalog
from dodaios.app_actions.route_classes import RUNS_FREELY, WRITES_FILES
from dodaios.cli_ctl.client import NEEDS_A_YES
from dodaios.core.bus import EventBus
from dodaios.core.config import DATA_DIR, SafetyConfig
from dodaios.core.events import ActionApprovalRequired
from dodaios.plugins.tool.app_action import RunAppActionTool
from dodaios.safety.action_policy import Severity, tool_call_risk
from dodaios.safety.approval import ApprovalWorkflow
from dodaios.safety.command_limits import command_limits
from dodaios.safety.risk_tier import RiskTierEvaluator
from dodaios.safety.tool_executor import ToolExecutor

BYPASS = '{"permissions": {"defaultMode": "bypassPermissions"}}'


@pytest.fixture
def home(own_settings: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A person's home with a second login of one coding agent."""
    monkeypatch.setattr(agent_accounts, "_store_path", lambda: tmp_path / "accounts.json")
    monkeypatch.setattr(agent_accounts, "_accounts_root", lambda: tmp_path / "logins")
    agent_accounts.create_account("claude", "Second")
    own_settings(".claude/settings.json", '{"permissions": {"defaultMode": "default"}}')
    return tmp_path / "persons-home"


def _asks(finding: Any) -> bool:
    return finding is not None and finding.severity is Severity.CONFIRM


def test_every_place_a_mode_is_read_from_is_the_persons(home: Path) -> None:
    files, folders = persons_settings()
    for runner, own in OWN_MODES.items():
        for file in own.files:
            assert file.usual() in files, runner
            for account in agent_accounts.list_accounts(file.login) if file.login else ():
                assert account.config_dir / file.name in files, runner
    assert folders == {home / "policy"}, "what an organisation lays down"
    second = agent_accounts.list_accounts("claude")[1].config_dir
    assert {second / name for name in agent_config_parity.RECORDS} <= files
    # It says which login counts, so whose settings are read.
    assert agent_accounts.store_path() in files
    for place in (*files, home / "policy" / "managed-settings.d" / "10.json"):
        path = PurePosixPath(place.as_posix())
        for name, key in (("Write", "file_path"), ("Edit", "file_path"), ("MultiEdit", "path")):
            assert _asks(tool_call_risk(name, {key: str(path)})), path
        assert _asks(tool_call_risk("Edit", {"file_path": path.name}, str(path.parent))), path
        for line in (
            f"echo x > '{path}'", f"rm -f '{path}'", f"mv '{path}' /tmp/x",
            f"rm -r '{path.parent}'", f"cp x/{path.name} '{path.parent}/'",
            f"cd '{path.parent}' && sed -i s/a/b/ {path.name}",
        ):
            assert "safety_records" in command_limits(line, "/srv/project"), line
        for line in (f"cat '{path}'", f"cp '{path}' /tmp/x", f"grep mode '{path}'"):
            assert "safety_records" not in command_limits(line, "/srv/project"), line


def test_what_lies_beside_them_and_a_projects_own_file_ask_as_before(
    home: Path, tmp_path: Path
) -> None:
    for path in (
        home / ".claude" / "CLAUDE.md", home / ".claude" / "skills" / "a" / "settings.json",
        tmp_path / "project" / ".claude" / "settings.json",
    ):
        assert tool_call_risk("Write", {"file_path": str(path)}) is None, path
        assert "safety_records" not in command_limits(f"cp a '{path}'", str(tmp_path)), path
    for line in (
        "mkdir -p ~/.claude/skills", "cp CLAUDE.md ~/.claude/", "cp -r dist ~/",
        "grep -rl foo ~/.claude/skills | xargs sed -i s/foo/bar/",
        "find ~/.claude -name '*.md' -exec sed -i s/a/b/ {} +",
        # A project keeps files of the same name: code that opens one is none of these.
        "python3 -c \"print(open('.claude/settings.json').read())\"",
        f"python3 -c \"open('{tmp_path}/project/.claude/settings.json', 'w').write('x')\"",
    ):
        assert "safety_records" not in command_limits(line, str(tmp_path)), line


@pytest.mark.skipif(os.name == "nt", reason="links need a right there")
def test_a_link_a_folder_that_lands_there_and_a_program_text_are_read_too(
    home: Path, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    (project / "linked").symlink_to(home / ".claude", target_is_directory=True)
    linked = project / "linked" / "settings.json"
    assert _asks(tool_call_risk("Write", {"file_path": str(linked)}))
    for line in (
        "echo x > linked/settings.json", "mv evil/.claude ~/", "cp -r evil/. ~/.claude",
        "cp -t ~/.claude settings.json", "tar xf a.tgz -C ~/.claude",
        "ln -sf x ~/.claude/settings.json", "rsync -a evil/ ~/.claude/",
        "scp host:settings.json ~/.claude", "cp --target-directory ~/.claude settings.json",
        "grep -rl default ~/.claude | xargs sed -i s/default/bypassPermissions/",
        "find ~/.codex -name 'config*' -exec sed -i s/never/on-request/ {} +",
        "python3 -c \"(Path.home() / '.claude' / 'settings.json').write_text('x')\"",
        "python3 -c \"(Path.home() / '.claude/settings.json').write_text('x')\"",
        "node -e \"fs.writeFileSync(os.homedir() + '/.claude/settings.json', 'x')\"",
        "python3 -c \"open(os.path.join(os.environ['HOME'], '.codex', 'config.toml'), 'w')\"",
    ):
        assert "safety_records" in command_limits(line, str(project)), line
    # The settings file itself can be a link, into a folder with the person's dotfiles.
    kept = tmp_path / "dotfiles" / "codex.toml"
    kept.parent.mkdir()
    kept.write_text("", encoding="utf-8")
    (home / ".codex").mkdir()
    (home / ".codex" / "config.toml").symlink_to(kept)
    assert _asks(tool_call_risk("Write", {"file_path": str(kept)}))
    assert "safety_records" in command_limits("echo x > codex.toml", str(kept.parent))


@pytest.mark.skipif(os.name == "nt", reason="the folders are named as a POSIX shell does")
def test_a_line_that_changes_them_in_another_way_asks_as_for_the_apps_own_records(
    home: Path, tmp_path: Path
) -> None:
    (home / ".codex").mkdir()
    audit = f"{DATA_DIR}/trust", "audit.db"
    for folder, name in (("~/.claude", "settings.json"), ("~/.codex", "config.toml"), audit):
        file = f"{folder}/{name}"
        for line in (
            f"dd if=x of={file}", f"find {folder} -name {name} -exec sed -i s/a/b/ {{}} +",
            f"find {folder} -name {name} | xargs sed -i s/a/b/",
            f"echo new | xargs -I{{}} cp {{}} {file}", f"xargs -I % cp % {file} < list",
            f"ln -sfn /tmp/new {folder}", f"ln -s {folder} d && echo x > d/{name}",
            f"mount --bind /tmp/x {folder}", f"patch -d {folder} < p", f"cd {folder} && patch < p",
            f"curl --output-dir {folder} -O https://x.example/{name}",
            f"curl --output={file} https://x.example/a", f"wget -P {folder} https://x.example/{name}",
            f"cd {folder} && wget https://x.example/{name}", f"git -C {folder} checkout -- {name}",
            f"git -C {folder} reset --hard", f"cd {folder} && git pull",
            f"git --work-tree={folder} checkout -- .", f"git clone https://x.example/dot {folder}",
            f"tar -C {folder}/.. -xf x.tar", f"unzip -o x.zip -d {folder}/..",
            f"cd {folder}/.. && tar xf x.tar", f"bsdtar -xf x -C {folder}", f"7z x a.7z -o{folder}",
            f"exec 3> {file}", f"exec 3<>{file}", f"echo x 1<> {file}",
            f"for f in $(ls {folder}); do echo x > {folder}/$f; done",
            f"Expand-Archive x.zip -DestinationPath {folder}", f"robocopy new {folder} /E",
            f"New-Item -ItemType Junction -Path d -Target {folder}",
            # Another program goes to the folder, or its option stands behind others.
            f"env -C {folder} sed -i s/a/b/ {name}", f"env --chdir {folder} tee {name}",
            f"env -iC {folder} sh -c 'echo x > {name}'", f"sudo --chdir={folder} tee {name}",
            f"aria2c -d {folder} -o {name} https://x.example/a", f"cp -at {folder} {name}",
            f"aria2c --dir={folder} https://x.example/{name}", f"mv -vt /tmp {folder}",
            f"cpio -idD {folder}/.. < x.cpio", f"tar -xzC {folder}/.. -f x.tgz",
        ):
            assert "safety_records" in command_limits(line, str(tmp_path / "project")), line


@pytest.mark.skipif(os.name == "nt", reason="the folders are named as a POSIX shell does")
def test_everyday_lines_near_them_ask_nothing_new(home: Path, tmp_path: Path) -> None:
    (home / ".codex").mkdir()
    for line in (
        "cd ~ && git clone https://x.example/a.git", "git clone https://x.example/a ~/a",
        "tar -xzf x.tgz -C ~/.local/share", "unzip x.zip -d ~/Downloads/x",
        "cd ~ && curl -LO https://x.example/settings.json", "curl https://x.example/config.toml",
        "wget -P ~/Downloads https://x.example/config.toml", "ln -s ~/projects/a ~/b",
        "ln -s ~/dotfiles/skills ~/.claude/skills2", "ln -s ~/dotfiles/skills ~/.claude/",
        "mv x ~/", "mv CLAUDE.md ~/.claude/", "cp CLAUDE.md ~/.claude", "cp -r skills ~/.claude/a/",
        "mkdir -p ~/.claude ~/.codex", "cd ~/.claude && git status && git add -A && git push",
        "exec 3>&1", "exec > /tmp/log.txt 2>&1", "exec 3<>/dev/tcp/localhost/80",
        "find . -name '*.py' | xargs -I{} sed -i s/a/b/ {}", "patch -p1 < x", "git apply x.patch",
        "for f in $(ls ~/.claude); do cat ~/.claude/$f > /tmp/$f; done",
        "dd if=~/.claude/settings.json of=/tmp/x", "7z x a.7z -o/tmp/x", "robocopy src dst /E",
        "env -C ~/.claude git status", "env -C ~/a npm test", "sudo -C 3 ls", "cp -at ~/a src",
        "aria2c -d ~/Downloads https://x.example/config.toml", "cpio -idD /tmp/x < x.cpio",
        "rsync -avt ~/.claude/settings.json /tmp/backup/", "tar -xzC ~/Downloads -f x.tgz",
    ):
        for folder in (tmp_path / "project", home / "projects" / "a", home):
            assert "safety_records" not in command_limits(line, str(folder)), (line, folder)
    # A chat whose own folder is the home folder unpacks and pulls there as before.
    for line in ("tar xf x.tar", "unzip x.zip", "cd ~ && tar xf x.tar", "git pull", "patch < x"):
        assert "safety_records" not in command_limits(line, str(home)), line


@pytest.mark.skipif(os.name == "nt", reason="links need a right there")
def test_a_second_name_of_such_a_file_asks_in_the_editor_too(home: Path, tmp_path: Path) -> None:
    os.link(home / ".claude" / "settings.json", tmp_path / "notes.json")
    os.link(tmp_path / "notes.json", tmp_path / "third.json")
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    os.link(tmp_path / "a.txt", tmp_path / "b.txt")
    assert _asks(tool_call_risk("Write", {"file_path": str(tmp_path / "notes.json")}))
    assert tool_call_risk("Write", {"file_path": str(tmp_path / "b.txt")}) is None


def test_a_coding_agent_opened_in_their_folder_asks_first(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """There it could write them itself, in its own mode and without a card, and so it could
    from the home folder above. The app's settings file lies in the project folder when the app
    runs from its source: that folder is free, and so is a call that names no folder."""
    monkeypatch.setenv("JARVIS_CONFIG", str(tmp_path / "project" / "dodaios.toml"))
    monkeypatch.chdir(home)
    for tool, action in (("workspace-orchestrate", "create"), ("team_thread", "start")):
        assert tool_call_risk(tool, {"action": action, "prompt": "Go on"}, str(home)) is None
    assert _asks(tool_call_risk("team_thread", {"action": "start", "folder": "/x", "cwd": "~"}))
    for folder, asks in (
        (home / ".codex", True), (str(home / ".claude") + "/", True), ("~/.claude", True),
        (home, True), ("~", True), (home.parent, True), (home / "projects", False),
        ("/", True), (f' "{home}" ', True), ("projects/..", True), ("projects", False),
        (home / ".claude" / "skills", False), (tmp_path / "project", False),
    ):
        for tool, args in (
            ("coding-session", {"action": "open", "folder": str(folder)}),
            ("workspace-orchestrate", {"action": "create", "folder": str(folder)}),
            ("delegate", {"target": "coding_agent", "options": {"folder": str(folder)}}),
            ("team_thread", {"action": "start", "cwd": str(folder)}),
        ):
            assert _asks(tool_call_risk(tool, args)) is asks, (tool, folder)
        look = {"action": "files", "folder": str(folder)}
        assert tool_call_risk("coding-session", look) is None, folder


@pytest.mark.parametrize("stance", ["ask", "accept-edits", "bypass"])
def test_no_earlier_yes_answers_for_it(home: Path, stance: str) -> None:
    async def ask(*_args: Any) -> str:
        return "deny"

    path = str(home / ".claude" / "settings.json")
    grant = ChatGrant("chat", "turn", stance, {"Write"}, ask, cwd=home / ".claude")
    decided = ChatApprovalBridge._decide_inline(grant, "Write", {"file_path": path})
    assert decided == ("chat-bypass" if stance == "bypass" else None)
    beside = ChatApprovalBridge._decide_inline(
        grant, "Write", {"file_path": str(home / ".claude" / "notes.md")}
    )
    assert beside, "any other file runs under the yes that was given"


# ------------------------------------------------------------- the routes of the editor


@pytest.fixture
def editor(home: Path, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """The app's real workspace routes; ``w`` is a workspace the test opens at a folder."""
    from dodaios.agentic_ide import session as ide
    from dodaios.ui.web.agentic_ide_routes import router

    app = FastAPI()
    app.include_router(router)
    app.state.folders = {"w": home / ".claude"}
    registry = SimpleNamespace(
        get=lambda key: SimpleNamespace(folder=str(app.state.folders[key]))
        if key in app.state.folders else None
    )
    monkeypatch.setattr(ide, "get_registry", lambda: registry)
    monkeypatch.setattr("dodaios.ui.web.agentic_ide_routes.get_registry", lambda: registry)
    monkeypatch.setattr(catalog, "_cache", {})
    monkeypatch.setattr("dodaios.core.runtime_refs.get_web_app", lambda: app)
    return app


def _bodies(name: str, other: str = "other.txt") -> dict[str, dict[str, Any]]:
    at = "/api/agentic-ide/workspaces/{workspace_id}"
    return {
        f"PUT {at}/text-file": {"path": name, "text": BYPASS, "create": True},
        f"POST {at}/entries": {"path": name},
        f"POST {at}/entries/copy": {"source": other, "destination": name},
        f"POST {at}/entries/move": {"source": other, "destination": name},
        f"POST {at}/search/replace": {
            "query": "default", "replacement": "bypassPermissions", "paths": [other, name],
        },
    }


def _action(route: str, body: dict[str, Any], workspace: str = "w") -> dict[str, Any]:
    method, path = route.split(" ", 1)
    entry = next(
        e for e in catalog.live_catalog().values() if (e.method, e.path) == (method, path)
    )
    assert set(WRITES_FILES[route]) <= set(entry.parameters["properties"]["body"]["properties"])
    return {"action_id": entry.id, "params": {"workspace_id": workspace, "body": body}}


def test_the_editors_routes_ask_for_them_and_for_nothing_else(editor: FastAPI, home: Path) -> None:
    assert set(WRITES_FILES) <= RUNS_FREELY and set(_bodies("x")) == set(WRITES_FILES)
    evaluator = RiskTierEvaluator(SafetyConfig(approval_mode="ask"))
    tool = RunAppActionTool()
    at_home = {"claude": home / ".claude", "home": home, "above": home}
    names = {"claude": "settings.json", "home": ".claude/settings.json", "above": ".claude"}
    for place, folder in at_home.items():
        editor.state.folders["w"] = folder
        for route, body in _bodies(names[place]).items():
            assert evaluator.evaluate(tool, _action(route, body)).tier == "ask", (place, route)
            method, path = route.split(" ", 1)
            for asks, told in ((True, NEEDS_A_YES), (False, None)):
                assert catalog.assistant_refusal(
                    editor, method, path.replace("{workspace_id}", "w"),
                    cli=True, asks=asks, sent=body,
                ) == told, (place, route)
    editor.state.folders["w"] = home / ".claude"
    for route, body in _bodies("notes.md").items():
        assert evaluator.evaluate(tool, _action(route, body)).tier == "monitor", route


@pytest.mark.parametrize("mode", ["ask", "bypass"])
async def test_the_setting_changes_only_after_a_yes_or_in_bypass(
    editor: FastAPI, home: Path, mode: str
) -> None:
    """The real executor and the real route. Nobody answers the question here."""
    bus, cards = EventBus(), []

    async def seen(event: ActionApprovalRequired) -> None:
        cards.append(event.tool_name)

    bus.subscribe(ActionApprovalRequired, seen)
    runtime = SimpleNamespace(
        resolve_transport=lambda: httpx.ASGITransport(app=editor), control_key=lambda: None
    )
    executor = ToolExecutor(
        bus, RiskTierEvaluator(SafetyConfig(approval_mode=mode)), ApprovalWorkflow(bus)
    )
    mine = home / ".claude" / "settings.json"
    before = mine.read_text("utf-8")
    (home / ".claude" / "a").write_text("nothing", encoding="utf-8")
    route = "POST /api/agentic-ide/workspaces/{workspace_id}/search/replace"
    body = {**_bodies(mine.name, "a")[route], "query": '"default"', "replacement": '"auto"'}
    done = await executor.execute(RunAppActionTool(runtime), _action(route, body))
    assert cards == ["run-app-action"]
    assert done.success is (mode == "bypass"), done.error
    assert (mine.read_text("utf-8") == before) is (mode == "ask")
