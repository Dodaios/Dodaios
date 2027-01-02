"""Security tests for Lote 8.1: Delegated Worker Authorization Envelope."""

from __future__ import annotations

import threading
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from dodaios.agent_chat.authorization import (
    DelegatedAuthorizationError,
    EnvelopeRegistry,
    WorkerAuthorizationEnvelope,
    get_default_registry,
    resolve_active_envelope,
)
from dodaios.agent_chat.folder_tools import folder_tools
from dodaios.agent_chat.tools import execute_tool
from dodaios.brain.workspace_git_tool import WorkspaceGitTool
from dodaios.core.protocols import ExecutionContext


def _ctx(config: dict[str, Any] | None = None) -> ExecutionContext:
    return ExecutionContext(
        trace_id=uuid4(),
        user_utterance="run tool",
        config=dict(config or {}),
        memory_read=None,
    )


class _StubGateway:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def run(self, payload: dict[str, Any], *, trace_id: str) -> dict[str, Any]:
        self.calls.append(payload)
        return {"status": "ok", "success": True, "op": payload.get("op")}


def test_envelope_is_immutable(tmp_path: Path) -> None:
    env = WorkerAuthorizationEnvelope(
        session_id="sess-1",
        worker_id="worker-1",
        allowed_roots=(tmp_path,),
    )
    with pytest.raises(FrozenInstanceError):
        env.allow_shell = True  # type: ignore[misc]


def test_authorize_tool_fail_closed_and_precedence(tmp_path: Path) -> None:
    env = WorkerAuthorizationEnvelope(
        session_id="sess-1",
        worker_id="worker-1",
        allowed_roots=(tmp_path,),
        allowed_tools=frozenset({"Read", "Write", "RunCommand"}),
        denied_tools=frozenset({"Write"}),
        allow_shell=False,
    )
    env.authorize_tool("Read")

    with pytest.raises(DelegatedAuthorizationError) as exc_denied:
        env.authorize_tool("Write")
    assert exc_denied.value.code == "tool_denied"
    assert isinstance(exc_denied.value, PermissionError)

    with pytest.raises(DelegatedAuthorizationError) as exc_shell:
        env.authorize_tool("RunCommand")
    assert exc_shell.value.code == "shell_denied"

    with pytest.raises(DelegatedAuthorizationError) as exc_not_allowed:
        env.authorize_tool("Edit")
    assert exc_not_allowed.value.code == "tool_not_allowed"

    with pytest.raises(DelegatedAuthorizationError) as exc_empty:
        env.authorize_tool("   ")
    assert exc_empty.value.code == "invalid_tool"


def test_authorize_path_enforces_roots_traversal_and_junctions(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    inside_file = root / "src" / "main.py"
    inside_file.parent.mkdir()
    inside_file.write_text("print('ok')\n", encoding="utf-8")
    outside_file = outside / "secret.txt"
    outside_file.write_text("secret", encoding="utf-8")

    # Empty allowed_roots fails closed.
    no_roots = WorkerAuthorizationEnvelope(session_id="s", worker_id="w")
    with pytest.raises(DelegatedAuthorizationError) as exc_empty:
        no_roots.authorize_path("src/main.py", cwd=root)
    assert exc_empty.value.code == "no_allowed_roots"

    env = WorkerAuthorizationEnvelope(
        session_id="s",
        worker_id="w",
        allowed_roots=(root,),
    )
    assert env.authorize_path("src/main.py", cwd=root) == inside_file.resolve()
    assert env.authorize_path(inside_file) == inside_file.resolve()

    with pytest.raises(DelegatedAuthorizationError) as exc_outside:
        env.authorize_path(outside_file)
    assert exc_outside.value.code == "path_outside_root"

    with pytest.raises(DelegatedAuthorizationError) as exc_trav:
        env.authorize_path("../outside/secret.txt", cwd=root)
    assert exc_trav.value.code in {"traversal", "path_outside_root"}

    with pytest.raises(DelegatedAuthorizationError) as exc_junction:
        env.authorize_path(
            "src/main.py",
            cwd=root,
            is_reparse_or_symlink=lambda p: p.name == "src",
        )
    assert exc_junction.value.code == "symlink_or_junction"


def test_authorize_git_op_fail_closed() -> None:
    readonly_env = WorkerAuthorizationEnvelope(
        session_id="s", worker_id="w", allow_git_write=False
    )
    readonly_env.authorize_git_op("state")
    readonly_env.authorize_git_op("worktrees")
    readonly_env.authorize_git_op("pull_requests")

    for op in ("commit", "push", "pull_request", "worktree_create", "unknown_mutating_op"):
        with pytest.raises(DelegatedAuthorizationError) as exc:
            readonly_env.authorize_git_op(op)
        assert exc.value.code == "git_write_denied"

    writer_env = WorkerAuthorizationEnvelope(session_id="s", worker_id="w", allow_git_write=True)
    writer_env.authorize_git_op("commit")
    writer_env.authorize_git_op("push")


def test_authorize_mcp_server() -> None:
    restricted = WorkerAuthorizationEnvelope(
        session_id="s",
        worker_id="w",
        allowed_mcp_servers=frozenset({"docs", "github"}),
    )
    restricted.authorize_mcp_server("docs")
    with pytest.raises(DelegatedAuthorizationError) as exc:
        restricted.authorize_mcp_server("prod-db")
    assert exc.value.code == "mcp_server_denied"

    deny_all = WorkerAuthorizationEnvelope(
        session_id="s", worker_id="w", allowed_mcp_servers=frozenset()
    )
    with pytest.raises(DelegatedAuthorizationError):
        deny_all.authorize_mcp_server("docs")


def test_narrow_is_strictly_monotonic(tmp_path: Path) -> None:
    parent_root = tmp_path / "repo" / "pkg"
    sibling_root = tmp_path / "other"
    sub_root = parent_root / "sub"
    sub_root.mkdir(parents=True)
    sibling_root.mkdir(parents=True)

    parent = WorkerAuthorizationEnvelope(
        session_id="sess-parent",
        worker_id="lead",
        allowed_roots=(parent_root,),
        allowed_tools=frozenset({"Read", "Edit", "Ls"}),
        denied_tools=frozenset({"RunCommand"}),
        allow_git_write=False,
        allow_shell=False,
        allowed_mcp_servers=frozenset({"docs", "git"}),
    )

    # Child attempts to widen every dimension — all widening must fail/attenuate.
    child = parent.narrow(
        worker_id="child-1",
        allowed_roots=(tmp_path / "repo", sibling_root),  # broader parent & unrelated sibling
        allowed_tools=("Read", "Write", "RunCommand"),
        denied_tools=("Edit",),
        allow_git_write=True,
        allow_shell=True,
        allowed_mcp_servers=("docs", "admin-mcp"),
    )

    assert child.parent_envelope_id == parent.envelope_id
    assert child.session_id == "sess-parent"
    # Broad parent intersected with parent_root stays parent_root; sibling is dropped.
    assert child.allowed_roots == (parent_root.resolve(),)
    # Allowed tools intersected and denied tools unioned.
    assert child.allowed_tools == frozenset({"Read"})
    assert child.denied_tools == frozenset({"RunCommand", "Edit"})
    # Boolean AND keeps write/shell False.
    assert child.allow_git_write is False
    assert child.allow_shell is False
    # MCP servers intersected.
    assert child.allowed_mcp_servers == frozenset({"docs"})

    # Narrowing to a sub-directory strictly narrows allowed_roots.
    grandchild = child.narrow(worker_id="child-2", allowed_roots=(sub_root,))
    assert grandchild.allowed_roots == (sub_root.resolve(),)
    assert grandchild.parent_envelope_id == child.envelope_id


def test_registry_thread_safe_and_resolution_precedence(tmp_path: Path) -> None:
    reg = EnvelopeRegistry()
    sess_env = WorkerAuthorizationEnvelope(
        session_id="sess-1", worker_id="sess-default", allowed_roots=(tmp_path,)
    )
    worker_env = WorkerAuthorizationEnvelope(
        session_id="sess-1", worker_id="worker-a", allowed_roots=(tmp_path,)
    )
    explicit_env = WorkerAuthorizationEnvelope(
        session_id="sess-1", worker_id="explicit", allowed_roots=(tmp_path,)
    )

    reg.register(sess_env, bind_session=True)
    reg.register(worker_env)

    assert resolve_active_envelope(session_id="sess-1", registry=reg) is sess_env
    assert (
        resolve_active_envelope(worker_id="worker-a", session_id="sess-1", registry=reg)
        is worker_env
    )
    assert (
        resolve_active_envelope(
            worker_id="worker-a", session_id="sess-1", envelope=explicit_env, registry=reg
        )
        is explicit_env
    )

    # Concurrent register/get/revoke smoke test.
    errors: list[Exception] = []

    def _churn(idx: int) -> None:
        try:
            e = WorkerAuthorizationEnvelope(
                session_id=f"s-{idx}", worker_id=f"w-{idx}", allowed_roots=(tmp_path,)
            )
            reg.register(e, bind_session=True)
            assert reg.get(worker_id=f"w-{idx}") is e
            assert reg.revoke(worker_id=f"w-{idx}") is True
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=_churn, args=(i,)) for i in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []


@pytest.mark.asyncio
async def test_folder_tools_and_execute_tool_enforce_envelope(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    outside = tmp_path / "outside"
    repo.mkdir()
    outside.mkdir()
    ok_file = repo / "hello.txt"
    ok_file.write_text("hello world\n", encoding="utf-8")
    secret = outside / "secret.txt"
    secret.write_text("do not read\n", encoding="utf-8")

    env = WorkerAuthorizationEnvelope(
        session_id="s-tools",
        worker_id="w-tools",
        allowed_roots=(repo,),
        allowed_tools=frozenset({"Read", "Ls"}),
        allow_shell=False,
    )

    # Direct execute_tool: inside root allowed.
    out, is_err = await execute_tool("Read", {"file_path": "hello.txt"}, cwd=repo, envelope=env)
    assert is_err is False
    assert "hello world" in out

    # Direct execute_tool: outside root denied.
    out, is_err = await execute_tool("Read", {"file_path": str(secret)}, cwd=repo, envelope=env)
    assert is_err is True
    assert "path_outside_root" in out

    # Direct execute_tool: shell tool denied.
    out, is_err = await execute_tool("RunCommand", {"command": "echo hi"}, cwd=repo, envelope=env)
    assert is_err is True
    assert "shell_denied" in out

    # FolderTool wrapper with envelope.
    tools = folder_tools(repo, envelope=env)
    res_ok = await tools["Read"].execute({"file_path": "hello.txt"}, _ctx())
    assert res_ok.success is True
    res_denied = await tools["Write"].execute(
        {"file_path": "new.txt", "content": "x"}, _ctx()
    )
    assert res_denied.success is False
    assert "tool_not_allowed" in (res_denied.error or "")

    # Un-enveloped callers preserve backward compatibility.
    plain_tools = folder_tools(repo)
    res_plain = await plain_tools["Read"].execute({"file_path": str(secret)}, _ctx())
    assert res_plain.success is True
    assert "do not read" in res_plain.output


@pytest.mark.asyncio
async def test_workspace_git_tool_enforces_envelope_and_preserves_unenveloped(
    tmp_path: Path,
) -> None:
    gateway = _StubGateway()
    reg = get_default_registry()
    worker_id = f"git-worker-{uuid4().hex}"
    env = WorkerAuthorizationEnvelope(
        session_id="s-git",
        worker_id=worker_id,
        allowed_roots=(tmp_path,),
        allow_git_write=False,
    )
    reg.register(env)
    try:
        tool = WorkspaceGitTool(gateway)

        # Read-only git op passes under read-only envelope.
        res_state = await tool.execute({"op": "state"}, _ctx({"worker_id": worker_id}))
        assert res_state.success is True

        # Mutating git op is blocked before hitting gateway.
        res_commit = await tool.execute(
            {"op": "commit", "message": "wip"}, _ctx({"worker_id": worker_id})
        )
        assert res_commit.success is False
        assert "git_write_denied" in (res_commit.error or "")
        assert [c["op"] for c in gateway.calls] == ["state"]

        # Un-enveloped caller still passes through unchanged.
        res_plain = await tool.execute({"op": "commit", "message": "ok"}, _ctx())
        assert res_plain.success is True
        assert [c["op"] for c in gateway.calls] == ["state", "commit"]
    finally:
        reg.revoke(worker_id=worker_id)
