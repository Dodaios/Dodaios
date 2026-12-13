"""Regression tests for dodaios/clis parity and reliability fixes (#17.1, #17.5, #17.14, #17.15)."""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.clis.auth import CliAuthManager
from dodaios.clis.catalog import CliCatalog
from dodaios.clis.external_terminal import _spawn_linux
from dodaios.clis.installer import CliInstaller
from dodaios.clis.prober import CliStatusProber
from dodaios.clis.registry import CliToolRegistry
from dodaios.clis.spec import (
    AuthConfig,
    CliCapabilityDecl,
    CliSpec,
    InstallMethods,
    RiskConfig,
)
from dodaios.clis.tool import _split_command
from dodaios.clis.usage_log import UsageLog


def _api_key_spec(tmp_path: Path, script_path: Path) -> CliSpec:
    return CliSpec(
        name="render",
        display_name="Render",
        description="API key test CLI",
        homepage="",
        binary_name=sys.executable,
        check_command=(sys.executable, str(script_path), "--version"),
        version_parse_regex=r"(\d+\.\d+\.\d+)",
        install=InstallMethods(npm_package="render-cli", recommended="npm"),
        auth=AuthConfig(
            type="api_key",
            status_command=(sys.executable, str(script_path), "whoami"),
            status_parse="text_contains_email",
            secret_keys=("render_api_key",),
            env_vars=("RENDER_API_KEY",),
        ),
        risk=RiskConfig(default_tier="monitor"),
    )


def _write_fake_api_key_cli(tmp_path: Path) -> Path:
    script = tmp_path / "fake_render.py"
    script.write_text(
        "import os, sys\n"
        "if sys.argv[1] == '--version':\n"
        "    print('2.1.0')\n"
        "    sys.exit(0)\n"
        "if os.environ.get('RENDER_API_KEY') == 'valid-secret-123':\n"
        "    print('dev@example.com')\n"
        "    sys.exit(0)\n"
        "print('unauthorized', file=sys.stderr)\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    return script


@pytest.mark.asyncio
async def test_api_key_cli_probes_connected_via_keyring_and_stays_usable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#17.1: API-key CLIs must inject stored keyring env vars into _probe_auth."""
    script = _write_fake_api_key_cli(tmp_path)
    spec = _api_key_spec(tmp_path, script)
    keyring_store: dict[str, str] = {}

    monkeypatch.delenv("RENDER_API_KEY", raising=False)
    monkeypatch.setattr(
        "dodaios.clis.auth.get_secret",
        lambda key, env_fallback=None: keyring_store.get(key),
    )
    monkeypatch.setattr(
        "dodaios.clis.auth.set_secret",
        lambda key, val: keyring_store.__setitem__(key, val) is None,
    )

    prober = CliStatusProber()
    auth = CliAuthManager(prober=prober)

    # Without a stored secret, probe reports not_connected.
    before = await prober.probe(spec)
    assert before.installed is True
    assert before.auth_status == "not_connected"

    # connect_api_key validates via child-local extra_env without mutating os.environ.
    observed_env_during_probe: list[str | None] = []
    real_probe = prober.probe

    async def spy_probe(s: CliSpec, *, extra_env: dict[str, str] | None = None):
        observed_env_during_probe.append(os.environ.get("RENDER_API_KEY"))
        return await real_probe(s, extra_env=extra_env)

    monkeypatch.setattr(prober, "probe", spy_probe)
    ok, err = await auth.connect_api_key(
        spec, {"render_api_key": "valid-secret-123"}, validate=True
    )
    assert ok is True and err is None
    assert observed_env_during_probe == [None]
    assert "RENDER_API_KEY" not in os.environ
    assert keyring_store["render_api_key"] == "valid-secret-123"

    # Subsequent bootstrap/refresh probes using keyring env and exposes cli_render.
    monkeypatch.setattr(prober, "probe", real_probe)

    class _SingleCatalog:
        def all(self) -> dict[str, CliSpec]:
            return {spec.name: spec}

        def get(self, name: str) -> CliSpec | None:
            return spec if name == spec.name else None

    reg = CliToolRegistry(
        catalog=_SingleCatalog(),  # type: ignore[arg-type]
        usage_log=UsageLog(db_path=tmp_path / "usage.db"),
    )
    await reg.bootstrap()
    assert reg.status_of("render") is not None
    assert reg.status_of("render").auth_status == "connected"
    assert [t.name for t in reg.active_tools()] == ["cli_render"]


@pytest.mark.asyncio
async def test_installer_and_auth_resolve_executable_for_windows_shims(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#17.5: installer._run_job and auth OAuth resolve argv[0] via resolve_executable."""
    seen_argv: list[tuple[str, ...]] = []

    class _FakeProc:
        returncode = 0

        def __init__(self) -> None:
            self.stdout = self

        async def readline(self) -> bytes:
            return b""

        async def wait(self) -> int:
            return 0

        async def communicate(self) -> tuple[bytes, bytes]:
            return (b"", b"")

        def terminate(self) -> None:
            pass

        def kill(self) -> None:
            pass

    async def fake_exec(*argv: str, **_kwargs: object) -> _FakeProc:
        seen_argv.append(tuple(argv))
        return _FakeProc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(
        "dodaios.clis.installer.resolve_executable",
        lambda exe: f"C:\\shims\\{exe}.cmd",
    )
    monkeypatch.setattr(
        "dodaios.clis.auth.resolve_executable",
        lambda exe: f"C:\\shims\\{exe}.cmd",
    )

    spec = CliSpec(
        name="demo",
        display_name="Demo",
        description="demo",
        homepage="",
        binary_name="demo",
        check_command=("demo", "--version"),
        version_parse_regex=r"(\d+)",
        install=InstallMethods(npm_package="@acme/demo"),
        auth=AuthConfig(
            type="oauth_cli",
            login_command=("demo", "login"),
            logout_command=("demo", "logout"),
            status_command=("demo", "whoami"),
        ),
        risk=RiskConfig(),
    )

    installer = CliInstaller()
    job = installer.start(spec, "npm")
    assert job is not None and job.task is not None
    res = await job.task
    assert res.ok is True
    assert seen_argv[-1][0] == "C:\\shims\\npm.cmd"

    auth = CliAuthManager()
    ok_out, _ = await auth.disconnect_oauth(spec)
    assert ok_out is True
    assert seen_argv[-1][0] == "C:\\shims\\demo.cmd"


def test_split_command_strips_outer_quotes_on_windows_mode() -> None:
    """#17.5: posix=False must strip enclosing token quotes while keeping Windows backslashes."""
    win_parts = _split_command(
        r'gh issue create --title "Hello world" --label \'bug fix\' C:\repo\file.txt',
        posix=False,
    )
    assert win_parts[0:4] == ["gh", "issue", "create", "--title"]
    assert win_parts[4] == "Hello world"
    assert win_parts[-1] == r"C:\repo\file.txt"

    win_single = _split_command("gh pr create --title 'My PR'", posix=False)
    assert win_single == ["gh", "pr", "create", "--title", "My PR"]

    # POSIX mode keeps intentional inner quotes intact (does not double-strip).
    posix_parts = _split_command("""gh issue create --title "'quoted'" """, posix=True)
    assert posix_parts == ["gh", "issue", "create", "--title", "'quoted'"]


def test_custom_catalog_roundtrips_capabilities_and_recommended_and_protects_corrupt_file(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """#17.14: _spec_to_json preserves capabilities & recommended; corrupt file stays intact."""
    custom_path = tmp_path / "custom.json"
    seed_path = tmp_path / "seed.json"
    seed_path.write_text('{"entries": []}', encoding="utf-8")

    catalog = CliCatalog(seed_path=seed_path, custom_path=custom_path)
    spec = CliSpec(
        name="mycli",
        display_name="My CLI",
        description="Custom CLI",
        homepage="https://example.test",
        binary_name="mycli",
        check_command=("mycli", "--version"),
        version_parse_regex=r"(\d+\.\d+)",
        install=InstallMethods(npm_package="mycli", scoop_package="mycli", recommended="scoop"),
        auth=AuthConfig(type="none"),
        risk=RiskConfig(default_tier="monitor"),
        source="custom",
        capabilities=(
            CliCapabilityDecl(
                domains=("deploy",),
                verbs=("deploy",),
                objects=("service",),
                description="Deploy services.",
            ),
        ),
    )
    catalog.register_custom(spec)
    reloaded = CliCatalog(seed_path=seed_path, custom_path=custom_path).get("mycli")
    assert reloaded is not None
    assert reloaded.install.recommended == "scoop"
    assert len(reloaded.capabilities) == 1
    assert reloaded.capabilities[0].domains == ("deploy",)

    # Corrupt custom.json must log an error and raise instead of silently wiping prior entries.
    corrupt_raw = "{not valid json"
    custom_path.write_text(corrupt_raw, encoding="utf-8")
    with caplog.at_level(logging.ERROR, logger="dodaios.clis.catalog"):
        with pytest.raises(ValueError, match="unreadable"):
            catalog.register_custom(spec)
    assert custom_path.read_text(encoding="utf-8") == corrupt_raw
    assert any("unreadable" in r.message for r in caplog.records)


def test_usage_log_record_start_scrubs_secrets(tmp_path: Path) -> None:
    """#17.15: record_start must scrub secrets before writing full_command and args_preview."""
    usage = UsageLog(db_path=tmp_path / "usage.db")
    fake_key = "sk-" + "a" * 32
    usage.record_start(
        cli_name="curl",
        full_command=f"curl -H 'Authorization: Bearer {fake_key}' https://api.example.test",
        caller="brain",
        started_at_ms=1000,
    )
    rows = usage.list_for("curl", limit=5)
    assert len(rows) == 1
    assert fake_key not in rows[0].full_command
    assert fake_key not in (rows[0].args_preview or "")
    assert "<REDACTED>" in rows[0].full_command
    usage.close()


def test_xfce4_terminal_uses_x_flag_for_multi_token_payload(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """#17.15: xfce4-terminal must use -x (not -e) for multi-token argv payloads."""
    spawned: list[list[str]] = []

    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(
        "dodaios.clis.external_terminal.shutil.which",
        lambda name: "/usr/bin/xfce4-terminal" if name == "xfce4-terminal" else None,
    )
    monkeypatch.setattr(
        "dodaios.clis.external_terminal.subprocess.Popen",
        lambda argv, **_kw: spawned.append(list(argv)) or SimpleNamespace(pid=1),
    )

    ok, method = _spawn_linux("gh auth login", str(tmp_path), "Login")
    assert (ok, method) == (True, "xfce4-terminal")
    assert "-x" in spawned[0]
    assert "-e" not in spawned[0]
    x_idx = spawned[0].index("-x")
    assert spawned[0][x_idx + 1 : x_idx + 3] == ["sh", "-c"]
