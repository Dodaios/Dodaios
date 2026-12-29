"""Unit tests for the mutation safety gate (dodaios.cli_ctl.safety).

Model: reads and reversible mutations proceed without friction; only destructive
requests (DELETE + denylist, or an explicit dangerous=True) require --yes.
"""
from __future__ import annotations

import pytest
import typer
from typer.testing import CliRunner

from dodaios.cli_ctl import safety
from dodaios.cli_ctl.__main__ import app


def test_is_mutating():
    assert not safety.is_mutating("GET")
    for m in ("POST", "PUT", "PATCH", "DELETE", "post"):
        assert safety.is_mutating(m)


def test_is_dangerous_heuristic():
    assert safety.is_dangerous("DELETE", "/api/tasks/1")
    assert safety.is_dangerous("POST", "/api/missions/x/dispatch")
    assert safety.is_dangerous("POST", "/api/settings/restart-app")
    assert safety.is_dangerous("POST", "/api/contacts/x/call")
    assert not safety.is_dangerous("POST", "/api/voice/call")
    assert not safety.is_dangerous("POST", "/api/integrations/callbacks")
    assert not safety.is_dangerous("POST", "/api/tasks")
    assert not safety.is_dangerous("GET", "/api/missions")


def test_get_never_gated():
    assert safety.gate_request("GET", "/api/missions") is True


def test_reversible_mutation_proceeds_without_yes():
    # A non-dangerous POST is agent-first: it just runs (server-audited).
    assert safety.gate_request("POST", "/api/tasks") is True


def test_dry_run_prints_and_blocks(capsys):
    assert safety.gate_request("POST", "/api/tasks", body={"a": 1}, dry_run=True) is False
    out = capsys.readouterr().out
    assert "dry_run" in out or "POST" in out


def test_dangerous_requires_yes():
    with pytest.raises(typer.Exit) as exc:
        safety.gate_request("DELETE", "/api/tasks/1")
    assert exc.value.exit_code == 1


def test_dangerous_with_yes_proceeds():
    assert safety.gate_request("DELETE", "/api/tasks/1", assume_yes=True) is True


def test_dangerous_env_yes(monkeypatch):
    monkeypatch.setenv("JARVIS_CLI_ASSUME_YES", "1")
    assert safety.gate_request("DELETE", "/api/tasks/1") is True


def test_explicit_dangerous_override_true():
    # A plain path forced dangerous (e.g. config set) needs --yes.
    with pytest.raises(typer.Exit):
        safety.gate_request("PUT", "/api/control/config", dangerous=True)
    assert (
        safety.gate_request(
            "PUT", "/api/control/config", dangerous=True, assume_yes=True
        )
        is True
    )


def test_explicit_dangerous_override_false():
    # A heuristically-dangerous path forced safe (reversible) proceeds.
    assert safety.gate_request("POST", "/api/missions/x/dispatch", dangerous=False) is True


@pytest.mark.parametrize("dangerous", [None, False])
@pytest.mark.parametrize("path", ["/api/missions/ki%6cl/w", "/api/%73ecrets/openai"])
def test_an_encoded_marker_still_needs_yes(path, dangerous):
    with pytest.raises(typer.Exit):
        safety.gate_request("POST", path, dangerous=dangerous)


def test_a_preview_hides_a_credential(capsys):
    body = {"token": "ghp_CANARY", "extra": [{"api_key": "CANARY2"}], "name": "gh"}
    safety.gate_request("POST", "/api/x", body=body, dry_run=True, as_json=True)
    shown = capsys.readouterr().out
    assert "CANARY" not in shown and "gh" in shown


@pytest.mark.parametrize(
    "args",
    [
        ["sessions", "resume", "../missions", "M1/cancel?"],
        ["skills", "enable", "../missions/ki%6cl/W1?"],
        ["local-models", "options", "clear", "../../../../contacts/alice?"],
        ["local-models", "options", "clear", "../../../../%73ecrets/openai?"],
        ["ide", "rename-terminal", "..", "x"],
    ],
)
def test_an_id_cannot_leave_its_route(capture_api, args):
    assert CliRunner().invoke(app, args).exit_code != 0
    assert capture_api["calls"] == []


def test_a_question_mark_in_an_id_is_part_of_the_id(capture_api):
    assert CliRunner().invoke(app, ["skills", "disable", "What now?"]).exit_code == 0
    assert [c["path"] for c in capture_api["calls"]] == ["/api/skills/What now?/disable"]
