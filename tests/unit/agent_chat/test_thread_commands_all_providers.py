"""Slash-command discovery and execution across every non-Claude coding agent."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from dodaios.agent_chat import runner_cli as rc
from dodaios.agent_chat import thread_commands, typeahead
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_runtimes.acp import AcpTurn


def _write_skill(root: Path, name: str, description: str) -> None:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n# {name}\n",
        encoding="utf-8",
    )


def _write_md(path: Path, body: str, description: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    header = f"---\ndescription: {description}\n---\n" if description else ""
    path.write_text(header + body, encoding="utf-8")


@pytest.fixture(autouse=True)
def _clean_caches():
    typeahead.forget_cli_commands()
    typeahead.forget_folder()
    yield
    typeahead.forget_cli_commands()
    typeahead.forget_folder()


# ----------------------------------------------------------- slash discovery


def test_every_coding_agent_runner_enables_slash_trigger() -> None:
    for runner in (
        "claude-cli",
        "glm-cli",
        "codex-cli",
        "agy-cli",
        "grok-cli",
        "opencode-cli",
        "kimi-cli",
        "cursor-cli",
        "devin-cli",
        "dsh-cli",
    ):
        assert "/" in typeahead.triggers_for(runner), runner
    # Codex still keeps "$" for skills alongside "/".
    assert "$" in typeahead.triggers_for("codex-cli")


def test_agy_slash_lists_native_builtins_disk_skills_and_thread_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    _write_skill(tmp_path / ".agents" / "skills", "deploy-app", "Deploy project")
    _write_skill(home / ".gemini" / "antigravity-cli" / "skills", "global-helper", "Global skill")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))

    got = typeahead.suggest(runner="agy-cli", cwd=tmp_path, trigger="/", surface="agent", limit=100)
    names = {row["value"] for row in got["items"]}
    assert {"clear", "model", "effort", "plan", "permissions", "rename", "status", "diff"} <= names
    assert {
        "compact",
        "goal",
        "boost",
        "browser",
        "grill-me",
        "learn",
        "swarm",
        "teamwork",
    } <= names
    assert {"deploy-app", "global-helper"} <= names


def test_codex_slash_lists_codex_commands_and_legacy_prompts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    codex_dir = tmp_path / "codex_home"
    _write_md(codex_dir / "prompts" / "audit.md", "Audit $ARGUMENTS", "Audit code")
    monkeypatch.setattr(typeahead, "codex_home", lambda: codex_dir)

    got = typeahead.suggest(
        runner="codex-cli", cwd=tmp_path, trigger="/", surface="agent", limit=100
    )
    names = {row["value"] for row in got["items"]}
    assert {"clear", "compact", "review", "init", "model", "effort", "plan", "permissions"} <= names
    assert "prompts:audit" in names


def test_grok_slash_and_agents_use_inspect_probe_and_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        rc,
        "read_grok_inspect",
        lambda folder=None: (
            [{"name": "ship-it", "description": "Ship changes"}],
            [{"name": "reviewer", "description": "Reviews diffs"}],
        ),
    )
    slash = typeahead.suggest(
        runner="grok-cli", cwd=tmp_path, trigger="/", surface="agent", limit=100
    )
    slash_names = {row["value"] for row in slash["items"]}
    assert {"clear", "model", "effort", "plan", "usage", "ship-it"} <= slash_names

    mention = typeahead.suggest(
        runner="grok-cli", cwd=tmp_path, trigger="@", surface="agent", limit=100
    )
    assert any(r["value"] == "reviewer" and r["kind"] == "agent" for r in mention["items"])

    # Disk fallback when grok inspect returns None.
    typeahead.forget_cli_commands()
    monkeypatch.setattr(rc, "read_grok_inspect", lambda folder=None: None)
    monkeypatch.setattr(typeahead, "_grok_home", lambda: tmp_path / "grok_home")
    _write_skill(tmp_path / ".grok" / "skills", "disk-skill", "From disk")
    fallback = typeahead.suggest(
        runner="grok-cli", cwd=tmp_path, trigger="/", surface="agent", limit=100
    )
    assert "disk-skill" in {row["value"] for row in fallback["items"]}


def test_opencode_slash_and_plan_command_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    _write_md(tmp_path / ".opencode" / "commands" / "changelog.md", "Write changelog", "Changelog")
    (tmp_path / "opencode.json").write_text(
        json.dumps({"commands": {"release": {"description": "Cut a release"}}}),
        encoding="utf-8",
    )
    _write_skill(tmp_path / ".opencode" / "skills", "lint-fix", "Fix lint")

    got = typeahead.suggest(
        runner="opencode-cli", cwd=tmp_path, trigger="/", surface="agent", limit=100
    )
    names = {row["value"] for row in got["items"]}
    assert {"clear", "init", "review", "changelog", "release", "lint-fix", "model", "plan"} <= names

    monkeypatch.setattr(rc, "opencode_argv_prefix", lambda: ["opencode"])
    plan = rc.plan_opencode(
        prompt="/review main",
        cwd=tmp_path,
        model="anthropic/claude-sonnet",
        effort="",
        permission_mode="auto",
        resume="sess-1",
    )
    assert "--command" in plan.argv
    idx = plan.argv.index("--command")
    assert plan.argv[idx + 1] == "review"
    assert plan.argv[-2:] == ["--", "main"]

    custom_plan = rc.plan_opencode(
        prompt="/release",
        cwd=tmp_path,
        model="",
        effort="",
        permission_mode="auto",
        resume=None,
    )
    assert "--command" in custom_plan.argv
    assert custom_plan.argv[custom_plan.argv.index("--command") + 1] == "release"


def test_kimi_cursor_devin_and_dsh_slash_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    _write_skill(tmp_path / ".kimi-code" / "skills", "kimi-skill", "Kimi skill")
    _write_md(tmp_path / ".cursor" / "commands" / "fix-tests.md", "Fix tests", "Fix tests")
    _write_skill(tmp_path / ".dsh" / "skills", "dsh-skill", "DSH skill")

    kimi_names = {
        r["value"]
        for r in typeahead.suggest(runner="kimi-cli", cwd=tmp_path, trigger="/", surface="agent")[
            "items"
        ]
    }
    assert {"clear", "goal", "kimi-skill", "model", "plan"} <= kimi_names

    cursor_names = {
        r["value"]
        for r in typeahead.suggest(runner="cursor-cli", cwd=tmp_path, trigger="/", surface="agent")[
            "items"
        ]
    }
    assert {"clear", "ask", "plan", "model", "fix-tests"} <= cursor_names

    dsh_names = {
        r["value"]
        for r in typeahead.suggest(runner="dsh-cli", cwd=tmp_path, trigger="/", surface="agent")[
            "items"
        ]
    }
    assert {"clear", "dsh-skill", "rename", "status", "diff"} <= dsh_names
    assert "model" not in dsh_names

    # ACP available_commands_update feeds Devin's "/" list dynamically.
    captured: list[list[dict[str, Any]]] = []
    turn = AcpTurn(
        turn_id="t1",
        cwd=str(tmp_path),
        prompt_text="hi",
        on_commands=lambda cmds: (
            captured.append(cmds),
            typeahead.remember_cli_commands("devin-cli", tmp_path, cmds),
        ),
    )
    turn._on_available_commands(
        {
            "availableCommands": [
                {
                    "name": "summarize",
                    "description": "Summarize thread",
                    "input": {"hint": "[focus]"},
                }
            ]
        }
    )
    assert len(captured) == 1
    devin_names = {
        r["value"]
        for r in typeahead.suggest(runner="devin-cli", cwd=tmp_path, trigger="/", surface="agent")[
            "items"
        ]
    }
    assert {"clear", "summarize", "model", "plan"} <= devin_names


# ----------------------------------------------------------- command execution


class _FakeService:
    def __init__(self, store: AgentChatStore) -> None:
        self.store = store
        self.emitted: list[tuple[str, dict[str, Any]]] = []

    async def _emit(self, session_id: str, event: dict[str, Any]) -> None:
        self.emitted.append((session_id, event))


def test_thread_commands_execute_local_and_rewriting_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AgentChatStore(tmp_path / "chat.db")
    svc = _FakeService(store)
    session = store.create_session(
        provider="antigravity",
        model="gemini-2.5-pro",
        effort="",
        cwd=str(tmp_path),
        surface="agent",
    )

    # /model updates session + emits session_updated and notice
    out = asyncio.run(thread_commands.execute(svc, session, "agy-cli", "/model gemini-3-pro"))
    assert out.handled and out.prompt is None
    assert store.get_session(session.session_id).model == "gemini-3-pro"
    assert any(
        ev["kind"] == "session_updated" and ev["payload"]["model"] == "gemini-3-pro"
        for _, ev in svc.emitted
    )

    # /effort updates session
    out = asyncio.run(
        thread_commands.execute(
            svc, store.get_session(session.session_id), "agy-cli", "/effort high"
        )
    )
    assert out.handled and out.prompt is None
    assert store.get_session(session.session_id).effort == "high"

    # /rename updates thread title
    out = asyncio.run(
        thread_commands.execute(
            svc, store.get_session(session.session_id), "agy-cli", "/rename Fix slash commands"
        )
    )
    assert out.handled and out.prompt is None
    assert store.get_session(session.session_id).title == "Fix slash commands"

    # /plan with task switches permission_mode and preserves /plan for agy-cli
    out = asyncio.run(
        thread_commands.execute(
            svc, store.get_session(session.session_id), "agy-cli", "/plan refactor router"
        )
    )
    assert out.handled and out.prompt == "/plan refactor router"
    assert store.get_session(session.session_id).permission_mode == "plan"

    # /status emits multi-line summary notice
    svc.emitted.clear()
    out = asyncio.run(
        thread_commands.execute(svc, store.get_session(session.session_id), "agy-cli", "/status")
    )
    assert out.handled and out.prompt is None
    notice = svc.emitted[-1][1]
    assert notice["kind"] == "notice"
    assert notice["payload"]["kind"] == thread_commands.COMMAND_NOTICE_KIND
    assert "Provider: antigravity (agy-cli)" in notice["payload"]["text"]

    # Claude Code / GLM are never intercepted by thread_commands
    assert not thread_commands.handles(session, "claude-cli", "/model sonnet")
    assert not thread_commands.handles(session, "glm-cli", "/status")


def test_codex_compact_init_prompts_and_review_planning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AgentChatStore(tmp_path / "chat.db")
    svc = _FakeService(store)
    session = store.create_session(
        provider="codex", model="", effort="", cwd=str(tmp_path), surface="agent"
    )

    # /compact without a vendor session explains clearly instead of failing
    out = asyncio.run(thread_commands.execute(svc, session, "codex-cli", "/compact"))
    assert out.handled and out.prompt is None
    assert "Nothing to compact" in svc.emitted[-1][1]["payload"]["text"]

    # /compact with a vendor session calls compact_codex_thread
    store.update_session(session.session_id, vendor_session="thread-123")
    calls: list[str] = []

    async def _fake_compact(thread_id: str, cwd: Path | None = None) -> tuple[bool, str]:
        calls.append(thread_id)
        return True, "Conversation compacted."

    monkeypatch.setattr(rc, "compact_codex_thread", _fake_compact)
    out = asyncio.run(
        thread_commands.execute(svc, store.get_session(session.session_id), "codex-cli", "/compact")
    )
    assert out.handled and out.prompt is None
    assert calls == ["thread-123"]
    assert svc.emitted[-1][1]["payload"]["text"] == "Conversation compacted."

    # /init rewrites to AGENTS.md init prompt
    out = asyncio.run(thread_commands.execute(svc, session, "codex-cli", "/init"))
    assert out.handled and out.prompt and "AGENTS.md" in out.prompt

    # /prompts:<name> expands $ARGUMENTS from CODEX_HOME/prompts
    codex_dir = tmp_path / "codex_home"
    _write_md(codex_dir / "prompts" / "check.md", "Check module: $ARGUMENTS")
    monkeypatch.setattr(typeahead, "codex_home", lambda: codex_dir)
    out = asyncio.run(thread_commands.execute(svc, session, "codex-cli", "/prompts:check auth.py"))
    assert out.handled and out.prompt == "Check module: auth.py"

    # plan_codex routes /review to `codex exec review --json`
    monkeypatch.setattr(rc, "codex_argv_prefix", lambda: ["codex"])
    review_default = rc.plan_codex(
        prompt="/review",
        cwd=tmp_path,
        model="gpt-5",
        effort="high",
        permission_mode="auto",
        resume="thread-123",
    )
    assert review_default.argv[:4] == ["codex", "exec", "review", "--json"]
    # A review runs in the thread's own sandbox, never in whatever Codex's config says.
    assert 'sandbox_mode="workspace-write"' in review_default.argv
    assert "sandbox_workspace_write.network_access=false" in review_default.argv
    for prompt in ("/review", "/review --base main look closely"):
        planned = rc.plan_codex(
            prompt=prompt, cwd=tmp_path, model="", effort="", permission_mode="plan", resume=None
        )
        assert 'sandbox_mode="read-only"' in planned.argv
    assert "--uncommitted" in review_default.argv
    assert review_default.stdin_text is None

    review_custom = rc.plan_codex(
        prompt="/review --base main check error handling",
        cwd=tmp_path,
        model="",
        effort="",
        permission_mode="auto",
        resume=None,
    )
    assert "--base" in review_custom.argv and "main" in review_custom.argv
    assert review_custom.stdin_text == "check error handling"


def test_cursor_custom_command_expansion_and_kimi_plan_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AgentChatStore(tmp_path / "chat.db")
    svc = _FakeService(store)
    session = store.create_session(
        provider="cursor", model="", effort="", cwd=str(tmp_path), surface="agent"
    )
    _write_md(tmp_path / ".cursor" / "commands" / "explain.md", "Explain $1 in detail.")

    out = asyncio.run(thread_commands.execute(svc, session, "cursor-cli", "/explain router.py"))
    assert out.handled and out.prompt == "Explain router.py in detail."

    # Kimi plan mode must not prepend _PLAN_PREAMBLE before a leading /command.
    monkeypatch.setattr(rc, "kimi_argv_prefix", lambda: ["kimi"])
    kimi_plan = rc.plan_kimi(
        prompt="/goal ship feature",
        cwd=tmp_path,
        model="",
        effort="",
        permission_mode="plan",
        resume=None,
    )
    assert kimi_plan.argv[-1] == "/goal ship feature"


def test_ide_moves_native_skills_to_slash_without_shadowing_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = "codex-cli"
    monkeypatch.setattr(typeahead, "codex_home", lambda: tmp_path / "home")
    for name in ("review", "ship", "docs"):
        _write_skill(tmp_path / ".agents" / "skills", name, "A project skill")
    dollar = typeahead.suggest(runner=runner, cwd=tmp_path, surface="agent", trigger="$")
    assert dollar["items"] == []
    slash = typeahead.suggest(runner=runner, cwd=tmp_path, surface="agent", trigger="/")
    assert {"review", "skill:review", "ship", "docs"} <= {x["value"] for x in slash["items"]}
    assert typeahead.skill_prompt(runner, str(tmp_path), "/review") is None
    assert typeahead.skill_prompt(runner, str(tmp_path), "/skill:review abc") == "$review abc"
    assert typeahead.skill_prompt(runner, str(tmp_path), "/ship abc\nxyz") == "$ship abc\nxyz"
    assert typeahead.skill_prompt(runner, str(tmp_path), "/unknown") is None
    assert typeahead.skill_prompt("custom-cli", str(tmp_path), "/ship") is None
    assert "$" in typeahead.triggers_for(runner, "jarvis")


def test_agent_effort_shortcut_uses_session_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(typeahead, "cli_commands", lambda *_: [])
    rows = typeahead.suggest(
        runner="claude-cli", cwd=tmp_path, trigger="/", surface="agent", query="ultra"
    )["items"]
    assert [row["value"] for row in rows] == ["effort ultracode"]


def test_thread_preserves_visible_skill_but_sends_native_spelling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.agent_chat.service import AgentChatService

    _write_skill(tmp_path / ".agents" / "skills", "ship", "A native skill")
    monkeypatch.setattr(typeahead, "codex_home", lambda: tmp_path / "home")
    session = AgentChatStore().create_session(
        provider="openai-codex", model="", effort="", cwd=str(tmp_path), surface="agent",
    )
    done, _, prompt, display = asyncio.run(
        AgentChatService._intercept_coding_command(
            None, session, "/ship notes", [], direct_user=True,
            incoming=None, control_owned=False, author=None, display_text=None,
        )
    )
    assert not done
    assert (prompt, display) == ("$ship notes", "/ship notes")
