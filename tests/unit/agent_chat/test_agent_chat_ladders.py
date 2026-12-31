"""Permission ladders, the agy wire shape, CLI model catalogs, API effort."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.agent_chat import permissions, runner_cli
from dodaios.agent_chat.catalog import provider_row
from dodaios.agent_chat.runner_cli import (
    _AgyState,
    agy_model_args,
    agy_model_catalog,
    plan_agy,
    plan_claude,
    plan_codex,
    translate_agy_line,
)
from dodaios.plugins.brain._anthropic_base import _is_reasoning_model, reasoning_kwargs

# ------------------------------------------------------------ permissions


async def test_agy_cold_chat_resolves_catalog_before_building_command(tmp_path, monkeypatch):
    seen = []

    def catalog(**kwargs):
        seen.append("catalog")
        return []

    def planner(**kwargs):
        assert seen == ["catalog"]
        assert kwargs["effort"] == "high"
        raise runner_cli.CliUnavailable("stop before process launch")

    monkeypatch.setattr(runner_cli, "read_agy_models", catalog)
    monkeypatch.setitem(runner_cli._PLANNERS, "agy-cli", planner)
    handle = SimpleNamespace(
        session=SimpleNamespace(
            session_id="society:nala",
            cwd=str(tmp_path),
            provider="antigravity",
            model="new-model",
            effort="high",
            permission_mode="plan",
        )
    )
    result = await runner_cli._run_cli_once(handle, "Read a page", "agy-cli", None)
    assert result.status == "error"
    assert result.error == "stop before process launch"


def test_agy_refreshes_a_cached_fallback_missing_the_scheduled_model(monkeypatch):
    import subprocess
    import time

    monkeypatch.setattr(
        runner_cli,
        "_AGY_CATALOG",
        {
            "at": time.monotonic(),
            "rows": [{"id": "old-model", "efforts": []}],
        },
    )
    monkeypatch.setattr(runner_cli, "agy_argv_prefix", lambda: ["agy"])
    calls = []

    def models(*args, **kwargs):
        calls.append(args)
        return SimpleNamespace(
            stdout=json.dumps(
                {
                    "command": {
                        "data": {
                            "models": [
                                {"id": "current-model-low"},
                                {"id": "current-model-high"},
                            ]
                        }
                    }
                }
            ).encode()
        )

    monkeypatch.setattr(subprocess, "run", models)
    rows = runner_cli.read_agy_models(required_model="current-model")
    assert agy_model_args("current-model", "high", rows) == [
        "--model",
        "current-model",
        "--effort",
        "high",
    ]
    runner_cli.read_agy_models(required_model="current-model")
    assert len(calls) == 1


def test_every_runner_has_a_ladder_with_its_default_on_it():
    for runner in ("claude-cli", "codex-cli", "agy-cli", "grok-cli", "api", "jarvis"):
        ids = permissions.permission_ids(runner)
        assert ids, runner
        assert permissions.default_permission(runner) in ids, runner
        # Plan is the Build | Plan switch; every ladder offers it.
        assert "plan" in ids, runner


@pytest.mark.parametrize(
    ("runner", "picked", "expected"),
    [
        # acceptEdits and dontAsk left the menu; a stored one keeps its stance.
        ("claude-cli", "acceptEdits", "auto"),
        ("claude-cli", "dontAsk", "default"),
        ("codex-cli", "read-only", "plan"),
        ("claude-cli", "auto", "auto"),  # Claude Code's own classifier mode
        ("claude-cli", "ask", "default"),  # legacy draft value
        ("claude-cli", "full-access", "bypassPermissions"),
        ("codex-cli", "acceptEdits", "auto"),  # Codex's "auto" = workspace-write
        ("codex-cli", "bypassPermissions", "full-access"),
        ("codex-cli", "plan", "plan"),
        ("agy-cli", "default", "accept-edits"),  # ask is never folded onto plan
        ("agy-cli", "bypassPermissions", "skip-permissions"),
        ("api", "acceptEdits", "accept-edits"),
        ("api", "", "ask"),
        ("api", "read-only", "plan"),
        # The Jarvis ladder's words, folded onto every seat's own spelling.
        ("claude-cli", "bypass", "bypassPermissions"),
        ("claude-cli", "accept-edits", "auto"),
        ("claude-cli", "ask", "default"),
        ("codex-cli", "ask", "approve-for-me"),
        ("codex-cli", "accept-edits", "auto"),
        ("codex-cli", "bypass", "full-access"),
        ("agy-cli", "bypass", "skip-permissions"),
        ("agy-cli", "ask", "accept-edits"),
        ("grok-cli", "accept-edits", "default"),
        ("grok-cli", "bypass", "bypassPermissions"),
        ("jarvis", "", "ask"),
        ("jarvis", "acceptEdits", "accept-edits"),
        ("jarvis", "bypassPermissions", "bypass"),
        ("jarvis", "plan", "plan"),
    ],
)
def test_normalize_permission_folds_across_runners(runner, picked, expected):
    assert permissions.normalize_permission(runner, picked) == expected


@pytest.mark.parametrize(
    ("source", "runner", "picked", "expected"),
    [
        # Claude Code's and Codex's "auto" ask before risky actions; the same
        # word is full access on OpenCode, Cursor and the API runner. It must
        # never fold onto a runner's top rung.
        ("claude-cli", "glm-cli", "auto", "acceptEdits"),
        ("claude-cli", "agy-cli", "auto", "accept-edits"),
        ("claude-cli", "grok-cli", "auto", "default"),
        ("claude-cli", "opencode-cli", "auto", "default"),
        ("claude-cli", "cursor-cli", "auto", "ask"),
        ("claude-cli", "api", "auto", "accept-edits"),
        ("codex-cli", "opencode-cli", "auto", "default"),
        ("codex-cli", "api", "auto", "accept-edits"),
        # Full access stays full access where the target says it in other words.
        ("opencode-cli", "claude-cli", "auto", "bypassPermissions"),
        ("api", "codex-cli", "auto", "full-access"),
        # The same word with the same stance passes through.
        ("claude-cli", "codex-cli", "auto", "auto"),
        ("opencode-cli", "api", "auto", "auto"),
        ("claude-cli", "claude-cli", "auto", "auto"),
    ],
)
def test_a_mode_is_read_in_the_words_of_the_ladder_it_was_picked_on(
    source, runner, picked, expected
):
    assert permissions.normalize_permission(runner, picked, source=source) == expected


@pytest.mark.parametrize("runner", ["glm-cli", "agy-cli", "grok-cli"])
def test_an_auto_of_unknown_origin_is_never_full_access(runner):
    # A GLM thread stored in "auto" before GLM had its own ladder (Claude
    # Code's classifier mode then) ran with --permission-mode bypassPermissions.
    folded = permissions.normalize_permission(runner, "auto")
    assert folded not in ("bypassPermissions", "skip-permissions"), folded


def test_an_old_glm_thread_in_auto_keeps_its_middle_step():
    assert permissions.normalize_permission("glm-cli", "auto") == "acceptEdits"


def test_the_jarvis_ladder_is_the_three_stances_and_plan():
    assert permissions.permission_ids("jarvis") == ("ask", "accept-edits", "plan", "bypass")
    assert permissions.ladder_key("jarvis", "claude-cli") == "jarvis"
    assert permissions.ladder_key("jarvis", "brain") == "jarvis"
    assert permissions.ladder_key("agent", "claude-cli") == "claude-cli"
    stances = [permissions.stance_of(m) for m in ("plan", "ask", "accept-edits", "bypass")]
    assert stances == [0, 1, 2, 3]
    assert permissions.stance_of("nonsense") == 1


# ------------------------------------------------------------ planners


def test_claude_planner_passes_the_cli_mode_through(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(runner_cli, "claude_argv_prefix", lambda: ["claude"])
    plan = plan_claude(
        prompt="hi", cwd=tmp_path, model="opus", effort="xhigh", permission_mode="plan", resume=None
    )
    argv = plan.argv
    assert argv[argv.index("--permission-mode") + 1] == "plan"
    assert argv[argv.index("--effort") + 1] == "xhigh"
    assert argv[argv.index("--model") + 1] == "opus"
    assert plan.shape == "claude" and plan.keep_stdin
    # The control protocol: NDJSON user message in, prompts answered on stdin.
    assert argv[argv.index("--input-format") + 1] == "stream-json"
    assert argv[argv.index("--permission-prompt-tool") + 1] == "stdio"
    assert json.loads(plan.stdin_text or "") == {
        "type": "user",
        "message": {"role": "user", "content": "hi"},
    }


def test_claude_planner_turns_ultracode_into_xhigh_plus_the_setting(monkeypatch, tmp_path: Path):
    """Ultracode is no ``--effort`` value: xhigh plus the ``ultracode`` setting."""
    monkeypatch.setattr(runner_cli, "claude_argv_prefix", lambda: ["claude"])

    def argv_for(effort: str, mode: str) -> list[str]:
        return plan_claude(
            prompt="hi", cwd=tmp_path, model="", effort=effort, permission_mode=mode, resume=None
        ).argv

    for mode in ("bypass", "ask"):
        argv = argv_for("ultracode", mode)
        assert argv[argv.index("--effort") + 1] == "xhigh"
        assert argv.count("--settings") == 1
        assert json.loads(argv[argv.index("--settings") + 1]) == {"ultracode": True}
    # Any other level sends no settings at all.
    assert "--settings" not in argv_for("max", "ask")
    assert "--settings" not in argv_for("high", "bypass")


def test_ultra_code_is_offered_only_where_claude_code_answers():
    from dodaios.agent_chat.effort import effort_for_model, normalize_effort

    claude = provider_row("claude-api")
    assert claude is not None
    assert claude.to_dict()["effort_levels"][-1] == "ultracode"
    assert normalize_effort("claude-api", "ultracode") == "ultracode"
    # A model with its own shorter ladder folds it to its top step.
    assert effort_for_model("claude-api", "ultracode", ("low", "medium", "high", "max")) == "max"
    # Codex's ultra and Claude Code's ultracode fold onto each other's lower neighbour.
    assert normalize_effort("openai-codex", "ultracode") == "ultra"
    assert normalize_effort("claude-api", "ultra") == "max"


def test_claude_planner_asks_for_thinking_summaries(monkeypatch, tmp_path: Path):
    """Print mode leaves thinking blocks empty; summaries are the thread's reasoning."""
    from dodaios import claude_auth

    monkeypatch.setattr(runner_cli, "claude_argv_prefix", lambda: ["claude"])
    monkeypatch.setattr(runner_cli, "_registry_env", lambda _name, env: env)
    monkeypatch.setitem(claude_auth._THINKING_DISPLAY_CACHE, ("claude",), True)
    args = dict(
        prompt="hi", cwd=tmp_path, model="", effort="", permission_mode="default", resume=None
    )
    argv = plan_claude(**args).argv
    assert argv[argv.index("--thinking-display") + 1] == "summarized"
    # GLM rides Claude Code against another endpoint and is never asked.
    assert "--thinking-display" not in runner_cli.plan_glm(**args).argv
    # An older CLI (probe False) gets no flag it would reject.
    monkeypatch.setitem(claude_auth._THINKING_DISPLAY_CACHE, ("claude",), False)
    assert "--thinking-display" not in plan_claude(**args).argv


def test_claude_planner_opens_the_control_protocol(monkeypatch, tmp_path: Path):
    """The handshake, without which no permission mode can ever ask.

    ``--permission-prompt-tool stdio`` is a flag Claude Code accepts and then
    ignores until a client announces itself over the control protocol. Without
    this frame every tool call ran straight through, so "Ask before acting"
    behaved exactly like "Auto-accept edits" (maintainer report 2026-08-24).
    """
    monkeypatch.setattr(runner_cli, "claude_argv_prefix", lambda: ["claude"])
    plan = plan_claude(
        prompt="hi", cwd=tmp_path, model="", effort="", permission_mode="default", resume=None
    )
    assert plan.control_init is not None
    frame = json.loads(plan.control_init)
    assert frame["type"] == "control_request"
    assert frame["request"]["subtype"] == "initialize"
    # One frame per line: the CLI reads its stdin as NDJSON.
    assert plan.control_init.endswith("\n")


def test_codex_planner_maps_the_presets(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(runner_cli, "codex_argv_prefix", lambda: ["codex"])
    monkeypatch.setattr(runner_cli, "read_codex_models", lambda: None)

    def argv_for(mode: str, effort: str = "high", model: str = "") -> list[str]:
        return plan_codex(
            prompt="p", cwd=tmp_path, model=model, effort=effort, permission_mode=mode, resume=None
        ).argv

    assert 'sandbox_mode="read-only"' in argv_for("read-only")
    assert 'sandbox_mode="workspace-write"' in argv_for("auto")
    assert "--dangerously-bypass-approvals-and-sandbox" in argv_for("full-access")
    approve = argv_for("approve-for-me")
    assert (
        'approvals_reviewer="auto_review"' in approve
        and 'sandbox_mode="workspace-write"' in approve
    )
    plan = plan_codex(
        prompt="p", cwd=tmp_path, model="", effort="high", permission_mode="plan", resume=None
    )
    assert 'sandbox_mode="read-only"' in plan.argv
    assert plan.stdin_text is not None and plan.stdin_text.startswith("PLAN MODE")
    # Never the flags codex exec rejects with exit 2.
    for argv in (argv_for("auto"), argv_for("full-access")):
        assert "--full-auto" not in argv and "-a" not in argv
    assert "model_reasoning_summary=detailed" in argv_for("auto")
    # Effort is snapped to the model's own ladder when the catalog knows it.
    monkeypatch.setattr(
        runner_cli,
        "read_codex_models",
        lambda: [
            {"id": "gpt-5.5", "label": "GPT-5.5", "efforts": ["low", "medium", "high", "xhigh"]}
        ],
    )
    assert "model_reasoning_effort=xhigh" in argv_for("auto", effort="ultra", model="gpt-5.5")


def test_persistent_effort_survives_session_normalization_and_launch(monkeypatch, tmp_path):
    from dodaios.agent_chat.effort import normalize_effort

    stored = normalize_effort("openai-codex", "persistent")
    assert stored == "persistent"
    monkeypatch.setattr(runner_cli, "codex_argv_prefix", lambda: ["codex"])
    models = [
        {"id": "new", "efforts": ["medium", "max", "ultra", "persistent"]},
        {"id": "older", "efforts": ["medium", "max", "ultra"]},
    ]
    monkeypatch.setattr(runner_cli, "read_codex_models", lambda: models)
    for model, expected in (("new", "persistent"), ("older", "max")):
        plan = plan_codex(
            prompt="p",
            cwd=tmp_path,
            model=model,
            effort=stored,
            permission_mode="auto",
            resume=None,
        )
        assert f"model_reasoning_effort={expected}" in plan.argv


def test_codex_resume_uses_the_resume_subcommand(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(runner_cli, "codex_argv_prefix", lambda: ["codex"])
    monkeypatch.setattr(runner_cli, "read_codex_models", lambda: None)
    argv = plan_codex(
        prompt="p", cwd=tmp_path, model="", effort="", permission_mode="auto", resume="thread-1"
    ).argv
    assert argv[1:4] == ["exec", "resume", "thread-1"]
    assert "--cd" not in argv  # exec resume has no --cd
    assert argv[-1] == "-"


def test_agy_planner_speaks_agy(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(runner_cli, "agy_argv_prefix", lambda: ["agy"])
    monkeypatch.setattr(runner_cli, "_agy_catalog_cached", lambda: None)
    plan = plan_agy(
        prompt="do it",
        cwd=tmp_path,
        model="gemini-4-carbon",
        effort="xhigh",
        permission_mode="accept-edits",
        resume=None,
    )
    argv = plan.argv
    assert plan.shape == "acp"
    assert plan.stdin_text is None and plan.keep_stdin is True
    assert argv[:2] == ["agy", "acp"]
    assert argv[argv.index("--add-dir") + 1] == str(tmp_path)
    assert "--dangerously-skip-permissions=false" in argv
    assert plan.acp is not None
    assert plan.acp.prompt_text == "do it"
    assert plan.acp.mode == "accept-edits"
    assert plan.acp.model == "gemini-4-carbon"
    # Carbon's ladder stops at high, so xhigh snaps to high before ACP setup.
    assert plan.acp.effort == "high"
    assert plan.acp.auto_allow is False and plan.acp.auto_deny is False
    assert plan.env.get("AGY_CLI_HIDE_LOGO") == "1"

    skip = plan_agy(
        prompt="x",
        cwd=tmp_path,
        model="gemini-4-neon-xhigh",
        effort="",
        permission_mode="skip-permissions",
        resume="c1",
    )
    assert skip.shape == "acp" and skip.acp is not None
    assert "--dangerously-skip-permissions" in skip.argv
    assert skip.acp.resume == "c1" and skip.acp.mode == ""
    assert skip.acp.model == "gemini-4-neon" and skip.acp.effort == "xhigh"
    assert skip.acp.auto_allow is True and skip.acp.auto_deny is False

    planned = plan_agy(
        prompt="x",
        cwd=tmp_path,
        model="gemini-pro-orchestrator-neon",
        effort="high",
        permission_mode="plan",
        resume=None,
    )
    assert planned.shape == "acp" and planned.acp is not None
    assert "--dangerously-skip-permissions=false" in planned.argv
    assert planned.acp.mode == "plan" and planned.acp.auto_deny is True
    assert planned.acp.effort == ""


def test_agy_planner_keeps_stream_json_for_remote_planning(monkeypatch, tmp_path: Path):
    from dodaios.agent_chat.runner_cli.base import _REMOTE_PLANNING

    monkeypatch.setattr(runner_cli, "agy_argv_prefix", lambda: ["agy"])
    monkeypatch.setattr(runner_cli, "_agy_catalog_cached", lambda: None)
    token = _REMOTE_PLANNING.set(True)
    try:
        plan = plan_agy(
            prompt="do it",
            cwd=tmp_path,
            model="gemini-3.1-pro",
            effort="medium",
            permission_mode="accept-edits",
            resume="c1",
        )
    finally:
        _REMOTE_PLANNING.reset(token)
    argv = plan.argv
    assert plan.shape == "agy" and plan.acp is None
    assert plan.stdin_text == "do it" and "-p" not in argv and "--print" not in argv
    assert argv[argv.index("--mode") + 1] == "accept-edits"
    assert "--dangerously-skip-permissions" in argv
    assert argv[argv.index("--add-dir") + 1] == str(tmp_path)
    assert argv[argv.index("--print-timeout") + 1] == f"{365 * 24 * 3600}s"
    assert argv[argv.index("--model") + 1] == "gemini-3.1-pro"
    assert argv[argv.index("--effort") + 1] == "medium"
    assert argv[argv.index("--conversation") + 1] == "c1"


def test_agy_planner_resolves_a_relative_cwd(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(runner_cli, "agy_argv_prefix", lambda: ["agy"])
    monkeypatch.setattr(runner_cli, "_agy_catalog_cached", lambda: None)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data" / "society" / "test" / "workspace").mkdir(parents=True)
    plan = plan_agy(
        prompt="x",
        cwd=Path("data") / "society" / "test" / "workspace",
        model="",
        effort="",
        permission_mode="accept-edits",
        resume=None,
    )
    added = Path(plan.argv[plan.argv.index("--add-dir") + 1])
    assert added.is_absolute()
    assert added.name == "workspace"


def test_agy_model_args_respects_the_strict_pairing():
    assert agy_model_args("claude-sonnet-4-6", "high") == ["--model", "claude-sonnet-4-6"]
    assert agy_model_args("gpt-oss-120b", "low") == ["--model", "gpt-oss-120b"]
    assert agy_model_args("gemini-3.5-flash", "high") == [
        "--model",
        "gemini-3.5-flash",
        "--effort",
        "high",
    ]
    assert agy_model_args("", "medium") == ["--effort", "medium"]
    # A suffixed id is passed through untouched (no --effort next to it).
    assert agy_model_args("gemini-3.5-flash-low", "high") == ["--model", "gemini-3.5-flash-low"]
    # A Gemini release newer than the catalog still gets the level agy
    # demands ("requires --effort"): the chosen one, else the default.
    assert agy_model_args("gemini-9.9-flash", "") == [
        "--model",
        "gemini-9.9-flash",
        "--effort",
        "high",
    ]
    assert agy_model_args("gemini-9.9-flash", "low")[-1] == "low"


def test_agy_new_gemini_base_model_keeps_required_effort_with_stale_catalog():
    stale = agy_model_catalog(None)
    assert agy_model_args("gemini-3.8-flash", "medium", stale) == [
        "--model",
        "gemini-3.8-flash",
        "--effort",
        "medium",
    ]
    assert agy_model_args("gemini-3.8-flash", "", stale)[-2:] == ["--effort", "high"]
    assert agy_model_args("gemini-3.8-flash-low", "high", stale) == [
        "--model",
        "gemini-3.8-flash-low",
    ]


def test_agy_model_catalog_folds_suffixed_ids():
    raw = [
        {"id": "gemini-3.7-flash-high", "label": "Gemini 3.7 Flash (High)"},
        {"id": "gemini-3.7-flash-low", "label": "Gemini 3.7 Flash (Low)"},
        {"id": "gemini-3.7-flash-medium", "label": "Gemini 3.7 Flash (Medium)"},
        {"id": "gemini-3.1-pro-high", "label": "Gemini 3.1 Pro (High)"},
        {"id": "gemini-3.1-pro-low", "label": "Gemini 3.1 Pro (Low)"},
        {"id": "claude-sonnet-4-6", "label": "Claude Sonnet 4.6 (Thinking)"},
        {"id": "gpt-oss-120b-medium", "label": "GPT-OSS 120B (Medium)"},
    ]
    rows = agy_model_catalog(raw)
    by_id = {r["id"]: r for r in rows}
    assert by_id["gemini-3.7-flash"] == {
        "id": "gemini-3.7-flash",
        "label": "Gemini 3.7 Flash",
        "efforts": ["low", "medium", "high"],
        "vendor": "gemini",
    }
    assert by_id["gemini-3.1-pro"]["efforts"] == ["low", "high"]
    assert by_id["claude-sonnet-4-6"]["efforts"] == []
    assert by_id["gpt-oss-120b"]["efforts"] == ["medium"]
    # No list at all -> the fallback table.
    assert agy_model_catalog(None)[0]["id"] == "gemini-4-neon"


#: ``agy models`` of agy 1.5.21 (2026-12-01), in its own order.
AGY_1_5_21 = [
    ("gemini-4-neon-high", "Gemini 4 Neon (High)"),
    ("gemini-4-neon-xhigh", "Gemini 4 Neon (XHigh)"),
    ("gemini-4-neon-medium", "Gemini 4 Neon (Medium)"),
    ("gemini-4-neon-low", "Gemini 4 Neon (Low)"),
    ("gemini-4-carbon-medium", "Gemini 4 Carbon (Medium)"),
    ("gemini-4-carbon-high", "Gemini 4 Carbon (High)"),
    ("gemini-4-carbon-low", "Gemini 4 Carbon (Low)"),
    ("gemini-pro-orchestrator", "Orchestrator (Carbon)"),
    ("claude-opus-5-5-low", "Claude Opus 5.5 (Low)"),
    ("claude-opus-5-5-high", "Claude Opus 5.5 (High)"),
]


def test_agy_xhigh_is_a_level_of_the_model_not_a_model_of_its_own():
    rows = agy_model_catalog([{"id": mid, "label": label} for mid, label in AGY_1_5_21])
    assert [(r["id"], r["label"], r["efforts"]) for r in rows] == [
        ("gemini-4-neon", "Gemini 4 Neon", ["low", "medium", "high", "xhigh"]),
        ("gemini-4-carbon", "Gemini 4 Carbon", ["low", "medium", "high"]),
        ("gemini-pro-orchestrator", "Orchestrator (Carbon)", []),
        ("claude-opus-5-5", "Claude Opus 5.5", ["low", "high"]),
    ]

    def args(model: str, effort: str) -> list[str]:
        return agy_model_args(model, effort, rows, live=True)

    # agy 1.5.21 refuses a level the model lacks, and any level on an Orchestrator.
    assert args("gemini-4-neon", "xhigh")[-1] == "xhigh"
    assert args("gemini-4-neon", "max")[-1] == "xhigh"
    assert args("gemini-4-neon", "")[-1] == "high"
    assert args("gemini-4-carbon", "xhigh")[-1] == "high"
    assert args("gemini-pro-orchestrator", "high") == ["--model", "gemini-pro-orchestrator"]
    # A pick saved while xhigh was listed as its own model keeps running.
    assert args("gemini-4-neon-xhigh", "high") == ["--model", "gemini-4-neon-xhigh"]
    # The default model is unknown, so it gets no level above high.
    assert args("", "max") == ["--effort", "high"]


def _agy_answers(monkeypatch, answers: list):
    """A fake ``agy models``: each read takes the next answer (``None`` = too slow)."""
    import subprocess

    calls: list[float] = []
    monkeypatch.setattr(runner_cli, "_AGY_CATALOG", {"at": 0.0, "rows": None})
    monkeypatch.setattr(runner_cli, "_account_env", lambda platform: {})
    monkeypatch.setattr(runner_cli, "agy_argv_prefix", lambda: ["agy"])

    def run(*args, **kwargs):
        calls.append(kwargs["timeout"])
        answer = answers[len(calls) - 1]
        if answer is None:
            raise subprocess.TimeoutExpired("agy", kwargs["timeout"])
        models = [{"id": mid, "label": mid} for mid in answer]
        return SimpleNamespace(
            returncode=0, stdout=json.dumps({"command": {"data": {"models": models}}}).encode()
        )

    monkeypatch.setattr(subprocess, "run", run)
    return calls


def test_a_slow_agy_gets_time_to_answer_and_its_last_list_outlives_a_failure(monkeypatch):
    """``agy models`` took 27 s on a real desktop. An 8 s limit kept the picker
    on the list shipped with the app, and kept that list for ten minutes."""
    calls = _agy_answers(monkeypatch, [["gemini-9-xenon-high"], None, ["gemini-9-radon-high"]])
    assert runner_cli.read_agy_models()[0]["id"] == "gemini-9-xenon"
    assert calls[0] >= 60.0
    assert runner_cli._agy_catalog_is_live()
    # After a restart the next read fails: the saved list answers, not the shipped one.
    monkeypatch.setattr(runner_cli, "_AGY_CATALOG", {"at": 0.0, "rows": None})
    assert runner_cli._agy_catalog_cached()[0]["id"] == "gemini-9-xenon"
    assert runner_cli.read_agy_models()[0]["id"] == "gemini-9-xenon"
    assert not runner_cli._agy_catalog_is_live()
    # A failure is retried soon, not after the ten minutes a real answer lasts.
    runner_cli._AGY_CATALOG["at"] -= 31.0
    assert runner_cli.read_agy_models()[0]["id"] == "gemini-9-radon"


def test_agy_is_asked_once_for_every_project_folder(monkeypatch, tmp_path):
    calls = _agy_answers(monkeypatch, [["gemini-9-xenon-high"], ["unexpected"]])
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
        with runner_cli.cli_catalog_scope(cwd=tmp_path / name):
            assert runner_cli.read_agy_models()[0]["id"] == "gemini-9-xenon"
    assert len(calls) == 1


def test_a_starting_agy_turn_does_not_wait_for_a_fresh_list(monkeypatch):
    calls = _agy_answers(monkeypatch, [["gemini-9-xenon-high"], ["gemini-9-radon-high"]])
    runner_cli.read_agy_models()
    monkeypatch.setattr(runner_cli, "_AGY_CATALOG", {"at": 0.0, "rows": None})
    rows = runner_cli.read_agy_models_for_turn("gemini-9-xenon")
    assert rows[0]["id"] == "gemini-9-xenon" and len(calls) == 1
    # A model the saved list does not have is worth asking for, briefly.
    rows = runner_cli.read_agy_models_for_turn("gemini-9-radon")
    assert rows[0]["id"] == "gemini-9-radon" and calls[1] == 8.0


def test_preflight_refuses_no_seat_on_an_old_agy_list(monkeypatch):
    from dodaios.agent_chat import service
    from dodaios.society import seat_preflight

    monkeypatch.setattr(service, "resolve_runner", lambda *_a, **_k: "agy-cli")
    _agy_answers(monkeypatch, [["gemini-9-xenon-xhigh"], None])
    assert seat_preflight._live_model_ids("antigravity", "") == {
        "gemini-9-xenon",
        "gemini-9-xenon-xhigh",
    }
    monkeypatch.setattr(runner_cli, "_AGY_CATALOG", {"at": 0.0, "rows": None})
    assert seat_preflight._live_model_ids("antigravity", "") is None


# ------------------------------------------------------------ agy translation


def _agy_lines() -> list[dict]:
    return [
        {"event": "init", "conversation_id": "conv-1", "init": {"cwd": "C:\\x", "tools": []}},
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": "conv-1",
                "step_index": 1,
                "state": "ACTIVE",
                "step_type": "agent_response",
                "text_delta": "Let me ",
            },
        },
        {
            "event": "step_update",
            "step_update": {
                "step_index": 1,
                "state": "DONE",
                "step_type": "agent_response",
                "text_delta": "look.",
            },
        },
        {
            "event": "step_update",
            "step_update": {
                "step_index": 2,
                "state": "ACTIVE",
                "step_type": "tool",
                "tool_name": "run_command",
                "tool_info": {"name": "run_command", "parameters": {"CommandLine": "echo HELLO"}},
            },
        },
        {
            "event": "step_update",
            "step_update": {
                "step_index": 2,
                "state": "DONE",
                "step_type": "tool",
                "tool_name": "run_command",
                "tool_info": {
                    "name": "run_command",
                    "parameters": {"CommandLine": "echo HELLO"},
                    "output": "HELLO\r\n",
                },
                "duration_seconds": 1.5,
            },
        },
        {
            "event": "step_update",
            "step_update": {
                "step_index": 3,
                "state": "ERROR",
                "step_type": "tool",
                "tool_name": "run_command",
                "tool_info": {
                    "name": "run_command",
                    "parameters": {"CommandLine": "rm x"},
                    "error": {"type": "TOOL_ERROR", "message": "user denied permission"},
                },
            },
        },
        {
            "event": "result",
            "result": {
                "conversation_id": "conv-1",
                "status": "SUCCESS",
                "response": "Done: HELLO",
                "duration_seconds": 9.7,
                "num_turns": 1,
                "usage": {"input_tokens": 10, "output_tokens": 5, "thinking_tokens": 2},
            },
        },
    ]


def test_translate_agy_line_builds_the_timeline():
    st = _AgyState(turn_id="t1")
    events: list[dict] = []
    for line in _agy_lines():
        events.extend(translate_agy_line(line, st))
    kinds = [e["kind"] for e in events]
    assert kinds == [
        "text_delta",
        "text_delta",
        "assistant_text",
        "tool_call",
        "tool_result",
        "tool_call",
        "tool_result",
        "usage_delta",
    ]
    assert events[2]["payload"]["text"] == "Let me look."
    call = events[3]["payload"]
    assert call["name"] == "run_command" and call["summary"] == "echo HELLO"
    result = events[4]["payload"]
    assert result["output"].startswith("HELLO") and result["is_error"] is False
    assert result["duration_ms"] == 1500
    denied = events[6]["payload"]
    assert denied["is_error"] and "denied" in denied["output"]
    assert st.vendor_session == "conv-1"
    assert st.status == "done" and st.result_text == "Done: HELLO"
    assert st.usage == {"input_tokens": 10, "output_tokens": 5, "thinking_tokens": 2}


def test_translate_agy_line_reads_failure_from_result_status():
    st = _AgyState(turn_id="t2")
    translate_agy_line(
        {"event": "result", "result": {"status": "ERROR", "error": "timeout waiting for response"}},
        st,
    )
    assert st.status == "error" and "timeout" in (st.error or "")
    st2 = _AgyState(turn_id="t3")
    translate_agy_line({"event": "result", "result": {"status": "CANCELED"}}, st2)
    assert st2.status == "error"


def test_translate_agy_line_keeps_thinking_steps_out_of_assistant_text():
    st = _AgyState(turn_id="t4")
    events: list[dict] = []
    for line in (
        {
            "event": "step_update",
            "step_update": {
                "step_index": 1,
                "state": "ACTIVE",
                "step_type": "thinking",
                "thinking_delta": "Weighing options.",
            },
        },
        {
            "event": "step_update",
            "step_update": {
                "step_index": 1,
                "state": "DONE",
                "step_type": "thinking",
                "thinking_delta": "Weighing options.",
                "duration_seconds": 1.2,
            },
        },
        {
            "event": "step_update",
            "step_update": {
                "step_index": 2,
                "state": "DONE",
                "step_type": "agent_response",
                "thinking_delta": "Final check.",
                "text_delta": "Here is the answer.",
            },
        },
    ):
        events.extend(translate_agy_line(line, st))
    assert [ev["kind"] for ev in events] == [
        "reasoning_delta",
        "reasoning",
        "reasoning_delta",
        "reasoning",
        "text_delta",
        "assistant_text",
    ]
    assert [ev["payload"]["text"] for ev in events if ev["kind"] == "assistant_text"] == [
        "Here is the answer."
    ]
    assert [ev["payload"]["text"] for ev in events if ev["kind"] == "reasoning"] == [
        "Weighing options.",
        "Final check.",
    ]


# ------------------------------------------------------------ codex catalog


def test_read_codex_models_uses_the_executing_cli_not_a_foreign_cache(monkeypatch, tmp_path: Path):
    home = tmp_path / "codex-home"
    home.mkdir()
    (home / "models_cache.json").write_text(
        json.dumps({"client_version": "future", "models": [{"slug": "unavailable"}]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(runner_cli, "_account_env", lambda platform: {"CODEX_HOME": str(home)})
    monkeypatch.setattr(runner_cli, "codex_argv_prefix", lambda: ["codex-test"])
    calls = []

    def discover(argv, env, cwd):
        calls.append((argv, env))
        return [{"id": "future-supported-model", "label": "Future", "efforts": ["high"]}]

    monkeypatch.setattr(runner_cli, "discover_codex_models", discover)
    rows = runner_cli.read_codex_models()
    assert [row["id"] for row in rows] == ["future-supported-model"]
    assert calls == [(["codex-test"], {"CODEX_HOME": str(home)})]
    assert runner_cli.read_codex_models() == rows
    # Society discovery is scoped for exec isolation. The read-only app-server
    # must still receive only flags that its own subcommand accepts.
    with runner_cli.cli_catalog_scope(ignore_user_config=True):
        assert runner_cli.read_codex_models() == rows
    assert len(calls) == 1


def test_read_grok_models_reads_the_account_cache(monkeypatch, tmp_path: Path):
    home = tmp_path / "grok-home"
    home.mkdir()
    (home / "models_cache.json").write_text(
        json.dumps(
            {
                "models": {
                    "grok-4.7": {
                        "info": {
                            "id": "grok-4.7",
                            "name": "Grok 4.7",
                            "description": "SpaceXAI's latest frontier model",
                            "hidden": False,
                            "reasoning_efforts": [
                                {"value": "xhigh"},
                                {"value": "high"},
                                {"value": "low"},
                            ],
                        }
                    },
                    "grok-4.7-build-fast": {
                        "info": {
                            "id": "grok-4.7-build-fast",
                            "name": "Grok 4.7 Fast",
                            "description": "Fast variant. 2x the price.",
                            "hidden": False,
                            "reasoning_efforts": [{"value": "high"}],
                        }
                    },
                    "retired": {"info": {"id": "grok-old", "name": "Old", "hidden": True}},
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr("dodaios.grok_build_auth.installed_grok_major", lambda: 1)
    monkeypatch.setattr(runner_cli, "_account_env", lambda platform: {"GROK_HOME": str(home)})
    rows = runner_cli.read_grok_models()
    assert rows is not None
    assert [row["id"] for row in rows] == ["grok-4.7", "grok-4.7-build-fast"]
    assert rows[0]["label"] == "Grok 4.7"
    assert rows[0]["efforts"] == ["", "low", "high", "xhigh"]
    assert rows[0]["note"] == "SpaceXAI's latest frontier model"
    assert rows[1]["note"] == "Fast variant. 2x the price."
    monkeypatch.setattr(runner_cli, "_account_env", lambda platform: {"GROK_HOME": str(tmp_path)})
    assert runner_cli.read_grok_models() is None


def test_grok_2_is_asked_for_its_models_and_a_signed_out_answer_is_not_kept(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from dodaios.agent_chat.runner_cli import grok

    answers = iter(
        [
            "You are not authenticated.\n\nDefault model: default\n\n"
            "Available models:\n  * default (default)\n",
            "Default model: grok-4.7\n\nAvailable models:\n"
            "  * grok-4.7 (default)\n  - claude-sonnet-5-5\n",
        ]
    )
    calls: list[list[str]] = []

    def run(argv, **_kwargs):
        calls.append(argv)
        return SimpleNamespace(stdout=next(answers))

    monkeypatch.setattr("dodaios.grok_build_auth.installed_grok_major", lambda: 2)
    monkeypatch.setattr(runner_cli, "_account_env", lambda platform: {"GROK_HOME": str(tmp_path)})
    monkeypatch.setattr(runner_cli, "grok_argv_prefix", lambda: ["grok"])
    monkeypatch.setattr(grok.subprocess, "run", run)
    monkeypatch.setattr(grok, "_UNIFIED_CATALOG", {"key": "", "at": 0.0, "rows": None})
    # What the 1.x CLI left behind is never offered; it only names a known model.
    (tmp_path / "models_cache.json").write_text(
        json.dumps(
            {
                "models": {
                    "grok-4.7": {"info": {"id": "grok-4.7", "name": "Grok 4.7"}},
                    "grok-old": {"info": {"id": "grok-old", "name": "Old"}},
                }
            }
        ),
        encoding="utf-8",
    )
    assert runner_cli.read_grok_models() is None
    rows = runner_cli.read_grok_models()
    assert rows is not None
    assert [(row["id"], row["label"]) for row in rows] == [
        ("grok-4.7", "Grok 4.7"),
        ("claude-sonnet-5-5", "claude-sonnet-5-5"),
    ]
    assert runner_cli.read_grok_models() == rows
    assert calls == [["grok", "models"]] * 2


def test_catalog_rows_carry_per_model_efforts_for_cli_runners():
    agy = provider_row("antigravity")
    assert agy is not None
    models = agy.to_dict()["curated_models"]
    by_id = {m["id"]: m for m in models}
    assert by_id["gemini-4-neon"]["efforts"] == ["low", "medium", "high", "xhigh"]
    assert by_id["gemini-4-carbon"]["efforts"] == ["low", "medium", "high"]
    assert by_id["gemini-pro-orchestrator"]["efforts"] == []
    assert by_id["claude-opus-5-5"]["vendor"] == "claude"
    codex = provider_row("openai-codex")
    assert codex is not None
    assert codex.to_dict()["curated_models"][0]["efforts"][-1] == "ultra"


# ------------------------------------------------------------ Anthropic API effort


def test_anthropic_adapter_effort_and_temperature_rules():
    # Claude 5 / 4.x families: no temperature.
    for model in ("claude-fable-5", "claude-opus-5", "claude-sonnet-5", "claude-opus-4-8"):
        assert _is_reasoning_model(model), model
    assert not _is_reasoning_model("claude-3-5-sonnet-20241022")
    # No effort requested -> nothing added (the voice brain's requests stay as they were).
    assert reasoning_kwargs("claude-opus-5", None) == {}
    assert reasoning_kwargs("claude-opus-5", "") == {}
    # Effort -> output_config.effort + adaptive thinking on the models that take it.
    assert reasoning_kwargs("claude-opus-5", "xhigh") == {
        "output_config": {"effort": "xhigh"},
        "thinking": {"type": "adaptive"},
    }
    # Opus 4.6 has no xhigh: snaps to high; Opus 4.5 tops out at high.
    assert reasoning_kwargs("claude-opus-4-6", "xhigh")["output_config"] == {"effort": "high"}
    assert reasoning_kwargs("claude-opus-4-5", "max")["output_config"] == {"effort": "high"}
    assert "thinking" not in reasoning_kwargs("claude-opus-4-5", "max")
    # Haiku 4.5 rejects the parameter: nothing is sent.
    assert reasoning_kwargs("claude-haiku-4-5-20251001", "high") == {}
    # none/minimal mean "as little as possible" -> the lowest rung.
    assert reasoning_kwargs("claude-sonnet-5", "none")["output_config"] == {"effort": "low"}
    # The multi-agent steps never fall to low: Ultracode runs on xhigh, ultra on max.
    assert reasoning_kwargs("claude-opus-5", "ultracode")["output_config"] == {"effort": "xhigh"}
    assert reasoning_kwargs("claude-opus-5", "ultra")["output_config"] == {"effort": "max"}


def test_claude_planner_asks_for_tool_summaries(monkeypatch, tmp_path: Path):
    """Claude Code titles each run of tool calls; GLM's endpoint is never asked."""
    monkeypatch.setattr(runner_cli, "claude_argv_prefix", lambda: ["claude"])
    monkeypatch.setattr(runner_cli, "_registry_env", lambda _name, env: env)
    monkeypatch.delenv("CLAUDE_CODE_EMIT_TOOL_USE_SUMMARIES", raising=False)
    args = dict(
        prompt="hi", cwd=tmp_path, model="", effort="", permission_mode="default", resume=None
    )
    assert plan_claude(**args).env["CLAUDE_CODE_EMIT_TOOL_USE_SUMMARIES"] == "true"
    assert "CLAUDE_CODE_EMIT_TOOL_USE_SUMMARIES" not in runner_cli.plan_glm(**args).env


def test_an_assistants_chat_turns_off_claude_codes_silent_turn_reminder(
    monkeypatch, tmp_path: Path
):
    """Every text in an assistant's chat is a message the person receives.

    Claude Code's own "the user hasn't heard from you, say what you're doing"
    reminder made the assistant send status messages nobody asked for. A coding
    thread (no identity) keeps the CLI's own behaviour.
    """
    from dodaios.agent_chat import dodaios_harness

    monkeypatch.setattr(runner_cli, "claude_argv_prefix", lambda: ["claude"])
    monkeypatch.setattr(runner_cli, "_registry_env", lambda _name, env: env)
    monkeypatch.delenv(runner_cli.SILENT_TURN_REMINDER_ENV, raising=False)
    identity = dodaios_harness.Identity(session_id="s", text="x", compact="x", path=None)
    args = dict(
        prompt="hi", cwd=tmp_path, model="", effort="", permission_mode="default", resume=None
    )
    for plan in (plan_claude, runner_cli.plan_glm):
        assert plan(**args, identity=identity).env[runner_cli.SILENT_TURN_REMINDER_ENV] == "0"
        assert runner_cli.SILENT_TURN_REMINDER_ENV not in plan(**args).env


@pytest.mark.parametrize(
    ("message", "noted"),
    [("/context", False), ("  /goal ship the release", False), ("Fix /usr/bin paths", True),
     ("/usr/bin/env is missing", True)],
)
async def test_a_slash_command_stays_the_first_word_of_the_message(
    tmp_path, monkeypatch, message, noted
):
    """The effort note goes in front of a message, never in front of a command:
    Claude Code runs "/context" only as the message's first word."""
    prompts: list[str] = []

    def planner(**kwargs):
        prompts.append(kwargs["prompt"])
        raise runner_cli.CliUnavailable("stop before process launch")

    monkeypatch.setattr(runner_cli, "warm_claude_capabilities", lambda: None)
    monkeypatch.setitem(runner_cli._PLANNERS, "claude-cli", planner)
    handle = SimpleNamespace(
        session=SimpleNamespace(
            session_id="t1",
            cwd=str(tmp_path),
            provider="claude-api",
            model="",
            effort="high",
            permission_mode="default",
        )
    )
    await runner_cli._run_cli_once(handle, message, "claude-cli", None)
    assert ("<jarvis_turn_settings>" in prompts[0]) is noted
    assert prompts[0].endswith(message)


@pytest.mark.parametrize("resume", [None, "existing-thread"])
def test_all_advertised_efforts_reach_launch(monkeypatch, tmp_path, resume):
    from dodaios.agent_chat.effort import effort_for_model, normalize_effort

    levels = ["low", "medium", "high", "xhigh", "max", "ultra", "persistent"]
    monkeypatch.setattr(runner_cli, "codex_argv_prefix", lambda: ["codex"])
    monkeypatch.setattr(
        runner_cli, "read_codex_models", lambda: [{"id": "test-model", "efforts": levels}]
    )
    for level in levels:
        stored = normalize_effort("openai-codex", level)
        assert stored == level
        plan = plan_codex(
            prompt="p",
            cwd=tmp_path,
            model="test-model",
            effort=effort_for_model("openai-codex", stored, levels),
            permission_mode="read-only",
            resume=resume,
        )
        flags = [arg for arg in plan.argv if arg.startswith("model_reasoning_effort=")]
        assert flags == [f"model_reasoning_effort={level}"]


@pytest.mark.parametrize(
    ("level", "ladder", "expected"),
    [
        ("xhigh", ("low", "medium", "high"), "high"),
        ("xhigh", ("low", "medium", "max"), "medium"),
        ("minimal", ("low", "medium", "high"), "low"),
        ("bogus", ("low", "medium", "high"), "low"),
        (" MEDIUM ", ("low", "medium", "high"), "medium"),
        ("", ("low", "medium", "high"), ""),
        (None, ("low", "medium", "high"), ""),
        ("high", (), ""),
    ],
)
def test_snap_to_ladder_folds_a_level_onto_the_offered_ones(level, ladder, expected):
    from dodaios.agent_chat.effort import snap_to_ladder

    assert snap_to_ladder(level, ladder) == expected
