"""Antigravity's plan limits: the table, the guarded run and the background reading."""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.google_cli import auth_service, usage

#: Printed by a real ``agy -p /usage`` (1.5.21, Windows, 2026-12-01).
REAL_TABLE = (
    "Gemini Models\tWeekly Limit Remaining\t100%\t2026-12-08T09:24:50Z\n"
    "Gemini Models\tFive Hour Limit Remaining\t99%\t2026-12-01T14:24:50Z\n"
    "Claude and GPT models\tWeekly Limit Remaining\t78%\t2026-12-07T23:55:53Z\n"
    "Claude and GPT models\tFive Hour Limit Remaining\t100%\t1970-01-01T00:00:00Z\n"
)
#: 2026-12-01T10:00:00Z
NOW = 1796119200.0


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No test starts a real agy or touches the real data folder."""
    usage.reset()
    usage._versions.clear()
    monkeypatch.setattr(usage, "_usage_home_root", lambda: str(tmp_path / "usage-home"))
    monkeypatch.setenv("GEMINI_HOME", str(tmp_path / "gemini"))


def _wait_until_idle() -> None:
    deadline = time.monotonic() + 5
    while usage._state.running and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not usage._state.running


# ------------------------------------------------------------------ the table


def test_windows_show_what_is_used_and_split_the_groups() -> None:
    windows = usage.windows_from_table(REAL_TABLE, now=NOW)
    found = {(w.kind, w.scope_label or w.raw_label): w for w in windows}
    assert found[("weekly", None)].percent == 0.0
    assert found[("session", None)].percent == pytest.approx(1.0)
    assert found[("session", None)].window_minutes == 300
    assert found[("weekly_scoped", "Claude and GPT models")].percent == pytest.approx(22.0)
    assert ("other", "Claude and GPT models · 5 h") in found


def test_a_reset_time_of_1970_is_no_reset_time() -> None:
    windows = usage.windows_from_table(REAL_TABLE, now=NOW)
    assert next(w for w in windows if w.kind == "other").resets_at is None
    assert next(w for w in windows if w.kind == "weekly").resets_at == "2026-12-08T09:24:50Z"


def test_a_percentage_stays_between_0_and_100() -> None:
    table = "Gemini Models\tWeekly Limit Remaining\t104%\t2026-12-08T09:24:50Z\n"
    (window,) = usage.windows_from_table(table, now=NOW)
    assert window.percent == 0.0


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Please sign in\nusage: agy [flags]\n",
        "a\tb\tnot-a-percent\tc\n",
        "Gemini Models\tMonthly Limit Remaining\t50%\t2026-12-08T09:24:50Z\n",
    ],
)
def test_text_this_build_cannot_read_gives_no_limits(text: str) -> None:
    assert usage.windows_from_table(text, now=NOW) == ()


# ------------------------------------------------------------------- the run


def _agy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, version: str | None) -> list[dict]:
    """A fake installed agy; returns the runs it was asked for."""
    binary = tmp_path / "agy.exe"
    binary.write_bytes(b"agy")
    calls: list[dict] = []

    def run(argv: list[str], *, env: dict[str, str], cwd: str, timeout_s: float) -> str | None:
        calls.append({"args": argv[1:], "env": env, "cwd": cwd})
        return version if argv[1:] == ["--version"] else REAL_TABLE

    monkeypatch.setattr(usage, "native_agy", lambda: str(binary))
    monkeypatch.setattr(usage, "_run", run)
    return calls


@pytest.mark.parametrize("version", ["1.0.8", "1.1.10", "nonsense", None])
def test_an_agy_that_would_start_a_model_turn_is_never_asked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, version: str | None
) -> None:
    calls = _agy(monkeypatch, tmp_path, version)
    windows, error = usage.read_windows()
    assert windows == () and error
    assert all(call["args"] == ["--version"] for call in calls)


def test_the_version_is_asked_once_per_installed_program(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls = _agy(monkeypatch, tmp_path, "1.1.11")
    assert usage.read_windows()[0]
    assert usage.read_windows()[0]
    assert [call["args"] for call in calls] == [["--version"], ["-p", "/usage"], ["-p", "/usage"]]


def test_agy_runs_in_its_own_home_and_folder_without_keys(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "must-not-be-passed-on")
    calls = _agy(monkeypatch, tmp_path, "1.5.21")
    usage.read_windows()
    root = str(tmp_path / "usage-home")
    assert len(calls) == 2
    for call in calls:
        assert call["env"]["USERPROFILE"] == call["env"]["HOME"] == root
        assert call["cwd"] == os.path.join(root, "work")
        assert not {"GEMINI_API_KEY", "GEMINI_HOME"} & set(call["env"])
    settings = Path(root, ".gemini", "settings.json").read_text(encoding="utf-8")
    # Without this choice agy waits forever; a model, hooks or servers do not belong here.
    assert settings == '{"security": {"auth": {"selectedType": "oauth-personal"}}}'


def test_without_an_isolated_home_agy_does_not_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls = _agy(monkeypatch, tmp_path, "1.5.21")
    monkeypatch.setattr(
        "dodaios.google_cli.isolated_home.ensure_isolated_home", lambda **_kwargs: None
    )
    assert usage.read_windows()[0] == ()
    assert calls == []


def test_a_batch_wrapper_on_path_is_never_used(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("dodaios.google_cli.resolver._default_agy_path", lambda: None)
    monkeypatch.setattr(usage.shutil, "which", lambda name: rf"C:\shim\{name}.cmd")
    assert usage.native_agy() is None


def test_the_installed_program_wins_over_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("dodaios.google_cli.resolver._default_agy_path", lambda: "/opt/agy")
    monkeypatch.setattr(usage.shutil, "which", lambda name: "/elsewhere/agy")
    assert usage.native_agy() == "/opt/agy"


def test_a_run_that_hangs_is_ended_with_everything_it_started(tmp_path: Path) -> None:
    psutil = pytest.importorskip("psutil")
    pid_file = tmp_path / "child.pid"
    child = "import time; time.sleep(60)"
    script = (
        "import pathlib, subprocess, sys, time\n"
        f"child = subprocess.Popen([sys.executable, '-c', {child!r}])\n"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(child.pid))\n"
        "time.sleep(60)\n"
    )
    out = usage._run(
        [sys.executable, "-c", script], env=dict(os.environ), cwd=str(tmp_path), timeout_s=5
    )
    assert out is None
    pid = int(pid_file.read_text())
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
                return
        except psutil.NoSuchProcess:
            return
        time.sleep(0.1)
    pytest.fail("a process started by the run is still alive")


def test_a_failed_run_gives_no_output(tmp_path: Path) -> None:
    env = dict(os.environ)
    argv = [sys.executable, "-c", "print('a table'); raise SystemExit(3)"]
    assert usage._run(argv, env=env, cwd=str(tmp_path), timeout_s=30) is None
    missing = [str(tmp_path / "missing")]
    assert usage._run(missing, env=env, cwd=str(tmp_path), timeout_s=30) is None


# --------------------------------------------------------- the shared reading


def test_nobody_waits_for_the_first_run(monkeypatch: pytest.MonkeyPatch) -> None:
    release = threading.Event()
    runs: list[int] = []

    def slow() -> tuple[tuple, str]:
        runs.append(1)
        release.wait(5)
        return usage.windows_from_table(REAL_TABLE, now=NOW), ""

    monkeypatch.setattr(usage, "read_windows", slow)
    started = time.monotonic()
    assert usage.reading() is None
    assert usage.reading(refresh=True) is None
    assert time.monotonic() - started < 1
    release.set()
    _wait_until_idle()
    found = usage.reading()
    assert found is not None and (found.status, found.source) == ("ok", "live")
    assert found.account_id == usage.ACCOUNT_ID and len(found.windows) == 4
    assert len(runs) == 1


def test_a_failure_is_not_tried_again_on_every_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    runs: list[int] = []

    def fail() -> tuple[tuple, str]:
        runs.append(1)
        return (), "Update Antigravity"

    monkeypatch.setattr(usage, "read_windows", fail)
    usage.reading()
    _wait_until_idle()
    for _ in range(5):
        found = usage.reading(refresh=True)
        assert found is not None and found.status == "unavailable"
        assert found.message == "Update Antigravity"
    assert len(runs) == 1
    # The Refresh button may ask again after a short pause; a poll may not.
    usage._state.started = time.monotonic() - usage.FORCED_GAP_S - 1
    usage.reading()
    _wait_until_idle()
    assert len(runs) == 1
    usage.reading(refresh=True)
    _wait_until_idle()
    assert len(runs) == 2


def test_the_first_failure_is_retried_soon_and_the_next_ones_later(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answers = iter(["", "", "", REAL_TABLE, ""])

    def read() -> tuple[tuple, str]:
        windows = usage.windows_from_table(next(answers), now=NOW)
        return windows, "" if windows else "busy"

    monkeypatch.setattr(usage, "read_windows", read)
    pauses: list[int] = []
    for _ in range(5):
        usage._state.started, usage._state.due = None, 0.0
        usage.reading()
        _wait_until_idle()
        pauses.append(round(usage._state.due - time.monotonic(), -1))
    assert pauses == [120, 900, 900, 300, 120]


def test_a_crash_while_reading_is_an_answer_not_a_dead_panel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def crash() -> tuple[tuple, str]:
        raise RuntimeError("boom")

    monkeypatch.setattr(usage, "read_windows", crash)
    usage.reading()
    _wait_until_idle()
    found = usage.reading()
    assert found is not None and found.status == "unavailable"


def test_an_older_answer_says_so_and_then_disappears(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        usage, "read_windows", lambda: (usage.windows_from_table(REAL_TABLE, now=NOW), "")
    )
    usage.reading()
    _wait_until_idle()
    usage._state.error = "failed since"
    usage._state.as_of = time.time() - 1200
    older = usage.reading()
    assert older is not None and (older.status, older.source) == ("ok", "cached")
    usage._state.as_of = time.time() - usage.MAX_AGE_S - 1
    gone = usage.reading()
    assert gone is not None and gone.status == "unavailable"


def test_a_run_from_before_a_sign_out_changes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    release = threading.Event()
    done = threading.Event()
    original = usage._refresh

    def tracked(state: object) -> None:
        original(state)  # type: ignore[arg-type]
        done.set()

    def slow() -> tuple[tuple, str]:
        release.wait(5)
        return usage.windows_from_table(REAL_TABLE, now=NOW), ""

    monkeypatch.setattr(usage, "_refresh", tracked)
    monkeypatch.setattr(usage, "read_windows", slow)
    usage.reading()
    usage.reset()
    release.set()
    assert done.wait(5)
    assert usage._state.windows == () and usage._state.started is None


# -------------------------------------------------------------------- the row


def test_a_gemini_cli_login_is_not_an_antigravity_login(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(auth_service, "_agy_keyring_login_present", lambda: False)
    monkeypatch.setattr(usage, "native_agy", lambda: "/opt/agy")
    home = tmp_path / "gemini"
    home.mkdir()
    (home / "oauth_creds.json").write_text("{}", encoding="utf-8")
    assert usage.seat() is None
    token = home / "antigravity-cli" / "antigravity-oauth-token"
    token.parent.mkdir()
    token.write_text("", encoding="utf-8")
    assert usage.seat() is None
    token.write_text("x", encoding="utf-8")
    seat = usage.seat()
    assert seat is not None and seat.connected and seat.email is None
    assert seat.account.id == usage.ACCOUNT_ID


@pytest.mark.parametrize(("platform", "expected"), [("win32", True), ("darwin", False)])
def test_only_windows_trusts_the_credential_store(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, platform: str, expected: bool
) -> None:
    # A redirected home hides the macOS login keychain from agy.
    monkeypatch.setattr(auth_service, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(auth_service, "_agy_keyring_login_present", lambda: True)
    assert auth_service.agy_login_present(tmp_path) is expected


def test_without_agy_there_is_no_row(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(usage, "native_agy", lambda: None)
    assert usage.seat() is None


# ----------------------------------------------------------------- the routes


def test_the_routes_list_the_row_and_say_when_it_is_still_loading(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from dodaios import agent_usage
    from dodaios.agent_accounts import AccountSnapshot, AgentAccount
    from dodaios.ui.web import agent_accounts_routes as routes

    account = AgentAccount(usage.ACCOUNT_ID, usage.PLATFORM, "Google", tmp_path, builtin=True)
    snapshot = AccountSnapshot(account, True, "subscription", "Signed in.")
    monkeypatch.setattr(usage, "seat", lambda: snapshot)
    monkeypatch.setattr(routes, "platforms", lambda: ())
    monkeypatch.setattr(routes.agent_accounts, "all_accounts", lambda: [])
    (group,) = routes._collect()["platforms"]
    assert group["display_name"] == "Antigravity"
    assert group["active_account"] == usage.ACCOUNT_ID

    monkeypatch.setattr(usage, "reading", lambda refresh=False: None)
    waiting = routes._usage(refresh=False)
    assert waiting["pending"] is True and waiting["accounts"] == []
    found = agent_usage.AccountUsage(usage.ACCOUNT_ID, usage.PLATFORM, "ok")
    monkeypatch.setattr(usage, "reading", lambda refresh=False: found)
    ready = routes._usage(refresh=False)
    assert ready["pending"] is False
    assert [row["account_id"] for row in ready["accounts"]] == [usage.ACCOUNT_ID]

    monkeypatch.setattr(usage, "seat", lambda: None)
    signed_out = routes._usage(refresh=False)
    assert signed_out["pending"] is False and signed_out["accounts"] == []
    assert routes._collect()["platforms"] == []


@pytest.mark.asyncio
async def test_the_row_has_no_resets_instead_of_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from dodaios.agent_accounts import AccountSnapshot, AgentAccount
    from dodaios.ui.web import agent_accounts_routes as routes

    account = AgentAccount(usage.ACCOUNT_ID, usage.PLATFORM, "Google", tmp_path, builtin=True)
    snapshot = AccountSnapshot(account, True, "subscription", "Signed in.")
    monkeypatch.setattr(usage, "seat", lambda: snapshot)
    answer = await routes.list_account_resets(usage.ACCOUNT_ID)
    assert answer["status"] == "unsupported" and answer["can_redeem"] is False


# ------------------------------------------------------------ usage --json


def test_windows_from_json_parses_buckets_skips_disabled_and_falls_back_to_response() -> None:
    import json

    payload = {
        "status": "SUCCESS",
        "response": REAL_TABLE,
        "command": {
            "name": "usage",
            "data": {
                "groups": [
                    {
                        "name": "Gemini Models",
                        "buckets": [
                            {
                                "id": "gemini-weekly",
                                "window": "weekly",
                                "remaining_fraction": 0.648,
                                "reset_time": "2026-12-08T09:24:50Z",
                            },
                            {
                                "id": "gemini-5h",
                                "window": "5h",
                                "remaining_fraction": 0.62,
                                "reset_time": "2026-12-01T14:24:50Z",
                            },
                        ],
                    },
                    {
                        "name": "Claude and GPT models",
                        "buckets": [
                            {
                                "id": "3p-weekly",
                                "window": "weekly",
                                "remaining_fraction": 0,
                                "reset_time": "2026-12-07T23:55:53Z",
                            },
                            {
                                "id": "3p-5h",
                                "window": "5h",
                                "disabled": True,
                                "remaining_fraction": 1,
                            },
                        ],
                    },
                ]
            },
        },
    }
    windows = usage.windows_from_json(json.dumps(payload), now=NOW)
    found = {(w.kind, w.scope_label or w.raw_label): w for w in windows}
    assert len(windows) == 3
    assert found[("weekly", None)].percent == pytest.approx(35.2)
    assert found[("session", None)].percent == pytest.approx(38.0)
    scoped = found[("weekly_scoped", "Claude and GPT models")]
    assert scoped.percent == 100.0 and scoped.severity == "critical"

    # Without structured groups, falls back to the embedded tab table.
    fallback = usage.windows_from_json(json.dumps({"response": REAL_TABLE}), now=NOW)
    assert len(fallback) == 4
    assert usage.windows_from_json("not-json", now=NOW) == ()


def test_read_windows_prefers_usage_json_on_1_6_and_falls_back_when_it_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import json

    binary = tmp_path / "agy.exe"
    binary.write_bytes(b"agy")
    monkeypatch.setattr(usage, "native_agy", lambda: str(binary))

    json_out = json.dumps(
        {
            "command": {
                "data": {
                    "groups": [
                        {
                            "name": "Gemini Models",
                            "buckets": [
                                {
                                    "window": "weekly",
                                    "remaining_fraction": 0.75,
                                    "reset_time": "2026-12-08T09:24:50Z",
                                }
                            ],
                        }
                    ]
                }
            }
        }
    )

    calls: list[list[str]] = []

    def ok_run(argv: list[str], **_kwargs) -> str | None:
        calls.append(argv[1:])
        return "1.6.4" if argv[1:] == ["--version"] else json_out

    monkeypatch.setattr(usage, "_run", ok_run)
    windows, error = usage.read_windows()
    assert error == ""
    assert [(w.kind, w.percent) for w in windows] == [("weekly", 25.0)]
    assert calls == [["--version"], ["usage", "--json"]]

    # If `usage --json` fails, fall back cleanly to `-p /usage`.
    calls.clear()

    def fallback_run(argv: list[str], **_kwargs) -> str | None:
        calls.append(argv[1:])
        if argv[1:] == ["usage", "--json"]:
            return None
        return REAL_TABLE

    monkeypatch.setattr(usage, "_run", fallback_run)
    windows, error = usage.read_windows()
    assert error == "" and len(windows) == 4
    assert calls == [["usage", "--json"], ["-p", "/usage"]]
