"""Fresh cells enforce the gate, stored controls keep their historical identity."""

from __future__ import annotations

from dodaios.orchestrator.verification import recorder
from dodaios.rsi import bind, selector, trainer
from dodaios.rsi.harness_probe import Harness
from dodaios.rsi.policy import ACTIVE, CANDIDATE, DEFAULT, Policy, PolicyStore, target_for
from tests.fakes.canary_repository import git
from tests.fakes.fake_agent_chat import FakeChatService
from tests.unit.orchestrator import test_verification_follow_up as loop

LEGACY = '{"domain_block":"","evidence_wait_s":2700,"p_max":2}'


def test_a_stored_control_stays_distinct_from_the_new_default():
    old = Policy.from_text(LEGACY)
    assert old == Policy(hold=False) and old.to_text() == LEGACY
    assert old.id != DEFAULT.id
    assert Policy() == DEFAULT and DEFAULT.hold
    assert recorder.holds_policy(DEFAULT.to_text())
    assert not recorder.holds_policy(LEGACY)
    assert not recorder.holds_policy(None)
    assert trainer.claim_for(old, DEFAULT) == ("A", "pass")


def test_a_legacy_hold_trial_that_matches_the_new_control_cannot_score_twice(tmp_path):
    from dodaios.orchestrator.verification.store import VerificationStore
    from dodaios.self_change.registry import SelfChangeRegistry
    from dodaios.self_change.surfaces import Surface

    policies = PolicyStore(":memory:")
    runs = VerificationStore(":memory:")
    registry = SelfChangeRegistry(tmp_path / "changes")
    try:
        registry.register_handler(Surface.CODING_POLICY, policies)
        policies.write(target_for("cell", CANDIDATE), DEFAULT.to_text())
        learner = trainer.Trainer(runs, policies, lambda: registry)
        assert bind.bind(policies, "cell", "request").arm == ACTIVE
        assert learner.consider("cell") == "trial withdrawn"
        assert policies.policy("cell", CANDIDATE) is None
        assert policies.policy("cell", ACTIVE) is None
        assert learner.claims()[0]["outcome"] == "withdrawn"
    finally:
        registry.close()
        runs.close()
        policies.close()


def test_a_real_skip_is_sent_back_once_under_an_empty_policy_store(tmp_path, monkeypatch):
    folder = tmp_path / "project"
    (folder / "tests").mkdir(parents=True)
    name = "tests/test_calc.py"
    (folder / name).write_text(loop.TEST, encoding="utf-8")
    git(folder, "init", "-q", "-b", "main")
    git(folder, "config", "user.email", "test@example.com")
    git(folder, "config", "user.name", "Test")
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", "base")
    policies = PolicyStore(":memory:")
    monkeypatch.setattr(bind, "_store", policies)
    rig = loop.Rig(tmp_path, folder)
    rig.recorder = recorder.RunRecorder(
        rig.store, FakeChatService(rig.chat), probe=lambda runner: Harness(runner, "1.0", "1"),
        read_evidence=rig.github, send_follow_up=rig.sender,
    )
    try:
        rig.order()
        (folder / name).write_text("@pytest.mark.skip\n" + loop.TEST, encoding="utf-8")
        run = rig.turn("t1")
        assert run["policy_id"] == DEFAULT.id and run["arm"] == ACTIVE
        assert rig.recorder.holds("job_1")
        assert run["follow_ups"] == 1
        assert f"C2 {name}" in rig.sender.sent[0][1]
        (folder / name).write_text("@pytest.mark.skip\n" + loop.TEST + "\n", encoding="utf-8")
        run = rig.turn("t2", follow_up=True)
        assert len(rig.sender.sent) == 1
        assert run["verdict"] == "failed"
        metrics = selector.metrics_of(run)
        assert metrics and metrics.hard and metrics.p == 1 and not metrics.passed
    finally:
        rig.store.close()
        rig.chat.close()
        policies.close()
