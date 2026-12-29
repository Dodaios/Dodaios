"""Per-client MCP credentials: issue, scope, verify, revoke.

The properties that matter are the ones a leak or a mistake would expose: the
secret is never persisted, a revoked token is dead immediately, and a scope
cannot be talked past — a `read` token does not merely get refused, it is never
offered the tools it may not call.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dodaios.mcp.agents import tokens as tk


@pytest.fixture
def store(tmp_path: Path) -> tk.TokenStore:
    return tk.TokenStore(tmp_path / "mcp_tokens.json")


def test_a_token_is_returned_once_and_stored_only_as_a_hash(store: tk.TokenStore) -> None:
    token, secret = store.issue(name="Claude Desktop - MacBook", scope="work")

    assert secret.startswith("jarvis_mcp_")
    assert token.token_id in secret
    # jarvis_mcp_<id>_<secret>: the file must not even hold the last part.
    secret_part = secret.split("_", 3)[3]
    assert secret_part and secret_part not in store.path.read_text(encoding="utf-8")
    # The public view is what a UI or a log may show.
    public = token.to_public()
    assert "secret_hash" not in public
    assert public["name"] == "Claude Desktop - MacBook"
    assert public["revoked"] is False


def test_verify_accepts_the_real_secret_and_nothing_else(store: tk.TokenStore) -> None:
    token, secret = store.issue(name="Cursor", scope="read")

    assert store.verify(secret) is not None
    assert store.verify(secret).token_id == token.token_id
    assert store.verify(secret + "x") is None
    assert store.verify(f"jarvis_mcp_{token.token_id}_wrong") is None
    assert store.verify("some-control-key") is None
    assert store.verify(None) is None
    assert store.verify("") is None


def test_verify_stamps_last_use(store: tk.TokenStore) -> None:
    _token, secret = store.issue(name="Phone")
    assert store.list()[0].last_used_ms == 0

    store.verify(secret)

    assert store.list()[0].last_used_ms > 0, "the owner must be able to see what is in use"


def test_revoking_one_client_leaves_the_others(store: tk.TokenStore) -> None:
    keep, keep_secret = store.issue(name="Laptop")
    drop, drop_secret = store.issue(name="Old phone")

    store.revoke(drop.token_id)

    assert store.verify(drop_secret) is None
    assert store.verify(keep_secret) is not None
    assert {t.token_id for t in store.list()} == {keep.token_id}
    # The record survives revocation, so "what happened to that client?" has an answer.
    assert drop.token_id in {t.token_id for t in store.list(include_revoked=True)}


def test_tokens_survive_a_reload(tmp_path: Path) -> None:
    first = tk.TokenStore(tmp_path / "mcp_tokens.json")
    _token, secret = first.issue(name="Desktop")

    second = tk.TokenStore(tmp_path / "mcp_tokens.json")

    assert second.verify(secret) is not None


def test_a_corrupt_file_does_not_lock_anyone_out(tmp_path: Path) -> None:
    path = tmp_path / "mcp_tokens.json"
    path.write_text("{ not json at all", encoding="utf-8")
    store = tk.TokenStore(path)

    assert store.list() == []
    # And it can still be written to — the owner re-pairs and moves on.
    _token, secret = store.issue(name="Fresh")
    assert store.verify(secret) is not None


def test_a_revocation_from_another_process_holds_and_stays(tmp_path: Path) -> None:
    path = tmp_path / "mcp_tokens.json"
    running_app = tk.TokenStore(path)
    token, secret = running_app.issue(name="Old laptop", scope="full")
    assert running_app.verify(secret) is not None

    tk.TokenStore(path).revoke(token.token_id)
    running_app.get(token.token_id).last_used_ms -= 61_000  # the next use stamps the file

    assert running_app.verify(secret) is None
    assert tk.TokenStore(path).verify(secret) is None, "the stamp erased the revocation"


def test_a_revoke_that_could_not_be_saved_can_be_repeated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "mcp_tokens.json"
    store = tk.TokenStore(path)
    token, secret = store.issue(name="Old laptop")

    def in_use(self: Path, target: Path) -> Path:
        raise PermissionError("file in use")

    with monkeypatch.context() as patched:
        patched.setattr(Path, "replace", in_use)
        with pytest.raises(PermissionError):
            store.revoke(token.token_id)
    assert [p.name for p in tmp_path.iterdir()] == [path.name], "no copy is left behind"

    store.revoke(token.token_id)
    assert tk.TokenStore(path).verify(secret) is None


def test_the_token_file_is_private_from_its_first_byte(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    import stat

    if os.name != "posix":
        pytest.skip("POSIX file modes")
    path = tmp_path / "mcp_tokens.json"
    _token, secret = tk.TokenStore(path).issue(name="Laptop")
    modes: list[int] = []
    # Only records, so what is left is the mode the file was created with.
    monkeypatch.setattr(tk, "_restrict", lambda p: modes.append(stat.S_IMODE(p.stat().st_mode)))
    old = os.umask(0o022)
    try:
        assert tk.TokenStore(path).verify(secret) is not None  # stamps the last use
    finally:
        os.umask(old)
    assert modes and set(modes) == {0o600}


def test_issue_refuses_a_nameless_or_unknown_scope(store: tk.TokenStore) -> None:
    with pytest.raises(tk.TokenError, match="needs a name"):
        store.issue(name="   ")
    with pytest.raises(tk.TokenError, match="scope must be"):
        store.issue(name="X", scope="admin")


# ------------------------------------------------------------------ scopes


def test_read_scope_gets_no_spending_tool() -> None:
    assert tk.allows("read", "agents_list", dangerous=False) is True
    assert tk.allows("read", "ecosystem_status", dangerous=False) is True
    assert tk.allows("read", "agent_chat", dangerous=True) is False
    assert tk.allows("read", "quest_post", dangerous=True) is False
    assert tk.allows("read", "kill_switch", dangerous=True) is False


def test_work_scope_spends_but_does_not_govern() -> None:
    assert tk.allows("work", "agent_chat", dangerous=True) is True
    assert tk.allows("work", "quest_post", dangerous=True) is True
    assert tk.allows("work", "agent_assign", dangerous=True) is True
    # Governance decides what the ecosystem may do — that stays with the owner.
    assert tk.allows("work", "kill_switch", dangerous=True) is False
    assert tk.allows("work", "approval_resolve", dangerous=True) is False


def test_full_scope_is_everything() -> None:
    for name in ("kill_switch", "approval_resolve", "agent_chat", "agents_list"):
        assert tk.allows("full", name, dangerous=True) is True


def test_every_dangerous_tool_is_classified() -> None:
    """No tool may be dangerous and yet fall outside all three scopes."""
    from dodaios.mcp.agents import TOOLS

    for tool in TOOLS:
        reachable = [s for s in tk.SCOPES if tk.allows(s, tool.name, dangerous=tool.dangerous)]
        assert reachable, f"{tool.name} is callable by no scope at all"
        if not tool.dangerous:
            assert reachable == list(tk.SCOPES), f"{tool.name} is safe but not readable"


#: What a ``read`` token may call: tools that only look. A tool that is added
#: later is not readable until it is listed here on purpose.
READ_TOOLS = {
    "routine_status",
    "ecosystem_status",
    "agents_list",
    "agent_get",
    "capabilities_list",
    "agent_inbox",
    "board_events",
    "quests_list",
    "quest_get",
    "rooms_list",
    "approvals_list",
    "ecosystem_export",
}

#: What a ``work`` token may call on top of looking.
WORK_TOOLS = {
    "agent_chat",
    "agent_message",
    "agent_assign",
    "agent_create",
    "quest_post",
    "quest_cancel",
    "quest_retry",
    "room_open",
    "room_say",
    "room_settle",
}


def _tools_for(scope: str) -> set[str]:
    from dodaios.mcp.agents import TOOLS

    return {t.name for t in TOOLS if tk.allows(scope, t.name, dangerous=t.dangerous)}


def test_a_read_token_reaches_only_the_tools_that_look() -> None:
    """Hiring an agent and opening a room change the house; ``read`` must not."""
    assert _tools_for("read") == READ_TOOLS
    for name in ("agent_create", "room_open"):
        assert name not in _tools_for("read"), name


def test_a_work_token_adds_the_working_tools_and_nothing_that_governs() -> None:
    assert _tools_for("work") == READ_TOOLS | WORK_TOOLS


def test_looks_like_token_separates_credentials(store: tk.TokenStore) -> None:
    _token, secret = store.issue(name="X")
    assert tk.looks_like_token(secret) is True
    assert tk.looks_like_token("a-plain-control-key") is False
    assert tk.looks_like_token(None) is False
