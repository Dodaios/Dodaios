"""The running app runs Folio's rule learner (#2355): the pass calls the learning round,
the round stops while the person stopped self-improvement or Folio, Folio reads the learned
values at its start, and the self-change registry can take back and lock them.

No model and no network: the stores are scratch files, the app's state a plain namespace.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios import self_change
from dodaios.folio import loop, policy
from dodaios.folio.loop import META_PAUSED, Folio
from dodaios.folio.store import FolioStore
from dodaios.self_change import Draft, SelfChangeRegistry, State, Surface


def _config() -> Any:
    return SimpleNamespace(ui=SimpleNamespace(language="en"))


@pytest.fixture
def clean_state() -> Iterator[None]:
    """The process-wide stores these tests install are put back afterwards."""
    from dodaios.rsi import params

    registry, folio, rules = self_change.current(), loop._current, policy.installed()  # noqa: SLF001
    policy.install(None)
    yield
    self_change.set_current(registry)
    loop._current = folio  # noqa: SLF001
    params.install(None)
    found = policy.installed()
    if found is not None:
        policy.release(found)
    if rules is not None:
        policy._store = rules  # noqa: SLF001


def _folio(tmp_path: Path, policy_round: Any) -> Folio:
    from dodaios.folio.loop import Deps

    store = FolioStore(tmp_path / "folio.db")

    async def nothing(*_args: Any, **_kwargs: Any) -> Any:
        return None

    deps = Deps(
        store=store,
        config=_config,
        thread=SimpleNamespace(),
        host=lambda: None,
        seat=nothing,
        brief=lambda folder, repo: None,
        assess=nothing,
        review=nothing,
    )
    return Folio(
        deps,
        library_projects=list,
        library_threads=lambda _project_id: [],
        policy_round=policy_round,
    )


def test_folios_pass_runs_the_learning_round_and_says_when_a_value_moved(tmp_path: Path) -> None:
    asked: list[int] = []
    reports: list[dict[str, Any] | None] = [
        None,  # not due
        {"checked": [], "decided": [{"outcome": "proposed"}], "proposed": None},  # waits
        {"checked": [{"outcome": "reverted"}], "decided": [], "proposed": None},  # taken back
        {"checked": [], "decided": [], "proposed": {"id": "c1"}},  # proposed
    ]

    def round_(stamp: int) -> dict[str, Any] | None:
        asked.append(stamp)
        return reports.pop(0)

    folio = _folio(tmp_path, round_)
    assert [folio.learn() for _ in range(4)] == [False, False, True, True]
    assert len(asked) == 4 and all(stamp > 0 for stamp in asked)


def test_a_failed_learning_round_costs_nothing_but_itself(tmp_path: Path) -> None:
    def broken(stamp: int) -> dict[str, Any] | None:
        raise RuntimeError("the decision log is busy")

    assert _folio(tmp_path, broken).learn() is False


def test_the_learning_round_never_runs_while_self_improvement_or_folio_is_stopped(
    tmp_path: Path, clean_state: None
) -> None:
    store = FolioStore(tmp_path / "folio.db")
    rules = policy.install(tmp_path / "data")
    registry = SelfChangeRegistry(tmp_path / "data", notify=lambda _payload: None)
    assert rules is not None
    registry.register_handler(Surface.FOLIO_POLICY, rules)
    self_change.set_current(registry)
    paused = {"night": True}
    night = SimpleNamespace(paused=lambda: paused["night"])
    app_state = SimpleNamespace(self_improvement=SimpleNamespace(night=night))
    run = loop._rules_round(store, app_state)  # noqa: SLF001
    try:
        assert run(10**12) is None, "self-improvement is stopped"
        paused["night"] = False
        store.set_meta(META_PAUSED, "1")
        assert run(10**12) is None, "Folio is stopped"
        assert loop._rules_round(store, SimpleNamespace())(10**12) is None, "not running"  # noqa: SLF001
        assert store.meta("policy_round") == "", "no round ran, so none is marked"
        store.set_meta(META_PAUSED, "0")
        report = run(10**12)
        assert report is not None and report["proposed"] is None
        assert run(10**12 + 1) is None, "one round a day"
    finally:
        registry.close()


def test_folio_reads_the_learned_values_of_its_data_folder_at_its_start(
    tmp_path: Path, clean_state: None
) -> None:
    learned = policy.PolicyStore(tmp_path / policy.FILE_NAME)
    learned.write(
        "choice.sources", policy.text_for("choice.sources", ("scout", "issue", "signal", "idea"))
    )
    folio = loop.install(tmp_path, _config)
    found = policy.installed()
    assert found is not None and found.path == tmp_path / policy.FILE_NAME
    assert policy.current()["choice.sources"] == ("scout", "issue", "signal", "idea")
    assert folio._policy_round is not None, "the running app learns its rules"  # noqa: SLF001


def test_the_running_apps_round_is_told_the_apps_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the version the round could never tell an app update, and a value would never
    be checked again on the whole log after one."""
    from dodaios import __version__

    told: dict[str, Any] = {}

    def learn(_store: Any, _registry: Any, **kwargs: Any) -> None:
        told.update(kwargs)

    monkeypatch.setattr(policy, "learn", learn)
    night = SimpleNamespace(paused=lambda: False)
    app_state = SimpleNamespace(self_improvement=SimpleNamespace(night=night))
    loop._rules_round(FolioStore(tmp_path / "folio.db"), app_state)(10**12)  # noqa: SLF001
    assert told["app"] == __version__ and told["now"] == 10**12


def test_the_registry_of_the_app_takes_back_and_locks_folios_values(
    tmp_path: Path, clean_state: None
) -> None:
    from dodaios.self_change import wiring

    registry = wiring.install(tmp_path, _config())
    try:
        assert registry.knows_target(Surface.FOLIO_POLICY, "choice.sources")
        text = policy.text_for("choice.sources", ("scout", "issue", "signal", "idea"))
        change = registry.propose(
            Draft(Surface.FOLIO_POLICY, "choice.sources", text, author=policy.LEARNER)
        )
        # With its handler the value waits for its measurement; without one it would wait
        # for nothing, and Take back or Lock would find nothing to write.
        assert (change.state, change.waits) == (State.PROPOSED, "measurement")
        assert registry.lock(Surface.FOLIO_POLICY, "choice.sources") is True
        assert registry.store.get(change.id).state is State.BLOCKED
    finally:
        registry.close()
