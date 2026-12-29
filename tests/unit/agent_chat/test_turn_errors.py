"""The failed-turn card gets a short reason; raw runtime output stays redacted details."""

from __future__ import annotations

import asyncio
import os

import pytest

from dodaios.agent_chat import turn_errors
from dodaios.agent_chat.turn_errors import (
    APP_RESTARTED,
    readable_turn_error,
    redact,
    stall_reason,
)

HOME = os.path.expanduser("~")

RAW_DUMP = "\n".join(
    [
        "2026-10-27 17:05:19 [INFO] tools.tool_search: tool_search activated (tier 1): "
        "10 core/visible tools kept, 381 deferred",
        "2026-10-27 17:05:19 [INFO] acp_adapter.server: New session 6d5a "
        f"(cwd={HOME}\\Desktop\\Personal Jarvis\\data\\society\\qa-local\\workspace)",
        "2026-10-27 17:05:21 [INFO] acp_adapter.server: Prompt on session 6d5a: <jarvis_identity>",
        "## You are QA local",
        "Tier: specialist. Permission ceiling: ask. You do not",
        "2026-10-27 17:05:21 [INFO] agent.turn_context: conversation turn: session=6d5a "
        "model=qwen3.5:9b msg='<jarvis_identity> ## You are QA local  Tier: spec...'",
        "2026-10-27 17:05:25 [INFO] run_agent: OpenAI client created provider=custom "
        "base_url=http://127.0.0.1:47821/api/runtime-gateway/v1 model=qwen3.5:9b",
    ]
)


def test_a_raw_stderr_dump_becomes_a_short_reason_with_redacted_details() -> None:
    reason, details = readable_turn_error(RAW_DUMP, runner="devin-cli", provider="ollama")
    assert reason == "Devin stopped with an error. Try again."
    assert details is not None
    for leak in (
        "<jarvis_identity>",
        "You are QA local",
        "Permission ceiling",
        "127.0.0.1:47821",
        "runtime-gateway",
        HOME,
    ):
        assert leak not in details, leak
    assert "tool_search activated" in details
    assert "[url]" in details


def test_redact_strips_prompt_blocks_urls_secrets_and_home() -> None:
    text = (
        "<jarvis_identity>secret persona</jarvis_identity> ok "
        "https://api.example.com/v1?token=abc sk-abcdefghijklmnop "
        f"{HOME}/projects/x /home/someone/y C:\\Users\\Other\\z"
    )
    out = redact(text)
    assert "secret persona" not in out
    assert "token=abc" not in out and "[url]" in out
    assert "sk-abcdefghijklmnop" not in out
    assert HOME not in out and "someone" not in out and "Other" not in out
    assert out.startswith("[agent instructions removed] ok")


def test_a_bare_internal_error_names_the_runtime() -> None:
    reason, details = readable_turn_error("Internal error", runner="devin-cli")
    assert reason == "Devin hit an internal error and stopped this turn. Try again."
    assert details is None


def test_a_stall_uses_the_display_name_and_suspects_a_local_model() -> None:
    cloud = stall_reason("devin-cli", 300, provider="openai-codex")
    assert cloud.startswith("Devin got no reply from the model for 5 minutes")
    assert "devin-cli" not in cloud
    local = stall_reason("devin-cli", 300, provider="ollama")
    assert "local model" in local and "busy" in local
    legacy, _ = readable_turn_error(
        "devin-cli stopped responding (nothing for 5 minutes); the turn was stopped.",
        runner="devin-cli",
        provider="ollama",
    )
    assert legacy == local


def test_an_app_restart_says_so_in_old_and_new_wording() -> None:
    for text in (
        "Dodaios restarted while this turn was running. Everything after the last step "
        "shown here was not captured.",
        "Jarvis restarted while this turn was running.",
    ):
        assert readable_turn_error(text)[0] == APP_RESTARTED


def test_deliberate_reasons_pass_through_unchanged() -> None:
    for text in (
        "The ChatGPT subscription reached its usage limit: the plan's allowance is used up "
        "until it resets (it resets at 2026-11-18T17:19:20Z). Until then, choose another "
        "connected model in the agent's settings. No fallback provider was called.",
        "Ollama is not reachable. If it is a model server on this computer, start it.",
        "mandated_tool_unfulfilled",
    ):
        assert readable_turn_error(text, runner="devin-cli") == (text, None)
    assert readable_turn_error("devin-cli exited with code 1.") == (
        "Devin exited with code 1.",
        None,
    )
    assert readable_turn_error(None) == (None, None)


def test_the_key_a_provider_quotes_is_not_on_the_card() -> None:
    key = "sk-" + "proj-Ab3dEf7Gh1Jk2"
    reason, details = readable_turn_error(f"Incorrect API key provided: {key}.", runner="api")
    assert reason is not None and reason.startswith("Incorrect API key provided: ")
    assert key not in reason and details is None
    for told in turn_errors._PROVIDER_DOWN.values():  # noqa: SLF001
        assert readable_turn_error(told, runner="brain") == (told, None)


def test_the_service_publishes_the_reason_and_keeps_details_apart(tmp_path) -> None:
    from dodaios.agent_chat.events import make_event
    from dodaios.agent_chat.service import AgentChatService
    from dodaios.agent_chat.store import AgentChatStore

    store = AgentChatStore(tmp_path / "chat.db")
    service = AgentChatService(store)
    session = store.create_session(
        provider="devin",
        model="qwen3.5:9b",
        effort="",
        cwd=str(tmp_path),
        surface="society",
    )
    seen: list[dict] = []

    async def run() -> None:
        queue = service.subscribe(session.session_id)
        service._publish_event(
            session.session_id,
            make_event(
                "turn_finished",
                {"turn_id": "t1", "status": "error", "usage": {}, "error": RAW_DUMP},
            ),
        )
        seen.append(queue.get_nowait())

    asyncio.run(run())
    payload = seen[0]["payload"]
    assert "jarvis_identity" not in payload["error"]
    assert payload["error"] == "Devin stopped with an error. Try again."
    assert "You are QA local" not in payload["error_details"]
    stored = [e for e in store.list_events(session.session_id) if e["kind"] == "turn_finished"]
    assert stored and stored[0]["payload"]["error"] == payload["error"]


def test_runner_labels_cover_every_cli_runner() -> None:
    from typing import get_args

    from dodaios.agent_chat.catalog import Runner

    for runner in get_args(Runner):
        assert turn_errors.runner_label(runner) and "-cli" not in turn_errors.runner_label(runner)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "2026-10-27 17:05:19 [ERROR] provider: HTTP 429 usage limit reached, "
            "resets at 2026-10-28T15:04:00Z",
            "The usage limit for this model is used up. It resets at 2026-10-28T15:04:00Z.",
        ),
        (
            "You've hit your usage limit. " + "Upgrade for more. " * 40
            + "try again at Oct 15th, 2026 3:37 PM",
            "The usage limit for this model is used up. "
            "You can try again at Oct 15th, 2026 3:37 PM.",
        ),
        (
            "Internal error: usage limit reached; resets at 2026-10-28T15:04:00Z",
            "The usage limit for this model is used up. It resets at 2026-10-28T15:04:00Z.",
        ),
        (
            "error:\nrequest failed\nstatus 400\ncontext_length_exceeded: prompt is too long",
            "The conversation no longer fits this model's context window.",
        ),
    ],
)
def test_a_dump_naming_a_spent_allowance_or_full_window_keeps_that_meaning(
    raw: str, expected: str
) -> None:
    # The card hides Retry until the reset and offers the context action, so a
    # long or logged usage-limit error must not become the generic crash reason.
    reason, details = readable_turn_error(raw, runner="devin-cli")
    assert reason == expected
    assert details


def test_redact_hides_a_profile_folder_with_spaces() -> None:
    out = redact("C:/Users/First Last/proj/a.py and /home/first last/b")
    assert "Last" not in out and "last" not in out
    assert out == "~/proj/a.py and ~/b"


@pytest.mark.parametrize(
    "raw",
    [
        "2026-12-02T09:02:59.076650Z ERROR codex_core::session::session: "
        "failed to initialize thread persistence: thread-store conflict: "
        "thread 01a23129-85ce-73e1-bd7b-a74c42dc20e0 already has an active writer",
        "Error: thread/resume: thread/resume failed: "
        "thread 01a23129-85ce-73e1-bd7b-a74c42dc20e0 already has an active writer (code -32600)",
    ],
)
def test_an_active_writer_conflict_explains_why_the_turn_could_not_resume(raw: str) -> None:
    reason, details = readable_turn_error(raw, runner="codex-cli")
    assert reason == turn_errors.ACTIVE_WRITER
    assert details and "active writer" in details
