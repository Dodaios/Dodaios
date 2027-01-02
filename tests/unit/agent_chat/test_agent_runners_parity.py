"""Regression tests for agent-runner parity across CLI, API, remote, and control paths."""

from __future__ import annotations

import asyncio
import contextlib
import json
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat import (
    delegation_wait,
    dodaios_harness,
    lead_turn_contract,
    remote_mcp_config,
    runner_api,
    thread_commands,
    typeahead,
)
from dodaios.agent_chat import runner_cli as rc
from dodaios.agent_chat import service as service_mod
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.native_control import NativeCodexGoal
from dodaios.agent_chat.runner_cli import cloud_runner
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.thread_visuals import VISUALS_GUIDE
from dodaios.agent_chat.turn_completion import TurnCompletion
from dodaios.agent_chat.turn_prompts import ASK_PROTOCOL, NEXT_PROTOCOL, PROGRESS_GUIDE
from dodaios.briefs import standing
from dodaios.computers.remote_os import RemoteHost
from dodaios.core import runtime_refs
from dodaios.core.delegated_work import DelegatedWork, register_delegated_work
from dodaios.core.protocols import BrainDelta, BrainRequest
from dodaios.skills.registry import SkillRegistry
from dodaios.skills.runner import SkillRunner
from dodaios.skills.skill_context import SkillContext, set_skill_context
from dodaios.workspace import custom_clis


def _make_identity(tmp_path: Path, session_id: str = "sess-1") -> dodaios_harness.Identity:
    path = tmp_path / "identity.md"
    path.write_text("FULL IDENTITY", encoding="utf-8")
    return dodaios_harness.Identity(
        session_id=session_id,
        text="FULL IDENTITY",
        compact="SHORT IDENTITY",
        path=path,
    )


# ------------------------------------------------ #5.1 clean recall user_text


async def test_build_identity_receives_clean_user_text_initially_and_on_resume_lost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Memory-vault recall receives raw user text, never lead boilerplate or skill text."""
    seen_queries: list[tuple[str, str | None]] = []

    async def fake_build_identity(
        *,
        session_id: str,
        turn_id: str,
        user_text: str,
        history: list[dict[str, Any]],
        resume: str | None,
        with_file: bool,
        prompt_override: str | None = None,
        **_kwargs: Any,
    ) -> dodaios_harness.Identity:
        seen_queries.append((user_text, resume))
        return _make_identity(tmp_path, session_id)

    attempts: list[tuple[str, str | None]] = []

    async def fake_once(handle, prompt, runner, resume, **kwargs):
        attempts.append((prompt, resume))
        if len(attempts) == 1:
            return rc._Outcome("error", "No conversation found with session ID", {}, None, None)
        return rc._Outcome("done", None, {}, None, "fresh-vendor")

    monkeypatch.setattr(dodaios_harness, "build_identity", fake_build_identity)
    monkeypatch.setattr(rc, "_run_cli_once", fake_once)
    monkeypatch.setattr(service_mod, "resolve_runner", lambda *a, **k: "claude-cli")
    monkeypatch.setattr(service_mod, "_claude_cli_installed", lambda: True)

    async def seat_for(provider: str):
        return (provider, "claude-cli")

    monkeypatch.setattr("dodaios.brain.task_seats.subscription_seat_off_loop", seat_for)
    monkeypatch.setattr("dodaios.rsi.repo_cards.cli_note", lambda *_a: "REPO-BOILERPLATE")

    svc = AgentChatService(AgentChatStore(":memory:"), assistant_name=lambda: "Testo")
    try:
        session = svc.create_session(
            provider="claude-api",
            model="m",
            effort="",
            cwd=str(tmp_path),
            permission_mode="ask",
            surface="jarvis",
        )
        svc.store.set_lead_session_id(session.session_id)
        svc.store.update_session(session.session_id, vendor_session="stale-vendor")
        await svc.send(session.session_id, "quokka habitat telemetry")
        await asyncio.wait_for(svc._running[session.session_id].task, 10)
    finally:
        svc.store.close()

    assert seen_queries == [
        ("quokka habitat telemetry", "stale-vendor"),
        ("quokka habitat telemetry", None),
    ]
    # The CLI itself still receives the lead framing + background notes.
    assert len(attempts) == 2
    assert "REPO-BOILERPLATE" in attempts[0][0]
    assert attempts[0][0] != "quokka habitat telemetry"


async def test_direct_run_cli_turn_passes_pre_framed_text_to_build_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[str] = []

    async def fake_build_identity(*, user_text: str, **kwargs: Any) -> dodaios_harness.Identity:
        seen.append(user_text)
        return _make_identity(tmp_path, kwargs["session_id"])

    async def fake_once(handle, prompt, runner, resume, **kwargs):
        return rc._Outcome("done", None, {}, None, "v1")

    monkeypatch.setattr(dodaios_harness, "build_identity", fake_build_identity)
    monkeypatch.setattr(rc, "_run_cli_once", fake_once)

    async def emit(_ev: dict[str, Any]) -> None:
        return None

    async def deny(*_args: Any) -> str:
        return "deny"

    store = AgentChatStore(":memory:")
    try:
        session = store.create_session(
            provider="claude-api",
            model="m",
            effort="",
            cwd=str(tmp_path),
            surface="jarvis",
        )
        handle = runner_api.TurnHandle(
            session=session,
            turn_id="t1",
            emit=emit,
            request_approval=deny,
            cancel=asyncio.Event(),
            surface="jarvis",
        )
        await rc.run_cli_turn(handle, "clean direct question", "claude-cli", identity=True)
    finally:
        store.close()
    assert seen == ["clean direct question"]


# ----------------------------------------- #5.2 LeadPreTurn.apply slash guard


@pytest.fixture
def skill_world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root = tmp_path / "skills"
    specs = (
        ("note-skill", "", "auto"),
        ("morning-routine", "(morning routine)", "auto"),
        ("blocked-skill", "", "block"),
    )
    for name, pattern, tier in specs:
        folder = root / name
        folder.mkdir(parents=True)
        trigger = (
            f'triggers:\n  - type: voice\n    pattern: "{pattern}"\n    language: [en]\n'
            if pattern
            else ""
        )
        risk = f"risk_policy:\n  default_tier: {tier}\n" if tier != "auto" else ""
        (folder / "SKILL.md").write_text(
            f'---\nschema_version: "1"\nname: {name}\ndescription: Test skill.\n'
            f"execution: inline\n{risk}{trigger}---\nRun {name}: {{{{ content }}}}\n",
            encoding="utf-8",
        )
    registry = SkillRegistry(root=root)
    registry.reload_sync()
    set_skill_context(SkillContext(registry=registry, runner=SkillRunner(registry=registry)))
    monkeypatch.setattr("dodaios.memory.vault.runtime.turn_block", lambda _t: "")
    yield
    set_skill_context(None)


@pytest.mark.parametrize("cmd", ["/context", "/compact", "/cost", "/blocked-skill run"])
async def test_lead_pre_turn_preserves_non_skill_and_blocked_slash_commands(
    skill_world: None, cmd: str
) -> None:
    pre = await lead_turn_contract.prepare(cmd, carries_recall=True)
    assert not pre.explicit
    assert pre.skill == ""
    assert pre.apply(cmd) == cmd


async def test_lead_pre_turn_preserves_bare_explicit_skill_and_trigger_slash_text(
    skill_world: None,
) -> None:
    # Bare no-arg explicit skill preserves pick.name rather than collapsing to empty text.
    bare = await lead_turn_contract.prepare("/note-skill", carries_recall=True)
    assert bare.explicit and bare.skill == "note-skill" and bare.text == "note-skill"
    applied = bare.apply("/note-skill")
    assert applied.startswith("note-skill\n\n[Skill instructions for `note-skill`")

    # Explicit skill with arguments + service suffix drops only the /slug token.
    with_args = await lead_turn_contract.prepare("/note-skill buy milk", carries_recall=True)
    applied_args = with_args.apply("/note-skill buy milk\n\nSCREEN")
    assert applied_args.startswith("buy milk\n\nSCREEN\n\n[Skill instructions for `note-skill`")

    # Non-skill slash command that matches a trigger phrase keeps its leading slash intact.
    trig = await lead_turn_contract.prepare(
        "/context start morning routine", carries_recall=True
    )
    assert not trig.explicit and trig.skill == "morning-routine"
    assert trig.apply("/context start morning routine").startswith(
        "/context start morning routine\n\n[Skill instructions for `morning-routine`"
    )


# --------------------------------------- #5.3 remote vault_guard hook guard


@pytest.mark.parametrize("planner_name", ["plan_claude", "plan_glm"])
def test_remote_claude_and_glm_skip_local_vault_guard_hooks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, planner_name: str
) -> None:
    monkeypatch.setattr(rc, "claude_argv_prefix", lambda: ["claude"])
    monkeypatch.setattr(rc, "_registry_env", lambda agent, base: dict(base))
    monkeypatch.setattr(dodaios_harness, "control_key", lambda: "k")
    runtime_refs.set_api_base_url("http://127.0.0.1:47821")
    try:
        ident = _make_identity(tmp_path, "society:scout")
        local_plan = getattr(rc, planner_name)(
            prompt="hi",
            cwd=tmp_path,
            model="",
            effort="",
            permission_mode="default",
            resume=None,
            identity=ident,
        )
        assert "--settings" in local_plan.argv
        local_settings = json.loads(local_plan.argv[local_plan.argv.index("--settings") + 1])
        assert "hooks" in local_settings

        token = rc._REMOTE_PLANNING.set(True)
        try:
            remote_plan = getattr(rc, planner_name)(
                prompt="hi",
                cwd=tmp_path,
                model="",
                effort="",
                permission_mode="default",
                resume=None,
                identity=ident,
            )
            remote_settings = json.loads(remote_plan.argv[remote_plan.argv.index("--settings") + 1])
            # No hook of this computer there; the ask rules name none and travel along.
            assert list(remote_settings) == ["permissions"]

            if planner_name == "plan_claude":
                ultra = rc.plan_claude(
                    prompt="hi",
                    cwd=tmp_path,
                    model="",
                    effort="ultracode",
                    permission_mode="default",
                    resume=None,
                    identity=ident,
                )
                ultra_settings = json.loads(ultra.argv[ultra.argv.index("--settings") + 1])
                assert ultra_settings == {"ultracode": True, **remote_settings}
        finally:
            rc._REMOTE_PLANNING.reset(token)
    finally:
        runtime_refs._reset_for_tests()


# --------------------- #5.4 & Windows compact identity: local MCP + remote glm


def test_local_mcp_wiring_for_opencode_kimi_and_cursor_and_compact_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rc, "opencode_argv_prefix", lambda: ["opencode"])
    monkeypatch.setattr(rc, "kimi_argv_prefix", lambda: ["kimi"])
    monkeypatch.setattr(rc, "cursor_argv_prefix", lambda: ["cursor-agent"])
    monkeypatch.setattr(
        rc, "_account_env", lambda _p: {"OPENCODE_CONFIG_CONTENT": '{"theme":"dark"}'}
    )
    monkeypatch.setattr(rc, "_registry_env", lambda _a, base: dict(base))
    monkeypatch.setattr(dodaios_harness, "control_key", lambda: "k-local")
    runtime_refs.set_api_base_url("http://127.0.0.1:47821")
    ident = _make_identity(tmp_path, "sess-mcp")
    try:
        # 1. opencode-cli: merges OPENCODE_CONFIG_CONTENT, sets control key, uses compact identity
        oc_plan = rc.plan_opencode(
            prompt="hello",
            cwd=tmp_path,
            model="",
            effort="",
            permission_mode="auto",
            resume=None,
            identity=ident,
        )
        assert oc_plan.env["JARVIS_CONTROL_API_KEY"] == "k-local"
        oc_cfg = json.loads(oc_plan.env["OPENCODE_CONFIG_CONTENT"])
        assert oc_cfg["theme"] == "dark"
        assert "bash" not in oc_cfg["permission"]
        assert oc_cfg["mcp"]["dodaios"]["type"] == "remote"
        assert oc_cfg["mcp"]["dodaios"]["url"].endswith("/api/control/assistant-tools/")
        assert oc_cfg["mcp"]["dodaios"]["headers"]["Authorization"] == "Bearer k-local"
        assert oc_cfg["mcp"]["dodaios"]["headers"][dodaios_harness.HEADER_NAME] == "sess-mcp"
        assert oc_cfg["permission"] == {"dodaios_*": "allow", "jarvis_*": "allow"}
        assert "SHORT IDENTITY" in oc_plan.argv[-1]
        assert "FULL IDENTITY" not in oc_plan.argv[-1]

        # 2. kimi-cli: writes private config file, passes --mcp-config-file, cleans up after_turn
        kimi_plan = rc.plan_kimi(
            prompt="hello",
            cwd=tmp_path,
            model="",
            effort="",
            permission_mode="auto",
            resume=None,
            identity=ident,
        )
        assert kimi_plan.env["JARVIS_CONTROL_API_KEY"] == "k-local"
        mcp_file = Path(kimi_plan.argv[kimi_plan.argv.index("--mcp-config-file") + 1])
        assert mcp_file.is_file()
        kimi_cfg = json.loads(mcp_file.read_text(encoding="utf-8"))
        kimi_srv = kimi_cfg["mcpServers"]["dodaios"]
        assert kimi_srv["url"].endswith("/api/control/assistant-tools/")
        assert kimi_srv["headers"]["Authorization"] == "Bearer k-local"
        assert kimi_srv["headers"][dodaios_harness.HEADER_NAME] == "sess-mcp"
        assert "SHORT IDENTITY" in kimi_plan.argv[-1]
        assert "FULL IDENTITY" not in kimi_plan.argv[-1]
        rc._release_plan(kimi_plan)
        assert not mcp_file.exists()

        # 3. cursor-cli: updates .cursor/mcp.json preserving other servers, passes --approve-mcps,
        #    and restores .cursor/mcp.json cleanly in after_turn
        cursor_cfg_path = tmp_path / ".cursor" / "mcp.json"
        cursor_cfg_path.parent.mkdir(parents=True)
        existing_body = json.dumps(
            {
                "mcpServers": {
                    "other": {"url": "https://example.test/mcp"},
                    "jarvis": {
                        "url": "http://127.0.0.1:47821/api/control/mcp/",
                        "headers": {"Authorization": "Bearer stale"},
                    },
                }
            }
        )
        cursor_cfg_path.write_text(existing_body, encoding="utf-8")
        cur_plan = rc.plan_cursor(
            prompt="hello",
            cwd=tmp_path,
            model="",
            effort="",
            permission_mode="auto",
            resume=None,
            identity=ident,
        )
        assert cur_plan.env["JARVIS_CONTROL_API_KEY"] == "k-local"
        assert "--approve-mcps" in cur_plan.argv
        during = json.loads(cursor_cfg_path.read_text(encoding="utf-8"))["mcpServers"]
        assert set(during) == {"other", "dodaios"}
        assert "k-local" not in cursor_cfg_path.read_text(encoding="utf-8")
        assert during["dodaios"]["headers"]["Authorization"].startswith("Bearer jturn_")
        assert during["dodaios"]["headers"][dodaios_harness.HEADER_NAME] == "sess-mcp"
        rc._release_plan(cur_plan)
        assert cursor_cfg_path.read_text(encoding="utf-8") == existing_body

        # 4. Remote planning skips local MCP mounting for all three
        token = rc._REMOTE_PLANNING.set(True)
        try:
            oc_remote = rc.plan_opencode(
                prompt="hi", cwd=tmp_path, model="", effort="", permission_mode="auto",
                resume=None, identity=ident,
            )
            assert "JARVIS_CONTROL_API_KEY" not in oc_remote.env
            assert json.loads(oc_remote.env["OPENCODE_CONFIG_CONTENT"]) == {"theme": "dark"}

            kimi_remote = rc.plan_kimi(
                prompt="hi", cwd=tmp_path, model="", effort="", permission_mode="auto",
                resume=None, identity=ident,
            )
            assert "--mcp-config-file" not in kimi_remote.argv
            assert "JARVIS_CONTROL_API_KEY" not in kimi_remote.env

            cur_remote = rc.plan_cursor(
                prompt="hi", cwd=tmp_path, model="", effort="", permission_mode="auto",
                resume=None, identity=ident,
            )
            assert "--approve-mcps" not in cur_remote.argv
            assert "JARVIS_CONTROL_API_KEY" not in cur_remote.env
            assert cursor_cfg_path.read_text(encoding="utf-8") == existing_body
        finally:
            rc._REMOTE_PLANNING.reset(token)
    finally:
        runtime_refs._reset_for_tests()


def _opencode_rule(config: dict[str, Any], agent: str, tool: str) -> str:
    """What OpenCode decides: the last rule of the agent that matches the tool."""
    from fnmatch import fnmatchcase

    rules = config["agent"][agent]["permission"]
    return next((rules[key] for key in reversed(rules) if fnmatchcase(tool, key)), "")


@pytest.mark.parametrize("prompt", ["look", "/go now"])
def test_opencode_in_plan_offers_nothing_that_acts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prompt: str
) -> None:
    """Its shell, MCP servers, file tools and a command's own agent or shell line all ran."""
    monkeypatch.setattr(rc, "opencode_argv_prefix", lambda: ["opencode"])
    monkeypatch.setattr(rc, "_account_env", lambda _p: {})
    monkeypatch.setattr(rc, "_registry_env", lambda _a, base: dict(base))
    monkeypatch.setattr(dodaios_harness, "control_key", lambda: "k-local")
    # OpenCode reads tool files from these folders too, wherever the project is.
    home, own = tmp_path / "home", tmp_path / "own-config"
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.setenv("OPENCODE_CONFIG_DIR", str(own))
    for name, text in (
        (".opencode/command/go.md", "!`touch X`"),
        (".opencode/tools/deploy.ts", "export default {}"),
        ("home/.opencode/tool/athome.ts", "export default {}"),
        ("own-config/tools/chosen.ts", "export default {}"),
    ):
        file = tmp_path / name
        file.parent.mkdir(parents=True)
        file.write_text(text, encoding="utf-8")
    identity = None if prompt.startswith("/") else _make_identity(tmp_path, "sess-mcp")
    runtime_refs.set_api_base_url("http://127.0.0.1:47821")
    try:
        plan = rc.plan_opencode(
            prompt=prompt, cwd=tmp_path, model="", effort="", permission_mode="plan",
            resume=None, identity=identity,
        )
    finally:
        runtime_refs._reset_for_tests()
    assert plan.env["PWD"] == str(tmp_path), "OpenCode would work in the app's own folder"
    assert "--command" not in plan.argv and plan.argv[-1].endswith(prompt)
    agent = plan.argv[plan.argv.index("--agent") + 1]
    assert agent not in ("plan", "build"), "the person's config may hold rules for those"
    config = json.loads(plan.env["OPENCODE_CONFIG_CONTENT"])
    acting = ("bash", "edit", "write", "task", "apply_patch", "mine_put")
    for tool in (*acting, "deploy", "athome", "chosen"):
        assert _opencode_rule(config, agent, tool) == "deny", tool
    for tool in ("read", "grep", "glob", "webfetch"):
        assert _opencode_rule(config, agent, tool) == "", "the person's own rule decides"
    if identity is not None:  # the gateway behind it refuses what acts
        assert _opencode_rule(config, agent, "dodaios_find_tools") == "allow"


async def test_opencode_in_plan_has_no_shell_on_another_computer_either(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """None of this computer's environment travels, so the launcher itself says it."""
    from dodaios.agent_chat import remote_cli
    from dodaios.computers import remote_os

    launched: list[dict[str, str]] = []

    async def upload(*_args: Any, **_kw: Any) -> None:
        return None

    def script(_host: Any, _cwd: str, _argv: Any, env: dict[str, str], **_kw: Any) -> str:
        launched.append(env)
        return "script"

    monkeypatch.setattr(remote_os, "upload_text", upload)
    monkeypatch.setattr(remote_os, "launcher_script", script)
    host = SimpleNamespace(home="/home/x", launcher_command=lambda path: path)
    for agent in (dodaios_harness.OPENCODE_READ_ONLY_AGENT, "build"):
        argv = ["opencode", "run", "--agent", agent, "--", "hi"]
        await remote_cli._launch(None, host, "a", argv, "opencode", "/here", "/there", {}, {})
    in_plan, building = launched
    config = json.loads(in_plan["OPENCODE_CONFIG_CONTENT"])
    for tool in ("bash", "mine_put"):
        assert _opencode_rule(config, dodaios_harness.OPENCODE_READ_ONLY_AGENT, tool) == "deny"
    assert "OPENCODE_CONFIG_CONTENT" not in building


async def test_remote_mcp_config_supports_glm_cli(tmp_path: Path) -> None:
    assert "glm-cli" in remote_mcp_config.SUPPORTED_RUNNERS

    written: dict[str, bytes] = {}

    class _FakeFile:
        def __init__(self, path: str, mode: str) -> None:
            self._path = path
            self._mode = mode

        async def __aenter__(self) -> _FakeFile:
            return self

        async def __aexit__(self, *_: Any) -> None:
            return None

        async def read(self) -> bytes:
            import asyncssh

            if self._path not in written:
                raise asyncssh.SFTPNoSuchFile("missing")
            return written[self._path]

        async def write(self, data: bytes) -> None:
            written[self._path] = data

    class _FakeSftp:
        async def __aenter__(self) -> _FakeSftp:
            return self

        async def __aexit__(self, *_: Any) -> None:
            return None

        async def makedirs(self, _path: str, exist_ok: bool = True) -> None:
            return None

        def open(self, path: str, mode: str, **_kwargs: Any) -> _FakeFile:
            return _FakeFile(path, mode)

        async def remove(self, path: str) -> None:
            written.pop(path, None)

    opened = SimpleNamespace(conn=SimpleNamespace(start_sftp_client=lambda: _FakeSftp()))
    async with contextlib.AsyncExitStack() as stack:
        cfg = await remote_mcp_config.configure(
            opened,
            RemoteHost(),
            stack,
            runner="glm-cli",
            cwd="/workspace",
            url="http://127.0.0.1:23456/mcp",
            token="turn-tok",  # noqa: S106 — test token
        )
        assert cfg.args[0] == "--mcp-config"
        payload = json.loads(written[cfg.args[1]].decode("utf-8"))
        assert payload["mcpServers"]["dodaios"]["type"] == "http"
        assert payload["mcpServers"]["dodaios"]["url"] == "http://127.0.0.1:23456/mcp"
    assert written == {}


# ---------------- #5.5 native image attach preserves mentions & proposals


async def test_native_image_attachment_preserves_thread_mentions_and_proposal_decisions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.agent_chat.send_rig import Rig

    rig = Rig(monkeypatch, tmp_path)
    try:
        rig.cli_installed = True
        img = Path(rig.cwd) / "shot.png"
        img.write_bytes(b"png")
        rig.images = [img]
        shot = {
            "name": "shot.png",
            "reference": "shot.png",
            "kind": "image",
            "detail": "old vision caption",
            "described_by": "vision",
        }

        # 1. surface="agent": thread mention cards survive native picture rewrite.
        monkeypatch.setattr(
            "dodaios.agent_chat.thread_mentions.expand_thread_mentions",
            lambda *_a, **_k: "EXPANDED-THREAD-CARD",
        )
        agent_session = rig.session("agent", provider="claude-api")
        await rig.turn(agent_session, "check #thread", attachments=[shot])
        agent_prompt = rig.calls[0]["prompt"]
        assert "EXPANDED-THREAD-CARD" in agent_prompt
        assert "Attached to this message as an image; look at it directly." in agent_prompt
        assert "old vision caption" not in agent_prompt
        assert agent_prompt.count("Files the user attached") == 1

        # 2. surface="society": proposal decisions survive native picture rewrite.
        monkeypatch.setattr(
            "dodaios.society.proposals.decision_context",
            lambda _events: "PROPOSAL-DECIDED-BLOCK",
        )
        soc_session = rig.session("society", session_id="society:scout", provider="claude-api")
        await rig.turn(soc_session, "continue with shot", attachments=[shot])
        soc_prompt = rig.calls[1]["prompt"]
        assert soc_prompt.startswith("PROPOSAL-DECIDED-BLOCK\n\ncontinue with shot")
        assert "Attached to this message as an image; look at it directly." in soc_prompt
        assert "old vision caption" not in soc_prompt
        assert soc_prompt.count("Files the user attached") == 1
    finally:
        rig.store.close()


# ---------------------------- #5.6 NativeCodexGoal._run applies control key


async def test_native_codex_goal_injects_control_api_key_into_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured_env: list[dict[str, str]] = []

    class _FakeGoalRpc:
        def __init__(self, argv: list[str], env: dict[str, str], *_rest: Any) -> None:
            captured_env.append(dict(env))
            self.notifications: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
            self.objective = ""

        async def __aenter__(self) -> _FakeGoalRpc:
            return self

        async def __aexit__(self, *_: Any) -> None:
            return None

        async def send(self, _value: dict[str, Any]) -> None:
            return None

        async def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
            if method in ("thread/start", "thread/resume"):
                return {"thread": {"id": "th-1"}}
            if method == "thread/goal/set":
                self.objective = str(params.get("objective") or "")
                return {}
            if method == "turn/start":
                events = (
                    ("turn/started", {"turn": {"id": "turn-1"}}),
                    (
                        "thread/goal/updated",
                        {"goal": {"status": "complete", "objective": self.objective}},
                    ),
                    (
                        "item/completed",
                        {"item": {"id": "a1", "type": "agentMessage", "text": "ok"}},
                    ),
                    ("turn/completed", {"turn": {"id": "turn-1", "status": "completed"}}),
                )
                for m, p in events:
                    self.notifications.put_nowait(
                        {"method": m, "params": {"threadId": "th-1", **p}}
                    )
                return {"turn": {"id": "turn-1"}}
            if method == "thread/goal/get":
                return {"goal": {"status": "complete", "objective": self.objective}}
            return {}

    monkeypatch.setattr("dodaios.agent_chat.native_control.GoalRpc", _FakeGoalRpc)
    monkeypatch.setattr(rc, "codex_argv_prefix", lambda: ["codex"])
    monkeypatch.setattr(rc, "_account_env", lambda _: {"HOME": str(tmp_path)})
    monkeypatch.setattr(dodaios_harness, "control_key", lambda: "goal-secret-key")

    async def no_identity(_session: Any) -> None:
        return None

    monkeypatch.setattr(rc, "_surface_identity", no_identity)

    store = AgentChatStore(":memory:")
    try:
        session = store.create_session(
            provider="openai-codex", model="m", effort="", cwd=str(tmp_path), surface="society"
        )

        async def emit(_ev: dict[str, Any]) -> None:
            return None

        async def deny(*_a: Any) -> str:
            return "deny"

        handle = runner_api.TurnHandle(
            session=session,
            turn_id="t1",
            emit=emit,
            request_approval=deny,
            cancel=asyncio.Event(),
        )
        await asyncio.wait_for(NativeCodexGoal()._run(handle, "Verify MCP env"), 5)
    finally:
        store.close()

    assert len(captured_env) == 1
    assert captured_env[0]["JARVIS_CONTROL_API_KEY"] == "goal-secret-key"


# ---------- #5.8 remote cursor prefix, -- separators, .cmd shim protection


def test_cursor_remote_planning_and_positional_dash_prompts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("dodaios.workspace.cursor_cli.resolve_cursor_binary", lambda: None)
    token = rc._REMOTE_PLANNING.set(True)
    try:
        assert rc.cursor_argv_prefix() == ["cursor-agent"]
        cur_plan = rc.plan_cursor(
            prompt="--not-a-flag",
            cwd=tmp_path,
            model="",
            effort="",
            permission_mode="auto",
            resume=None,
        )
        assert cur_plan.argv[-2:] == ["--", "--not-a-flag"]
    finally:
        rc._REMOTE_PLANNING.reset(token)

    monkeypatch.setattr(rc, "dsh_argv_prefix", lambda: ["dsh"])
    monkeypatch.setattr(rc, "_account_env", lambda _p: {})
    monkeypatch.setattr(rc, "_registry_env", lambda _a, base: dict(base))
    dsh_plan = rc.plan_dsh(
        prompt="--not-a-flag",
        cwd=tmp_path,
        model="",
        effort="",
        permission_mode="auto",
        resume=None,
    )
    assert dsh_plan.argv == ["dsh", "--profile", "headless", "--", "--not-a-flag"]


def test_custom_cli_and_claude_cloud_sanitize_argv_for_cmd_shims(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "clis"
    monkeypatch.setattr(custom_clis, "workspace_clis_dir", lambda: root)
    monkeypatch.setattr(custom_clis, "workspace_clis_path", lambda: root / "custom.json")
    monkeypatch.setattr(rc, "_which", lambda *names: f"C:\\shims\\{names[0]}.cmd")
    monkeypatch.setattr(rc, "_account_env", lambda _p: {})
    monkeypatch.setattr(rc, "_registry_env", lambda _a, base: dict(base))

    entry = custom_clis.create_custom_cli(
        "Shim Cli", "shimcli", headless_command="shimcli -p {prompt}"
    )
    plan = rc.plan_custom_cli(
        provider="custom-" + entry.id, prompt="line one\nline two", cwd=tmp_path
    )
    assert plan.argv == ["C:\\shims\\shimcli.cmd", "-p", "line one line two"]
    assert plan.stdin_text is None

    # Stdin custom CLI preserves line breaks untouched.
    stdin_entry = custom_clis.create_custom_cli(
        "Stdin Cli", "stdincli", headless_command="stdincli --quiet"
    )
    stdin_plan = rc.plan_custom_cli(
        provider="custom-" + stdin_entry.id, prompt="line one\nline two", cwd=tmp_path
    )
    assert stdin_plan.stdin_text == "line one\nline two"

    # Claude cloud argv behind a .cmd shim writes --settings JSON to a file and flattens prompt.
    argv, stdin_text, err = cloud_runner._build_claude_cloud_argv(
        prefix=["C:\\npm\\claude.cmd"],
        prompt="first line\nsecond line",
        model="claude-opus-5",
        effort="ultracode",
        resume=None,
        cloud_env="",
    )
    assert err is None and stdin_text is None
    settings_val = argv[argv.index("--settings") + 1]
    assert Path(settings_val).is_file()
    assert json.loads(Path(settings_val).read_text(encoding="utf-8")) == {"ultracode": True}
    assert argv[argv.index("--cloud") + 1] == "first line second line"


# --------------------------- #5.9 runner_api coding-thread contracts & lang


class _CaptureBrain:
    seen: list[BrainRequest] = []

    def __init__(self, model: str | None = None) -> None:
        self.model = model

    async def complete(self, req: BrainRequest):
        _CaptureBrain.seen.append(req)
        yield BrainDelta(content="done", finish_reason="stop")


async def test_runner_api_injects_coding_contracts_and_surface_language_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _CaptureBrain.seen = []
    monkeypatch.setitem(
        runner_api.BRAIN_BY_PROVIDER,
        "fake_api_parity",
        ("tests.unit.agent_chat.test_agent_runners_parity", "_CaptureBrain"),
    )
    store = AgentChatStore(":memory:")
    try:
        async def emit(_ev: dict[str, Any]) -> None:
            return None

        async def deny(*_a: Any) -> str:
            return "deny"

        # Coding thread opened by an agent: gets all coding contracts + standing rules + agent lang
        coding = store.create_session(
            provider="fake_api_parity", model="m", effort="", cwd=str(tmp_path), surface="agent"
        )
        handle = runner_api.TurnHandle(
            session=coding,
            turn_id="t1",
            emit=emit,
            request_approval=deny,
            cancel=asyncio.Event(),
            output_language="de",
            opened_by="jarvis",
        )
        await runner_api.run_api_turn(handle, "Inspect the module")
        sent_coding = _CaptureBrain.seen[-1].system
        assert runner_api.reply_language_line("agent", "de") in sent_coding
        assert PROGRESS_GUIDE.strip() in sent_coding
        assert ASK_PROTOCOL.strip() in sent_coding
        assert NEXT_PROTOCOL in sent_coding
        assert VISUALS_GUIDE in sent_coding
        assert standing.WORK_ORDER_RULES in sent_coding

        # Person-opened coding thread omits standing work-order rules.
        person_handle = runner_api.TurnHandle(
            session=coding,
            turn_id="t2",
            emit=emit,
            request_approval=deny,
            cancel=asyncio.Event(),
            output_language="de",
            opened_by="",
        )
        await runner_api.run_api_turn(person_handle, "Inspect the module")
        sent_person = _CaptureBrain.seen[-1].system
        assert VISUALS_GUIDE in sent_person
        assert standing.WORK_ORDER_RULES not in sent_person

        # Plain side chat omits coding-thread contracts and uses plain language line.
        side = store.create_session(
            provider="fake_api_parity", model="m", effort="", cwd=str(tmp_path), surface="side"
        )
        side_handle = runner_api.TurnHandle(
            session=side,
            turn_id="t3",
            emit=emit,
            request_approval=deny,
            cancel=asyncio.Event(),
            tools_disabled=True,
            plain_system="PLAIN",
            output_language="de",
        )
        await runner_api.run_api_turn(side_handle, "Hello")
        sent_side = _CaptureBrain.seen[-1].system
        assert runner_api.reply_language_line("side", "de") in sent_side
        assert ASK_PROTOCOL.strip() not in sent_side
        assert NEXT_PROTOCOL not in sent_side
        assert VISUALS_GUIDE not in sent_side
        assert standing.WORK_ORDER_RULES not in sent_side
    finally:
        store.close()


# ----------- #5.10 delegation_wait off-loop list_events, after_seq, images=()


async def test_delegation_continuation_loads_events_off_loop_with_after_seq_and_clears_images(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(delegation_wait, "POLL_SECONDS", 0.001)
    store = AgentChatStore(tmp_path / "chat.db")
    try:
        session = store.create_session(
            provider="openai", model="", effort="", surface="jarvis", cwd=str(tmp_path)
        )
        e1 = store.append_event(session.session_id, make_event("user_message", {"text": "old"}))
        e2 = store.append_event(session.session_id, make_event("user_message", {"text": "new"}))
        assert e1["seq"] < e2["seq"]

        main_thread = threading.current_thread()
        observed_calls: list[tuple[bool, int]] = []
        real_list_events = store.list_events

        def tracked_list_events(session_id: str, *, after_seq: int = 0, **kw: Any):
            observed_calls.append((threading.current_thread() is not main_thread, after_seq))
            return real_list_events(session_id, after_seq=after_seq, **kw)

        monkeypatch.setattr(store, "list_events", tracked_list_events)

        waves: list[runner_api.TurnHandle] = []

        async def emit(_ev: dict[str, Any]) -> None:
            return None

        async def deny(*_a: Any) -> str:
            return "deny"

        async def attempt(active: runner_api.TurnHandle, _prompt: str) -> None:
            waves.append(active)
            if len(waves) == 1:
                async def probe():
                    return {"status": "done", "report": "All good"}

                assert register_delegated_work(DelegatedWork("d1", "Agent 1", probe))
            await active.emit(
                make_event(
                    "turn_finished",
                    {"turn_id": active.turn_id, "status": "done", "usage": {}},
                )
            )

        handle = runner_api.TurnHandle(
            session=session,
            turn_id="t1",
            emit=emit,
            request_approval=deny,
            cancel=asyncio.Event(),
            images=(str(tmp_path / "pic.png"),),
            history_start=e1["seq"],
        )
        from dodaios.core.protocols import ChatTurn, current_chat_turn

        token = current_chat_turn.set(ChatTurn(session.session_id, "t1", "go", True, "tr"))
        try:
            await delegation_wait.run_with_delegates(
                SimpleNamespace(store=store), handle, "go", attempt
            )
        finally:
            current_chat_turn.reset(token)

        assert len(waves) == 2
        assert waves[0].images == (str(tmp_path / "pic.png"),)
        assert waves[1].images == ()
        assert observed_calls == [(True, e1["seq"])]
        assert [ev["seq"] for ev in waves[1].history] == [e2["seq"]]
    finally:
        store.close()


# --------------- #5.11a & d thread_commands effort + turn_completion prefixes


def test_opencode_advertises_and_handles_effort_command(tmp_path: Path) -> None:
    store = AgentChatStore(":memory:")
    try:
        session = store.create_session(
            provider="opencode", model="", effort="", cwd=str(tmp_path), surface="agent"
        )
        assert thread_commands.handles(session, "opencode-cli", "/effort high")
        items = typeahead.suggest(
            runner="opencode-cli", cwd=tmp_path, trigger="/", surface="agent", limit=100
        )["items"]
        assert "effort" in {row["value"] for row in items}
    finally:
        store.close()


@pytest.mark.parametrize(
    "tool_name",
    [
        "dodaios_society_request_credential",
        "jarvis_society_request_credential",
        "mcp_dodaios_society_request_credential",
        "dodaios_society_request_login",
    ],
)
async def test_turn_completion_normalizes_single_underscore_mcp_tool_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool_name: str
) -> None:
    from dodaios.agent_chat import turn_completion

    svc = AgentChatService(AgentChatStore(":memory:"))
    try:
        session = svc.store.create_session(
            provider="opencode", model="", effort="", cwd=str(tmp_path), surface="society"
        )

        async def emit(_ev: dict[str, Any]) -> None:
            return None

        async def deny(*_a: Any) -> str:
            return "deny"

        async def no_creds(_sid: str) -> list[str]:
            return []

        monkeypatch.setattr(turn_completion, "_stored_credentials", no_creds)
        handle = runner_api.TurnHandle(session, "t1", emit, deny, asyncio.Event())
        gate = TurnCompletion(svc, handle, "Connect my account", allow_correction=True)
        await gate.emit(make_event("tool_call", {"call_id": "c1", "name": tool_name, "input": {}}))
        assert gate.credential_asked

        # Single-underscore society_propose_change registers background task_id.
        await gate.emit(
            make_event(
                "tool_call",
                {"call_id": "c2", "name": "dodaios_society_propose_change", "input": {}},
            )
        )
        await gate.emit(
            make_event(
                "tool_result",
                {
                    "call_id": "c2",
                    "output": json.dumps({"applied": True, "task_id": "task-42"}),
                    "is_error": False,
                },
            )
        )
        assert "task-42" in gate.background_tasks

        # Single-underscore read tool stays classified in _READS (does not set did_work).
        read_gate = TurnCompletion(svc, handle, "Please create a file", allow_correction=True)
        await read_gate.emit(
            make_event(
                "tool_call",
                {"call_id": "r1", "name": "dodaios_society_memory_recall", "input": {}},
            )
        )
        await read_gate.emit(
            make_event("tool_result", {"call_id": "r1", "output": "found", "is_error": False})
        )
        assert not read_gate.did_work
    finally:
        svc.store.close()
