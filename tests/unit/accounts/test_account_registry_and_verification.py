"""Unit tests for the 5-account registry, token isolation, verification, and routes."""

from __future__ import annotations

import json
import types
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.accounts import (
    APPROVED_ACCOUNT_EMAILS,
    SERVICE_STATUSES,
    AccountConnectManager,
    AccountRegistry,
    verify_account_service,
)
from dodaios.core.plugin_token_store import (
    ChunkedBackend,
    InMemoryBackend,
    Tokens,
    TokenStore,
    scoped_plugin_id,
)
from dodaios.platform import chromium_profile as cp
from dodaios.platform import open_path as op
from dodaios.ui.web.accounts_routes import router as accounts_router


def test_five_approved_accounts_and_statuses(tmp_path: Path) -> None:
    reg = AccountRegistry(tmp_path / "accounts" / "registry.json")
    accounts = reg.list_accounts()
    assert [a["email"] for a in accounts] == list(APPROVED_ACCOUNT_EMAILS)
    assert len(SERVICE_STATUSES) == 7

    with pytest.raises(ValueError, match="approved"):
        reg.set_selected("stranger@example.com", selected=True)


def test_chrome_profile_discovery_metadata_only_and_matching(tmp_path: Path) -> None:
    user_data = tmp_path / "Google" / "Chrome" / "User Data"
    prof_dir = user_data / "Profile 7"
    prof_dir.mkdir(parents=True, exist_ok=True)
    # Create sentinel cookie/login files that MUST NOT be read.
    (prof_dir / "Cookies").write_bytes(b"\x00\xffSECRET_COOKIE_DATA")
    (prof_dir / "Login Data").write_bytes(b"\x00\xffSECRET_PASSWORD_DATA")
    (user_data / "Local State").write_text(
        json.dumps(
            {
                "profile": {
                    "last_used": "Profile 7",
                    "info_cache": {
                        "Profile 7": {
                            "name": "Alex",
                            "gaia_name": "Alex Rivera",
                            "user_name": APPROVED_ACCOUNT_EMAILS[1],
                            "active_time": 1234.5,
                        },
                        "Guest Profile": {
                            "name": "Guest",
                            "is_ephemeral": True,
                        },
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    discovery = cp.discover_chrome_profiles(user_data=user_data)
    assert discovery["metadata_only"] is True
    assert discovery["available"] is True
    assert len(discovery["profiles"]) == 1
    assert discovery["profiles"][0]["email"] == APPROVED_ACCOUNT_EMAILS[1]
    assert "SECRET_COOKIE_DATA" not in json.dumps(discovery)
    assert "SECRET_PASSWORD_DATA" not in json.dumps(discovery)

    reg = AccountRegistry(tmp_path / "registry.json")
    matched = reg.match_chrome_profiles(user_data=user_data, auto_bind_exact_email=True)
    assert matched["profiles"][0]["matched_account_email"] == APPROVED_ACCOUNT_EMAILS[1]
    acct = reg.get_account(APPROVED_ACCOUNT_EMAILS[1])
    assert acct["chrome_profile_dir"] == "Profile 7"


def test_per_account_token_store_isolation() -> None:
    store = TokenStore(InMemoryBackend())
    t1 = Tokens(access="tok-account-1")
    t2 = Tokens(access="tok-account-2")
    store.save("gmail", t1, account="demovedu1345@gmail.com")
    store.save("gmail", t2, account="alex.rivera@example.com")

    assert store.load("gmail", account="demovedu1345@gmail.com") == t1
    assert store.load("gmail", account="alex.rivera@example.com") == t2
    assert store.load("gmail") is None

    store.delete("gmail", account="demovedu1345@gmail.com")
    assert store.load("gmail", account="demovedu1345@gmail.com") is None
    assert store.load("gmail", account="alex.rivera@example.com") == t2


async def test_identity_verification_and_mismatch_detection() -> None:
    store = TokenStore(InMemoryBackend())
    store.save("gmail", Tokens(access="tok-1"), account="alex.rivera@example.com")

    mismatch_transport = httpx.MockTransport(
        lambda _req: httpx.Response(200, json={"emailAddress": "demovedu1345@gmail.com"})
    )
    res_bad = await verify_account_service(
        "alex.rivera@example.com",
        "gmail",
        token_store=store,
        transport=mismatch_transport,
    )
    assert res_bad.status == "failed"
    assert res_bad.identity_mismatch is True
    assert res_bad.verified_email == "demovedu1345@gmail.com"

    ok_transport = httpx.MockTransport(
        lambda _req: httpx.Response(200, json={"emailAddress": "alex.rivera@example.com"})
    )
    res_ok = await verify_account_service(
        "alex.rivera@example.com",
        "gmail",
        token_store=store,
        transport=ok_transport,
    )
    assert res_ok.status == "verified"
    assert res_ok.identity_mismatch is False
    assert res_ok.verified_email == "alex.rivera@example.com"

    expired_transport = httpx.MockTransport(
        lambda _req: httpx.Response(401, json={"error": "invalid"})
    )
    res_exp = await verify_account_service(
        "alex.rivera@example.com",
        "gmail",
        token_store=store,
        transport=expired_transport,
    )
    assert res_exp.status == "expired"


def test_agent_account_isolation_and_routes(tmp_path: Path) -> None:
    reg = AccountRegistry(tmp_path / "registry.json")
    mgr = AccountConnectManager(registry=reg, token_store=TokenStore(InMemoryBackend()))

    app = FastAPI()
    app.state.account_registry = reg
    app.state.account_connect_manager = mgr
    app.include_router(accounts_router)
    client = TestClient(app)

    resp = client.get("/api/accounts")
    assert resp.status_code == 200
    body: dict[str, Any] = resp.json()
    assert len(body["accounts"]) == 5

    acct_id = body["accounts"][0]["id"]
    acct_email = body["accounts"][0]["email"]

    sel = client.patch(
        f"/api/accounts/{acct_id}/select",
        json={"selected": True, "services": ["gmail", "google_drive", "custom"]},
    )
    assert sel.status_code == 200
    assert sel.json()["account"]["selected"] is True

    custom = client.post(
        f"/api/accounts/{acct_id}/custom-services",
        json={"service_id": "my_wiki", "label": "Internal Wiki", "url": "https://wiki.example.com"},
    )
    assert custom.status_code == 200
    assert "custom:my-wiki" in custom.json()["account"]["services"]

    bind = client.put("/api/accounts/agents/agent-alpha/binding", json={"account_id": acct_id})
    assert bind.status_code == 200
    assert bind.json()["binding"]["account_email"] == acct_email

    ctx = client.get("/api/accounts/agents/agent-alpha/context")
    assert ctx.status_code == 200
    assert ctx.json()["account_email"] == acct_email

    other_ctx = client.get("/api/accounts/agents/agent-beta/context")
    assert other_ctx.status_code == 200
    assert other_ctx.json()["account_email"] is None


def test_accounts_routes_scopes_registry_to_app_config_data_dir(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from dodaios.ui.web.accounts_routes import router as accounts_router

    app = FastAPI()
    app.state.config = SimpleNamespace(memory=SimpleNamespace(data_dir=str(tmp_path)))
    app.include_router(accounts_router)
    client = TestClient(app)

    resp = client.get("/api/accounts")
    assert resp.status_code == 200
    acct_id = resp.json()["accounts"][0]["id"]

    sel = client.patch(
        f"/api/accounts/{acct_id}/select",
        json={"selected": True, "services": ["gmail"]},
    )
    assert sel.status_code == 200
    assert (tmp_path / "accounts" / "registry.json").is_file()


def test_scoped_plugin_id_and_chunked_token_store_isolation() -> None:
    acct_a = "Demovedu1345@gmail.com"
    acct_b = "alex.rivera@example.com"
    assert scoped_plugin_id("gmail", acct_a) == scoped_plugin_id("gmail", f"  {acct_a.lower()} ")
    assert scoped_plugin_id("gmail", acct_a) != scoped_plugin_id("gmail", acct_b)
    assert scoped_plugin_id("gmail", None) == "gmail"
    assert scoped_plugin_id("", acct_a) == ""

    raw_backend = InMemoryBackend()
    store = TokenStore(ChunkedBackend(raw_backend, chunk_size=64))
    with pytest.raises(ValueError, match="invalid plugin_id"):
        store.save("", Tokens(access="bad"), account=acct_a)

    tok_prod = Tokens(access="prod-" + ("p" * 150), refresh="r-prod")
    tok_a = Tokens(access="acct-a-" + ("a" * 150), refresh="r-a")
    tok_b = Tokens(access="acct-b-" + ("b" * 150), refresh="r-b")

    store.save("gmail", tok_prod)
    store.save("gmail", tok_a, account=acct_a)
    store.save("gmail", tok_b, account=acct_b)

    assert store.load("gmail") == tok_prod
    assert store.load("gmail", account=acct_a) == tok_a
    assert store.load("gmail", account=acct_b) == tok_b

    tok_a_next = Tokens(access="acct-a-next-" + ("x" * 150), refresh="r-a2")
    assert store.compare_and_save("gmail", tok_b, tok_a_next, account=acct_a) is False
    assert store.compare_and_save("gmail", tok_a, tok_a_next, account=acct_a) is True
    assert store.load("gmail", account=acct_a) == tok_a_next
    assert store.load("gmail", account=acct_b) == tok_b
    assert store.load("gmail") == tok_prod

    store.delete("gmail", account=acct_a)
    assert store.load("gmail", account=acct_a) is None
    assert store.load("gmail", account=acct_b) == tok_b
    assert store.load("gmail") == tok_prod


def test_registry_strict_one_to_one_binding_and_non_secret_persistence(tmp_path: Path) -> None:
    reg_path = tmp_path / "accounts" / "registry.json"
    reg = AccountRegistry(reg_path)
    acct_a, acct_b = APPROVED_ACCOUNT_EMAILS[0], APPROVED_ACCOUNT_EMAILS[1]

    reg.bind_character(acct_a, character_id="char-one")
    assert reg.resolve_agent_account_context("char-one").account_email == acct_a

    # Rebinding acct_a to char-two must unbind char-one cleanly.
    reg.bind_character(acct_a, character_id="char-two")
    assert reg.resolve_agent_account_context("char-one").account_email is None
    assert reg.resolve_agent_account_context("char-two").account_email == acct_a

    # Unbinding via character_id=None must clear _agent_bindings even across reloads.
    reg.bind_character(acct_a, character_id=None)
    assert reg.resolve_agent_account_context("char-two").account_email is None
    reloaded = AccountRegistry(reg_path)
    assert reloaded.resolve_agent_account_context("char-two").account_email is None

    # Rebinding char-one from acct_a to acct_b clears acct_a.character_id.
    reloaded.bind_character(acct_a, character_id="char-one")
    reloaded.bind_character(acct_b, character_id="char-one")
    assert reloaded.get_account(acct_a)["character_id"] is None
    assert reloaded.get_account(acct_b)["character_id"] == "char-one"
    assert reloaded.resolve_agent_account_context("char-one").account_email == acct_b

    # Binding another agent to acct_b replaces char-one (strict 1-to-1).
    reloaded.bind_agent_account("agent-two", acct_b)
    assert reloaded.resolve_agent_account_context("char-one").account_email is None
    assert reloaded.resolve_agent_account_context("agent-two").account_email == acct_b
    assert reloaded.get_account(acct_b)["character_id"] == "agent-two"
    assert reloaded.resolve_agent_account_context("").account_email is None

    # Custom service isolation & credential-URL rejection.
    reloaded.register_custom_service(
        acct_a,
        service_id="custom:internal_docs",
        label="Internal Docs",
        url="https://docs.example.com",
    )
    assert "custom:internal-docs" in reloaded.get_account(acct_a)["services"]
    assert "custom:internal-docs" not in reloaded.get_account(acct_b)["services"]
    with pytest.raises(ValueError, match="credentials"):
        reloaded.register_custom_service(
            acct_a,
            service_id="bad_svc",
            label="Bad",
            url="https://user:secret@example.com",
        )

    # Atomic save leaves no .tmp artifacts and persists zero secret keys.
    assert [p.name for p in reg_path.parent.iterdir()] == ["registry.json"]
    raw_text = reg_path.read_text(encoding="utf-8")
    assert "secret" not in raw_text
    assert "access_token" not in raw_text


def test_chrome_profile_discovery_bom_and_empty_env_isolation(tmp_path: Path) -> None:
    # Empty env must not fall back to reading the host machine's real Local State.
    empty_res = cp.discover_chrome_profiles(env={})
    assert empty_res["available"] is False
    assert empty_res["profiles"] == []

    user_data = tmp_path / "User Data"
    user_data.mkdir(parents=True)
    (user_data / "Profile 1").mkdir()
    (user_data / "Profile 7").mkdir()
    (user_data / "Local State").write_text(
        json.dumps(
            {
                "profile": {
                    "last_used": "Default",
                    "info_cache": {
                        "Default": {"name": "Personal", "user_name": "demovedu1345@gmail.com"},
                        "Profile 1": {"name": "Work", "user_name": "alex.rivera@example.com"},
                    },
                }
            }
        ),
        encoding="utf-8-sig",
    )
    discovered = cp.discover_chrome_profiles(user_data=user_data)
    assert discovered["available"] is True
    assert len(discovered["profiles"]) == 2
    # On-disk profile directory must NOT fall back to last_used when absent from Local State.
    assert cp.resolve_chrome_profile_directory("Profile 7", user_data=user_data, env={}) == (
        "Profile 7"
    )
    # Truly nonexistent profile directory must return None, never fall back to last_used.
    assert cp.resolve_chrome_profile_directory("Profile 999", user_data=user_data, env={}) is None
    # Unknown email must not silently resolve to another account's last_used profile.
    assert cp.resolve_chrome_profile_directory(
        "unknown@example.com", user_data=user_data, env={}
    ) is None


def test_open_url_windows_prioritizes_chrome_and_passes_profile_when_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    edge = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
    chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    user_data = tmp_path / "User Data"
    user_data.mkdir(parents=True)
    (user_data / "Local State").write_text(
        json.dumps(
            {
                "profile": {
                    "last_used": "Default",
                    "info_cache": {
                        "Default": {"name": "Account A", "user_name": "demovedu1345@gmail.com"},
                        "Profile 7": {
                            "name": "Account B",
                            "user_name": "alex.rivera@example.com",
                        },
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    caps = types.SimpleNamespace(display_present=True)
    popen_calls: list[list[str]] = []
    monkeypatch.setattr(cp, "detect_platform", lambda: "win32")
    monkeypatch.setattr(cp, "chrome_user_data_dir", lambda _env=None: user_data)
    monkeypatch.setattr(op, "detect_capabilities", lambda: caps)
    monkeypatch.setattr(op, "detect_platform", lambda: "win32")
    monkeypatch.setattr(op, "_windows_browser_candidates", lambda: [edge, chrome])
    monkeypatch.setattr(op, "_windows_default_browser_profile", lambda: "Default")
    monkeypatch.setattr(op, "configured_chrome_profile", lambda: None)
    monkeypatch.setattr(op.subprocess, "Popen", lambda argv, **_kw: popen_calls.append(argv))

    url = "https://accounts.google.com/o/oauth2/v2/auth?client_id=1&login_hint=k"
    assert op.open_url(url, chrome_profile="Profile 7") is True
    assert op.open_url(url, chrome_profile="alex.rivera@example.com") is True
    assert popen_calls == [
        [chrome, "--profile-directory=Profile 7", url],
        [chrome, "--profile-directory=Profile 7", url],
    ]


def test_open_url_macos_and_linux_resolve_chrome_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_data = tmp_path / "User Data"
    user_data.mkdir(parents=True)
    (user_data / "Local State").write_text(
        json.dumps(
            {
                "profile": {
                    "info_cache": {
                        "Profile 4": {
                            "name": "Visuals",
                            "user_name": "visuals.marketings@gmail.com",
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    caps = types.SimpleNamespace(display_present=True)
    run_calls: list[list[str]] = []
    popen_calls: list[list[str]] = []

    monkeypatch.setattr(cp, "chrome_user_data_dir", lambda _env=None: user_data)
    monkeypatch.setattr(op, "detect_capabilities", lambda: caps)

    def _fake_run(argv: list[str], **_kw: Any) -> types.SimpleNamespace:
        run_calls.append(argv)
        return types.SimpleNamespace(returncode=0)

    with patch.object(op, "detect_platform", return_value="darwin"), patch.object(
        cp, "detect_platform", return_value="darwin"
    ), patch.object(op.subprocess, "run", side_effect=_fake_run):
        assert op.open_url("https://chatgpt.com", chrome_profile="visuals.marketings@gmail.com")
    assert run_calls == [
        [
            "open",
            "-na",
            "Google Chrome",
            "--args",
            "--profile-directory=Profile 4",
            "https://chatgpt.com",
        ]
    ]

    with patch.object(op, "detect_platform", return_value="linux"), patch.object(
        cp, "detect_platform", return_value="linux"
    ), patch.object(
        op.shutil,
        "which",
        side_effect=lambda name: "/usr/bin/google-chrome" if name == "google-chrome" else None,
    ), patch.object(
        op.subprocess, "Popen", side_effect=lambda argv, **_kw: popen_calls.append(argv)
    ):
        assert op.open_url("https://chatgpt.com", chrome_profile="Visuals")
    assert popen_calls == [
        ["/usr/bin/google-chrome", "--profile-directory=Profile 4", "https://chatgpt.com"]
    ]


def test_windows_browser_candidates_finds_chrome_via_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_chrome = tmp_path / "CustomChrome" / "chrome.exe"
    fake_chrome.parent.mkdir(parents=True)
    fake_chrome.write_text("exe", encoding="utf-8")

    monkeypatch.setattr(op, "_windows_default_browser_exe", lambda: None)
    monkeypatch.setattr(op, "_WINDOWS_BROWSER_RELPATHS", ())
    monkeypatch.setattr(op, "_windows_chrome_registry_exes", lambda: [str(fake_chrome)])
    monkeypatch.setattr(op.shutil, "which", lambda _name: None)

    candidates = op._windows_browser_candidates()
    assert candidates == [str(fake_chrome)]


@pytest.mark.asyncio
async def test_oauth_finish_deletes_token_on_identity_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.accounts.connect import AccountConnectManager, _PendingAccountFlow
    from dodaios.core.plugin_token_store import InMemoryBackend, Tokens, TokenStore
    from dodaios.marketplace.auth import AuthSession, FlowResult

    reg = AccountRegistry(tmp_path / "accounts" / "registry.json")
    store = TokenStore(InMemoryBackend())
    mgr = AccountConnectManager(registry=reg, token_store=store)

    class FakeHandler:
        async def await_completion(self, _session: AuthSession) -> FlowResult:
            return FlowResult(tokens=Tokens(access="wrong-acct-tok"), error=None)

    session = AuthSession(flow_id="flow-mm", plugin_id="gmail", kind="browser_redirect")
    pending = _PendingAccountFlow(
        flow_id="flow-mm",
        account_id="demovedu1345-gmail-com",
        account_email="demovedu1345@gmail.com",
        service_id="gmail",
        plugin_id="gmail",
        handler=FakeHandler(),  # type: ignore[arg-type]
        session=session,
    )
    mgr._pending["flow-mm"] = pending

    async def fake_verify(acct_id: str, service_id: str, **_kw: Any) -> dict[str, Any]:
        assert store.load("gmail", account="demovedu1345@gmail.com") is not None
        return reg.update_service_status(
            acct_id,
            service_id,
            status="failed",
            verified_email="other@gmail.com",
            identity_mismatch=True,
            mismatch_message="Signed in as other@gmail.com, expected demovedu1345@gmail.com.",
            last_error="identity_mismatch",
        )

    monkeypatch.setattr(mgr, "verify_service", fake_verify)
    await mgr._finish_plugin_oauth(pending)

    assert store.load("gmail", account="demovedu1345@gmail.com") is None
    svc = reg.get_account("demovedu1345@gmail.com")["services"]["gmail"]
    assert svc["status"] == "failed"
    assert svc["identity_mismatch"] is True
