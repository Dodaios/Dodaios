"""Finding a CLI's record follows change, not the clock (ADR-0049, item 2).

Untitled panes are looked up on a backoff, and every look used to glob the
CLI's session tree. These tests count the globs: with unchanged search roots a
pane costs one search, then none, and a record that lands is still found at the
next look.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from dodaios.agentic_ide import cli_title

PANES = 20
TICK_S = float(cli_title.MISS_BACKOFF_S) + 1
_OLD = time.time() - 3600


class _Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Clock]:
    clock = _Clock()
    monkeypatch.setattr(cli_title, "_clock", clock)
    monkeypatch.setattr(cli_title, "_account_home", lambda agent, account: None)
    cli_title.reset_for_tests()
    _held.clear()
    yield clock
    cli_title.reset_for_tests()


@pytest.fixture
def globs(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    real = Path.glob

    def counting(self: Path, pattern: str, *args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        calls.append(pattern)
        return real(self, pattern, *args, **kwargs)

    monkeypatch.setattr(Path, "glob", counting)
    return calls


def _sid(number: int) -> str:
    return f"00000000-0000-4000-8000-{number:012d}"


#: A source lives as long as a pane's record holds it; the registry only weakly refers to it.
_held: list[cli_title._Source] = []


def _check(agent: str, sid: str, home: Path, epoch: object = None) -> cli_title._Source:
    source = cli_title._source_for(agent, sid, home)
    _held.append(source)
    with source.lock:
        cli_title._refresh(source, agent, sid, home, epoch=epoch)
    return source


def _claude_project(home: Path) -> Path:
    project = cli_title.agent_sessions._claude_home(home) / "projects" / "proj"
    project.mkdir(parents=True)
    return project


def _write_title(path: Path, title: str) -> None:
    path.write_text(json.dumps({"type": "ai-title", "aiTitle": title}) + "\n", encoding="utf-8")
    os.utime(path, (_OLD, _OLD))


def test_untitled_panes_with_unchanged_roots_glob_once(
    tmp_path: Path, globs: list[str], _fresh: _Clock
) -> None:
    _claude_project(tmp_path)
    for _ in range(3):  # every pane looked at on each backoff, nothing ever written
        for number in range(PANES):
            _check("claude", _sid(number), tmp_path)
        _fresh.now += TICK_S
    assert len(globs) == PANES  # one search per pane, not one per look

    _fresh.now += cli_title.RESOLVE_FALLBACK_S
    for number in range(PANES):
        _check("claude", _sid(number), tmp_path)
    assert len(globs) == 2 * PANES  # the long fallback, for a change the roots cannot show


def test_a_found_record_without_a_title_is_never_searched_again(
    tmp_path: Path, globs: list[str], _fresh: _Clock
) -> None:
    record = _claude_project(tmp_path) / f"{_sid(1)}.jsonl"
    record.write_text(json.dumps({"type": "user"}) + "\n", encoding="utf-8")
    os.utime(record, (_OLD, _OLD))

    for _ in range(30):
        source = _check("claude", _sid(1), tmp_path)
        _fresh.now += TICK_S
    assert len(globs) == 1
    assert not source.title

    with record.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"type": "ai-title", "aiTitle": "Fix the login"}) + "\n")
    _fresh.now += cli_title.MISS_BACKOFF_MAX_S
    assert _check("claude", _sid(1), tmp_path).title == "Fix the login"
    assert len(globs) == 1


def test_a_record_that_lands_in_an_existing_project_folder_is_found(
    tmp_path: Path, globs: list[str], _fresh: _Clock
) -> None:
    project = _claude_project(tmp_path)
    for _ in range(3):
        _check("claude", _sid(1), tmp_path)
        _fresh.now += TICK_S
    assert len(globs) == 1

    _write_title(project / f"{_sid(1)}.jsonl", "Named in an old folder")
    os.utime(project, None)  # adding an entry moves the folder's mtime
    _fresh.now += TICK_S
    assert _check("claude", _sid(1), tmp_path).title == "Named in an old folder"


def test_a_record_in_a_new_project_folder_is_found(tmp_path: Path, _fresh: _Clock) -> None:
    projects = cli_title.agent_sessions._claude_home(tmp_path) / "projects"
    projects.mkdir(parents=True)
    _check("claude", _sid(1), tmp_path)
    _fresh.now += TICK_S

    (projects / "new").mkdir()
    _write_title(projects / "new" / f"{_sid(1)}.jsonl", "Named in a new folder")
    assert _check("claude", _sid(1), tmp_path).title == "Named in a new folder"


def test_a_prompt_searches_once_even_when_the_roots_did_not_change(
    tmp_path: Path, globs: list[str], _fresh: _Clock
) -> None:
    _claude_project(tmp_path)
    _check("claude", _sid(1), tmp_path)
    _fresh.now += TICK_S
    _check("claude", _sid(1), tmp_path)
    assert len(globs) == 1

    _check("claude", _sid(1), tmp_path, epoch=1.0)
    assert len(globs) == 2


def test_codex_re_resolves_only_when_its_home_changes(
    tmp_path: Path, globs: list[str], _fresh: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli_title.agent_sessions, "_codex_home", lambda home=None: tmp_path)
    resolved: list[tuple[Path, ...]] = []
    resolver, reader = cli_title._AGENT_IO["codex"]

    def spy(session_id: str, home: Path | None) -> tuple[Path, ...]:
        resolved.append(resolver(session_id, home))
        return resolved[-1]

    monkeypatch.setitem(cli_title._AGENT_IO, "codex", (spy, reader))
    for _ in range(3):
        _check("codex", _sid(1), tmp_path)
        _fresh.now += TICK_S
    assert len(resolved) == 1

    (tmp_path / "state_5.sqlite").write_bytes(b"")
    _fresh.now += TICK_S
    _check("codex", _sid(1), tmp_path)
    assert tmp_path / "state_5.sqlite" in resolved[-1]
