"""Subscriptions a coding CLI already has on this computer, taken over without a sign-in."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios import agent_accounts, agent_config_parity
from dodaios.agent_accounts import AccountError
from dodaios.ui.web import agent_accounts_routes as routes


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home folder of its own, with the store and the app's account folders beside it."""
    for name in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "GROK_HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setattr(agent_accounts, "_store_path", lambda: tmp_path / "accounts.json")
    monkeypatch.setattr(agent_accounts, "_accounts_root", lambda: tmp_path / "dirs")
    monkeypatch.setattr("dodaios.claude_credentials._keychain_item_exists", lambda _service: False)
    routes._invalidate_accounts_cache()  # noqa: SLF001
    (tmp_path / "home").mkdir()
    return tmp_path / "home"


def _codex(folder: Path, email: str, plan: str = "plus") -> Path:
    claims = {"email": email, "https://api.openai.com/auth": {"chatgpt_plan_type": plan}}
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    tokens = {"id_token": f"h.{body}.s", "access_token": "t", "refresh_token": "r"}
    folder.mkdir(parents=True)
    auth = {"auth_mode": "chatgpt", "OPENAI_API_KEY": None, "tokens": tokens}
    (folder / "auth.json").write_text(json.dumps(auth), encoding="utf-8")
    return folder


def _claude(folder: Path, email: str, tier: str = "max") -> Path:
    folder.mkdir(parents=True)
    oauth = {"accessToken": "sk-ant-oat-test", "refreshToken": "r", "subscriptionType": tier}
    (folder / ".credentials.json").write_text(json.dumps({"claudeAiOauth": oauth}), "utf-8")
    identity = {"oauthAccount": {"emailAddress": email}}
    (folder / ".claude.json").write_text(json.dumps(identity), encoding="utf-8")
    return folder


def test_a_second_login_folder_is_found_with_its_plan(home: Path) -> None:
    _codex(home / ".codex", "me@example.com")
    work = _codex(home / ".codex-work", "work@example.com", "pro")
    _claude(home / ".claude_team", "team@example.com")
    (login,) = agent_accounts.found_logins("codex")
    assert (login.account.label, login.email, login.plan) == (
        "work", "work@example.com", "ChatGPT Pro",
    )  # fmt: skip
    assert login.account.config_dir == work
    (login,) = agent_accounts.found_logins("claude")
    assert (login.account.label, login.plan) == ("team", "Claude Max")


def test_a_backup_a_signed_out_folder_and_a_file_are_no_logins(home: Path) -> None:
    _codex(home / ".codex", "me@example.com")
    _codex(home / ".codex.bak", "ME@example.com")
    (home / ".codex-empty").mkdir()
    (home / ".codex-notes").write_text("x", encoding="utf-8")
    assert agent_accounts.found_logins("codex") == []


def test_taking_a_login_over_uses_its_folder_and_offers_it_no_more(home: Path) -> None:
    work = _codex(home / ".codex-work", "work@example.com")
    account = agent_accounts.adopt_login("codex", str(work))
    assert agent_accounts.found_logins("codex") == []
    stored = agent_accounts.resolve(account.id)
    assert stored is not None and stored.external and stored.config_dir == work
    assert agent_accounts.env_overrides("codex", account.id) == {"CODEX_HOME": str(work)}
    # It waits to be picked: the login in use stays the one it was.
    assert agent_accounts.active_account("codex").builtin
    assert agent_accounts.rename_account(account.id, "Office").external


def test_only_a_found_folder_can_be_taken_over(home: Path, tmp_path: Path) -> None:
    elsewhere = _codex(tmp_path / "elsewhere", "other@example.com")
    with pytest.raises(AccountError):
        agent_accounts.adopt_login("codex", str(elsewhere))


def test_the_persons_folder_is_neither_changed_nor_erased(home: Path) -> None:
    native = _codex(home / ".codex", "me@example.com")
    (native / "config.toml").write_text('approval_policy = "never"\n', encoding="utf-8")
    (native / "prompts").mkdir()
    (native / "prompts" / "mine.md").write_text("x", encoding="utf-8")
    work = _codex(home / ".codex-work", "work@example.com")
    (work / "config.toml").write_text('model = "gpt-6"\n', encoding="utf-8")
    before = {p.name: p.read_bytes() for p in work.iterdir()}

    account = agent_accounts.adopt_login("codex", str(work))
    agent_config_parity.share_user_setup("codex", account.id)
    agent_config_parity.ensure_parity("codex", account.id)
    agent_accounts.inherit_default_mode("codex", account.id)
    assert {p.name: p.read_bytes() for p in work.iterdir()} == before

    agent_accounts.delete_account(account.id, remove_files=True)
    assert agent_accounts.resolve(account.id) is None
    assert {p.name: p.read_bytes() for p in work.iterdir()} == before


def test_the_routes_list_and_add_a_found_login(home: Path) -> None:
    work = _codex(home / ".codex-work", "work@example.com")
    app = FastAPI()
    app.include_router(routes.router)
    with TestClient(app) as client:
        (login,) = client.get("/api/agent-accounts/found").json()["logins"]
        assert (login["email"], login["plan"]) == ("work@example.com", "ChatGPT Plus")
        body = {"platform": "codex", "config_dir": login["config_dir"]}
        added = client.post("/api/agent-accounts/found", json=body).json()["account"]
        assert (added["config_dir"], added["connected"]) == (str(work), True)
        assert client.get("/api/agent-accounts/found").json()["logins"] == []
        assert client.post("/api/agent-accounts/found", json=body).status_code == 422
