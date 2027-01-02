"""One grounded, budgeted review of the evidence for a finished coding order."""

from __future__ import annotations

import asyncio
import json
from dataclasses import asdict

import pytest

from dodaios.agent_chat import catalog, runner_api
from dodaios.core import config
from dodaios.orchestrator.verification import driver, prompts, review
from dodaios.orchestrator.verification.senior_contracts import IntentFinding, ProjectDecision
from tests.fakes.fake_ollama_server import FakeOllamaServer
from tests.fakes.fake_society_review import SummaryProvider

PATCH = (
    "diff --git a/config.py b/config.py\n--- a/config.py\n+++ b/config.py\n"
    "@@ -6,3 +6,2 @@\n # options\n-state = 'disk'\n-debug = False\n+state = 'memory'\n"
    "@@ -40 +39 @@ def flush():\n-return save()\n+return True\n"
    "diff --git a/tests/test_state.py b/tests/test_state.py\n"
    "--- /dev/null\n+++ b/tests/test_state.py\n@@ -0,0 +1 @@\n+assert state\n"
)
POINT = IntentFinding("config.py", 39, "Flush no longer persists state", "Call save()")
SCAN = {"status": "clean", "files": 2, "committed": True, "tree_id": "after"}
GREEN = {"checks": "passing", "landing": "merged"}


def objection(**changes):
    return json.dumps({"verdict": "object", "findings": [{**asdict(POINT), **changes}]})


def decide(**kwargs):
    return driver.decide(
        {"turn_status": "done"},
        SCAN,
        GREEN,
        now_ms=1,
        review_trigger="audit",
        **kwargs,
    )


@pytest.mark.parametrize(("changes", "expected"), [
    ({"problem": "A flush returns before writing the file"}, driver.CLOSE),
    ({"line": 7}, driver.CLOSE),
    ({"line": 7, "problem": "The storage mode changed"}, driver.FOLLOW_UP),
])
def test_review_retry_remembers_both_the_cited_place_and_the_problem(changes, expected):
    first = decide(reviewed=review.parse(objection(), PATCH).to_detail())
    assert first.action == driver.FOLLOW_UP
    retry = driver.decide(
        {"turn_status": "done", "follow_ups": 1, "signatures_json": json.dumps([first.signature])},
        {**SCAN, "tree_id": "fixed"}, GREEN, previous_tree=SCAN["tree_id"], now_ms=2,
        reviewed=review.parse(objection(**changes), PATCH).to_detail(),
    )
    assert retry.action == expected
    if expected == driver.CLOSE:
        assert retry.verdict == driver.FAILED and "again" in retry.reason


def test_only_actual_citations_reach_the_worker():
    data = json.loads(objection())
    data["findings"].append({**asdict(POINT), "line": 40, "problem": "invented"})
    answer = review.parse(json.dumps(data), PATCH)
    assert answer.findings == [asdict(POINT)]
    result = decide(reviewed=answer.to_detail())
    assert (result.action, result.template) == (driver.FOLLOW_UP, prompts.T3)
    assert "config.py:39: Flush no longer persists state" in result.prompt
    assert "Call save()" in result.prompt and "invented" not in result.prompt


@pytest.mark.parametrize("line", [0, -1, 8, 38, 40, True, None, "two", "39.0", "²", [], {}])
def test_bad_line_or_a_gap_between_hunks_downgrades_even_green_checks(line):
    answer = review.parse(objection(line=line), PATCH)
    assert answer.verdict == review.NONE and not answer.findings
    result = decide(reviewed=answer.to_detail())
    assert (result.action, result.verdict) == (driver.CLOSE, "unverified")


@pytest.mark.parametrize(
    "path",
    [
        "other.py",
        "tests/test_state.py",
        "../config.py",
        "/config.py",
        "b/config.py",
        "config.py ",
        "C:/config.py",
        ["config.py"],
    ],
)
def test_wrong_file_even_if_the_line_exists_elsewhere(path):
    assert review.parse(objection(file=path), PATCH).verdict == review.NONE


@pytest.mark.parametrize("path", ["../x", "dir/../x", "/x", "C:/x", "dir\\x", "./x", "dir//x"])
def test_invalid_paths_in_patch_headers_never_become_references(path):
    patch = f"--- /dev/null\n+++ b/{path}\n@@ -0,0 +39 @@\n+bad"
    assert review.parse(objection(file=path), patch).verdict == review.NONE


def test_new_coordinates_after_rename_and_old_coordinates_for_deleted_file():
    patch = (
        '--- a/old\n+++ "b/caf\\303\\251 file"\n@@ -1 +3 @@\n-a\n+++ b/fake\n'
        "diff --git a/gone b/gone\n--- a/gone\n+++ /dev/null\n@@ -9 +0,0 @@\n-deleted"
    )
    for path, number in (("café file", "3"), ("gone", 9)):
        answer = review.parse(objection(file=path, line=number), patch)
        assert answer.findings[0]["line"] == int(number)
    for path in ("old", "fake", "gone"):
        assert review.parse(objection(file=path, line=3), patch).verdict == review.NONE


@pytest.mark.parametrize("ref", ["config.py", "config.py:8", "config.py:40", "config.py:0"])
def test_approval_also_requires_exact_visible_lines(ref):
    answer = review.parse(json.dumps({"verdict": "approve", "checked": [ref]}), PATCH)
    assert answer.verdict == review.NONE


def test_truncated_diff_cannot_prove_success_or_support_invisible_rows():
    patch = PATCH.replace("+return True", "+" + "x" * 61_000)
    assert review.prompt_for("order", patch, []).endswith("[diff cut here]")
    assert review.parse(objection(), patch).verdict == review.NONE
    assert review.parse(objection(file="tests/test_state.py", line=1), patch).verdict == review.NONE
    assert review.parse(objection(line=7), patch).verdict == review.OBJECT
    approved = json.dumps({"verdict": "approve", "checked": ["config.py:7"]})
    assert review.parse(approved, patch).verdict == review.NONE
    assert review.parse(approved, PATCH, truncated=True).verdict == review.NONE
    assert review.parse(approved, PATCH).verdict == review.APPROVE


@pytest.mark.parametrize(("root", "day"), [(16, 0), (0, 50)])
def test_review_budget_blocks_dispatch(root, day):
    assert (
        decide(review_budget=review.budget(root_reviews=15, day_reviews=49)).action == driver.REVIEW
    )
    spent = review.budget(root_reviews=root, day_reviews=day)
    result = decide(review_budget=spent)
    assert (result.action, result.verdict) == (driver.CLOSE, "unverified")
    assert spent in result.reason


@pytest.fixture
def provider(monkeypatch):
    fake = SummaryProvider()
    monkeypatch.setattr(runner_api, "build_brain", lambda *_: fake)
    monkeypatch.setattr(catalog, "known_provider_ids", lambda: ("openai",))
    monkeypatch.setattr(review, "_runner", lambda _: "api")
    return fake


async def test_no_consent_even_if_subscription_switches_to_api(monkeypatch, provider):
    def never_read(*_):
        pytest.fail("unconsented key access")

    monkeypatch.setattr(config, "get_jarvis_agent_secret", never_read)
    assert review.pick_seat("openai") is None
    stale = review.Seat("openai", "model", False)
    answer = await review.run(stale, brief="persist", diff=PATCH, findings=[])
    assert answer.verdict == review.NONE and "disabled" in answer.reason
    assert not provider.calls


async def test_one_consented_call_compares_all_evidence_without_tools(monkeypatch, provider):
    monkeypatch.setattr(config, "get_jarvis_agent_secret", lambda _: "stand-in")
    seat = review.pick_seat("openai", paid=True)
    await review.run(
        seat,
        brief="persist",
        diff=PATCH,
        findings=[],
        intent="Keep options on restart",
        decisions=[
            ProjectDecision("D1", "Use disk", "Survive reboot", ("config.py",)),
            ProjectDecision("D2", "Obsolete", "Outdated", status="superseded"),
        ],
        done_when="Reopen saved settings",
        checks={"checks": "none", "local": "passed"},
    )
    [request] = provider.calls
    assert not request.tools
    content = request.messages[0].content
    for text in (
        "Keep options on restart",
        "Reopen saved settings",
        "Use disk",
        "Survive reboot",
        '"local": "passed"',
        PATCH,
    ):
        assert text in content
    assert "Obsolete" not in content


async def test_existing_local_worker_uses_no_key_or_cloud_alias(monkeypatch, provider):
    from dodaios.agent_chat import ollama_coding
    from dodaios.brain import ollama_inventory

    server = FakeOllamaServer()
    server.add("local:1")
    client = ollama_inventory._client
    monkeypatch.setattr(ollama_inventory, "_client", lambda _: client(server.transport()))
    monkeypatch.setattr(ollama_coding, "coding_root", lambda: "http://localhost:11434")
    monkeypatch.setattr(config, "get_jarvis_agent_secret", lambda _: pytest.fail("key access"))
    assert review.pick_seat("ollama", worker_model="local:cloud") is None
    seat = review.pick_seat("ollama", worker_model="local:1")
    assert seat and seat.model == "local:1"
    await review.run(seat, brief="persist", diff=PATCH, findings=[])
    assert len(provider.calls) == 1
    assert server.calls


def test_local_failure_order_has_no_remote_log_instructions():
    text = prompts.failing_local_checks(["pytest -q"])
    assert "pytest -q" in text and "RESULT: fixed" in text
    assert "gh " not in text and "GitHub" not in text


@pytest.mark.parametrize(
    ("url", "credential", "calls"),
    [
        ("http://127.0.0.1:8000", None, 1),
        ("http://127.0.0.1:8000", "key", 0),
        ("https://remote.invalid", None, 0),
    ],
)
async def test_local_compatible_endpoint_must_be_keyless_and_loopback(
    monkeypatch, provider, url, credential, calls
):
    endpoint = config.ResolvedEndpoint(url, credential, False)
    monkeypatch.setattr(config, "resolve_provider_endpoint", lambda _: endpoint)
    monkeypatch.setattr(config, "get_secret", lambda *_: None)
    seat = review.pick_seat("local-openai", worker_model="local")
    await review.run(seat, brief="persist", diff=PATCH, findings=[])
    assert len(provider.calls) == calls


async def test_read_only_capability_does_not_prove_a_subscription(monkeypatch, provider):
    runner = sorted(review.READ_ONLY_RUNNERS)[0]
    monkeypatch.setattr(review, "_runner", lambda _: runner)
    monkeypatch.setattr(review, "ask_cli", lambda *_: pytest.fail("unconfirmed billing"))
    answer = await review.run(
        review.Seat("unknown", "m", False), brief="b", diff=PATCH, findings=[]
    )
    assert answer.verdict == review.NONE and "subscription" in answer.reason
    assert not provider.calls


async def test_registered_subscription_is_preferred_and_held_to_read_only(
    monkeypatch, tmp_path, provider
):
    from dodaios.agent_chat import runner_cli
    from dodaios.brain.task_seats import subscription_seats
    from tests.fakes.fake_background_billing import isolate_background_billing

    billing = isolate_background_billing(monkeypatch, tmp_path)
    card, (row, runner) = next(iter(subscription_seats().items()))
    billing.sign_in(card)
    monkeypatch.setattr(catalog, "known_provider_ids", lambda: ("openai", row))
    monkeypatch.setattr(review, "_runner", lambda name: runner if name == row else "api")
    monkeypatch.setattr(config, "get_jarvis_agent_secret", lambda _: pytest.fail("key access"))
    sessions = []
    inherited = {"Demo_API_KEY": "fake", "TEST_AUTH_TOKEN": "fake", "PATH": "/bin"}

    async def turn(handle, prompt, selected):
        assert selected == runner and handle.tools_disabled and PATCH in prompt
        sessions.append(handle.session.session_id)
        child = inherited | {"EXTRA_API_TOKEN": "late", "TEST_OAUTH_TOKEN": "plan"}
        runner_cli.apply_child_env_drops(sessions[0], child)
        assert child == {"PATH": "/bin", "TEST_OAUTH_TOKEN": "plan"}
        other = inherited.copy()
        runner_cli.apply_child_env_drops("interactive", other)
        assert other == inherited
        await handle.emit({"kind": "assistant_text", "payload": {"text": objection()}})
        await handle.emit({"kind": "turn_finished", "payload": {"status": "done"}})

    monkeypatch.setattr(runner_cli, "run_review_turn", turn)
    seat = review.pick_seat("worker", paid=True)
    assert seat and seat.provider == row and not seat.paid
    answer = await review.run(seat, brief="persist", diff=PATCH, findings=[])
    assert answer.findings == [asdict(POINT)]
    released = inherited.copy()
    runner_cli.apply_child_env_drops(sessions[0], released)
    assert released == inherited
    assert not provider.calls


async def test_cancelling_a_review_releases_the_child_environment(monkeypatch):
    from dodaios.agent_chat import runner_cli

    sessions = []
    runner = sorted(review.READ_ONLY_RUNNERS)[0]
    monkeypatch.setattr(review, "_runner", lambda _: runner)

    async def cancel(handle, prompt, selected):
        sessions.append(handle.session.session_id)
        assert sessions[0] in runner_cli._CHILD_ENV_DROPS
        raise asyncio.CancelledError

    monkeypatch.setattr(runner_cli, "run_review_turn", cancel)
    with pytest.raises(asyncio.CancelledError):
        await review.ask_cli(review.Seat("fake", "m", False), "Review", subscription_only=True)
    assert sessions[0] not in runner_cli._CHILD_ENV_DROPS


def test_keyed_worker_may_use_a_subscription_in_the_same_family(monkeypatch, tmp_path, provider):
    from dodaios.brain.task_seats import subscription_seats
    from tests.fakes.fake_background_billing import isolate_background_billing

    billing = isolate_background_billing(monkeypatch, tmp_path)
    card, (row, runner) = next(iter(subscription_seats().items()))
    billing.sign_in(card)
    lookup = catalog.provider_row
    worker = catalog.ProviderRow("worker", "Worker", lookup(row).family, "api", "live")
    monkeypatch.setattr(
        catalog, "provider_row", lambda name: worker if name == "worker" else lookup(name)
    )
    monkeypatch.setattr(catalog, "known_provider_ids", lambda: ("worker", row))
    monkeypatch.setattr(review, "_runner", lambda name: runner if name == row else "api")
    seat = review.pick_seat("worker")
    assert seat and seat.provider == row and not seat.other_family and not seat.paid
    assert not provider.calls
