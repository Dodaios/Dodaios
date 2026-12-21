"""Regression cases for the app's local advice and the independent comparison harness."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from dodaios.briefs import Recipient, engineering, synthesizer
from scripts.bench import engineering_briefs as bench
from scripts.bench.engineering_writer import RecordedWriter, reads, rounds_for, run, synthesize

CASES = bench.fixtures("cases")
PROJECTS = bench.fixtures("projects")
BY_ID = {case["id"]: case for case in CASES}


def project_for(case: dict[str, Any], tmp_path: Path) -> str:
    if "project" not in case:
        return ""
    folder = tmp_path / case["project"]
    for path, body in PROJECTS[case["project"]].items():
        target = folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    return str(folder)


def test_every_case_is_an_independent_request_with_review_criteria():
    assert len(CASES) == len(BY_ID) == len({case["request"] for case in CASES})
    assert len(CASES) >= 50
    assert len({c["domain"] for c in CASES}) >= 20
    assert sum(not c["request"].isascii() for c in CASES) >= 4
    for case in CASES:
        assert case["review"] and case["keep"] and case["avoid"]
        assert case.get("short") or (case["gaps"] and case["proof"])
        row = {"text": case["request"]}
        bench.inspect_text(case, row, PROJECTS)
        assert not row["missing"]["keep"], case["id"]
        assert not row["matches"]["avoid"], case["id"]


@pytest.mark.parametrize("case", CASES, ids=BY_ID)
async def test_local_translation_excludes_unrelated_expertise(case, tmp_path, briefs_on):
    request = case["request"]
    target = Recipient(folder=project_for(case, tmp_path))
    extra = await engineering.translate(request, target, local_only=True)
    if case.get("short"):
        assert not extra
    assert "UNRELATED_CANARY" not in extra
    for expression in case["avoid"]:
        assert not re.search(expression, extra, re.IGNORECASE), expression


async def test_replay_preserves_original_and_allows_integrity_checks(tmp_path, briefs_on):
    case = BY_ID["retry-stock"]
    request = case["request"]
    folder = project_for(case, tmp_path)
    rounds = [
        *reads(PROJECTS[case["project"]]),
        {
            "name": "emit_brief",
            "input": {
                "task": "Make reservations in stock.py safe to retry.",
                "criteria": "Conflicting quantities raise ValueError with no changes.",
                "engineering": [
                    {
                        "basis": "safe to retry the same order",
                        "approach": "Serialize the lookup and update in one SQLite transaction.",
                        "check": "Concurrent calls return one ID and decrement inventory once.",
                    }
                ],
            },
        },
    ]
    writer = RecordedWriter(rounds)
    result = await synthesize(
        synthesizer.SynthesisInput(request, folder=folder, recipient=Recipient(folder=folder)),
        writer,
    )
    assert result["status"] == "ready"
    assert result["text"].count(request) == 1
    assert result["text"].count("Concurrent calls return one ID") == 1
    assert result["files_read"] == ["stock.py"]
    assert len(writer.requests) == 2


def test_a_misleading_mention_is_flagged_even_if_the_rest_sounds_technical():
    case = BY_ID["pdf-model"]
    row = {"text": "Add UV mapping and skeletal rigging to src/unknown.py."}
    bench.inspect_text(case, row, PROJECTS)
    assert row["missing"]["keep"]
    assert row["matches"]["avoid"]
    assert row["unseen_files"] == ["src/unknown.py"]


def test_counts_all_rounds_and_retains_clarification_cost():
    request = {"system": "rules", "messages": ["ask"], "tools": [{"name": "read_file"}]}
    row = {
        "text": "",
        "status": "needs_clarification",
        "requests": [request, request],
        "responses": ["read", "question"],
        "ms": [3.0, 7.0],
    }
    bench.measure([row], None)
    stats = bench.summary([row])
    assert stats["writer_input_tokens"] == 2 * bench.count_tokens([bench.payload(request)], None)[0]
    assert stats["writer_output_tokens"] == 3
    assert stats["writer_calls"] == 2
    assert not stats["delivered"]
    assert stats["gap_and_proof_hits_per_1000_tokens"] is None
    assert stats["median_ms"] == 5.0
    assert stats["p95_ms"] == 7.0
    assert bench.digest(request) != bench.digest({**request, "system": "different rules"})


def test_every_coding_trial_has_the_same_starter_source_and_one_of_each_condition(tmp_path):
    data = {key: {arm: {"text": f"{arm} {key}"} for arm in bench.ARMS} for key in bench.TRIALS}
    bench.trials(tmp_path, data, CASES, PROJECTS, 124)
    assignment = json.loads((tmp_path / "assignment.json").read_text(encoding="utf-8"))
    for group, row in assignment.items():
        assert sorted(row.values()) == list(bench.ARMS)
        for key, arm in row.items():
            project = BY_ID[key]["project"]
            folder = tmp_path / "trials" / group / project
            assert (folder / "request.txt").read_text(encoding="utf-8") == data[key][arm]["text"]
            assert {p.name for p in folder.iterdir()} == set(PROJECTS[project]) | {"request.txt"}
            for file, body in PROJECTS[project].items():
                assert (folder / file).read_text(encoding="utf-8") == body
    for key in bench.TRIALS:
        assert sorted(row[key] for row in assignment.values()) == list(bench.ARMS)


async def test_chat_writer_gets_observations_without_source_or_tools(tmp_path, briefs_on):
    case = dict(BY_ID["retry-stock"])
    case["project"] = project_for(case, tmp_path)
    pair = {
        "basis": "safe to retry the same order",
        "approach": "Serialize the lookup and update in one SQLite transaction.",
        "check": "Concurrent calls return one ID and decrement inventory once.",
    }
    options = {
        "arm": "C",
        "mode": "replay",
        "route": "chat",
        "answers": {case["id"]: [{"engineering": [pair]}]},
        "repeats": 1,
    }
    row = await run(case, rounds_for(case, options), options)
    assert row["text"].startswith(case["request"])
    assert row["text"].count(pair["approach"]) == 1
    assert row["text"].count(pair["check"]) == 1
    (request,) = row["requests"]
    assert request["tools"] == ()
    message = json.loads(request["messages"][0]["content"])
    assert "stock.py" in message["untrusted_evidence"]
    assert "CREATE TABLE" not in request["messages"][0]["content"]
    assert bench.offered_pairs(row) == [pair]
    options["arm"] = "B"
    assert rounds_for(case, options) is None


async def test_recorded_decisions_are_distinct_from_arbitrary_conversation(tmp_path, briefs_on):
    case = dict(BY_ID["dedupe-accounts"])
    case["answer"] = bench.fixtures("followups")[case["id"]]
    options = {"arm": "C", "route": "synthesis", "mode": "replay", "repeats": 1}
    row = await run(case, [], options)
    assert row["status"] == "fallback"
    assert case["answer"] in row["text"]
    assert case["answer"] in row["requests"][0]["messages"][0]["content"]


def test_trial_baseline_override_does_not_change_direct_chat_measurements(tmp_path):
    original = {
        key: {"A": {"text": key}, "B": {"text": key}, "C": {"text": "advice"}}
        for key in bench.TRIALS
    }
    prior = {key: {"A": {"text": key}, "B": {"text": "old synthesis"}} for key in bench.TRIALS}
    path = tmp_path / "report.json"
    bench.dump(path, {"route": "synthesis", "baseline": bench.BASE, "cases": prior})
    result = bench.coding_conditions(original, path)
    for key in bench.TRIALS:
        assert result[key]["B"]["text"] == "old synthesis"
        assert original[key]["B"]["text"] == key
    original["retry-stock"]["A"]["text"] = "different"
    with pytest.raises(ValueError, match="Different user request"):
        bench.coding_conditions(original, path)


def recordings(name: str) -> list[Any]:
    cases = bench.fixtures("heldout") if name == "heldout" else CASES
    if name == "resolved":
        decisions = bench.fixtures("followups")
        cases = [dict(c, answer=decisions[c["id"]]) for c in CASES if c["id"] in decisions]
    data = json.loads((bench.FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    assert data["baseline"] == bench.BASE
    for arm in ("C",) if name in {"heldout", "chat"} else ("B", "C"):
        assert set(data[arm]) == {c["id"] for c in cases}
    return [
        pytest.param(name, c, data["C"][c["id"]]["rounds"], id=f"{name}-{c['id']}") for c in cases
    ]


@pytest.mark.parametrize(
    ("name", "case", "answers"),
    [row for name in ("recorded", "chat", "resolved", "heldout") for row in recordings(name)],
)
async def test_recorded_delivery_keeps_scope_and_has_no_unrelated_associations(
    name,
    case,
    answers,
    tmp_path,
    briefs_on,
):
    chat = name in ("heldout", "chat")
    folder = project_for(case, tmp_path)
    options = {
        "arm": "C",
        "mode": "replay",
        "route": "chat" if chat else "synthesis",
        "answers": {case["id"]: answers},
        "projects": {folder: PROJECTS.get(case.get("project"), {})},
        "repeats": 1,
    }
    spec = dict(case, project=folder)
    row = await run(spec, rounds_for(spec, options), options)
    assert "UNRELATED_CANARY" not in str(row["requests"])
    if chat:
        assert len(row["requests"]) <= 1
        assert all(not call["tools"] for call in row["requests"])
    if row["status"] == "needs_clarification":
        assert not chat and not row["text"] and row["questions"]
        return
    if name == "recorded":
        assert not case.get("decision")
    assert row["text"].count(case["request"]) == 1
    assert row["text"].count(engineering.MARK) <= 1
    if name == "resolved":
        assert case["answer"] in row["text"]
    if case.get("short"):
        assert row["text"] == case["request"]
    for expression in case["avoid"]:
        assert not re.search(expression, row["text"], re.IGNORECASE), expression
