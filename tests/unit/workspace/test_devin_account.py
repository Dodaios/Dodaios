"""Reading the Devin sign-in and its models from what the CLI prints.

The texts copy the shape of CLI 3000.15.14's output with invented values.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from dodaios import agent_accounts, agent_login_flow
from dodaios.workspace import devin_cli, launch_picks

_SIGNED_IN = """Logged in (via Devin).

Credentials:
  File:              /home/someone/.config/devin/credentials.toml
  Devin webapp:      https://app.devin.ai

User:
  Name:              Ada Example
  Email:             ada@example.invalid
  User ID:           user-123

Account:
  Tier:              Devin Pro
  Plan:              Pro

Team settings:
  Allowed models:    3 explicitly allowed
"""

_MODELS = {
    "families": [
        {
            "family_label": "SWE-2",
            "family_uid": "swe-2",
            "slug": "swe-2",
            "aliases": ["swe"],
            "variants": [
                {"model_uid": "swe-2-high", "label": "SWE-2 High"},
                {"model_uid": "swe-2-max", "label": "SWE-2 Max"},
            ],
        },
        {
            "family_label": "Adaptive",
            "family_uid": "Adaptive",
            "slug": "adaptive",
            "aliases": [],
            "variants": [{"model_uid": "adaptive", "label": "Adaptive"}],
        },
    ]
}


class _Cli:
    """Stands in for the one subprocess seam of the Devin module."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, answers: dict[str, str | None]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, ...]] = []
        monkeypatch.setattr(devin_cli, "_run", self)
        devin_cli.forget_cached_answers()

    def __call__(self, *arguments: str) -> str | None:
        self.calls.append(arguments)
        return self.answers.get(arguments[0])


def test_the_signed_in_account_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = _Cli(monkeypatch, {"auth": _SIGNED_IN})

    account = devin_cli.auth_status()

    assert account == devin_cli.DevinAccount(
        signed_in=True, name="Ada Example", email="ada@example.invalid", tier="Devin Pro"
    )
    assert cli.calls == [("auth", "status")]
    assert devin_cli.auth_status() == account
    assert len(cli.calls) == 1, "a fresh answer is reused"


@pytest.mark.parametrize(
    ("printed", "expected"),
    [
        ("Not logged in. Run `devin auth login`.", False),
        ("Error: could not reach the server", None),
        ("", None),
        (None, None),
    ],
)
def test_only_a_clear_answer_counts_as_signed_out(
    monkeypatch: pytest.MonkeyPatch, printed: str | None, expected: bool | None
) -> None:
    _Cli(monkeypatch, {"auth": printed})

    account = devin_cli.auth_status()

    assert (None if account is None else account.signed_in) is expected


def test_the_account_list_names_who_is_signed_in(monkeypatch: pytest.MonkeyPatch) -> None:
    _Cli(monkeypatch, {"auth": _SIGNED_IN})

    snapshot = agent_accounts.describe(agent_accounts.active_account("devin"))

    assert snapshot.connected is True
    assert snapshot.email == "ada@example.invalid"
    assert "Ada Example" in snapshot.message and "Devin Pro" in snapshot.message


@pytest.mark.parametrize("printed", ["Not logged in.", None])
def test_without_a_confirmed_sign_in_the_account_is_not_connected(
    monkeypatch: pytest.MonkeyPatch, printed: str | None
) -> None:
    _Cli(monkeypatch, {"auth": printed})

    snapshot = agent_accounts.describe(agent_accounts.active_account("devin"))

    assert snapshot.connected is False


@pytest.mark.parametrize("headless", [False, True])
def test_signing_in_runs_the_clis_login_and_never_opens_a_server_browser(
    monkeypatch: pytest.MonkeyPatch, headless: bool
) -> None:
    monkeypatch.setattr(devin_cli, "resolve_devin_binary", lambda: "/opt/devin/devin")
    monkeypatch.setattr(devin_cli, "has_no_screen", lambda: headless)
    monkeypatch.setattr("shutil.which", lambda _name: None)

    argv, _title = agent_accounts.login_command(agent_accounts.active_account("devin"))

    manual = ["--force-manual-token-flow"] if headless else []
    assert argv == ["/opt/devin/devin", "auth", "login", "--process-model", "in-process", *manual]


def test_a_pasted_token_never_comes_back_in_the_sign_in_view(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    written: list[str] = []
    flow = agent_login_flow._Flow(flow_id="flow-1", account=agent_accounts.active_account("devin"))
    flow.handle = type("Handle", (), {"write": lambda _self, text: written.append(text)})()
    monkeypatch.setitem(agent_login_flow._REGISTRY, flow.flow_id, flow)
    agent_login_flow._ingest(flow, "Open https://app.devin.ai/auth/cli?x=1 then\nPaste token: ")
    assert flow.to_dict()["code_expected"] is True

    agent_login_flow.submit_code(flow.flow_id, "tok-very-secret")
    agent_login_flow._ingest(flow, "tok-very-secret\r\nSigned in? tok-very-")
    agent_login_flow._ingest(flow, "secret\r\n")

    assert written == ["tok-very-secret\r"]
    assert "tok-very" not in json.dumps(flow.to_dict())


def test_the_picker_lists_the_accounts_model_families(monkeypatch: pytest.MonkeyPatch) -> None:
    cli = _Cli(monkeypatch, {"models": json.dumps(_MODELS)})

    rows = devin_cli.read_devin_models()

    assert rows == [{"id": "swe-2", "label": "SWE-2"}, {"id": "adaptive", "label": "Adaptive"}]
    assert cli.calls == [("models", "list", "--format", "json")]
    names = devin_cli.model_family_names("swe-2")
    assert {"swe-2", "swe-2-high", "swe-2-max", "SWE-2 High"} <= names


@pytest.mark.parametrize("printed", [None, "", "not json", '{"families": 3}'])
def test_an_unreadable_model_list_offers_nothing_rather_than_guessing(
    monkeypatch: pytest.MonkeyPatch, printed: str | None
) -> None:
    _Cli(monkeypatch, {"models": printed})

    assert devin_cli.read_devin_models() == []
    assert devin_cli.model_family_names("swe-2") == {"swe-2"}


async def test_the_shared_model_reader_serves_the_local_entry_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _Cli(monkeypatch, {"models": json.dumps(_MODELS)})
    monkeypatch.setattr(launch_picks, "_installed", lambda runner: runner == "devin-cli")
    launch_picks._BACKGROUND_READS.clear()

    lists: dict[str, Any] = await launch_picks.live_models()

    assert [row["id"] for row in lists["devin-cli"]] == ["swe-2", "adaptive"]
    assert "devin-cloud-cli" not in lists


def test_the_windows_data_directory_is_the_one_the_cli_writes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    monkeypatch.setattr(devin_cli.sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path))

    assert devin_cli.native_devin_data_dir() == tmp_path / "devin"


def test_changing_a_shared_login_cannot_succeed_on_the_old_cached_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = agent_login_flow._Flow(
        flow_id="flow-1",
        account=agent_accounts.active_account("devin"),
        initial_devin_identity=("Old", "old@example.test"),
    )
    answers = iter([
        devin_cli.DevinAccount(True, name="Old", email="old@example.test"),
        devin_cli.DevinAccount(True, name="New", email="new@example.test"),
    ])
    cleared: list[bool] = []
    monkeypatch.setattr(devin_cli, "forget_cached_answers", lambda: cleared.append(True))
    monkeypatch.setattr(devin_cli, "auth_status", lambda: next(answers))

    assert agent_login_flow._connected_for_flow(flow) is False
    assert agent_login_flow._connected_for_flow(flow) is True
    assert len(cleared) == 2
