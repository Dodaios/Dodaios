"""Status derivation for the Google CLI auth service (no real binary/network)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import dodaios.google_cli.auth_service as auth_mod
from dodaios.google_cli.auth_service import (
    GoogleCliAuthService,
    _derive_google_auth,
)
from dodaios.google_cli.resolver import GoogleCli


@pytest.fixture(autouse=True)
def _no_real_keyring(monkeypatch):
    # Keep every test off the real Windows Credential Manager: a developer
    # machine with agy 1.4 signed in would otherwise read as connected.
    monkeypatch.setattr(auth_mod, "_agy_keyring_login_present", lambda: False)
    monkeypatch.setattr(auth_mod, "_delete_agy_keyring_login", lambda: None)
    # And off the real binary: status() probes --version/--help for the
    # version + compatibility fields; tests stub them, never spawn agy.
    monkeypatch.setattr(auth_mod, "cli_version", lambda cli: cli.version)
    monkeypatch.setattr(auth_mod, "cli_missing_flags", lambda cli, flags: None)


def test_derive_oauth_personal():
    settings = {"security": {"auth": {"selectedType": "oauth-personal"}}}
    assert _derive_google_auth(creds_present=True, settings=settings) == (
        True,
        "oauth-personal",
    )


def test_derive_creds_without_type_still_connected():
    assert _derive_google_auth(creds_present=True, settings={}) == (
        True,
        "oauth-personal",
    )


def test_derive_api_key_type_without_creds():
    settings = {"security": {"auth": {"selectedType": "gemini-api-key"}}}
    assert _derive_google_auth(creds_present=False, settings=settings) == (
        True,
        "api_key",
    )


def test_derive_unknown_when_nothing():
    assert _derive_google_auth(creds_present=False, settings={}) == (False, "unknown")


def _seed_gemini_home(tmp_path):
    gem = tmp_path / ".gemini"
    gem.mkdir()
    (gem / "oauth_creds.json").write_text(
        json.dumps({"access_token": "x", "refresh_token": "y"})
    )
    (gem / "settings.json").write_text(
        json.dumps(
            {
                "security": {"auth": {"selectedType": "oauth-personal"}},
                "model": {"name": "gemini-3.1-pro-preview"},
            }
        )
    )
    (gem / "google_accounts.json").write_text(json.dumps({"active": "user@example.com"}))
    return gem


def test_status_connected(tmp_path, monkeypatch):
    gem = _seed_gemini_home(tmp_path)
    monkeypatch.setenv("GEMINI_HOME", str(gem))
    svc = GoogleCliAuthService()
    svc._resolve = lambda: GoogleCli(  # type: ignore[method-assign]
        kind="gemini", argv_prefix=["gemini"], version="0.47.0"
    )
    st = svc.status()
    assert st.installed and st.connected
    assert st.mode == "oauth-personal"
    assert st.cli_kind == "gemini"
    assert st.user_email == "user@example.com"
    assert "google subscription" in st.message.lower()
    assert st.message_code == "connected_subscription_email"
    assert st.message_params["email"] == "user@example.com"
    assert st.to_dict()["message_code"] == "connected_subscription_email"


def test_status_not_installed(monkeypatch):
    svc = GoogleCliAuthService()
    svc._resolve = lambda: None  # type: ignore[method-assign]
    st = svc.status()
    assert not st.installed and not st.connected
    d = st.to_dict()
    assert d["mode"] == "unknown"
    assert d["installed"] is False


def test_status_installed_but_logged_out(tmp_path, monkeypatch):
    gem = tmp_path / ".gemini"
    gem.mkdir()  # no oauth_creds.json, no agy token
    monkeypatch.setenv("GEMINI_HOME", str(gem))
    svc = GoogleCliAuthService()
    svc._resolve = lambda: GoogleCli(  # type: ignore[method-assign]
        kind="agy", argv_prefix=["agy"], version=None
    )
    st = svc.status()
    assert st.installed and not st.connected
    assert st.cli_kind == "agy"


def _seed_agy_home(tmp_path):
    """A real-world agy login: the OAuth token lives under ``antigravity-cli/``,
    NOT as ``oauth_creds.json`` (verified live 2026-06-26 with agy 1.0.12)."""
    gem = tmp_path / ".gemini"
    (gem / "antigravity-cli").mkdir(parents=True)
    (gem / "antigravity-cli" / "antigravity-oauth-token").write_text(
        json.dumps({"auth_method": "personal", "token": {"access_token": "x"}})
    )
    # agy shares ~/.gemini for the account + the (clean) selected-type marker.
    (gem / "settings.json").write_text(
        json.dumps({"security": {"auth": {"selectedType": "oauth-personal"}}})
    )
    (gem / "google_accounts.json").write_text(json.dumps({"active": "user@example.com"}))
    return gem


def test_status_connected_via_agy_oauth_token(tmp_path, monkeypatch):
    # The reported bug: agy is logged in (token under antigravity-cli/) but the
    # status read the wrong path (~/.gemini/oauth_creds.json) and showed
    # "Installed but not logged in". It must now report connected.
    gem = _seed_agy_home(tmp_path)
    monkeypatch.setenv("GEMINI_HOME", str(gem))
    svc = GoogleCliAuthService()
    svc._resolve = lambda: GoogleCli(  # type: ignore[method-assign]
        kind="agy", argv_prefix=["agy.exe"], version="1.0.12"
    )
    st = svc.status()
    assert st.installed and st.connected
    assert st.mode == "oauth-personal"
    assert st.cli_kind == "agy"
    assert st.user_email == "user@example.com"


def test_status_agy_empty_token_file_is_not_connected(tmp_path, monkeypatch):
    # A zero-byte token file (interrupted login) must not read as connected.
    gem = tmp_path / ".gemini"
    (gem / "antigravity-cli").mkdir(parents=True)
    (gem / "antigravity-cli" / "antigravity-oauth-token").write_text("")
    monkeypatch.setenv("GEMINI_HOME", str(gem))
    svc = GoogleCliAuthService()
    svc._resolve = lambda: GoogleCli(kind="agy", argv_prefix=["agy"])  # type: ignore[method-assign]
    assert not svc.status().connected


def test_status_connected_via_agy_keyring_login(tmp_path, monkeypatch):
    # agy 1.4 keeps its login in the OS keyring and writes no token file; the
    # card stayed on "waiting for sign-in" after a successful login.
    gem = tmp_path / ".gemini"
    gem.mkdir()
    monkeypatch.setenv("GEMINI_HOME", str(gem))
    monkeypatch.setattr(auth_mod, "_agy_keyring_login_present", lambda: True)
    svc = GoogleCliAuthService()
    svc._resolve = lambda: GoogleCli(  # type: ignore[method-assign]
        kind="agy", argv_prefix=["agy.exe"], version="1.4.7"
    )
    st = svc.status()
    assert st.installed and st.connected
    assert st.mode == "oauth-personal"


def test_logout_removes_agy_keyring_login(tmp_path, monkeypatch):
    # Disconnect must also clear the keyring login, else it is a no-op for agy 1.4.
    gem = tmp_path / ".gemini"
    gem.mkdir()
    monkeypatch.setenv("GEMINI_HOME", str(gem))
    keyring = {"present": True}
    monkeypatch.setattr(auth_mod, "_agy_keyring_login_present", lambda: keyring["present"])
    monkeypatch.setattr(
        auth_mod, "_delete_agy_keyring_login", lambda: keyring.update(present=False)
    )
    svc = GoogleCliAuthService()
    svc._resolve = lambda: GoogleCli(kind="agy", argv_prefix=["agy.exe"])  # type: ignore[method-assign]
    ok, err = svc.logout_blocking()
    assert ok and err is None
    assert not svc.status().connected


def test_logout_removes_agy_token(tmp_path, monkeypatch):
    # Disconnect must clear the agy token too, not only oauth_creds.json — else
    # the Disconnect button is a no-op for an agy login.
    gem = _seed_agy_home(tmp_path)
    monkeypatch.setenv("GEMINI_HOME", str(gem))
    svc = GoogleCliAuthService()
    svc._resolve = lambda: GoogleCli(kind="agy", argv_prefix=["agy.exe"])  # type: ignore[method-assign]
    ok, err = svc.logout_blocking()
    assert ok and err is None
    assert not (gem / "antigravity-cli" / "antigravity-oauth-token").is_file()
    assert not svc.status().connected


def test_start_login_uses_bare_agy_not_login_subcommand(monkeypatch):
    # agy has NO `login` subcommand (verified 2026-06-21: `agy login` hangs
    # forever). The login is an interactive bare run, so start_login must NOT
    # append "login" — that would spawn a hung process behind the Connect button.
    svc = GoogleCliAuthService()
    svc._resolve = lambda: GoogleCli(kind="agy", argv_prefix=["agy.exe"])  # type: ignore[method-assign]
    captured: dict = {}

    def _fake_launch(argv, **kw):
        captured["argv"] = list(argv)
        captured["kwargs"] = kw
        return auth_mod.InteractiveTerminalLaunch(10, "test-terminal")

    monkeypatch.setattr(auth_mod, "launch_interactive_terminal", _fake_launch)
    svc.start_login()
    assert captured["argv"] == ["agy.exe"]  # bare binary, no "login"
    assert captured["kwargs"] == {"title": "Google sign-in"}


def test_provider_ready_requires_cli_even_with_api_key():
    missing = auth_mod.GoogleCliAuthStatus(installed=False)
    assert not auth_mod.antigravity_provider_ready(missing, api_key_present=True)

    installed = auth_mod.GoogleCliAuthStatus(installed=True)
    assert auth_mod.antigravity_provider_ready(installed, api_key_present=True)

    oauth = auth_mod.GoogleCliAuthStatus(
        installed=True,
        connected=True,
        mode="oauth-personal",
    )
    assert auth_mod.antigravity_provider_ready(oauth, api_key_present=False)


def test_install_command_is_platform_specific():
    assert auth_mod.antigravity_install_command("win32").startswith("irm ")
    assert auth_mod.antigravity_install_command("darwin").startswith("curl ")
    assert auth_mod.antigravity_install_command("linux").startswith("curl ")


def test_status_reports_version_and_compatibility(tmp_path, monkeypatch):
    # connected=True proves login material exists, not that a turn can run:
    # an agy too old for the adapter flags still connects while every turn
    # dies at flag parsing. status() must surface both facts.
    gem = _seed_agy_home(tmp_path)
    monkeypatch.setenv("GEMINI_HOME", str(gem))
    monkeypatch.setattr(auth_mod, "cli_version", lambda cli: "1.0.8")
    monkeypatch.setattr(
        auth_mod, "cli_missing_flags", lambda cli, flags: ["--output-format"]
    )
    svc = GoogleCliAuthService()
    svc._resolve = lambda: GoogleCli(  # type: ignore[method-assign]
        kind="agy", argv_prefix=["agy.exe"], version=None
    )
    st = svc.status()
    assert st.connected and st.version == "1.0.8"
    assert st.compatible is False
    assert st.to_dict()["compatible"] is False


def test_status_compatible_when_all_flags_present(tmp_path, monkeypatch):
    gem = _seed_agy_home(tmp_path)
    monkeypatch.setenv("GEMINI_HOME", str(gem))
    monkeypatch.setattr(auth_mod, "cli_version", lambda cli: "1.5.20")
    monkeypatch.setattr(auth_mod, "cli_missing_flags", lambda cli, flags: [])
    svc = GoogleCliAuthService()
    svc._resolve = lambda: GoogleCli(  # type: ignore[method-assign]
        kind="agy", argv_prefix=["agy.exe"]
    )
    st = svc.status()
    assert st.compatible is True


def test_status_compatibility_unknown_for_gemini(tmp_path, monkeypatch):
    gem = _seed_gemini_home(tmp_path)
    monkeypatch.setenv("GEMINI_HOME", str(gem))
    svc = GoogleCliAuthService()
    svc._resolve = lambda: GoogleCli(  # type: ignore[method-assign]
        kind="gemini", argv_prefix=["gemini"], version="0.47.0"
    )
    st = svc.status()
    assert st.compatible is None
    assert st.version == "0.47.0"


def test_logout_removes_creds_without_calling_agy_logout(tmp_path, monkeypatch):
    # agy has NO `logout` subcommand either; removing the on-disk OAuth creds IS
    # the disconnect. Trying `agy logout` would hang/time out for nothing.
    gem = _seed_gemini_home(tmp_path)
    monkeypatch.setenv("GEMINI_HOME", str(gem))
    svc = GoogleCliAuthService()
    svc._resolve = lambda: GoogleCli(kind="agy", argv_prefix=["agy.exe"])  # type: ignore[method-assign]

    ok, err = svc.logout_blocking()
    assert ok and err is None
    assert not (gem / "oauth_creds.json").is_file()  # creds actually removed


def test_logout_leaves_no_copy_in_the_apps_own_homes(tmp_path, monkeypatch):
    from dodaios.google_cli import isolated_home, usage

    home = _seed_agy_home(tmp_path)
    monkeypatch.setenv("GEMINI_HOME", str(home))
    monkeypatch.setattr(isolated_home, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(usage, "_usage_home_root", lambda: str(tmp_path / "agy-usage-home"))
    for root in (isolated_home.iso_home_root(), usage._usage_home_root()):
        isolated_home.ensure_isolated_home(real_dir=str(home), dest_root=root)
    assert len(list(tmp_path.rglob("antigravity-oauth-token"))) == 3
    assert GoogleCliAuthService().logout_blocking() == (True, None)
    assert list(tmp_path.rglob("antigravity-oauth-token")) == []


def test_a_locked_copy_does_not_keep_the_rest_of_the_login(tmp_path, monkeypatch):
    from pathlib import Path

    from dodaios.google_cli import isolated_home, usage

    home = _seed_agy_home(tmp_path)
    monkeypatch.setenv("GEMINI_HOME", str(home))
    monkeypatch.setattr(isolated_home, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(usage, "_usage_home_root", lambda: str(tmp_path / "agy-usage-home"))
    for root in (isolated_home.iso_home_root(), usage._usage_home_root()):
        isolated_home.ensure_isolated_home(real_dir=str(home), dest_root=root)
    keyring: list[str] = []
    monkeypatch.setattr(auth_mod, "_delete_agy_keyring_login", lambda: keyring.append("gone"))
    real = Path.unlink

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self.is_relative_to(isolated_home.iso_home_root()):
            raise PermissionError(13, "in use", str(self))
        real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    ok, error = GoogleCliAuthService().logout_blocking()
    assert ok is False and "in use" in error
    left = [p for p in tmp_path.rglob("antigravity-oauth-token")]
    assert [p.is_relative_to(isolated_home.iso_home_root()) for p in left] == [True]
    assert keyring == ["gone"]


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_a_preview_slot_leaves_the_persons_os_login_alone(monkeypatch, tmp_path, platform):
    monkeypatch.undo()  # the real keyring functions, over a store that must not be touched
    calls: list[str] = []

    def touch(what):
        return lambda *_a: calls.append(what) or 1

    monkeypatch.setenv("JARVIS_PREVIEW_SLOT", "2")
    monkeypatch.setenv("GEMINI_HOME", str(tmp_path))
    monkeypatch.setattr(auth_mod, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(
        auth_mod,
        "_advapi32",
        lambda: SimpleNamespace(
            CredReadW=touch("read"), CredDeleteW=touch("delete"), CredFree=touch("free")
        ),
    )
    monkeypatch.setattr(auth_mod, "_mac_keychain", lambda action: calls.append(action) or 0)
    assert auth_mod.agy_login_present(tmp_path) is False
    GoogleCliAuthService().logout_blocking()
    assert calls == []
