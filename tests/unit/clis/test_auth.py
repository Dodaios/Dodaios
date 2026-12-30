"""Checking a CLI key hands it to the check command only, never to the app itself."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest

from dodaios.clis import auth as cli_auth
from dodaios.clis import prober
from dodaios.clis.spec import AuthConfig, CliSpec, InstallMethods, RiskConfig

VAR, SLOT = "DODAIOS_TEST_CLI_KEY", "dodaios_test_cli_key"


def _spec(log: Path) -> CliSpec:
    # The check command writes down the key it was given, waits, then refuses it.
    code = (
        "import os,time;"
        f"f=open({str(log)!r},'a');f.write(os.environ.get({VAR!r},'-')+chr(10));f.close();"
        "time.sleep(0.4);raise SystemExit(1)"
    )
    return CliSpec(
        name="demo",
        display_name="Demo",
        description="",
        homepage="",
        binary_name=sys.executable,
        check_command=(sys.executable, "--version"),
        version_parse_regex=r"(\S+)$",
        install=InstallMethods(manual_url="https://example.com"),
        auth=AuthConfig(
            type="api_key",
            status_command=(sys.executable, "-c", code),
            status_parse="text_contains_email",
            secret_keys=(SLOT,),
            env_vars=(VAR,),
        ),
        risk=RiskConfig(default_tier="monitor"),
    )


async def test_overlapping_checks_never_put_a_key_into_the_app_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(VAR, raising=False)
    monkeypatch.setattr(cli_auth, "set_secret", lambda *_a: True)
    prober.clear_probe_cache()
    log = tmp_path / "seen.txt"
    manager, spec = cli_auth.CliAuthManager(), _spec(log)
    tasks, during = [], []
    for key in ("CANARY-0", "CANARY-1"):
        tasks.append(asyncio.create_task(manager.connect_api_key(spec, {SLOT: key})))
        await asyncio.sleep(0.2)
        during.append(os.environ.get(VAR))
    results = await asyncio.gather(*tasks)
    assert [ok for ok, _ in results] == [False, False]
    assert sorted(log.read_text(encoding="utf-8").split()) == ["CANARY-0", "CANARY-1"]
    assert during == [None, None] and os.environ.get(VAR) is None
