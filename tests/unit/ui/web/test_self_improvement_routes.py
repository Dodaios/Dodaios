"""HTTP API of the Self-improvement page: what it shows, the stop, and undo."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.rsi import night as nights
from dodaios.rsi import params
from dodaios.rsi.gate.alpha import grown, needed
from dodaios.self_change import Draft, Surface
from dodaios.ui.web.self_improvement_routes import router
from tests.unit.rsi import fakeworld
from tests.unit.rsi.fakeworld import BLIND, LIMIT, SCORE


@pytest.fixture
def box(tmp_path: Path, monkeypatch):
    """A sandbox two nights in: one change let in and confirmed, a second on trial."""
    built = fakeworld.sandbox(tmp_path, monkeypatch, plant={SCORE: BLIND})
    built.night.run()
    built.night.run()
    yield built
    built.close()


@pytest.fixture
def http(box) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.state.self_improvement = nights.NightService(box.night, lambda: True)
    return TestClient(app)


def test_the_page_gets_what_was_measured_what_is_in_effect_and_what_the_nights_did(http) -> None:
    splits = fakeworld.splits()
    body = http.get("/api/self-improvement").json()
    assert set(body) == {
        "status",
        "limits",
        "domains",
        "series",
        "stack",
        "candidates",
        "nights",
        "resting",
        "daily_use",
        "locks",
        "now_ms",
        "folio_policy",
    }
    assert body["daily_use"] is None  # this sandbox has no chat record
    # Folio is not running here: its section says so and measures nothing.
    folio = body["folio_policy"]
    assert (folio["running"], folio["changes"], folio["measure"]) == (False, [], None)
    status = body["status"]
    assert status["paused"] is False and status["last_night_ms"] > 0
    assert status["locks_readable"] is True and body["locks"] == []
    assert status["next_night_ms"] == status["last_night_ms"] + 20 * 3600 * 1000
    assert status["decides_on"] == ["made"] and status["own_tasks"] is True
    # The sandbox's rounds asked no model: no calls, and no window was read.
    assert status["last_round"]["calls"] == 0 and status["last_round"]["share"] is None
    assert body["limits"] == {
        "idle_after_s": 900.0,
        "every_s": 72000.0,
        "budget_share": 0.2,
        "full_percent": 80.0,
        "ceiling_calls": 200,
        "max_model_calls": 8,
        "ramp_model_calls": 24,
        "model_calls_tonight": 8,  # the sandbox's own tasks are enough to decide on
        "first_move_calls": 40,
    }

    domain, lead, briefs = body["domains"]
    # The lead's first move is a measured area too; without recorded lead turns it waits.
    assert lead["domain"] == "first_move" and lead["tasks_total"] == 0 and not lead["measured"]
    # So are its briefs; without tasks from past coding work they wait too.
    assert briefs["domain"] == "brief" and briefs["tasks_total"] == 0 and not briefs["measured"]
    assert domain["domain"] == "recall" and domain["measured"] is True
    assert domain["tasks"] == splits and domain["tasks_total"] == fakeworld.TASKS
    point = domain["point"]
    assert point["n"] == splits["sealed"] and point["diff"] == 0.0
    assert (point["now_tokens"], point["factory_tokens"]) == (50, 150)
    assert [p["split"] for p in body["series"]] == ["sealed", "sealed"]

    newest, first = body["stack"]  # newest first
    assert (first["target"], first["before"], first["after"]) == (SCORE, BLIND, 8.0)
    assert first["state"] == "live" and first["default"] == 0.0 and first["doc"]
    assert (first["lockable"], first["locked"]) == (True, False)
    assert first["author"] == "tuner" and "practice tasks" in first["reason"]
    admitted = first["admitted"]
    assert admitted["verdict"] == "accept" and admitted["split"] == "select"
    assert admitted["n"] == splits["select"] and admitted["low"] > 0.3
    assert admitted["reason"].startswith("better on")
    assert first["last_check"]["split"] == "guard" and first["last_check"]["n"] == splits["guard"]
    assert (newest["target"], newest["before"], newest["after"]) == (LIMIT, None, 2)
    assert newest["state"] == "trial" and newest["last_check"] is None
    assert newest["admitted"]["cost_diff"] == -100.0

    last, before = body["nights"]  # newest first
    assert last["settled"][0]["outcome"] == "kept" and last["decided"][0]["target"] == LIMIT
    assert before["decided"][0]["outcome"] == "admitted" and before["proposed"][0]["value"] == 8.0
    # The planted value did not come through the registry: it is no learned change.
    assert body["resting"] == [] and body["candidates"] == []


def test_the_page_says_what_an_unclear_comparison_waits_for(http, box) -> None:
    def held() -> dict | None:
        return http.get("/api/self-improvement").json()["domains"][0]["held"]

    assert held() is None
    name = "recall.fetch_factor"
    text = params.text_for(params.INDEX.by_name(name), 12)
    change = box.registry.propose(Draft(Surface.PARAMETER, name, text, author="tuner"))
    decision = box.night.gate.consider(change)
    assert "no clear difference" in decision.evidence.reason
    have = decision.evidence.target.n
    assert held() == {"params": [name], "have": have, "need": needed(have)}
    assert not grown(have, needed(have) - 1) and grown(have, needed(have))


def test_the_person_can_stop_the_loop_and_take_a_change_back(http, box) -> None:
    assert http.post("/api/self-improvement/pause", json={"paused": True}).json()["paused"]
    assert http.get("/api/self-improvement").json()["status"]["paused"] is True
    assert box.night.run().paused
    assert http.post("/api/self-improvement/pause", json={"paused": False}).status_code == 200

    newest, first = http.get("/api/self-improvement").json()["stack"]
    undone = http.post(f"/api/self-improvement/changes/{newest['id']}/undo")
    assert undone.status_code == 200 and undone.json()["reverted"] == [newest["id"]]
    assert params.get(LIMIT) == 6 and params.get(SCORE) == 8.0  # only that one
    assert [row["id"] for row in http.get("/api/self-improvement").json()["stack"]] == [first["id"]]
    again = http.post(f"/api/self-improvement/changes/{newest['id']}/undo")
    assert again.status_code == 409  # nothing in effect to take back
    assert http.post("/api/self-improvement/changes/nope/undo").status_code == 409
    http.post(f"/api/self-improvement/changes/{first['id']}/undo")
    assert params.get(SCORE) == BLIND  # the exact value from before the first learned change


def test_without_the_service_the_page_is_told_so() -> None:
    app = FastAPI()
    app.include_router(router)
    assert TestClient(app).get("/api/self-improvement").status_code == 503


def test_there_is_no_route_that_lets_a_change_in_or_writes_a_result() -> None:
    paths = {(tuple(sorted(route.methods)), route.path) for route in router.routes}
    assert paths == {
        (("GET",), "/api/self-improvement"),
        (("POST",), "/api/self-improvement/pause"),
        (("POST",), "/api/self-improvement/changes/{change_id}/undo"),
        (("POST",), "/api/self-improvement/locks"),
        (("POST",), "/api/self-improvement/locks/remove"),
    }
    source = Path(__file__).resolve().parents[4] / "dodaios/ui/web/self_improvement_routes.py"
    text = source.read_text(encoding="utf-8")
    for verb in ("admit(", "decline(", "settle(", "propose(", "add_results", "record_evidence"):
        assert verb not in text


# ------------------------------------------------------------------------ locks

LOCKS = "/api/self-improvement/locks"
UNLOCKS = "/api/self-improvement/locks/remove"


def _lock_body(target: str, surface: str = "parameter") -> dict[str, str]:
    return {"surface": surface, "target": target}


def test_the_person_can_lock_a_change_and_the_page_reads_it_back(http, box) -> None:
    newest, first = http.get("/api/self-improvement").json()["stack"]
    answer = http.post(LOCKS, json=_lock_body(SCORE))
    assert answer.status_code == 200 and answer.json() == {
        "ok": True,
        "locked": True,
        "changed": True,
    }
    assert http.post(LOCKS, json=_lock_body(SCORE)).json()["changed"] is False  # idempotent

    body = http.get("/api/self-improvement").json()
    locked = {row["target"]: (row["lockable"], row["locked"]) for row in body["stack"]}
    assert locked == {LIMIT: (True, False), SCORE: (True, True)}
    (lock,) = body["locks"]
    assert (lock["surface"], lock["target"], lock["exists"]) == ("parameter", SCORE, True)
    assert lock["set_ms"] > 0 and lock["title"] == lock["doc"] and lock["doc"]
    assert lock["policy"] is None and body["status"]["locks_readable"] is True

    # The person's own undo works as ever; the lock stays, and is listed without its change.
    # The assistant's app action is no click of the person: a locked change is refused to it.
    http.cookies.clear()  # the test client is a signed-in window; the assistant's call is not
    refused = http.post(f"/api/self-improvement/changes/{first['id']}/undo")
    assert refused.status_code == 409 and "locked" in refused.json()["detail"]
    window = {"Sec-Fetch-Site": "same-origin"}
    assert (
        http.post(f"/api/self-improvement/changes/{first['id']}/undo", headers=window).status_code
        == 200
    )
    assert params.get(SCORE) == BLIND
    after = http.get("/api/self-improvement").json()
    assert [row["target"] for row in after["stack"]] == [LIMIT]
    assert [row["target"] for row in after["locks"]] == [SCORE]

    removed = http.post(UNLOCKS, json=_lock_body(SCORE))
    assert removed.status_code == 200 and removed.json() == {
        "ok": True,
        "locked": False,
        "changed": True,
    }
    assert http.post(UNLOCKS, json=_lock_body(SCORE)).json()["changed"] is False
    assert http.get("/api/self-improvement").json()["locks"] == []
    assert newest["id"]


def test_a_lock_that_cannot_be_kept_is_refused_with_a_plain_message(http, box) -> None:
    for surface in ("lesson", "skill", "code", "instructions"):
        refused = http.post(LOCKS, json=_lock_body("lesson:abc", surface))
        assert refused.status_code == 422 and "cannot be locked" in refused.json()["detail"]
    unknown = http.post(LOCKS, json=_lock_body("recall.no_such_thing"))
    assert unknown.status_code == 404 and "recall.no_such_thing" in unknown.json()["detail"]
    assert http.post(LOCKS, json=_lock_body("x", "nonsense")).status_code == 404
    assert http.post(LOCKS, json={"surface": "parameter"}).status_code == 422  # no body target
    assert http.get("/api/self-improvement").json()["locks"] == []
    assert http.post(UNLOCKS, json=_lock_body("x", "lesson")).status_code == 422


def test_a_coding_policy_is_locked_by_its_cell_through_either_target(
    tmp_path: Path, monkeypatch
) -> None:
    from dodaios.rsi.policy import ACTIVE, PolicyStore, target_for
    from tests.unit.rsi import test_replay_and_trainer as loop

    built = fakeworld.sandbox(tmp_path, monkeypatch)
    policies = PolicyStore(tmp_path / "rsi.db")
    built.registry.register_handler(Surface.CODING_POLICY, policies)
    policies.write(target_for(loop.CELL, ACTIVE), loop.HELD.to_text())
    app = FastAPI()
    app.include_router(router)
    app.state.self_improvement = nights.NightService(built.night, lambda: True)
    web = TestClient(app)
    try:
        # A cell name holds "|" and "#": it travels in the body, never in a path.
        assert (
            web.post(LOCKS, json=_lock_body(f"{loop.CELL}#candidate", "coding_policy")).status_code
            == 200
        )
        (lock,) = web.get("/api/self-improvement").json()["locks"]
        assert (lock["surface"], lock["target"]) == ("coding_policy", loop.CELL)
        assert lock["policy"] == {
            "cell": loop.CELL,
            "domain": "backend",
            "model": "claude-opus-5-5",
            "harness": "claude-cli 2.1",
        }
        assert web.post(UNLOCKS, json=_lock_body(f"{loop.CELL}#active", "coding_policy")).json()[
            "changed"
        ]
        assert web.get("/api/self-improvement").json()["locks"] == []
    finally:
        policies.close()
        built.close()


def test_a_lock_that_rests_is_listed_so_it_can_be_lifted(http, box) -> None:
    box.registry.store.add_lock("parameter", "recall.removed_in_an_update")
    (lock,) = http.get("/api/self-improvement").json()["locks"]
    assert (lock["target"], lock["exists"], lock["doc"]) == (
        "recall.removed_in_an_update",
        False,
        "",
    )
    assert http.post(UNLOCKS, json=_lock_body("recall.removed_in_an_update")).json()["changed"]
    assert http.get("/api/self-improvement").json()["locks"] == []


def test_an_unreadable_lock_record_is_reported_and_nothing_can_be_locked_meanwhile(
    http, box
) -> None:
    import sqlite3

    http.post(LOCKS, json=_lock_body(SCORE))
    http.post(LOCKS, json=_lock_body(LIMIT))
    conn = sqlite3.connect(box.registry.store._path)
    conn.execute("INSERT INTO locks VALUES ('parameter', '', 5)")  # names no target
    conn.commit()

    body = http.get("/api/self-improvement").json()
    assert body["status"]["locks_readable"] is False and body["locks"] == []
    assert box.registry.is_locked(Surface.PARAMETER, SCORE)  # nothing lockable changes meanwhile
    for route in (LOCKS, UNLOCKS):
        refused = http.post(route, json=_lock_body(SCORE))
        assert refused.status_code == 409 and "cannot be read" in refused.json()["detail"]

    conn.execute("DELETE FROM locks WHERE target = ''")
    conn.commit()
    conn.close()
    again = http.get("/api/self-improvement").json()
    assert again["status"]["locks_readable"] is True
    assert {row["target"] for row in again["locks"]} == {SCORE, LIMIT}  # no lock was lost


def test_the_lock_routes_need_the_service_like_the_other_posts() -> None:
    app = FastAPI()
    app.include_router(router)
    web = TestClient(app)
    assert web.post(LOCKS, json=_lock_body(SCORE)).status_code == 503
    assert web.post(UNLOCKS, json=_lock_body(SCORE)).status_code == 503


def test_the_assistant_cannot_find_or_run_a_lock_route() -> None:
    """The ``app_action`` tool offers what the app's OpenAPI document lists, minus these."""
    from dodaios.app_actions.catalog import build_catalog, is_excluded

    app = FastAPI()
    app.include_router(router)
    spec = app.openapi()
    for path in ("/api/self-improvement/locks", "/api/self-improvement/locks/remove"):
        assert spec["paths"][path]["post"]["x-jarvis-exclude"] is True
        assert is_excluded(path)
    paths = {entry.path for entry in build_catalog(spec).values()}
    assert not any("/locks" in path for path in paths)
    assert "/api/self-improvement" in paths  # the read stays reachable, as before


def test_the_page_lists_a_coding_policy_change_with_the_measurement_that_let_it_in(
    tmp_path: Path, monkeypatch
) -> None:
    import time

    from dodaios.orchestrator.verification.store import VerificationStore
    from dodaios.rsi import trainer
    from dodaios.rsi.policy import ACTIVE, DEFAULT, Policy, PolicyStore, target_for
    from dodaios.self_change import Surface
    from tests.unit.rsi import test_replay_and_trainer as loop

    built = fakeworld.sandbox(tmp_path, monkeypatch)
    runs = VerificationStore(tmp_path / "verification.db")
    policies = PolicyStore(tmp_path / "rsi.db")
    built.registry.register_handler(Surface.CODING_POLICY, policies)
    learner = trainer.Trainer(runs, policies, lambda: built.registry, samples=300)
    app = FastAPI()
    app.include_router(router)
    app.state.self_improvement = nights.NightService(built.night, lambda: True)
    http = TestClient(app)
    hold = Policy(hold=True)
    try:
        # A fresh cell already holds. This trial belongs to a stored observing cell.
        assert policies.policy(loop.CELL, ACTIVE) is None
        assert DEFAULT == hold
        target = target_for(loop.CELL, ACTIVE)
        original = '{ "p_max": 2, "evidence_wait_s": 2700, "domain_block": "" }\n'
        assert Policy.from_text(original) == loop.OBSERVING
        policies.write(target, original)
        loop._factory_cell(runs, passing=50, withheld=15)
        assert learner.consider(loop.CELL) == f"candidate {hold.id} on trial"

        body = http.get("/api/self-improvement").json()
        assert body["stack"] == []  # on trial for half the requests: not learned yet
        (trial,) = body["candidates"]
        assert (trial["surface"], trial["state"]) == ("coding_policy", "trial")
        assert trial["policy"]["slot"] == "candidate" and trial["policy"]["kinds"] == ["hold"]
        assert trial["policy"]["claim"] == {"branch": "A", "target": "pass"}
        assert trial["admitted"] is None

        later = int(time.time() * 1000) + 10_000
        for i in range(65):
            loop.record(
                runs,
                policy=hold,
                outputs=[{}],
                started_ms=later,
                verdict="verified" if i < 60 else "failed",
            )
            if i < 42:
                loop.record(runs, policy=loop.OBSERVING, outputs=[{}], started_ms=later)
            else:
                loop._withheld(runs, started_ms=later)
        assert learner.consider(loop.CELL) == "trial ended: accept"

        body = http.get("/api/self-improvement").json()
        assert body["candidates"] == []  # the trial ended; its removal is no policy
        (row,) = body["stack"]  # the earlier candidate and its removal are left out
        assert (row["surface"], row["target"]) == ("coding_policy", f"{loop.CELL}#active")
        assert (row["state"], row["author"]) == ("trial", "rsi-selector")
        policy = row["policy"]
        assert policy["kinds"] == ["hold"] and policy["slot"] == "active"
        assert (policy["domain"], policy["model"], policy["harness"]) == (
            "backend",
            "claude-opus-5-5",
            "claude-cli 2.1",
        )
        assert row["before"] == {"hold": False, "p_max": 2, "evidence_wait_s": 2700, "lines": []}
        assert row["after"]["hold"] is True and row["measured"] is True
        admitted = row["admitted"]
        assert (admitted["step"], admitted["verdict"], admitted["metric"]) == (
            "admit",
            "accept",
            "pass",
        )
        assert (admitted["n"], admitted["n_reference"]) == (65, 65)
        assert admitted["diff"] == pytest.approx(18 / 65) and admitted["low"] > 0
        assert admitted["high"] is None  # the selector bounds from below only
        assert admitted["arms"]["candidate"]["pass"] == pytest.approx(60 / 65)
        assert admitted["arms"]["reference"]["pass"] == pytest.approx(42 / 65)
        assert admitted["reason"].startswith("branch A")

        # Restore the exact old bytes, including whitespace and the absent hold field.
        undone = http.post(f"/api/self-improvement/changes/{row['id']}/undo")
        assert undone.status_code == 200 and undone.json()["reverted"] == [row["id"]]
        assert policies.read(target) == original
        assert policies.policy(loop.CELL, ACTIVE) == loop.OBSERVING
        assert http.get("/api/self-improvement").json()["stack"] == []
        assert DEFAULT.hold is True
    finally:
        runs.close()
        policies.close()
        built.close()


def test_folios_rules_are_shown_and_a_learned_value_can_be_undone_and_locked(
    http, box, tmp_path: Path
) -> None:
    """Folio's own rules (#2355): the section in counts, and a value on trial in the list
    of what is in effect, with the person's undo and lock like any other."""
    from types import SimpleNamespace

    from dodaios.folio import policy
    from dodaios.folio.store import FolioStore
    from dodaios.self_change import State

    rules = policy.install(tmp_path / "folio-rules")
    assert rules is not None
    try:
        box.registry.register_handler(Surface.FOLIO_POLICY, rules)
        http.app.state.folio = SimpleNamespace(store=FolioStore(tmp_path / "folio.db"))
        section = http.get("/api/self-improvement").json()["folio_policy"]
        assert set(section) == {
            "running",
            "settings",
            "changes",
            "learned_differs",
            "measure",
            "log",
            "resting",
            "last_round_ms",
            "round_ms",
        }
        assert section["running"] is True
        assert section["log"] == {"decisions": 0, "lot": 0} and section["last_round_ms"] == 0
        assert section["measure"] is None, "no learning round has measured anything yet"
        assert section["changes"] == [] and section["learned_differs"] is False

        name = "choice.sources"
        scout_first = ("scout", "issue", "signal", "idea")
        change = box.registry.propose(
            Draft(
                Surface.FOLIO_POLICY,
                name,
                policy.text_for(name, scout_first),
                author=policy.LEARNER,
            )
        )
        found = policy.Evidence(
            policy._verdict("accept"),  # noqa: SLF001 - a measurement as the gate leaves it
            "measured better",
            policy.current().fingerprint("t"),
            "gate",
            policy.Tally(decisions=20, rule_agree=10, rule_clean=9, reference_agree=10),
            low=0.1,
            high=0.6,
            mean=0.4,
        )
        box.registry.admit(change.id, found, live=policy.current().fingerprint("t"))
        body = http.get("/api/self-improvement").json()
        row = next(r for r in body["stack"] if r["id"] == change.id)
        assert (row["surface"], row["state"], row["lockable"]) == ("folio_policy", "trial", True)
        assert row["after"] == list(scout_first)
        assert row["default"] == ["issue", "scout", "signal", "idea"]
        assert row["doc"] == policy.INDEX[name].doc
        assert row["admitted"]["counts"]["learned"] == {"agree": 10, "clean": 9}
        section = body["folio_policy"]
        assert [(c["target"], c["state"]) for c in section["changes"]] == [(name, "trial")]
        assert section["learned_differs"] is True

        assert http.post(LOCKS, json=_lock_body(name, "folio_policy")).status_code == 200
        (lock,) = http.get("/api/self-improvement").json()["locks"]
        assert (lock["surface"], lock["target"], lock["exists"]) == ("folio_policy", name, True)
        assert lock["title"] == policy.INDEX[name].doc and lock["policy"] is None
        window = {"Sec-Fetch-Site": "same-origin"}
        undo = http.post(f"/api/self-improvement/changes/{change.id}/undo", headers=window)
        assert undo.status_code == 200
        assert box.registry.store.get(change.id).state is State.REVERTED
        assert policy.current() == policy.FIXED
        assert http.post(UNLOCKS, json=_lock_body(name, "folio_policy")).status_code == 200
    finally:
        policy.release(rules)
