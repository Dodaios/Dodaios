"""Subscriptions that hold one login: how each is recognised and signed in to."""

from __future__ import annotations

from pathlib import Path

import pytest

from dodaios import agent_accounts, single_logins
from dodaios.workspace import agents as workspace_agents


@pytest.fixture
def kimi_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("KIMI_CODE_HOME", str(tmp_path))
    monkeypatch.setattr(workspace_agents, "kimi_generation", lambda: workspace_agents.KIMI_CURRENT)
    return tmp_path


def _connected(platform: str) -> bool:
    login = single_logins.get(platform)
    assert login is not None
    return bool(login.to_dict()["account"]["connected"])


def test_every_single_login_is_a_registered_cli_that_cannot_hold_several() -> None:
    names = [login.platform for login in single_logins.SINGLE_LOGINS]
    assert set(names) <= set(workspace_agents.coding_agent_names())
    assert not set(names) & set(agent_accounts.platforms())


def test_kimi_is_signed_in_by_its_own_login_file_only(kimi_home: Path) -> None:
    assert not _connected("kimi")
    credentials = kimi_home / "credentials"
    (credentials / "mcp").mkdir(parents=True)
    (credentials / "mcp" / "server.json").write_text("{}", encoding="utf-8")
    assert not _connected("kimi")
    (credentials / "kimi.json").write_text("{}", encoding="utf-8")
    assert _connected("kimi")


def test_glm_is_signed_in_by_its_saved_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(workspace_agents, "glm_spawn_env", lambda: None)
    assert not _connected("glm")
    monkeypatch.setattr(workspace_agents, "glm_spawn_env", lambda: {"ANTHROPIC_BASE_URL": "x"})
    assert _connected("glm")
    glm = single_logins.get("glm")
    assert glm is not None
    assert glm.to_dict()["key_slot"] == "zai_api_key"
    assert glm.to_dict()["key_url"].startswith("https://")


def test_the_sign_in_runs_the_clis_own_command(
    monkeypatch: pytest.MonkeyPatch, kimi_home: Path
) -> None:
    account = single_logins.resolve("kimi:default")
    assert account is not None
    monkeypatch.setattr(agent_accounts, "_cached_which", lambda name: f"/bin/{name}")
    argv, _title = agent_accounts.login_command(account)
    assert argv == ["/bin/kimi", "login"]
    monkeypatch.setattr(agent_accounts, "_cached_which", lambda name: None)
    with pytest.raises(FileNotFoundError, match="Kimi Code is not installed"):
        agent_accounts.login_command(account)


def test_only_known_default_accounts_resolve() -> None:
    assert single_logins.resolve("claude:default") is None
    assert single_logins.resolve("kimi:other") is None


@pytest.mark.asyncio
async def test_the_account_list_names_them_all(monkeypatch: pytest.MonkeyPatch) -> None:
    from dodaios.ui.web import agent_accounts_routes as routes

    monkeypatch.setattr(routes, "_collect", lambda: {"platforms": []})
    listed = await routes.list_accounts()
    assert [row["platform"] for row in listed["single_logins"]] == [
        "antigravity",
        "devin",
        "kimi",
        "glm",
    ]
    resets = await routes.list_account_resets("kimi:default")
    assert resets["status"] == "unsupported"
