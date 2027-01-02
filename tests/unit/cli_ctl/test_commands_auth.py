import json

import pytest
from typer.testing import CliRunner

from dodaios.cli_ctl import config, doctor
from dodaios.cli_ctl.__main__ import app

runner = CliRunner()


def test_version_runs_without_server():
    res = runner.invoke(app, ["version"])
    assert res.exit_code == 0
    assert "dodaiosctl" in res.stdout
    # The earlier name still runs it, and is the name it answers with.
    res = runner.invoke(app, ["version"], prog_name="jarvisctl")
    assert res.exit_code == 0
    assert res.stdout.startswith("jarvisctl ")


def test_login_stores_key_after_successful_probe(mock_api):
    mock_api[("GET", "/api/control/auth/probe")] = (200, {"ok": True})
    res = runner.invoke(
        app, ["auth", "login", "--url", "http://h:1", "--key", "jctl_x"]
    )
    assert res.exit_code == 0
    assert config.resolve_profile() == config.Profile("http://h:1", "jctl_x")


def test_login_never_shows_the_credentials_in_the_address(mock_api):
    mock_api[("GET", "/api/control/auth/probe")] = (200, {"ok": True})
    url = "http://user:made-up-pw@h:1"
    res = runner.invoke(app, ["auth", "login", "--url", url, "--key", "jctl_x"])
    assert res.exit_code == 0 and "http://h:1" in res.output
    assert "made-up-pw" not in res.output


@pytest.mark.parametrize(
    "url",
    [
        "bob:made-up-pw@127.0.0.1:1",
        "//bob:made-up-pw@127.0.0.1:1",
        "http:/bob:made-up-pw@127.0.0.1:1",
        "http://bob:made-up-pw/x@127.0.0.1:1",
        "http://bob:made-up-pw?x@127.0.0.1:1",
    ],
)
def test_what_is_no_address_is_refused_and_not_repeated(monkeypatch, url):
    monkeypatch.setenv("COLUMNS", "300")
    for command in (
        ["--url", url, "tasks", "list"],
        ["auth", "status", "--url", url],
        ["auth", "login", "--url", url, "--key", "jctl_x"],
    ):
        res = runner.invoke(app, command)
        assert res.exit_code == 2 and "server address is not valid" in res.output
        assert "made-up-pw" not in res.output + repr(res.exception)
    # The same text pinned as the default does not break the diagnosis of another server.
    monkeypatch.setenv("JARVISCTL_BASE_URL", url)
    assert "made-up-pw" not in doctor.unreachable_message("http://127.0.0.1:1")


def test_login_rejects_bad_key(mock_api):
    mock_api[("GET", "/api/control/auth/probe")] = (401, {"detail": "bad"})
    res = runner.invoke(
        app, ["auth", "login", "--url", "http://h:1", "--key", "wrong"]
    )
    assert res.exit_code == 1


def test_login_reads_key_from_stdin(mock_api):
    """`--key -` reads the key from stdin so it never lands in shell history."""
    mock_api[("GET", "/api/control/auth/probe")] = (200, {"ok": True})
    res = runner.invoke(
        app, ["auth", "login", "--url", "http://h:1", "--key", "-"],
        input="jctl_stdin\n",
    )
    assert res.exit_code == 0
    assert config.resolve_profile() == config.Profile("http://h:1", "jctl_stdin")


def test_login_prompts_when_key_omitted(mock_api):
    """Omitting --key prompts (hidden) instead of requiring an inline value."""
    mock_api[("GET", "/api/control/auth/probe")] = (200, {"ok": True})
    res = runner.invoke(
        app, ["auth", "login", "--url", "http://h:1"], input="jctl_prompted\n"
    )
    assert res.exit_code == 0
    assert config.resolve_profile() == config.Profile("http://h:1", "jctl_prompted")


def test_status_reports_reachability(mock_api):
    mock_api[("GET", "/api/control/auth/probe")] = (200, {"ok": True})
    res = runner.invoke(
        app, ["--json", "auth", "status", "--url", "http://h:1", "--key", "jctl_x"]
    )
    assert res.exit_code == 0
    assert json.loads(res.stdout)["reachable"] is True
