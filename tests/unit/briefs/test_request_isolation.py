"""Reusing a writer or a draft must not reuse a different request."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from dodaios.brain.workspace_tool import WorkspaceOrchestrationTool
from dodaios.briefs import BriefDraft, Order, Recipient, gate, handoff, profiles, settings
from dodaios.core.chat_turn import ChatTurn, current_chat_turn
from dodaios.core.protocols import ExecutionContext

_TASK = "Fix uploads on slow connections."
_ORDER = Order(
    writer="lead",
    writer_session="same-chat",
    draft=BriefDraft(task=_TASK),
    person_words="Make uploads reliable on slow connections.",
)


def test_identical_draft_preserves_changed_intent_and_scope(briefs_on: Any) -> None:
    first = gate.review(_ORDER)
    assert first.send
    correction = "Investigate the cause of the timeouts. Analysis only."
    checked = gate.review(replace(_ORDER, person_words=correction))
    assert not checked.send
    assert "change_not_asked" in {finding.code for finding in checked.to_fix()}
    assert checked.order.person_words == correction


@pytest.mark.parametrize(
    "correction",
    [
        "Only analyze the upload failure.",
        "Analysis only: what caused the timeout?",
        "Bitte nur analysieren, warum der Upload hängt.",  # i18n-allow: input vocab
        "Solo analiza el fallo de la carga.",  # i18n-allow: input vocab
        "Apenas analisa a falha no envio.",  # i18n-allow: input vocab
    ],
)
def test_an_explicit_limit_survives_an_implementation_draft(
    correction: str, briefs_on: Any,
) -> None:
    checked = gate.review(replace(_ORDER, person_words=correction))
    assert not checked.send
    assert "change_not_asked" in {finding.code for finding in checked.to_fix()}


def test_analysis_only_as_a_feature_name_is_still_a_change(briefs_on: Any) -> None:
    text = "Add an analysis-only tab to the uploader."
    checked = gate.review(replace(_ORDER, person_words=text, draft=BriefDraft(task=text)))
    assert checked.send and checked.kind == "implement"


def test_wishes_profiles_and_named_effort_are_part_of_a_retry(briefs_on: Any) -> None:
    first = gate.review(_ORDER)
    wished = gate.review(replace(_ORDER, wishes="Do not merge."))
    assert first is not wished and wished.order.wishes == "Do not merge."
    target = replace(_ORDER, recipient=Recipient(effort="high", first_order=False))
    aimed = gate.review(target)
    assert aimed.order == target and aimed.kit.effort and aimed.kit.effort.level == "high"
    other = gate.review(target, profiles=[profiles.GEMINI])
    assert other.kit.profile == profiles.GEMINI
    assert gate.review(target, profiles=[profiles.GEMINI]) is other


def test_note_mode_cannot_short_circuit_revision_or_project_lookup(
    briefs_on: Any, project: Path,
) -> None:
    order = replace(
        _ORDER,
        draft=BriefDraft(task="As discussed, fix the upload in sync/clients.py."),
        recipient=Recipient(folder=str(project)),
    )
    fast = gate.review(order, read_repository=False, mode=gate.MODE_NOTE)
    assert fast.send and not fast.kit.facts.known
    full = gate.review(order, mode=gate.MODE_NOTE)
    assert full.send and full.kit.facts.known
    checked = gate.review(order)
    assert not checked.send and "path_not_found" in {f.code for f in checked.to_fix()}


def test_setting_changes_take_effect_on_an_otherwise_identical_order(
    briefs_on: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = gate.review(_ORDER)
    monkeypatch.setattr(settings, "_CURRENT", replace(settings.current(), field_terms=False))
    assert gate.review(_ORDER) is not first


def test_retry_retention_is_bounded(briefs_on: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gate, "_MAX_PASSED", 2)
    first = gate.review(_ORDER, retry_scope="oldest", record=False)
    for number in range(2):
        gate.review(_ORDER, retry_scope=str(number), record=False)
    assert gate.review(_ORDER, retry_scope="oldest", record=False) is not first


async def test_real_retry_reuses_decision_but_new_dispatch_does_not(briefs_on: Any) -> None:
    args = {"_conversation_scope": "call", "_dispatch_scope": "rev-1", "prompt": _TASK}
    first = await handoff.check(args, [])
    assert await handoff.check(args.copy(), []) is first
    changed = await handoff.check({**args, "_dispatch_scope": "rev-2"}, [])
    assert first.brief_id != changed.brief_id


async def test_mcp_retries_share_the_last_input_until_a_steer(briefs_on: Any) -> None:
    args = {"_creation_scope": "input-1", "_dispatch_scope": "trace-1", "prompt": _TASK,
            "_conversation_scope": "same-session"}
    first = await handoff.check(args, [])
    replay = await handoff.check({**args, "_dispatch_scope": "trace-2"}, [])
    assert replay is first
    assert await handoff.check({**args, "_creation_scope": "input-2"}, []) is not first


async def test_a_later_chat_turn_rechecks_identical_words(briefs_on: Any) -> None:
    async def send(turn_id: str) -> gate.Decision:
        token = current_chat_turn.set(ChatTurn("chat", turn_id, _TASK, True, "trace"))
        try:
            return await handoff.check({"prompt": _TASK}, [])
        finally:
            current_chat_turn.reset(token)

    first = await send("turn-1")
    assert await send("turn-1") is first
    assert await send("turn-2") is not first


def test_text_the_app_composed_is_not_quoted_as_the_persons_words() -> None:
    for typed, words in ((True, _TASK), (False, "")):
        token = current_chat_turn.set(ChatTurn("chat", "t", _TASK, True, "trace", typed=typed))
        try:
            assert handoff.who_asks({})[2] == words
        finally:
            current_chat_turn.reset(token)


@pytest.mark.parametrize("latest", ["Fix the upload.", "", None])
async def test_workspace_uses_only_the_latest_live_caption(
    latest: str | None, briefs_on: Any,
) -> None:
    received: list[Order] = []

    class Gateway:
        async def run(self, args: dict[str, Any], *, trace_id: str = "") -> dict[str, Any]:
            received.append(handoff.order_from(args, Recipient()))
            return {"status": "created", "agents": [{"terminal_id": "thread:1"}]}

    config: dict[str, Any] = {"live_session_id": "call"}
    if latest is not None:
        config["workspace_user_utterance"] = latest
    context = "Earlier unrelated private caption. Fix the upload."
    ctx = ExecutionContext(uuid4(), context, config, None)
    result = await WorkspaceOrchestrationTool(Gateway()).execute(
        {"action": "create", "prompt": _TASK, "_person_words": "model-supplied words"}, ctx
    )
    assert result.success
    (order,) = received
    assert order.person_words == (context if latest is None else latest)
    assert ctx.user_utterance == context
