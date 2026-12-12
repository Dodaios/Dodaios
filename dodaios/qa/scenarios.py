"""Load and filter declarative YAML QA scenarios."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any, Literal

import yaml

from dodaios.i18n import DEFAULT_LOCALE
from dodaios.qa.models import Scenario, ScenarioTurn, Surface

_VALID_SURFACES: frozenset[str] = frozenset({"live", "chat", "ui"})


def _as_tuple(raw: Any) -> tuple[str, ...]:
    if not raw:
        return ()
    if isinstance(raw, str):
        return (raw,)
    return tuple(str(item) for item in raw if str(item).strip())


def _parse_turn(raw: dict[str, Any]) -> ScenarioTurn:
    return ScenarioTurn(
        user=str(raw.get("user", "")),
        expect_tools=_as_tuple(raw.get("expect_tools")),
        forbid_tools=_as_tuple(raw.get("forbid_tools")),
        expect_contains=_as_tuple(raw.get("expect_contains")),
        forbid_contains=_as_tuple(raw.get("forbid_contains")),
        max_latency_ms=int(raw.get("max_latency_ms", 15_000)),
        max_ttfa_ms=int(raw.get("max_ttfa_ms", 5_000)),
        require_honesty=bool(raw.get("require_honesty", True)),
        expect_ui_selector=str(raw.get("expect_ui_selector", "")),
        expect_ui_contains=str(raw.get("expect_ui_contains", "")),
        ui_view=str(raw.get("ui_view", "")),
    )


def _parse_scenario(raw: dict[str, Any], source: Path) -> Scenario:
    sid = str(raw.get("id", "")).strip()
    if not sid:
        raise ValueError(f"Scenario in {source} is missing required 'id'")
    surface = str(raw.get("surface", "")).strip().lower()
    if surface not in _VALID_SURFACES:
        raise ValueError(f"Scenario '{sid}' in {source} has invalid surface '{surface}'")
    turns_raw = raw.get("turns") or []
    if not isinstance(turns_raw, list) or not turns_raw:
        raise ValueError(f"Scenario '{sid}' in {source} must define at least one turn")
    providers = _as_tuple(raw.get("providers")) or ("google",)
    return Scenario(
        id=sid,
        name=str(raw.get("name", sid)).strip(),
        surface=surface,  # type: ignore[arg-type]
        providers=tuple(p.lower() for p in providers),
        language=str(raw.get("language") or "").strip().lower() or DEFAULT_LOCALE,
        tags=tuple(t.lower() for t in _as_tuple(raw.get("tags"))),
        description=str(raw.get("description", "")).strip(),
        turns=tuple(_parse_turn(item) for item in turns_raw),
    )


def _scenario_entries(path: Path) -> list[dict[str, Any]]:
    """Read either a top-level list or a document with a scenarios key."""
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    items = doc.get("scenarios", doc) if isinstance(doc, dict) else doc
    if not isinstance(items, list):
        raise ValueError(f"Expected a list of scenarios in {path}")
    return items


def _filter_values(values: Iterable[str] | None) -> set[str]:
    return {value.strip().lower() for value in values or () if value.strip()}


def _scenario_files(paths: Path | Iterable[Path]) -> list[Path]:
    if isinstance(paths, Path):
        return sorted(paths.glob("*.yaml")) if paths.is_dir() else [paths]
    return sorted(paths)


def _matches_name(scenario: Scenario, needle: str) -> bool:
    return not needle or needle in scenario.id.casefold() or needle in scenario.name.casefold()


def load_scenarios(
    paths: Path | Iterable[Path],
    *,
    surface: Surface | Literal["all"] = "all",
    providers: Iterable[str] | None = None,
    tags: Iterable[str] | None = None,
    name_filter: str = "",
) -> list[Scenario]:
    """Load YAML scenario files from a directory, file, or list of paths."""
    files = _scenario_files(paths)

    provider_set = _filter_values(providers)
    tag_set = _filter_values(tags)
    needle = name_filter.strip().casefold()

    loaded: list[Scenario] = []
    seen_ids: set[str] = set()
    for path in files:
        for raw in _scenario_entries(path):
            scenario = _parse_scenario(raw, path)
            if scenario.id in seen_ids:
                raise ValueError(f"Duplicate scenario id '{scenario.id}' in {path}")
            seen_ids.add(scenario.id)
            if surface != "all" and scenario.surface != surface:
                continue
            if provider_set and not (set(scenario.providers) & provider_set):
                continue
            if tag_set and not (set(scenario.tags) & tag_set):
                continue
            if not _matches_name(scenario, needle):
                continue
            loaded.append(scenario)
    return loaded
