"""Google Colab on the subscriptions page: what the CLI prints becomes numbers."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.clis import colab, shared
from dodaios.ui.web import colab_routes

# As google-colab-cli 0.8.1 prints them.
USAGE = "Current balance: 1874.25 compute units\nUsage rate: 1.19/hr\nActive assignments: 2\n"
SESSIONS = (
    "[trainer] gpu-t4-s-1abc | Hardware: T4 | Shape: Standard | Variant: GPU\n"
    "[?] m-s-2def | Hardware: CPU | Shape: Standard | Variant: DEFAULT\n"
)
WANTS_LOGIN = "\nTo authorize colab-cli, visit this URL in any browser:\n\n  https://accounts…\n"


@pytest.fixture
def cli(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Answers per subcommand, and every command that was run."""
    state: dict[str, Any] = {
        "usage": (0, USAGE, ""), "sessions": (0, SESSIONS, ""), "stop": (0, "", ""), "ran": [],
    }

    async def run(_path: str, *argv: str) -> tuple[int, str, str]:
        state["ran"].append(argv)
        return state[argv[0]]

    monkeypatch.setattr(colab, "_run", run)
    monkeypatch.setattr(colab, "supported", lambda: True)
    monkeypatch.setattr(colab, "binary", lambda: "/bin/colab")
    monkeypatch.setattr(shared, "_active_registry", None)
    return state


async def test_ready_reads_units_and_machines(cli: dict[str, Any]) -> None:
    assert await colab.status() == {
        "state": "ready",
        "balance": 1874.25,
        "hourly": 1.19,
        "machines": [
            {"name": "trainer", "endpoint": "gpu-t4-s-1abc", "hardware": "T4"},
            {"name": "?", "endpoint": "m-s-2def", "hardware": "CPU"},
        ],
    }


async def test_nothing_running_is_an_empty_list(cli: dict[str, Any]) -> None:
    cli["sessions"] = (0, "[colab] No active sessions found on server.\n", "")
    assert (await colab.status())["machines"] == []


async def test_an_unreadable_machine_list_is_not_reported_as_empty(cli: dict[str, Any]) -> None:
    cli["sessions"] = (1, "", "boom")
    result = await colab.status()
    assert result["balance"] == 1874.25
    assert result["machines"] is None


async def test_missing_login_and_failure_are_told_apart(cli: dict[str, Any]) -> None:
    cli["usage"] = (1, "Enter the authorization code: ", WANTS_LOGIN)
    assert (await colab.status())["state"] == "signed_out"
    cli["usage"] = (1, "", "[colab] Warning: failed to fetch compute-unit info: 503")
    assert (await colab.status())["state"] == "error"


async def test_windows_never_starts_the_cli(
    cli: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(colab, "supported", lambda: False)
    assert (await colab.status())["state"] == "unsupported"
    assert cli["ran"] == []


async def test_stop_names_the_machine_by_its_endpoint(cli: dict[str, Any]) -> None:
    await colab.stop("gpu-t4-s-1abc")
    assert cli["ran"] == [("stop", "-s", "gpu-t4-s-1abc")]


@pytest.mark.parametrize("endpoint", ["--all", "a b", ""])
async def test_stop_refuses_what_is_no_endpoint(cli: dict[str, Any], endpoint: str) -> None:
    with pytest.raises(colab.ColabError):
        await colab.stop(endpoint)
    assert cli["ran"] == []


async def test_stop_reports_a_refusal(cli: dict[str, Any]) -> None:
    cli["stop"] = (1, "", "[colab] Session not found.")
    with pytest.raises(colab.ColabError):
        await colab.stop("gpu-t4-s-1abc")


@pytest.mark.parametrize(("done", "state"), [(False, "installing"), (True, "install_failed")])
async def test_the_page_follows_the_install(
    cli: dict[str, Any], monkeypatch: pytest.MonkeyPatch, done: bool, state: str
) -> None:
    monkeypatch.setattr(colab, "binary", lambda: None)
    installer = SimpleNamespace(latest_for=lambda _name: SimpleNamespace(done=done))
    monkeypatch.setattr(
        colab_routes, "get_active_registry", lambda: SimpleNamespace(installer=lambda: installer)
    )
    assert (await colab_routes.colab_status())["state"] == state
