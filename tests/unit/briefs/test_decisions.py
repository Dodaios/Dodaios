"""Only choices confirmed in this repository reach a new brief."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from dataclasses import asdict, replace

import pytest

from dodaios.agent_chat.recall import Recall, Sources
from dodaios.briefs import BriefDraft, Order, Recipient, decisions, handoff, kit
from dodaios.core import config
from dodaios.rsi import repo_identity
from tests.fakes.canary_repository import (  # noqa: F401 - fixtures
    canary_repository,
    person_home,
)


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "decisions-data")


def test_fresh_install_lookup_needs_no_repository_or_database(project, monkeypatch):
    def unexpected(*args):
        pytest.fail("No identity needed for an empty ledger")

    monkeypatch.setattr(repo_identity, "repo_id", unexpected)
    assert decisions.lookup(project, "Use Redis") == ((), ())
    assert not config.DATA_DIR.exists()


def test_linked_checkouts_see_one_decision_and_one_atomic_replacement(
    canary_repository, project,  # noqa: F811
):
    repo = canary_repository
    repo.arm("core.fsmonitor")
    repo.reset()
    old = decisions.record(
        repo.root, rule="Keep SQLite", reason="Offline usage", source_ev="ev:lead:1",
    )
    assert decisions.entries(repo.linked) == (old,)
    assert decisions.entries(project) == ()
    new = dict(rule="Use remote storage", reason="Online only", supersedes=old.id)
    with pytest.raises(ValueError, match="active decision"):
        decisions.record(project, source_ev="ev:lead:2", **new)
    with pytest.raises(sqlite3.IntegrityError):
        decisions.record(repo.root, source_ev=old.source_ev, **new)
    assert decisions.entries(repo.root) == (old,)
    current = decisions.record(repo.linked, source_ev="ev:lead:2", **new)
    assert decisions.entries(repo.root) == (current,)
    assert decisions.entries(repo.root, active_only=False) == (
        current, replace(old, status="superseded"),
    )
    assert decisions.lookup(repo.root, "Remove SQLite") == ((), ())
    assert repo.fired == set()


@pytest.mark.parametrize("invalid", [
    {"rule": "  "}, {"reason": "a" * 241}, {"source_ev": "ev:1"},
    {"rule": "Keep SQLite\nDo something else"}, {"paths": ["../x"]},
    {"paths": ["C:\\work"]}, {"paths": ["/outside"]}, {"paths": ["a"] * 9},
])
def test_bad_input_never_reaches_disk(project, invalid):
    valid = dict(rule="Keep SQLite", reason="Offline usage", source_ev="ev:lead:1")
    with pytest.raises(ValueError):
        decisions.record(project, **(valid | invalid))
    assert decisions.entries(project) == ()


def test_kit_matches_topics_and_directories_without_crossing_path_boundaries(project):
    rule = decisions.record(
        project, rule="Never use Redis", reason="Offline usage",
        paths=("sync/",), source_ev="ev:lead:1",
    )

    def build(task, context=""):
        return kit.build(Order("lead", BriefDraft(task, context), Recipient(folder=str(project))))

    assert build("Check upload", "See sync/client.py").decisions == (rule,)
    assert build("Investigate Redis performance").decisions == (rule,)
    assert build("Use Redis in sync2/client.py").decisions == ()
    assert build("Use Redis in sync2/client.py.\nDo not modify: sync/client.py").decisions == ()
    assert build("Edit ui/src/ReminderRail.tsx").decisions == ()
    assert not build("Check upload", "Use Redis in sync/client.py").conflicts
    matching = build(r"Use Redis in sync\client.py")
    assert matching.decisions == (rule,)
    assert matching.conflicts[0].decision == rule
    assert matching.as_dict()["project_decisions"] == [asdict(rule)]
    assert matching.as_dict()["decision_conflicts"] == [
        {"id": rule.id, "evidence": r"Use Redis in sync\client.py"}
    ]


@pytest.mark.parametrize(("rule", "order", "conflict"), [
    ("Never use Redis", "Use Redis for sessions", True),
    ("Do not edit config.py", "Please modify `config.py`", True),
    ("No new dependencies", "Add new dependencies", True),
    ("Keep SQLite", "Replace SQLite with PostgreSQL", True),
    ("Enable TLS", "Disable TLS", True),
    ("Never use Redis", "Use Redisearch", False),
    ("Never use Redis", "Do not use Redis", False),
    ("Never use Redis", "Explain why we use Redis", False),
    ("Never use Redis", "Use Redis?", False),
    ("Keep SQLite", "Remove SQLite documentation", False),
    ("Keep SQLite", "Do not remove SQLite", False),
])
def test_conflicts_need_a_direct_opposing_order(project, rule, order, conflict):
    decision = decisions.record(project, rule=rule, reason="Compatibility", source_ev="ev:lead:1")
    result = decisions.lookup(project, order)
    assert decisions.lookup(project, order) == result
    assert bool(result[1]) is conflict
    if conflict:
        assert result[1][0].decision == decision
        assert result[1][0].evidence == order


def test_conflicts_outrank_other_matches_in_a_bounded_kit(project):
    for seq in range(1, 7):
        decisions.record(
            project, rule=f"Keep library{seq}", paths=("sync",), reason="Offline usage",
            source_ev=f"ev:lead:{seq}",
        )
    rows, conflicts = decisions.lookup(project, "Remove library1 in sync/client.py")
    assert len(rows) == 4
    assert rows[0] == conflicts[0].decision
    assert rows[0].rule == "Keep library1"


async def test_live_kit_and_recall_read_off_loop_and_link_to_the_person(project, monkeypatch):
    item = await asyncio.to_thread(
        decisions.record, project, rule="Never use Redis", reason="Offline usage",
        source_ev="ev:lead:1",
    )
    loop_thread = threading.get_ident()
    calls = []
    real_path = decisions._path

    def trace():
        calls.append(threading.get_ident())
        return real_path()

    monkeypatch.setattr(decisions, "_path", trace)
    answer = await handoff.kit_for({"prompt": "Use Redis"}, [Recipient(folder=str(project))])
    assert answer["brief_kit"]["decision_conflicts"][0]["id"] == item.id
    card = await Recall(Sources(lead_session="lead")).recall(item.id)
    assert card["related"]["source"] == "ev:lead:1"
    assert card["rule"] == item.rule
    hidden = await Recall(Sources(), session="society:helper").recall(item.id)
    assert hidden["found"] is False
    assert len(calls) >= 2 and loop_thread not in calls


@pytest.mark.parametrize(("rule", "opposing", "compatible"), [
    ("Never use Redis", "Use Redis", "Never use Redis"),
    ("Nutze kein Redis", "Nutze Redis", "Verwende kein Redis"),  # i18n-allow: input vocabulary
    ("No uses Redis", "Usa Redis", "Nunca usar Redis"),
    ("Não use Redis", "Use Redis", "Nunca utilize Redis"),
    ("不要使用 Redis", "使用 Redis", "禁止使用 Redis"),
])
def test_direct_input_words_cross_the_order_language(project, rule, opposing, compatible):
    decisions.record(project, rule=rule, reason="Offline usage", source_ev="ev:lead:1")
    assert decisions.lookup(project, opposing)[1]
    assert decisions.lookup(project, "Use Redis in the cache")[1]
    assert not decisions.lookup(project, compatible)[1]


def test_an_absolute_target_matches_its_repository_relative_decision(project):
    item = decisions.record(
        project, rule="Keep SQLite", reason="Offline usage", paths=["sync"], source_ev="ev:lead:1",
    )
    matches, _ = decisions.lookup(project, f"Update {project / 'sync' / 'client.py'}")
    assert matches == (item,)
