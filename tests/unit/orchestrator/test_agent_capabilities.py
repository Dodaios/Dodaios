from __future__ import annotations

from dodaios.agent_chat.runner_cli import plans
from dodaios.agent_runtimes import RUNNER_RUNTIMES
from dodaios.orchestrator.agent_capabilities import (
    list_runner_capabilities,
    missing_capabilities,
)


def test_lists_cli_and_acp_runners_from_the_shared_registries() -> None:
    rows = list_runner_capabilities()
    names = [row.runner for row in rows]
    expected = set(plans.CLI_RUNNERS) | set(RUNNER_RUNTIMES)
    assert set(names) == expected
    assert len(names) == len(set(names))
    assert all(row.available is None for row in rows)


def test_unavailable_runner_is_reported_without_fake_success(monkeypatch) -> None:
    from dodaios.agent_chat.runner_cli import base

    monkeypatch.setattr(base, "cli_installed", lambda runner: False)
    rows = list_runner_capabilities(probe=True)
    row = next(item for item in rows if item.runner == "codex-cli")
    assert row.available is False
    assert row.reason


def test_registered_chat_runners_are_not_misreported_as_mission_workers() -> None:
    rows = {row.runner: row for row in list_runner_capabilities()}
    assert rows["codex-cli"].mode == "mission_worker"
    assert rows["agy-cli"].mode == "mission_worker"
    assert rows["opencode-cli"].mode == "chat_only"
    assert rows["hermes-cli"].mode == "chat_only"
    assert rows["opencode-cli"].reason
    assert rows["hermes-cli"].reason


def test_listing_does_not_start_runtime_or_read_credentials(monkeypatch) -> None:
    from dodaios.agent_chat.runner_cli import base
    from dodaios.agent_runtimes import _DRIVERS

    monkeypatch.setattr(base, "cli_installed", lambda _runner: True)
    before = dict(_DRIVERS)
    list_runner_capabilities()
    assert dict(_DRIVERS) == before


def test_registered_direct_worker_aliases_report_mission_support(monkeypatch) -> None:
    from dodaios.agent_chat.runner_cli import base
    from dodaios.core.worker_provider_slugs import GROK_BUILD_SUBAGENT_SLUGS

    runners = plans.CLI_RUNNERS.intersection(GROK_BUILD_SUBAGENT_SLUGS)
    assert runners
    for installed in (None, True, False):
        monkeypatch.setattr(base, "cli_installed", lambda _runner: installed)
        rows = {
            row.runner: row
            for row in list_runner_capabilities(probe=installed is not None)
        }
        for runner in runners:
            assert rows[runner].mode == "mission_worker"
            assert rows[runner].available is installed
            assert bool(rows[runner].reason) is (installed is False)


def test_capability_mismatch_is_reported_deterministically() -> None:
    assert missing_capabilities(
        ("drive/search", "calendar/read"),
        ("drive/search",),
    ) == ("calendar/read",)
    assert missing_capabilities(("chat",), ("chat",)) == ()
