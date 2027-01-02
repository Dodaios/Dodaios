"""Real stores, HTTP and Git. No provider traffic, user checkouts or provider credentials."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat import handoff, handoff_cloud, handoff_computer, service
from dodaios.agent_chat.catalog import SUBSCRIPTION_ACCOUNT
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.handoff_workspace import Refused, collect, git
from dodaios.agent_chat.remote_cli_detached import start_detached_script, worker_script
from dodaios.agent_chat.runner_cli import cloud, cloud_history, cloud_runner, codex_cloud_ws
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.computers.remote_os import RemoteHost
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.ui.web import agent_chat_routes as routes


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "source"
    root.mkdir()
    git(root, "init", "-b", "main", "--template=", isolated=True)
    (root / "app.txt").write_text("initial\n", encoding="utf-8")
    (root / "old.txt").write_text("obsolete\n", encoding="utf-8")
    git(root, "add", ".", isolated=True)
    git(
        root,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@localhost",
        "commit",
        "-qm",
        "base",
        isolated=True,
    )
    git(root, "remote", "add", "origin", "https://github.com/example/checkpoint.git", isolated=True)
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    (root / "old.txt").unlink()
    (root / "app.txt").write_text("staged\n", encoding="utf-8")
    git(root, "add", "app.txt", isolated=True)
    (root / "app.txt").write_text("working\n", encoding="utf-8")
    (root / "extra.txt").write_text("untracked\n", encoding="utf-8")
    return root


def test_snapshot_is_private_and_index_untouched(repo: Path, tmp_path: Path) -> None:
    (repo / ".env").write_text("private", encoding="utf-8")
    (repo / "prod.env").write_text("no pattern knows this", encoding="utf-8")
    (repo / "notes").write_text("token = 'long-value'", encoding="utf-8")
    (repo / ".gitignore").write_text("ignore\n", encoding="utf-8")
    (repo / "ignore").write_text("private", encoding="utf-8")
    before = (repo / ".git" / "index").read_bytes()
    snap = collect(str(repo), delta=False)
    assert sorted(snap.omitted) == [".env", "notes", "prod.env"]
    target = tmp_path / "copy"
    target.mkdir()
    snap.materialize(target)
    assert git(target, "ls-files").splitlines() == [b".gitignore", b"app.txt", b"extra.txt"]
    assert git(target, "remote") == b""
    assert git(target, "rev-list", "--count", "HEAD").strip() == b"1"
    assert (target / "app.txt").read_text() == "working\n"
    assert (repo / ".git" / "index").read_bytes() == before
    assert git(repo, "show", ":app.txt").strip() == b"staged"
    with pytest.raises(Refused, match="unsafe"):
        collect(str(repo), delta=True)


def test_published_delta_round_trip(repo: Path, tmp_path: Path) -> None:
    work = collect(str(repo), delta=True)
    assert work.repo == "example/checkpoint"
    assert work.branch == "main"
    dest = tmp_path / "clone"
    git(repo, "clone", "--no-local", "--template=", str(repo), str(dest), isolated=True)
    (dest / "changes.patch").write_bytes(work.patch.encode())
    git(dest, "apply", "changes.patch", isolated=True)
    assert not (dest / "old.txt").exists()
    assert (dest / "extra.txt").read_text() == "untracked\n"
    assert (dest / "app.txt").read_text() == "working\n"
    (repo / "app.txt").write_text("password=hidden-value", encoding="utf-8")
    with pytest.raises(Refused, match="unsafe"):
        collect(str(repo), delta=True)


def test_an_ordinary_file_with_a_secret_like_name_does_not_stop_the_hand_off(repo: Path) -> None:
    """What stays here on a copy to a server is named there; here one such file refused it all."""
    names = ("docker/test.env", "templates/secret.yaml", "ansible/vault.yml", "infra/main.tfstate")
    for name in names:
        (repo / name).parent.mkdir(exist_ok=True)
        (repo / name).write_text("PORT: 8080\n", encoding="utf-8")
    patch = collect(str(repo), delta=True).patch
    assert [name for name in names if f"+++ b/{name}" not in patch] == []
    (repo / "server.key").write_text("x\n", encoding="utf-8")
    with pytest.raises(Refused, match="unsafe"):
        collect(str(repo), delta=True)


@pytest.fixture
def api(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    service = AgentChatService(AgentChatStore(tmp_path / "db"))
    session = service.store.create_session(
        provider="openai-codex", model="", effort="", cwd=str(repo), permission_mode="auto"
    )
    sid = session.session_id
    service.store.append_event(sid, make_event("user_message", {"text": "Finish the report"}))
    service.store.append_event(sid, make_event("assistant_text", {"text": "I saved the draft"}))
    service.store.append_event(sid, make_event("tool_result", {"output": "private trace"}))
    service.store.append_event(sid, make_event("turn_finished", {"status": "done"}))
    machine = SimpleNamespace(
        enabled=True,
        id="pc",
        host_key="test",
        host_fingerprint="fixture",
        name="Desktop",
        username="tester",
        health=SimpleNamespace(status="online"),
    )
    monkeypatch.setattr(handoff, "get_service", lambda: SimpleNamespace(all=lambda: [machine]))
    monkeypatch.setattr(
        handoff.agent_accounts,
        "active_account",
        lambda platform: SimpleNamespace(id="fixture", label="Test"),
    )
    monkeypatch.setattr(routes, "chat_working_folder", lambda *args: str(repo))
    app = FastAPI()
    app.include_router(routes.router)
    app.state.agent_chat = service
    with TestClient(app) as client:
        yield client, service, sid, machine


def _start(client: TestClient, sid: str, target: str) -> dict[str, Any]:
    path = f"/api/agent-chat/sessions/{sid}/handoff"
    context = client.post(path, json={"action": "options"}).json()["text"]
    assert "Finish the report" in context and "I saved the draft" in context
    assert "private trace" not in context
    body = {"action": "preview", "target": target, "text": context, "environment": "env1"}
    response = client.post(path, json=body)
    assert response.status_code == 200, response.text
    preview = response.json()
    return {
        **body,
        "action": "start",
        "id": preview["id"],
        "digest": preview["digest"],
        "confirm": True,
    }


def test_lease_survives_restart_and_duplicate_post(
    api: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client, svc, sid, _ = api
    path = f"/api/agent-chat/sessions/{sid}/handoff"
    calls = []

    async def launch(*args: Any, **kw: Any) -> None:
        calls.append(args)

    async def inspect(*args: Any, **kw: Any) -> dict[str, Any]:
        return {"phase": "running"}

    monkeypatch.setattr(handoff_computer, "launch", launch)
    monkeypatch.setattr(handoff_computer, "inspect", inspect)
    body = _start(client, sid, "codex-cli@pc")
    assert client.post(path, json={**body, "confirm": False}).status_code == 409
    assert client.post(path, json=body).json()["phase"] == "running"
    assert client.post(path, json=body).json()["phase"] == "running"
    assert len(calls) == 1
    change = client.patch(f"/api/agent-chat/sessions/{sid}", json={"computer_id": "cloud"})
    assert change.status_code == 409
    assert client.delete(f"/api/agent-chat/sessions/{sid}").status_code == 409
    assert not svc.store.delete_session(sid)
    recovered = AgentChatStore(tmp_path / "db")
    assert recovered.handoffs.get(sid)["id"] == body["id"]
    assert "Finish the report" not in str(recovered.handoffs.get(sid))
    with pytest.raises(ValueError, match="remote handoff"):
        asyncio.run(svc.send(sid, "do not run"))
    assert client.post(path, json={"action": "release", "id": body["id"]}).status_code == 409
    release = {"action": "release", "id": body["id"], "confirm": True}
    assert client.post(path, json=release).status_code == 409

    async def finished(*args: Any) -> dict[str, Any]:
        return {"phase": "done"}

    monkeypatch.setattr(handoff_computer, "inspect", finished)
    assert client.post(path, json={"action": "check", "id": body["id"]}).json()["phase"] == "done"
    assert (
        client.post(path, json={"action": "release", "id": body["id"], "confirm": True}).json()
        == {}
    )
    assert client.post(path, json=body).status_code == 409
    assert len(calls) == 1


def test_revalidate_worktree_destination_and_busy_state(api: Any, repo: Path) -> None:
    client, svc, sid, machine = api
    path = f"/api/agent-chat/sessions/{sid}/handoff"
    body = _start(client, sid, "codex-cli@pc")
    (repo / "extra.txt").write_text("changed", encoding="utf-8")
    assert client.post(path, json=body).json()["detail"] == "changed"
    machine.health.status = "offline"
    assert client.post(path, json=body).json()["detail"] == "offline"
    svc.store.update_session(sid, permission_mode="plan")
    assert client.post(path, json=body).json()["detail"] == "permissions"
    svc.store.append_event(sid, make_event("turn_started", {"turn_id": "abc"}))
    assert client.post(path, json=body).json()["detail"] == "busy"
    assert not svc.store.handoffs.get(sid)


def test_sleep_before_ack_never_resubmits(api: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _, sid, _ = api
    path = f"/api/agent-chat/sessions/{sid}/handoff"
    calls = []

    async def dropped(*args: Any, **kw: Any) -> None:
        calls.append(args)
        raise TimeoutError("network disconnected after admission")

    async def inspect(*args: Any, **kw: Any) -> dict[str, Any]:
        return {"phase": "done", "answer": "finished offline"}

    monkeypatch.setattr(handoff_computer, "launch", dropped)
    monkeypatch.setattr(handoff_computer, "inspect", inspect)
    body = _start(client, sid, "claude-cli@pc")
    assert client.post(path, json=body).json()["phase"] == "unknown"
    assert client.post(path, json=body).json()["phase"] == "unknown"
    check = client.post(path, json={"id": body["id"], "action": "check"})
    assert check.json()["answer"] == "finished offline"
    assert len(calls) == 1


def test_missing_environment_does_not_submit_or_keep_lease(
    api: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, svc, sid, _ = api
    path = f"/api/agent-chat/sessions/{sid}/handoff"
    body = _start(client, sid, "codex-cli")
    monkeypatch.setattr(handoff_cloud.cli, "_account_env", lambda _: {})
    monkeypatch.setattr(cloud, "_codex_auth_tokens", lambda _: ("fixture", "fixture"))
    monkeypatch.setattr(
        cloud, "resolve_codex_environment", lambda *a, **k: cloud.CodexEnvResolution()
    )
    assert client.post(path, json=body).json()["detail"] == "environment"
    assert svc.store.handoffs.get(sid) == {}
    assert client.post(path, json=body).status_code == 409


@pytest.mark.parametrize("runner", ["codex-cli", "claude-cli", "claude-cli-upload"])
def test_cloud_requires_independent_marker(
    api: Any, monkeypatch: pytest.MonkeyPatch, runner: str, repo: Path
) -> None:
    client, _, sid, _ = api
    path = f"/api/agent-chat/sessions/{sid}/handoff"
    upload = runner == "claude-cli-upload"
    runner = runner.removesuffix("-upload")
    if runner == "claude-cli":
        monkeypatch.setattr(service, "_claude_cli_installed", lambda: True)
        api[1].store.update_session(sid, provider="claude-api", account_id=SUBSCRIPTION_ACCOUNT)
    if upload:
        # Nothing published: the session gets an uploaded copy instead.
        git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    body = _start(client, sid, runner)
    calls = []
    history: list[Any] = []

    async def read(*args: Any) -> Any:
        return history, 0

    async def pty(argv: list[str], **kwargs: Any) -> Any:
        cwd = kwargs["cwd"]
        if upload:
            assert kwargs["env"]["CCR_FORCE_BUNDLE"] == "1"
            assert not git(cwd, "remote")
            assert "working" in (cwd / "app.txt").read_text()
        else:
            # Starts from the published commit: a clean checkout holding no
            # local file, and the local edits only as the reviewed patch.
            assert "CCR_FORCE_BUNDLE" not in kwargs["env"]
            url = git(cwd, "remote", "get-url", "origin").decode().strip()
            assert url == "https://github.com/example/checkpoint.git"
            assert git(cwd, "branch", "--show-current").strip() == b"main"
            assert git(cwd, "rev-parse", "HEAD") == git(repo, "rev-parse", "HEAD")
            assert git(cwd, "status", "--porcelain") == b""
            assert not (cwd / "app.txt").exists()
            assert "+working" in argv[-1] and "+untracked" in argv[-1]
        calls.append(argv[-1])
        return 0, "https://claude.ai/code/session_fixture123\n", "", False

    async def ws(*args: Any, **kwargs: Any) -> Any:
        assert kwargs["submit_only"] and "working" in kwargs["prompt"]
        assert kwargs["checkout"] == {"repositoryId": "github-42", "ref": "main"}
        calls.append(kwargs["prompt"])
        return codex_cloud_ws.CodexWsOutcome(True, True, thread_id="thread_fixture")

    monkeypatch.setattr(cloud_history, "read_prompts", read)
    monkeypatch.setattr(handoff_cloud.cli, "_account_env", lambda _: {})
    monkeypatch.setattr(handoff_cloud.cli, "claude_argv_prefix", lambda: ["test"])
    monkeypatch.setattr(cloud_runner, "run_pty_for_url", pty)
    monkeypatch.setattr(cloud, "_codex_auth_tokens", lambda _: ("fixture", "fixture"))
    monkeypatch.setattr(cloud, "_github_numeric_repo_id", lambda _: 42)
    monkeypatch.setattr(
        cloud,
        "resolve_codex_environment",
        lambda *a, **k: cloud.CodexEnvResolution(
            caas_environments=({"id": "env1", "repository_ids": "github-42"},)
        ),
    )
    monkeypatch.setattr(codex_cloud_ws, "run_codex_cloud_ws_turn", ws)
    response = client.post(path, json=body)
    assert response.json()["phase"] == "unknown", response.text
    history.append(cloud_history.RemotePrompt("id", "some other task"))
    check = {"action": "check", "id": body["id"]}
    assert client.post(path, json=check).json()["phase"] == "unknown"
    history.append(cloud_history.RemotePrompt("id", calls[0]))
    assert client.post(path, json=check).json()["phase"] == "running"
    assert not client.post(path, json=check).json()["verified"]
    tree = api[1].store.handoffs.get(sid)["tree"]
    history[-1].events.extend(
        [
            make_event("assistant_text", {"text": tree}),
            make_event(
                "tool_call", {"call_id": "read", "input": {"command": handoff_cloud._VERIFY}}
            ),
            make_event("tool_result", {"call_id": "read", "output": "a" * 40}),
        ]
    )
    assert not client.post(path, json=check).json()["verified"]
    history[-1].events[-1]["payload"]["output"] = tree
    assert client.post(path, json=check).json()["verified"]
    history[-1].text = calls[0][:80]
    assert not client.post(path, json=check).json()["verified"]
    history[-1].text = calls[0]
    history[-1].status = "done"
    assert client.post(path, json=check).json()["phase"] == "done"
    if runner == "codex-cli":
        query = {"action": "patch", "id": body["id"], "target": runner}
        details = SimpleNamespace(state="ready", diff="+++ b/file.txt\n+reviewed")
        monkeypatch.setattr(cloud_runner, "_cloud_details", lambda *args: details)
        assert client.post(path, json=query).json() == {"patch": details.diff}
        details.diff = "+++ b/.env\n+private"
        assert client.post(path, json=query).json()["detail"] == "unsafe"
        assert client.post(path, json={**query, "id": "f" * 32}).status_code == 409
    assert len(calls) == 1


@pytest.mark.skipif(not Path("/bin/sh").is_file(), reason="POSIX detached process")
def test_real_detach_after_source_disappears(repo: Path, tmp_path: Path) -> None:
    """A fake coding CLI waits until its submitting process and source folder are gone."""
    target = tmp_path / "target"
    target.mkdir()
    key = "a" * 32
    path = handoff_computer.directory(key)

    def shell(script: str) -> str:
        return subprocess.run(
            ["/bin/sh", "-s"],
            cwd=target,
            input=script,
            capture_output=True,
            check=True,
            env={"HOME": str(target), "PATH": "/usr/bin:/bin:/usr/local/bin"},
            encoding="utf-8",
            timeout=15,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        ).stdout

    shell(handoff_computer.prepare_script(path, "sh"))
    folder = target / path
    bundle = handoff_computer._bundle(collect(str(repo), delta=False))
    (folder / "work.b64").write_text(bundle, encoding="utf-8")
    shell(handoff_computer.unpack_script(path))
    (folder / "stdin.init").write_text("Finish the report\n", encoding="utf-8")
    script = worker_script(
        RemoteHost(home=str(target)),
        turn_dir=path,
        remote_cwd=str(folder / "project"),
        argv=[
            "sh",
            "-c",
            'read task; i=0; while [ ! -f ../go ] && [ "$i" -lt 200 ]; '
            "do sleep 0.1; i=$((i+1)); done; test -f ../go || exit 3; "
            'cat app.txt extra.txt > result.txt; echo "$task done"',
        ],
        env={},
        has_initial_stdin=True,
        keep_stdin=False,
    )
    (folder / "worker.sh").write_text(script, encoding="utf-8")
    shell(start_detached_script(path))
    shutil.rmtree(repo)
    (folder / "go").touch()
    for _ in range(100):
        if (folder / "exit.code").exists():
            break
        time.sleep(0.05)
    assert "exit 0\nFinish the report done" in shell(handoff_computer.read_script(key, patch=False))
    patch = shell(handoff_computer.read_script(key, patch=True))
    assert "+working" in patch and "+untracked" in patch


def test_refusal_names_the_files_to_fix(api: Any, repo: Path) -> None:
    client, _, sid, _ = api
    path = f"/api/agent-chat/sessions/{sid}/handoff"
    (repo / ".env.local").write_text("private", encoding="utf-8")
    body = {"action": "preview", "target": "codex-cli", "text": "Go on", "environment": "env1"}
    response = client.post(path, json=body)
    assert response.status_code == 409
    assert response.json() == {"detail": "unsafe", "files": [".env.local"]}
    (repo / ".env.local").unlink()
    for index in range(81):
        (repo / f"scratch{index:02}.txt").write_text("x", encoding="utf-8")
    (repo / "cache").mkdir()
    (repo / "cache" / "one.bin").write_text("x", encoding="utf-8")
    refused = client.post(path, json=body).json()
    assert refused["detail"] == "untracked"
    assert len(refused["files"]) == 20
    assert refused["files"][:2] == ["cache/ (1 files)", "extra.txt"]


def test_oversized_snapshot_is_refused_before_reading(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.agent_chat import handoff_workspace

    monkeypatch.setattr(handoff_workspace, "MAX_BYTES", 8)
    (repo / "logo.png").write_bytes(b"\x89PNG" * 10)
    opened: list[Path] = []

    def read_bytes(self: Path) -> bytes:
        opened.append(self)
        return b""

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    with pytest.raises(Refused, match="size") as refused:
        collect(str(repo), delta=False)
    assert refused.value.files == ["extra.txt (1 KiB)", "app.txt (1 KiB)"]
    assert opened == []


def test_export_follows_the_threads_own_worktree(
    api: Any, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.agentic_ide import session_branches
    from dodaios.ui.web import agentic_ide_git_routes

    client, _, sid, _ = api
    path = f"/api/agent-chat/sessions/{sid}/handoff"
    worktree = tmp_path / "feature"
    git(repo, "worktree", "add", "-q", "-b", "feature", str(worktree), "HEAD", isolated=True)
    (worktree / "feature.txt").write_text("only in the worktree\n", encoding="utf-8")
    stranger = tmp_path / "stranger"
    stranger.mkdir()
    git(stranger, "init", "-q", "--template=", isolated=True)
    found: list[Any] = [session_branches.PaneBranch("feature", str(worktree))]
    monkeypatch.setattr(agentic_ide_git_routes, "thread_branch_record", lambda *a: None)
    monkeypatch.setattr(session_branches, "pane_branch", lambda record: found[0])
    body = {"action": "preview", "target": "codex-cli@pc", "text": "Go on"}
    preview = client.post(path, json=body).json()
    assert Path(preview["folder"]) == worktree.resolve()
    assert "feature.txt" in preview["files"] and "extra.txt" not in preview["files"]
    # A branch in a different repository never replaces the thread's own folder.
    found[0] = session_branches.PaneBranch("main", str(stranger))
    assert Path(client.post(path, json=body).json()["folder"]) == repo


@pytest.mark.skipif(not Path("/bin/sh").is_file(), reason="POSIX shell on the destination")
def test_large_project_starts_from_github_on_a_computer(repo: Path, tmp_path: Path) -> None:
    """The computer clones the published commit and applies the reviewed patch itself."""
    work = collect(str(repo), delta=True)
    published = tmp_path / "published.git"
    git(repo, "clone", "-q", "--bare", "--template=", str(repo), str(published), isolated=True)
    home = tmp_path / "home"
    key = "b" * 32
    folder = home / handoff_computer.directory(key)
    folder.mkdir(parents=True)
    (folder / "changes.patch").write_text(work.patch, encoding="utf-8")
    (home / ".gitconfig").write_text(
        f'[url "{published.as_posix()}"]\n\tinsteadOf = https://github.com/example/checkpoint.git\n'
        "[uploadpack]\n\tallowFilter = true\n",
        encoding="utf-8",
    )
    subprocess.run(
        ["/bin/sh", "-s"],
        input=handoff_computer.github_unpack_script(handoff_computer.directory(key), work),
        capture_output=True,
        check=True,
        env={"HOME": str(home), "PATH": "/usr/bin:/bin:/usr/local/bin"},
        encoding="utf-8",
        timeout=60,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    project = folder / "project"
    assert (project / "app.txt").read_text() == "working\n"
    assert (project / "extra.txt").read_text() == "untracked\n"
    assert not (project / "old.txt").exists()
    assert git(project, "remote") == b""
    assert git(project, "status", "--porcelain") == b""
    base = (folder / "base").read_text().strip()
    assert git(project, "rev-parse", "HEAD").decode().strip() == base
    assert git(project, "rev-parse", "HEAD~1").strip() == work.head.encode()


def test_computer_prompt_says_the_patch_is_applied(
    api: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _, sid, _ = api
    path = f"/api/agent-chat/sessions/{sid}/handoff"
    body = {"action": "preview", "target": "codex-cli@pc", "text": "Go on"}
    assert client.post(path, json=body).json()["source"] == "upload"
    copy = handoff.collect

    def too_large(folder: str, *, delta: bool, new_files: bool = True) -> Any:
        if not delta:
            raise Refused("size", ["src/ (40 MiB)"])
        return copy(folder, delta=delta, new_files=new_files)

    monkeypatch.setattr(handoff, "collect", too_large)
    preview = client.post(path, json=body).json()
    assert preview["source"] == "github" and preview["files"] == []
    assert "already applied" in preview["prompt"] and "git apply" not in preview["prompt"]


def test_new_files_can_stay_here(api: Any, repo: Path) -> None:
    """A checkout full of unrelated new files still sends its tracked edits."""
    client, _, sid, _ = api
    path = f"/api/agent-chat/sessions/{sid}/handoff"
    (repo / "private").mkdir()
    for index in range(81):
        (repo / "private" / f"draft{index:02}.txt").write_text("x", encoding="utf-8")
    (repo / ".env.local").write_text("private", encoding="utf-8")
    body = {"action": "preview", "target": "codex-cli", "text": "Go on", "environment": "env1"}
    assert client.post(path, json=body).json()["detail"] == "untracked"
    preview = client.post(path, json={**body, "new_files": False}).json()
    assert preview["new_files"] is False
    assert "+working" in preview["patch"] and "extra.txt" not in preview["patch"]
    assert "draft" not in preview["patch"] and ".env" not in preview["patch"]
    copy_body = {"action": "preview", "target": "codex-cli@pc", "text": "Go on", "new_files": False}
    assert client.post(path, json=copy_body).json()["files"] == ["app.txt"]


@pytest.mark.parametrize(
    "provider,allowed",
    [
        ("openai-codex", "codex-cli"),
        ("claude-api", "claude-cli"),
        ("kimi-cli", ""),
    ],
)
def test_provider_boundary(
    api: Any, monkeypatch: pytest.MonkeyPatch, provider: str, allowed: str
) -> None:
    client, svc, sid, _ = api
    monkeypatch.setattr(service, "_claude_cli_installed", lambda: True)
    svc.store.update_session(sid, provider=provider, account_id=SUBSCRIPTION_ACCOUNT)
    path = f"/api/agent-chat/sessions/{sid}/handoff"
    options = client.post(path, json={"action": "options"}).json()
    targets = {row["target"] for row in options["choices"]}
    assert targets == {"claude-cli@pc", "codex-cli@pc"} | ({allowed} if allowed else set())
    for target in {"codex-cli", "claude-cli"} - {allowed}:
        for action in ("preview", "start", "environments"):
            body = {"action": action, "target": target, "text": "Go", "confirm": True}
            assert client.post(path, json=body).status_code == 409
    assert not svc.store.handoffs.get(sid)


@pytest.mark.parametrize("complete", [True, False])
def test_current_agent_reads_full_history(
    api: Any, monkeypatch: pytest.MonkeyPatch, complete: bool
) -> None:
    client, svc, sid, _ = api
    path = f"/api/agent-chat/sessions/{sid}/handoff"
    for i in range(40):
        text = f"Update {i} " + ("The report contains all rows. " * 40)
        svc.store.append_event(sid, make_event("assistant_text", {"text": text}))
    svc.store.append_event(sid, make_event("user_message", {"text": "token=private-value"}))
    svc.store.append_event(
        sid, make_event("user_message", {"text": "Correction: use CSV", "steered": True})
    )
    seen = []

    async def run(handle: Any, prompt: str, runner: str, **kwargs: Any) -> None:
        match = re.search(r"record at (.+?) \(read-only", prompt)
        assert match
        record = await asyncio.to_thread(Path(match[1]).read_text, encoding="utf-8")
        seen.append((handle.session.session_id, handle.session.permission_mode, runner, record))
        answer = dict(
            objective="Report",
            corrections="Use CSV",
            decisions="No PDF",
            progress="Draft",
            files="app.txt",
            tests="Not run",
            blockers="None",
            next="Export CSV",
            code=record.split()[-1],
        )
        await handle.emit(
            make_event(
                "assistant_text",
                {
                    "turn_id": handle.turn_id,
                    "text": json.dumps(answer) if complete else "incomplete",
                },
            )
        )
        await handle.emit(
            make_event("turn_finished", {"turn_id": handle.turn_id, "status": "done"})
        )

    monkeypatch.setattr(service, "run_cli_turn", run)
    options = client.post(path, json={"action": "options"}).json()
    assert options["excluded"] and "private-value" not in options["text"]
    body = {"action": "brief", "seq": options["seq"]}
    response = client.post(path, json=body)
    assert len(seen) == 1, response.text
    assert seen[0][:3] == (sid, "plan", "codex-cli")
    assert options["text"] in seen[0][3]
    assert client.post(path, json=body).status_code == 409
    if not complete:
        assert response.json()["detail"] == "brief_failed"
        return
    data = response.json()
    assert "Export CSV" in data["brief"]
    assert all(v in data["text"] for v in ("Finish the report", "Update 23", "Correction: use CSV"))
    preview = {
        "action": "preview",
        "target": "codex-cli@pc",
        "seq": data["seq"],
        "text": data["brief"],
        "history": data["text"],
    }
    draft = client.post(path, json=preview).json()
    assert draft["archive"] == "../conversation.txt" and "Export CSV" in draft["prompt"]
    svc.store.append_event(sid, make_event("user_message", {"text": "Now use XML"}))
    assert client.post(path, json=preview).json()["detail"] == "changed"


@pytest.mark.parametrize("delta", [True, False])
def test_the_recovery_patch_carries_nothing_the_export_leaves_here(repo: Path, delta: bool) -> None:
    """Git writes a binary file in base85: the secret check saw none in there."""
    (repo / "s.db").write_bytes(b"v1\0staged\n")
    git(repo, "add", "s.db", isolated=True)
    (repo / "s.db").write_bytes(b"\0hdr password = 'canary-hunter2-value'\n")
    with pytest.raises(Refused, match="unsafe") as refused:
        collect(str(repo), delta=delta)
    assert refused.value.files == ["s.db"]


def test_the_recovery_patch_carries_no_file_that_stays_here_for_its_name(repo: Path) -> None:
    (repo / "prod.env").write_text("STAGE=1\n", encoding="utf-8")
    git(repo, "add", "prod.env", isolated=True)
    (repo / "prod.env").write_text("STAGE=2\n", encoding="utf-8")
    with pytest.raises(Refused, match="unsafe") as refused:
        collect(str(repo), delta=False)
    assert refused.value.files == ["prod.env"]


def test_the_recovery_patch_names_no_link_target(repo: Path) -> None:
    try:
        (repo / "l.txt").symlink_to("/home/alice/client-list.txt")
    except OSError:
        pytest.skip("this account may not create symlinks")
    git(repo, "add", "l.txt", isolated=True)
    (repo / "l.txt").unlink()
    (repo / "l.txt").write_text("ok\n", encoding="utf-8")
    with pytest.raises(Refused, match="unsafe"):
        collect(str(repo), delta=False)


def test_a_link_that_git_writes_as_a_file_stays_here(repo: Path) -> None:
    """Without ``core.symlinks``, so on Windows, that file holds the target of the link."""
    git(repo, "config", "core.symlinks", "false", isolated=True)
    (repo / "l.txt").write_bytes(b"/home/alice/client-list.txt")
    blob = git(repo, "hash-object", "-w", "l.txt", isolated=True).decode().strip()
    git(repo, "update-index", "--add", "--cacheinfo", f"120000,{blob},l.txt", isolated=True)
    name = ("-c", "user.name=Test", "-c", "user.email=test@localhost")
    git(repo, *name, "commit", "-qm", "link", isolated=True)
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD", isolated=True)
    work = collect(str(repo), delta=False)
    assert "l.txt" in work.omitted and "app.txt" in work.files
    (repo / "l.txt").write_bytes(b"ok\n")
    with pytest.raises(Refused, match="unsafe"):
        collect(str(repo), delta=True)
    git(repo, "config", "core.symlinks", "true", isolated=True)  # now a file replaced the link
    assert collect(str(repo), delta=False).files["l.txt"][0] == b"ok\n"


def test_local_commit_rename_binary_and_staging(repo: Path, tmp_path: Path) -> None:
    name = ("-c", "user.name=Test", "-c", "user.email=test@localhost")
    git(repo, *name, "commit", "-qm", "local", isolated=True)
    git(repo, "mv", "app.txt", "renamed.txt", isolated=True)
    (repo / "image.bin").write_bytes(b"\0\xffbinary")
    before = (repo / ".git/index").read_bytes()
    work = collect(str(repo), delta=True)
    assert work.head != work.base and "GIT binary patch" in work.patch
    assert "staged" in work.staged
    dest = tmp_path / "dest"
    git(repo, "clone", "--template=", str(repo), str(dest), isolated=True)
    git(dest, "checkout", "--detach", work.base, isolated=True)
    (tmp_path / "review.patch").write_bytes(work.patch.encode())
    git(dest, "apply", "--index", "../review.patch", isolated=True)
    assert git(dest, "write-tree").decode().strip() == work.tree
    assert (dest / "image.bin").read_bytes() == b"\0\xffbinary"
    assert (dest / "renamed.txt").read_text() == "working\n"
    assert not (dest / "old.txt").exists() and not (dest / "app.txt").exists()
    assert (repo / ".git/index").read_bytes() == before
    (repo / "image.bin").write_bytes(b"\0token=private-example")
    with pytest.raises(Refused, match="unsafe"):
        collect(str(repo), delta=True)
