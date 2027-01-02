"""What a pane may be opened on, and what never reaches its command line.

Three questions this file settles, because getting any of them wrong is a
silent one: does a pick actually become an argument, does a pick this CLI
cannot express get dropped instead of passed on, and does every choice a
picker offers carry a sentence a person can read?
"""

from __future__ import annotations

import pytest

from dodaios.workspace import launch_picks
from dodaios.workspace.agents import coding_agent_names, get_agent

#: Every entry that declares picks — the whole table, so an entry added later
#: is held to the same rules without a line changing here.
DECLARING = [name for name in coding_agent_names() if launch_picks.picks_for(name) is not None]


@pytest.fixture(autouse=True)
def _no_in_flight_model_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test starts with no CLI model-list read in flight.

    A slow read one test leaves running can outlive that test's event loop
    on a slow runner. Its task then never completes and stays registered, so
    the next test would join it instead of starting its own read.
    """
    monkeypatch.setattr(launch_picks, "_IN_FLIGHT", {})


def test_some_entries_declare_picks() -> None:
    """A guard on the guard: an empty table would make every test below pass."""
    assert "claude" in DECLARING
    assert "codex" in DECLARING


@pytest.mark.parametrize("agent", DECLARING)
def test_every_offered_mode_has_a_sentence(agent: str) -> None:
    """A permission choice nobody can explain has no business in a picker."""
    for mode in launch_picks.permission_modes(agent):
        assert mode["label"] and mode["label"] != mode["id"], (
            f"{agent}: permission mode {mode['id']!r} has no label — "
            "either describe it in dodaios/agent_chat/permissions.py or stop offering it"
        )
        assert mode["description"], f"{agent}: permission mode {mode['id']!r} has no description"


@pytest.mark.parametrize("agent", DECLARING)
def test_every_offered_mode_reaches_the_command_line(agent: str) -> None:
    """Offering a stance the launch cannot express would be a dead control."""
    for mode in launch_picks.permission_modes(agent):
        assert launch_picks.launch_argv(agent, permission_mode=mode["id"])


@pytest.mark.parametrize("agent", DECLARING)
def test_every_offered_model_reaches_the_command_line(agent: str) -> None:
    for model in launch_picks.offered_models(agent):
        argv = launch_picks.launch_argv(agent, model=model["id"])
        assert model["id"] in argv


def test_claude_picks_become_its_own_flags() -> None:
    assert launch_picks.launch_argv(
        "claude", model="claude-opus-5", effort="high", permission_mode="acceptEdits"
    ) == ("--model", "claude-opus-5", "--effort", "high", "--permission-mode", "acceptEdits")


def test_a_pane_offers_only_what_the_chat_menu_offers() -> None:
    offered = [m["id"] for m in launch_picks.permission_modes("claude")]
    assert offered == ["default", "plan", "auto", "bypassPermissions"]
    # A layout saved with a mode the menu dropped still opens.
    assert launch_picks.normalize_permission("claude", "acceptEdits") == "acceptEdits"


def test_codex_effort_is_a_config_override_not_a_flag() -> None:
    """Codex has no ``--effort``; the level rides in as a ``-c`` override.

    Bare, not quoted: the value is parsed as TOML and falls back to the
    literal string, so quotes here would end up inside the setting.
    """
    argv = launch_picks.launch_argv("codex", effort="xhigh")
    assert argv == ("-c", "model_reasoning_effort=xhigh", "--sandbox", "workspace-write")


def test_codex_permission_words_are_sandbox_flags() -> None:
    assert launch_picks.launch_argv("codex", permission_mode="auto") == (
        "--sandbox",
        "workspace-write",
    )
    assert launch_picks.launch_argv("codex", permission_mode="full-access") == (
        "--dangerously-bypass-approvals-and-sandbox",
    )


def test_a_model_the_cli_does_not_offer_is_dropped() -> None:
    """A stale pick costs the CLI's own default, never a pane that will not start."""
    assert launch_picks.launch_argv("codex", model="claude-opus-5") == (
        "--sandbox",
        "workspace-write",
    )
    assert launch_picks.normalize_model("codex", "claude-opus-5") == ""


def test_a_flag_cannot_be_smuggled_in_as_a_model() -> None:
    """These strings come from a browser; an argv reads a stray flag as an order."""
    for hostile in ("--dangerously-skip-permissions", "-c evil=1", "a b", "$(whoami)", "x;y"):
        assert launch_picks.normalize_model("opencode", hostile) == "", hostile
        assert launch_picks.launch_argv("opencode", model=hostile) == (), hostile


def test_a_cli_with_no_published_list_takes_the_users_own_id() -> None:
    """OpenCode's models are the person's accounts, so the SHAPE is the check."""
    assert launch_picks.launch_argv("opencode", model="anthropic/claude-opus-5") == (
        "--model",
        "anthropic/claude-opus-5",
    )


def test_an_unknown_permission_mode_is_rejected_never_widened() -> None:
    with pytest.raises(ValueError, match="Unsupported permission mode"):
        launch_picks.normalize_permission("claude", "full-access")
    with pytest.raises(ValueError, match="Unsupported permission mode"):
        launch_picks.launch_argv("claude", permission_mode="full-access")


def test_an_effort_off_the_ladder_snaps_down_never_up() -> None:
    """A level this CLI has no word for must not become a stronger one."""
    assert launch_picks.normalize_effort("antigravity", "ultra") == "max"
    assert launch_picks.normalize_effort("claude", "ultra") == "max"


def _effort_of(argv: tuple[str, ...]) -> str:
    return argv[argv.index("--effort") + 1] if "--effort" in argv else ""


def test_an_antigravity_pane_starts_on_a_level_its_model_has() -> None:
    """agy refuses a level the model lacks, and any level on an Orchestrator."""
    launch = launch_picks.launch_argv
    assert _effort_of(launch("antigravity", model="gemini-4-neon", effort="xhigh")) == "xhigh"
    assert _effort_of(launch("antigravity", model="gemini-4-carbon", effort="xhigh")) == "high"
    orchestrator = launch("antigravity", model="gemini-pro-orchestrator", effort="high")
    assert "gemini-pro-orchestrator" in orchestrator and _effort_of(orchestrator) == ""
    # No model chosen: which one agy runs is unknown, so never above high.
    assert _effort_of(launch("antigravity", effort="max")) == "high"


def test_a_pane_keeps_a_model_only_the_cli_itself_knows() -> None:
    """The picker offers the CLI's own list; a pane start must not check the
    pick against the older list shipped with the app and drop it."""
    from dodaios.agent_chat import model_lists

    assert launch_picks.normalize_model("antigravity", "gemini-9-xenon") == ""
    model_lists.remember("agy-cli", [{"id": "gemini-9-xenon", "label": "X", "efforts": ["max"]}])
    argv = launch_picks.launch_argv("antigravity", model="gemini-9-xenon", effort="high")
    assert argv[:4] == ("--model", "gemini-9-xenon", "--effort", "max")


def test_a_cli_that_needs_an_effort_with_its_model_gets_one() -> None:
    """agy rejects a base Gemini id on its own — half an instruction kills the pane."""
    picks = launch_picks.picks_for("antigravity")
    assert picks is not None and picks.effort_required
    model = launch_picks.offered_models("antigravity")[0]["id"]
    argv = launch_picks.launch_argv("antigravity", model=model)
    assert "--effort" in argv


def test_an_entry_that_declares_nothing_offers_nothing() -> None:
    """A plain shell has no model to run on, and says so rather than pretending."""
    assert get_agent("shell") is not None
    assert launch_picks.launch_argv("shell", model="anything", permission_mode="auto") == ()
    assert launch_picks.offered("shell")["permission_modes"] == []


def test_an_unknown_entry_is_answered_not_raised() -> None:
    assert launch_picks.launch_argv("no-such-cli", model="x") == ()
    assert launch_picks.offered("no-such-cli")["models"] == []


def test_the_pane_retells_where_an_approval_is_answered() -> None:
    """The chat's ladder points at a card in the chat; a pane asks in its TUI.

    Pinned because the sentence is a substitution rather than a second ladder:
    reword the chat's copy and this fails instead of quietly leaving a picker
    telling people to look somewhere that has nothing on it.
    """
    from dodaios.agent_chat.permissions import permission_modes as chat_ladder

    chat = {m.id: m.description for m in chat_ladder("claude-cli")}
    assert "an approval card here in the chat" in chat["default"], (
        "the chat ladder no longer says this — update _CHAT_PLACE in launch_picks.py"
    )
    pane = {m["id"]: m["description"] for m in launch_picks.permission_modes("claude")}
    assert "here in the chat" not in pane["default"]
    assert "terminal" in pane["default"]


def test_a_grok_terminal_asks_where_its_thread_cannot() -> None:
    from dodaios.agent_chat.permissions import permission_modes as chat_ladder

    chat = {m.id: m for m in chat_ladder("grok-cli")}["default"]
    pane = {m["id"]: m for m in launch_picks.permission_modes("grok-build")}["default"]
    assert chat.label == "Runs without asking" and "cannot ask back" in chat.description
    assert pane["label"] == "Ask before acting"
    assert "asks in its own terminal" in pane["description"]


def test_offered_answers_in_the_composers_own_shape() -> None:
    """The IDE's picker is the chat's composer; it reads these exact keys."""
    offered = launch_picks.offered("claude")
    assert set(offered) == {
        "models",
        "default_model",
        "effort_levels",
        "default_effort",
        "permission_modes",
        "default_permission_mode",
    }
    assert offered["default_effort"] in offered["effort_levels"]
    assert offered["default_permission_mode"] == "default"


def test_a_live_list_replaces_the_curated_one() -> None:
    """What THIS account can pick beats what this app shipped a release ago."""
    live = {"codex-cli": [{"id": "gpt-9-imaginary", "label": "GPT-9"}]}
    assert launch_picks.offered_models("codex", live) == live["codex-cli"]
    # And a pick off that list is accepted, not measured against the fallback.
    assert launch_picks.runner_of("codex") == "codex-cli"


async def test_live_models_answers_within_budget_while_a_slow_cli_keeps_loading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A cold ``agy models`` took over a minute on a real box; the picker must
    not wait for it. The fast readers answer, the slow one is left out (its
    curated fallback stands) and finishes in the background.

    Proven by behaviour, not wall-clock: the slow read cannot finish before the
    test releases it, so an answer at all means the picker did not wait for
    it. The budget is wide enough for the fast readers' pool threads to start
    on a loaded runner; the timeout is only a hang guard.
    """
    import asyncio
    import threading

    from dodaios.agent_chat import model_lists, runner_cli

    release = threading.Event()

    def slow_agy() -> list[dict[str, str]]:
        release.wait(60.0)
        return [{"id": "late"}]

    monkeypatch.setattr(runner_cli, "read_agy_models", slow_agy)
    monkeypatch.setattr(runner_cli, "read_codex_models", lambda: [{"id": "gpt"}])
    monkeypatch.setattr(runner_cli, "read_grok_models", lambda: None)
    monkeypatch.setattr(runner_cli, "read_opencode_models", lambda: [])
    monkeypatch.setattr(
        launch_picks,
        "_installed",
        lambda r: r in {"agy-cli", "codex-cli", "grok-cli", "opencode-cli"},
    )
    monkeypatch.setattr(launch_picks, "_LIVE_MODELS_BUDGET_S", 2.0)
    try:
        out = await asyncio.wait_for(launch_picks.live_models(), 30.0)
        assert out == {"codex-cli": [{"id": "gpt"}], "opencode-cli": []}
        # The picker is told to ask again, and meanwhile an earlier answer
        # beats the shipped list.
        assert launch_picks.reads_running()
        model_lists.remember("agy-cli", [{"id": "last-time"}])
        again = await asyncio.wait_for(launch_picks.live_models(), 30.0)
        assert again["agy-cli"] == [{"id": "last-time"}]
    finally:
        release.set()


async def test_live_models_does_not_wait_again_for_a_read_an_earlier_request_started(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The slow read left running by one picker open must not cost the next
    open its budget again; the second request answers at once.

    Proven by behaviour, not wall-clock: the second request runs with a budget
    longer than the slow read itself, so waiting for the read again (or
    starting a second one) would return its late rows instead of ``{}``.
    """
    import threading

    from dodaios.agent_chat import runner_cli

    release = threading.Event()
    read_started = threading.Event()
    calls = []

    def slow_agy() -> list[dict[str, str]]:
        calls.append(1)
        read_started.set()
        release.wait(5.0)
        return [{"id": "late"}]

    monkeypatch.setattr(runner_cli, "read_agy_models", slow_agy)
    monkeypatch.setattr(launch_picks, "_installed", lambda r: r == "agy-cli")
    monkeypatch.setattr(launch_picks, "_LIVE_MODELS_BUDGET_S", 0.2)
    try:
        assert await launch_picks.live_models() == {}
        # The read runs in a pool thread; on a busy runner it may not have
        # begun within the first request's budget. Wait for it explicitly.
        assert read_started.wait(5.0)
        monkeypatch.setattr(launch_picks, "_LIVE_MODELS_BUDGET_S", 30.0)
        assert await launch_picks.live_models() == {}
        assert len(calls) == 1  # joined, not started twice
    finally:
        release.set()


def test_claude_ultracode_launch_argv_translates_to_xhigh_and_settings() -> None:
    """``ultracode`` is a settings flag on top of ``xhigh`` on argv, while
    interactive ``/effort ultracode`` stays intact."""
    argv = launch_picks.launch_argv(
        "claude", model="claude-opus-5", effort="ultracode", permission_mode="default"
    )
    assert argv == (
        "--model",
        "claude-opus-5",
        "--effort",
        "xhigh",
        "--settings",
        '{"ultracode": true}',
        "--permission-mode",
        "default",
    )
    assert launch_picks.runtime_command("claude", "effort", "ultracode") == "/effort ultracode"


def test_opencode_offered_models_exposes_live_models_and_runner_ladder() -> None:
    """``opencode`` shares its catalog provider row so live models surface in panes."""
    live = {
        "opencode-cli": [
            {"id": "anthropic/claude-opus-5", "label": "claude-opus-5", "note": "anthropic"},
            {"id": "opencode/big-pickle", "label": "big-pickle", "note": "opencode"},
        ]
    }
    assert launch_picks.runner_of("opencode") == "opencode-cli"
    assert launch_picks.offered_models("opencode", live) == live["opencode-cli"]
    assert launch_picks.offered("opencode", live)["models"] == live["opencode-cli"]
    modes = launch_picks.permission_modes("opencode")
    assert modes and modes[0]["id"] == "auto"
    assert "OpenCode" in modes[0]["description"]


def test_claude_ultracode_launch_argv_translates_to_xhigh_and_settings() -> None:
    """``ultracode`` is a settings flag on top of ``xhigh`` on argv, while
    interactive ``/effort ultracode`` stays intact."""
    argv = launch_picks.launch_argv(
        "claude", model="claude-opus-5", effort="ultracode", permission_mode="default"
    )
    assert argv == (
        "--model",
        "claude-opus-5",
        "--effort",
        "xhigh",
        "--settings",
        '{"ultracode": true}',
        "--permission-mode",
        "default",
    )
    assert launch_picks.runtime_command("claude", "effort", "ultracode") == "/effort ultracode"


def test_opencode_offered_models_exposes_live_models_and_runner_ladder() -> None:
    """``opencode`` shares its catalog provider row so live models surface in panes."""
    live = {
        "opencode-cli": [
            {"id": "anthropic/claude-opus-5", "label": "claude-opus-5", "note": "anthropic"},
            {"id": "opencode/big-pickle", "label": "big-pickle", "note": "opencode"},
        ]
    }
    assert launch_picks.runner_of("opencode") == "opencode-cli"
    assert launch_picks.offered_models("opencode", live) == live["opencode-cli"]
    assert launch_picks.offered("opencode", live)["models"] == live["opencode-cli"]
    modes = launch_picks.permission_modes("opencode")
    assert modes and modes[0]["id"] == "auto"
    assert "OpenCode" in modes[0]["description"]

