"""Grok Build auth service — status / login parsing, isolated worker home."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dodaios import grok_build_auth
from dodaios.grok_build_auth import (
    UNIFIED_AUTH_SCOPE,
    GrokBuildAuthService,
    GrokBuildAuthStatus,
    _derive_auth,
    _email_from_auth,
    grok_build_install_command,
    grok_build_login_in,
    grok_build_provider_ready,
    grok_major,
    prepare_worker_home,
)

_CLI_SCOPE = "https://auth.x.ai::b1a00492-073a-47ea-816f-4c329264a828"


@pytest.fixture(autouse=True)
def isolated_auth_scope(monkeypatch):
    for prefix in ("GROK_OIDC", "GROK_OAUTH2"):
        for suffix in ("ISSUER", "CLIENT_ID"):
            monkeypatch.delenv(f"{prefix}_{suffix}", raising=False)
    # The grok installed on the machine that runs the tests must not decide them.
    monkeypatch.setattr(grok_build_auth, "installed_grok_major", lambda: None)


_XAI_LOGIN = {"key": "test-xai", "auth_mode": "oidc", "email": "xai@example.com"}
_UNIFIED_LOGIN = {"key": "test-unified", "auth_mode": "oidc", "email": "new@example.com"}


@pytest.mark.parametrize(
    ("version", "major"),
    [
        ("grok 2.0.6 (945b2101f8a1, public 1.0.97) [unified]", 2),
        ("grok 1.0.77 (50ca579fa996) [stable]", 1),
        ("unreadable", None),
        (None, None),
    ],
)
def test_major_is_the_clis_own_version(version, major):
    assert grok_major(version) == major


def test_the_installed_generation_decides_which_login_counts():
    both = {_CLI_SCOPE: _XAI_LOGIN, UNIFIED_AUTH_SCOPE: _UNIFIED_LOGIN}
    assert _email_from_auth(both, 1) == "xai@example.com"
    assert _email_from_auth(both, 2) == "new@example.com"
    # grok 2 refuses a 1.x login, and 1.x cannot use a grok 2 login.
    assert _derive_auth({_CLI_SCOPE: _XAI_LOGIN}, 2) == (False, "unknown")
    assert _derive_auth({UNIFIED_AUTH_SCOPE: _UNIFIED_LOGIN}, 1) == (False, "unknown")
    assert _derive_auth({UNIFIED_AUTH_SCOPE: _UNIFIED_LOGIN}, 2) == (True, "subscription")
    assert _derive_auth({UNIFIED_AUTH_SCOPE: _UNIFIED_LOGIN}) == (True, "subscription")


@pytest.mark.parametrize("mode", ["oidc", "external"])
def test_both_modes_grok_2_loads_are_an_account_login(mode):
    auth = {UNIFIED_AUTH_SCOPE: {"key": "test", "auth_mode": mode}}
    assert _derive_auth(auth, 2) == (True, "subscription")


@pytest.mark.parametrize("scope", ["cursor::api_key", "cursor::xai_api_key"])
def test_a_key_pasted_into_grok_2_is_never_a_subscription(scope):
    assert _derive_auth({scope: {"key": "test", "auth_mode": "oidc"}}, 2) == (True, "api_key")


def test_status_follows_an_update_to_grok_2(monkeypatch, tmp_path):
    (tmp_path / "auth.json").write_text(
        json.dumps({_CLI_SCOPE: _XAI_LOGIN}), encoding="utf-8"
    )
    service = GrokBuildAuthService(grok_home_dir=tmp_path)
    monkeypatch.setattr(service, "_resolve_binary", lambda: "grok")
    monkeypatch.setattr(service, "_probe_version", lambda _: "grok 1.0.97")
    assert grok_build_provider_ready(service.status())
    monkeypatch.setattr(service, "_probe_version", lambda _: "grok 2.0.6")
    assert not grok_build_provider_ready(service.status())
    (tmp_path / "auth.json").write_text(
        json.dumps({UNIFIED_AUTH_SCOPE: _UNIFIED_LOGIN}), encoding="utf-8"
    )
    status = service.status()
    assert grok_build_provider_ready(status)
    assert status.user_email == "new@example.com"


def test_version_is_probed_again_after_an_update_in_place(monkeypatch, tmp_path):
    import os
    from types import SimpleNamespace

    binary = tmp_path / "grok"
    binary.write_text("1", encoding="utf-8")
    answers = iter(["grok 1.0.97", "grok 2.0.6"])
    monkeypatch.setattr(
        grok_build_auth.subprocess,
        "run",
        lambda *_a, **_k: SimpleNamespace(returncode=0, stdout=next(answers), stderr=""),
    )
    service = GrokBuildAuthService()
    assert service._probe_version(str(binary)) == "grok 1.0.97"
    assert service._probe_version(str(binary)) == "grok 1.0.97"
    os.utime(binary, ns=(1, 1))
    assert service._probe_version(str(binary)) == "grok 2.0.6"


def test_current_cli_store_connects_cards_and_agent_picker(monkeypatch, tmp_path):
    from dodaios.ui.web.agent_chat_routes import _cli_subscription_connected

    (tmp_path / "auth.json").write_text(
        json.dumps(
            {
                _CLI_SCOPE: {
                    "key": "test-bearer",
                    "auth_mode": "oidc",
                    "refresh_token": "test-refresh",
                    "email": "ada@example.com",
                },
                "https://other.example::client": {
                    "key": "other",
                    "auth_mode": "oidc",
                    "email": "other@example.com",
                },
            }
        ),
        encoding="utf-8",
    )
    service = GrokBuildAuthService(grok_home_dir=tmp_path)
    monkeypatch.setattr(service, "_resolve_binary", lambda: "grok")
    monkeypatch.setattr(service, "_probe_version", lambda _: "grok 1.0.13")
    status = service.status()
    assert grok_build_provider_ready(status)
    assert _cli_subscription_connected("grok-cli", status)
    assert status.user_email == "ada@example.com"
    assert "test-bearer" not in json.dumps(status.to_dict())
    assert "test-refresh" not in json.dumps(status.to_dict())


@pytest.mark.parametrize(
    "record",
    [
        {},
        None,
        "invalid",
        {"email": "ada@example.com"},
        {"auth_mode": "oidc", "key": " "},
        {"auth_mode": "external", "key": "test-key", "refresh_token": "test-refresh"},
        {"auth_mode": "web_login", "key": "test-key"},
    ],
)
def test_scoped_invalid_or_unsupported_login_is_disconnected(record):
    assert _derive_auth({_CLI_SCOPE: record}) == (False, "unknown")


def test_scoped_api_key_is_never_a_subscription():
    assert _derive_auth(
        {
            "xai::api_key": {
                "key": "test-api-key",
                "auth_mode": "api_key",
                "refresh_token": "test-refresh",
            }
        }
    ) == (True, "api_key")


def test_cli_scope_does_not_borrow_another_login(monkeypatch):
    auth = {_CLI_SCOPE: {"key": "test-bearer", "auth_mode": "oidc"}}
    monkeypatch.setenv("GROK_OIDC_ISSUER", "https://tenant.example/")
    monkeypatch.setenv("GROK_OIDC_CLIENT_ID", "test-client")
    assert _derive_auth(auth) == (False, "unknown")
    auth["https://tenant.example::test-client"] = {
        "key": "tenant-test-bearer",
        "auth_mode": "oidc",
        "email": "tenant@example.com",
    }
    assert _derive_auth(auth) == (True, "subscription")
    assert _email_from_auth(auth) == "tenant@example.com"


def test_scoped_refreshable_login_is_recognized():
    assert _derive_auth(
        {
            _CLI_SCOPE: {
                "auth_mode": "oidc",
                "refresh_token": "test-refresh",
            }
        }
    ) == (True, "subscription")


def test_derive_auth_subscription_tokens() -> None:
    connected, mode = _derive_auth({"tokens": {"access_token": "tok", "refresh_token": "ref"}})
    assert connected is True
    assert mode == "subscription"


def test_derive_auth_api_key_field() -> None:
    connected, mode = _derive_auth({"XAI_API_KEY": "xai-test"})
    assert connected is True
    assert mode == "api_key"


def test_derive_auth_empty() -> None:
    assert _derive_auth({}) == (False, "unknown")
    assert _derive_auth(None) == (False, "unknown")


def test_derive_auth_identity_without_token_is_disconnected() -> None:
    """Leftover profile JSON after logout must not paint Ready."""
    assert _derive_auth({"user": {"email": "ada@example.com"}}) == (False, "unknown")
    assert _derive_auth({"account": {"id": "u1", "username": "ada"}}) == (
        False,
        "unknown",
    )


def test_email_from_user_object() -> None:
    assert _email_from_auth({"user": {"email": "ada@example.com"}}) == "ada@example.com"


def test_login_in_reads_one_home(tmp_path: Path) -> None:
    (tmp_path / "auth.json").write_text(
        json.dumps({"tokens": {"access_token": "tok"}, "user": {"email": "ada@example.com"}}),
        encoding="utf-8",
    )
    connected, mode, email = grok_build_login_in(tmp_path)
    assert connected is True
    assert mode == "subscription"
    assert email == "ada@example.com"


def test_login_in_missing_file(tmp_path: Path) -> None:
    assert grok_build_login_in(tmp_path) == (False, "unknown", None)


def test_provider_ready_requires_installed_subscription() -> None:
    assert grok_build_provider_ready(GrokBuildAuthStatus()) is False
    assert (
        grok_build_provider_ready(
            GrokBuildAuthStatus(installed=True, connected=True, mode="api_key")
        )
        is False
    )
    assert (
        grok_build_provider_ready(
            GrokBuildAuthStatus(installed=True, connected=True, mode="subscription")
        )
        is True
    )


def test_install_command_is_os_specific() -> None:
    assert "x.ai/cli/unified/install.ps1" in grok_build_install_command("win32")
    assert "x.ai/cli/unified/install.sh" in grok_build_install_command("linux")


def test_worker_home_uses_the_login_in_place_and_no_hooks(tmp_path: Path) -> None:
    src = tmp_path / "src"
    dest = tmp_path / "dest"
    src.mkdir()
    (src / "auth.json").write_text(
        json.dumps({"tokens": {"access_token": "tok"}}),
        encoding="utf-8",
    )
    (src / "hooks").mkdir()
    (src / "hooks" / "evil.json").write_text("{}", encoding="utf-8")
    # A copy from an earlier version would spend the person's refresh token.
    dest.mkdir()
    (dest / "auth.json").write_text("{}", encoding="utf-8")
    env = prepare_worker_home(src_home=src, dest_root=dest)
    assert env == {"GROK_HOME": str(dest), "GROK_AUTH_PATH": str(src / "auth.json")}
    assert not (dest / "auth.json").exists()
    assert not (dest / "hooks").exists()
    assert "[cli]" in (dest / "config.toml").read_text(encoding="utf-8")


def test_prepare_worker_home_wipes_stale_copy_after_logout(tmp_path: Path) -> None:
    src = tmp_path / "src"
    dest = tmp_path / "dest"
    src.mkdir()
    dest.mkdir()
    (dest / "auth.json").write_text(
        json.dumps({"tokens": {"access_token": "stale"}}),
        encoding="utf-8",
    )
    (dest / ".jarvis_src_mtime").write_text("1.0", encoding="utf-8")
    isolated = prepare_worker_home(src_home=src, dest_root=dest)
    assert isolated is None
    assert not (dest / "auth.json").exists()
    assert not (dest / ".jarvis_src_mtime").exists()


def test_status_not_installed(monkeypatch, tmp_path: Path) -> None:
    service = GrokBuildAuthService(binary_path="grok-missing-binary", grok_home_dir=tmp_path)
    monkeypatch.setattr(service, "_resolve_binary", lambda: None)
    status = service.status()
    assert status.installed is False
    assert status.connected is False
    assert "not found" in status.message.lower() or "Install" in status.message


def test_status_connected_from_auth_file(monkeypatch, tmp_path: Path) -> None:
    (tmp_path / "auth.json").write_text(
        json.dumps({"tokens": {"access_token": "tok"}, "user": {"email": "ada@example.com"}}),
        encoding="utf-8",
    )
    service = GrokBuildAuthService(binary_path="grok", grok_home_dir=tmp_path)
    monkeypatch.setattr(service, "_resolve_binary", lambda: str(tmp_path / "grok"))
    monkeypatch.setattr(service, "_probe_version", lambda _binary: "grok 0.2.0")
    status = service.status()
    assert status.installed is True
    assert status.connected is True
    assert status.mode == "subscription"
    assert status.user_email == "ada@example.com"
