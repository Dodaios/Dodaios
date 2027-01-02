"""Pin what the spoken-request recogniser answers, input by input, before it is split.

``dodaios.agentic_ide.intent`` decides from a spoken or typed sentence whether the
person addressed a terminal, asked for new panes, wants the fleet closed, and so on.
A wrong answer starts or stops real work, so a refactor of that module must change
no answer, not even for a sentence that nearly matches.

This test runs a fixed corpus (``intent_characterization_inputs.json``: made-up
sentences in English, German, Spanish and Portuguese, taken from the module's own
tests or written for this one, with negations, questions,
quotes, typos, capitals, umlauts, empty and very long text) through every public
function and through the private names other code and tests read. It compares the
COMPLETE answers with ``intent_characterization_expected.jsonl``, which was written
by the unchanged code. A result that is ``None``, ``False`` or empty is left out of
its line, and a text answer equal to the input is written as ``=same as the input``,
so a line lists only what the recogniser actually found.

It also pins the one piece of state the module carries: its spoken-name patterns are
rebuilt when a coding CLI is added or removed, and a repeat call must not change an
answer. Calls from several threads at once must give the same answers as one thread.

Every German, Spanish or Portuguese sentence in the corpus is speech-recognition
input vocabulary, the content under test, not prose.

To rewrite the expected file after a change that is meant to alter an answer, run
this module's ``write_expected`` through a scratch script, and review the diff line
by line; never regenerate it to make a failure disappear.
"""

from __future__ import annotations

import dataclasses
import json
import re
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from typing import Any
from unittest import mock

from dodaios.agentic_ide import intent
from dodaios.workspace import agents as registry
from dodaios.workspace import custom_clis

_HERE = Path(__file__).parent
INPUTS = _HERE / "intent_characterization_inputs.json"
EXPECTED = _HERE / "intent_characterization_expected.jsonl"

NAMES = ["Alex", "Blake", "Casey", "Dana", "T1", "T2", "Nova", "Atlas", "Mira", "Lee"]


def _plain(value: Any) -> Any:
    """Turn an answer into JSON data, keeping the class name of every object."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        data = {f.name: _plain(getattr(value, f.name)) for f in dataclasses.fields(value)}
        return {"class": type(value).__name__, **data}
    if isinstance(value, re.Match):
        return {"span": list(value.span()), "text": value.group(0), "groups": value.groupdict()}
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (set, frozenset)):
        return sorted(_plain(v) for v in value)
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def _first_word(text: str) -> str:
    words = text.split()
    return words[0] if words else ""


def _calls(text: str) -> Iterator[tuple[str, Callable[[], Any]]]:
    """Every answer recorded for one input, by label."""
    yield "detect_all", lambda: intent.detect_all(text, names=NAMES)
    yield "detect_all_no_names", lambda: intent.detect_all(text)
    yield "detect", lambda: intent.detect(text, names=NAMES)
    yield "detect_no_names", lambda: intent.detect(text)
    yield "detect_visible", lambda: intent.detect_visible(text, names=NAMES)
    yield "detect_visible_pane", lambda: intent.detect_visible(text, terminal="Nova", names=NAMES)
    yield "detect_spawn", lambda: intent.detect_spawn(text)
    yield "detect_spawn_names", lambda: intent.detect_spawn(text, names=NAMES)
    yield "spawn_includes_task", lambda: intent.spawn_includes_task(text)
    yield "spawn_instruction", lambda: intent.spawn_instruction(text)
    yield "spawn_group_tasks", lambda: intent.spawn_group_tasks(text)
    yield "references_recent_fleet", lambda: intent.references_recent_fleet(text)
    yield "reports_undelivered", lambda: intent.reports_undelivered(text)
    yield "detect_close_fleet", lambda: intent.detect_close_fleet(text)
    yield "wants_split", lambda: intent.wants_split(text)
    yield "distributes_tasks", lambda: intent.distributes_tasks(text)
    yield "expects_several", lambda: intent.expects_several(text)
    yield "outranks_workspace", lambda: intent.spawn_vehicle_outranks_workspace(text)
    yield (
        "outranks_workspace_names",
        lambda: intent.spawn_vehicle_outranks_workspace(text, names=NAMES),
    )
    yield "owns_turn", lambda: intent.owns_turn(text)
    yield "owns_turn_names", lambda: intent.owns_turn(text, names=NAMES)
    yield "canonical_agent", lambda: intent.canonical_agent(text)
    yield "_canonical_agent", lambda: intent._canonical_agent(text)
    yield "_closest_clis", lambda: intent._closest_clis(_first_word(text))
    yield "_fleet_brief_search", lambda: intent._fleet_brief_search(text)
    yield "_fleet_brief_search_5", lambda: intent._fleet_brief_search(text, 5)
    yield "_fleet_brief_search_5_20", lambda: intent._fleet_brief_search(text, 5, 20)
    yield "_COORDINATION_RE", lambda: intent._COORDINATION_RE.match(text)
    yield "_TRAILING_NEGATION_RE", lambda: intent._TRAILING_NEGATION_RE.fullmatch(text)
    yield (
        "_QUESTION_DISCOURSE_PREFIX_RE",
        lambda: intent._QUESTION_DISCOURSE_PREFIX_RE.sub("", text),
    )
    yield "_GROUP_TASK_TRIM_RE", lambda: intent._GROUP_TASK_TRIM_RE.sub("", text)


def compute_case(text: str) -> dict[str, Any]:
    """The recorded answers for ``text``; a raised exception is an answer too."""
    out: dict[str, Any] = {}
    for label, call in _calls(text):
        try:
            value = _plain(call())
        except Exception as exc:  # noqa: BLE001 - a raised error is recorded as the answer
            value = {"raises": type(exc).__name__}
        if value is None or value is False or value == [] or value == {} or value == "":
            continue
        if value == text:
            value = "=same as the input"
        out[label] = value
    return out


def load_inputs() -> list[str]:
    return json.loads(INPUTS.read_text(encoding="utf-8"))


def _state_steps() -> Iterator[tuple[str, Callable[[], Any]]]:
    probes = (
        "open five warpdrive terminals",
        "Öffne zwei Warpdrive Terminals",  # i18n-allow: spoken input under test
        "open two claudes and a warpdrive",
        "tell warpdrive to run the tests",
    )

    def ask() -> dict[str, Any]:
        return {
            probe: _plain(
                {
                    "spawn": intent.detect_spawn(probe),
                    "canonical": intent.canonical_agent("warpdrive"),
                    "unsupported": intent._canonical_agent("Warpdrive"),
                }
            )
            for probe in probes
        }

    added: list[Any] = []
    yield "before_any_custom_cli", ask
    yield "refresh_with_nothing_changed", lambda: (intent.refresh_agent_patterns(), ask())[1]
    yield (
        "after_adding",
        lambda: (
            added.append(custom_clis.create_custom_cli("Warpdrive", "warpdrive --tui")),
            registry.refresh_custom_agents(),
            ask(),
        )[2],
    )
    yield (
        "refresh_twice_when_unchanged",
        lambda: (
            intent.refresh_agent_patterns(),
            intent.refresh_agent_patterns(),
            ask(),
        )[2],
    )
    yield (
        "after_removing",
        lambda: (
            custom_clis.delete_custom_cli(added[0].id),
            registry.refresh_custom_agents(),
            ask(),
        )[2],
    )


def compute_state(root: Path) -> list[dict[str, Any]]:
    """The answers while a coding CLI is added and removed, in a store under ``root``."""
    with ExitStack() as stack:
        stack.enter_context(mock.patch.object(custom_clis, "workspace_clis_dir", lambda: root))
        stack.enter_context(
            mock.patch.object(custom_clis, "workspace_clis_path", lambda: root / "custom.json")
        )
        registry.refresh_custom_agents()
        try:
            steps = [{"step": label, "answers": step()} for label, step in _state_steps()]
        finally:
            for path in root.glob("*"):
                if path.is_file():
                    path.unlink()
    # The store is out of reach again; rebuild the registry without it.
    registry.refresh_custom_agents()
    return steps


def expected_lines(root: Path) -> list[str]:
    lines = [
        json.dumps({"text": text, "r": compute_case(text)}, ensure_ascii=False, sort_keys=True)
        for text in load_inputs()
    ]
    for item in compute_state(root):
        lines.append(json.dumps({"state": item["step"], "r": item["answers"]}, ensure_ascii=False))
    return lines


def write_expected(root: Path) -> None:
    EXPECTED.write_text("\n".join(expected_lines(root)) + "\n", encoding="utf-8", newline="\n")


def test_every_answer_is_the_recorded_one(tmp_path: Path) -> None:
    recorded = EXPECTED.read_text(encoding="utf-8").splitlines()
    now = expected_lines(tmp_path / "clis")
    assert len(now) == len(recorded)
    wrong = [i for i, (a, b) in enumerate(zip(now, recorded, strict=True)) if a != b]
    assert not wrong, [(now[i], recorded[i]) for i in wrong[:3]]


def test_a_repeat_call_gives_the_same_answer() -> None:
    texts = load_inputs()[::9]
    first = [compute_case(t) for t in texts]
    assert [compute_case(t) for t in texts] == first


def test_calls_at_the_same_time_give_the_same_answers() -> None:
    texts = load_inputs()[::9]
    alone = [compute_case(t) for t in texts]
    with ThreadPoolExecutor(max_workers=8) as pool:
        together = list(pool.map(compute_case, texts))
    assert together == alone


def test_the_corpus_covers_every_locale_and_every_kind_of_request() -> None:
    answered: dict[str, int] = {}
    for line in EXPECTED.read_text(encoding="utf-8").splitlines():
        for label in json.loads(line)["r"]:
            answered[label] = answered.get(label, 0) + 1
    for label in (
        "detect_all",
        "detect_spawn",
        "detect_close_fleet",
        "wants_split",
        "distributes_tasks",
        "reports_undelivered",
        "references_recent_fleet",
        "spawn_instruction",
        "spawn_group_tasks",
        "owns_turn_names",
    ):
        assert answered.get(label, 0) >= 5, label
