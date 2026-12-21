"""Model requests pass through the real workspace creation and delivery path."""

from uuid import uuid4

import pytest

from dodaios.agent_chat import model_lists
from dodaios.agent_chat.catalog import provider_row
from dodaios.brain.workspace_tool import WorkspaceOrchestrationTool
from dodaios.core.protocols import ExecutionContext
from dodaios.society import coding_threads
from tests.contract import test_workspace_chat_threads as workspace

rig = workspace.rig


@pytest.fixture
def catalogs(monkeypatch, rig):
    models = {
        "codex-cli": [{
            "id": "gpt-6.2-astra",
            "label": "GPT-6.2 Astra",
            "speeds": [{"id": "priority", "label": "Fast"}],
        }],
        "agy-cli": [
            {"id": "gemini-pro-orchestrator-neon", "label": "Orchestrator (Neon)"},
            {"id": "gemini-4-neon", "label": "Gemini 4 Neon"},
        ],
    }
    installed = {"codex": True, "antigravity": True}

    async def detect():
        return installed

    monkeypatch.setattr(coding_threads, "_installed_clis", detect)
    monkeypatch.setattr(model_lists, "recall", lambda runner, **kwargs: models.get(runner))
    monkeypatch.setattr(
        rig.orchestrator.threads, "default_provider", lambda *args: provider_row("openai-codex")
    )
    return models, installed


@pytest.mark.parametrize(
    ("cli", "words", "provider", "model"),
    [
        (None, "Gemini Neon", "antigravity", "gemini-4-neon"),
        ("Codex", "GPT 6.2 Astra", "openai-codex", "gpt-6.2-astra"),
    ],
)
async def test_named_model_reaches_the_requested_runner(rig, catalogs, cli, words, provider, model):
    receipt = await workspace.create(rig, cli=cli, model=words)
    assert receipt["status"] == "created", receipt
    await rig.settle()
    [session] = rig.threads()
    assert (session.provider, session.model) == (provider, model)
    assert receipt["agents"][0]["model"] == model
    assert [sid for sid, _ in rig.service.prompts] == [session.session_id]


@pytest.mark.parametrize(
    ("cli", "model", "available"),
    [
        ("Codex", "Gemini Neon", True),
        (None, "Gemini Neon", False),
        (None, "Unlisted Model", True),
    ],
)
async def test_an_unavailable_pair_creates_and_dispatches_nothing(
    rig, catalogs, cli, model, available
):
    catalogs[1]["antigravity"] = available
    receipt = await workspace.create(rig, cli=cli, model=model)
    assert receipt.get("success") is False and receipt["kind"] == "model", receipt
    assert model in receipt["reason"]
    assert rig.threads() == [] and rig.service.prompts == []


async def test_two_installed_runners_offering_the_model_need_a_choice(rig, catalogs):
    models, installed = catalogs
    installed["opencode"] = True
    models["opencode-cli"] = [{"id": "gemini-4-neon", "label": "Gemini 4 Neon"}]
    receipt = await workspace.create(rig, cli=None, model="Gemini Neon")
    assert receipt["status"] == "needs_clarification", receipt
    assert rig.threads() == [] and rig.service.prompts == []


async def test_existing_mismatched_coding_thread_refuses_the_send_before_writing(rig, catalogs):
    session = rig.service.store.create_session(
        provider="openai-codex",
        model="Gemini Neon",
        effort="",
        permission_mode="plan",
        cwd=rig.workspace.folder,
        surface="agent",
    )
    with pytest.raises(ValueError, match="Gemini Neon"):
        await rig.service.send(session.session_id, "Continue working")
    assert rig.service.store.list_events(session.session_id) == []
    assert rig.service.prompts == []


async def test_live_empty_model_list_wins_over_the_saved_one(rig, catalogs, monkeypatch):
    from unittest.mock import AsyncMock

    from dodaios.agent_chat import launch_models

    monkeypatch.setattr(launch_models, "live_catalog", AsyncMock(return_value={"codex-cli": []}))
    receipt = await workspace.create(rig, cli="Codex", model="GPT 6.2 Astra")
    assert receipt["status"] == "not_accepted"
    assert rig.threads() == [] and rig.service.prompts == []


async def test_an_exact_id_on_an_unavailable_runner_never_becomes_a_weaker_match(rig, catalogs):
    models, installed = catalogs
    installed.update(antigravity=False, opencode=True)
    models["opencode-cli"] = [{"id": "google/gemini-4-neon", "label": "Gemini 4 Neon"}]
    receipt = await workspace.create(rig, cli=None, model="Gemini Neon")
    assert receipt["status"] == "not_accepted"
    assert rig.threads() == [] and rig.service.prompts == []


@pytest.mark.parametrize(
    ("words", "cli"), [("Gemini Neon", "antigravity"), ("google/gemini-4-neon", "opencode")]
)
async def test_native_model_and_explicit_namespaced_id_select_their_own_runners(
    rig, catalogs, words, cli
):
    models, installed = catalogs
    installed["opencode"] = True
    models["opencode-cli"] = [{"id": "google/gemini-4-neon", "label": "Gemini 4 Neon"}]
    receipt = await workspace.create(rig, cli=None, model=words)
    assert receipt["status"] == "created", receipt
    assert receipt["agents"][0]["cli"] == cli
    await rig.settle()


async def test_all_runners_are_checked_before_the_first_worktree_is_allocated(rig, monkeypatch):
    from dodaios.agent_chat import service
    from dodaios.orchestrator.verification import workdir

    monkeypatch.setattr(service, "_claude_cli_installed", lambda: False)
    monkeypatch.setattr(workdir, "for_new_thread", lambda *args: pytest.fail("worktree allocated"))
    receipt = await workspace.create(rig, agents=[{"cli": "Codex"}, {"cli": "Claude Code"}])
    assert receipt["status"] == "not_accepted"
    assert rig.threads() == [] and rig.service.prompts == []


def test_an_explicitly_selected_signed_out_account_is_refused_without_a_turn(monkeypatch):
    from types import SimpleNamespace

    from dodaios import agent_accounts
    from dodaios.agent_chat.launch_models import check_launch_login

    monkeypatch.setattr(
        agent_accounts, "active_account", lambda platform: SimpleNamespace(builtin=False)
    )
    monkeypatch.setattr(
        agent_accounts, "describe", lambda account: SimpleNamespace(connected=False)
    )
    with pytest.raises(ValueError, match="signed out"):
        check_launch_login(provider_row("openai-codex"))


async def test_project_name_resolves_to_the_catalogs_actual_workspace(rig, catalogs, monkeypatch):
    from pathlib import Path
    from unittest.mock import AsyncMock

    from dodaios.agent_chat import launch_models

    discover = AsyncMock(return_value={})
    monkeypatch.setattr(launch_models, "live_catalog", discover)
    receipt = await rig.orchestrator.create({
        "action": "create", "project": "Website", "model": "Gemini Neon",
    })
    assert receipt["status"] == "created", receipt
    [session] = rig.threads()
    assert Path(discover.await_args.args[0]) == Path(session.cwd)
    assert Path(session.cwd).name == "Website"


async def test_a_fresh_catalog_uses_the_coding_account_without_probing(tmp_path, monkeypatch):
    from dodaios.agent_chat.launch_models import live_catalog
    from dodaios.agent_chat.runner_cli import base
    from dodaios.workspace import launch_picks

    def cached(runner, *, max_age_s):
        assert runner == "opencode-cli"
        assert base.ACCOUNT_OVERRIDE.get() == "test-account"
        assert base._catalog_cwd() == tmp_path
        return [{"id": "custom/code", "label": "Custom Code"}]

    monkeypatch.setattr(model_lists, "recall", cached)
    monkeypatch.setattr(launch_picks, "_installed", lambda _: pytest.fail("unexpected CLI probe"))
    found = await live_catalog(str(tmp_path), {"opencode": True}, account_id="test-account")
    assert found["opencode-cli"][0]["id"] == "custom/code"


async def test_a_group_inherits_its_explicit_runner_before_any_thread_opens(rig, catalogs):
    receipt = await workspace.create(
        rig,
        cli="Codex",
        agents=[{"model": "GPT 6.2 Astra"}, {"model": "Gemini Neon"}],
    )
    assert receipt["status"] == "not_accepted" and "Gemini Neon" in receipt["reason"]
    assert rig.threads() == [] and rig.service.prompts == []


async def test_an_unconfirmed_cli_cannot_accept_a_launch_even_without_a_model(rig, catalogs):
    catalogs[1].clear()
    receipt = await workspace.create(rig, cli="Codex")
    assert receipt["status"] == "not_accepted" and receipt["success"] is False
    assert rig.threads() == [] and rig.service.prompts == []


async def test_an_unavailable_cli_cannot_turn_a_coding_launch_into_an_api_call(rig, monkeypatch):
    from dodaios.agent_chat import service

    monkeypatch.setattr(service, "_claude_cli_installed", lambda: False)
    receipt = await workspace.create(rig, cli="Claude Code")
    assert receipt["status"] == "not_accepted" and "unavailable" in receipt["reason"]
    assert rig.threads() == [] and rig.service.prompts == []


@pytest.mark.parametrize(
    "picks",
    [
        {"model": "GPT 6.2 Astra fast"},
        {"model": "GPT 6.2 Astra", "speed": "Fast"},
        {"agents": [{"cli": "Codex", "model": "GPT 6.2 Astra", "speed": "priority"}]},
    ],
)
async def test_fast_launch_keeps_model_effort_and_speed_independent(rig, catalogs, picks):
    tool = WorkspaceOrchestrationTool(rig.orchestrator)
    context = ExecutionContext(
        trace_id=uuid4(),
        user_utterance=(
            "Start a new coding agent on GPT 6.2 Astra Fast, medium effort, to fix the tests."
        ),
        config={"live_session_id": "test-call", "output_language": "en"},
        memory_read=None,
    )
    result = await tool.execute(
        {"action": "create", "cli": "Codex", "effort": "medium", "workspace": "Personal Jarvis",
         "prompt": "Fix the failing tests", **picks},
        context,
    )
    receipt = result.output
    assert result.success and receipt["status"] == "created", receipt
    await rig.settle()
    [session] = rig.threads()
    assert (session.model, session.effort, session.speed) == ("gpt-6.2-astra", "medium", "priority")
    assert receipt["agents"][0]["speed"] == "priority"
    assert [sid for sid, _ in rig.service.prompts] == [session.session_id]


@pytest.mark.parametrize(
    ("cli", "model"),
    [("Codex", "GPT 6.2 Astra fast"), ("antigravity", "Gemini Neon fast")],
)
async def test_unavailable_speed_never_starts_an_agent_on_standard(rig, catalogs, cli, model):
    catalogs[0]["codex-cli"][0].pop("speeds")
    receipt = await workspace.create(rig, cli=cli, model=model)
    assert receipt["status"] == "not_accepted" and receipt["kind"] == "speed", receipt
    assert rig.threads() == [] and rig.service.prompts == []


async def test_fast_in_a_real_model_name_is_preserved(rig, catalogs):
    catalogs[0]["agy-cli"].append({"id": "gemini-neon-fast", "label": "Gemini Neon Fast"})
    receipt = await workspace.create(rig, cli="antigravity", model="Gemini Neon Fast")
    assert receipt["status"] == "created", receipt
    await rig.settle()
    [session] = rig.threads()
    assert (session.model, session.speed) == ("gemini-neon-fast", "")
