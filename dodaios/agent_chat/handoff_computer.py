"""Independent, single-use SSH checkouts. A reader never starts or stops a worker."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import re
import shlex
import tempfile
from pathlib import Path
from typing import Any

from dodaios.agent_chat.handoff_workspace import Refused, Workspace, git, reviewed_patch
from dodaios.agent_chat.remote_cli_detached import start_detached_script, worker_script
from dodaios.computers import remote_os, ssh
from dodaios.computers.service import ComputerError, get_service
from dodaios.core.redact import redact_secrets

ROOT = "jarvis-agents/.handoffs"


def directory(job_id: str) -> str:
    if not re.fullmatch("[0-9a-f]{32}", job_id):
        raise Refused("missing")
    return f"{ROOT}/{job_id}"


def _bundle(workspace: Workspace) -> str:
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        workspace.materialize(root)
        git(root, "bundle", "create", "work.bundle", "HEAD", isolated=True)
        return base64.b64encode((root / "work.bundle").read_bytes()).decode("ascii")


def prepare_script(path: str, binary: str) -> str:
    login = {"codex": "codex login status", "claude": "claude auth status"}.get(binary, "true")
    return (
        remote_os._source_agent_env() + "set -eu\numask 077\n"
        "command -v base64 >/dev/null && command -v nohup >/dev/null || exit 78\n"
        f"{login} </dev/null >/dev/null 2>&1 || exit 78\n"
        f"command -v git >/dev/null && command -v {shlex.quote(binary)} >/dev/null || exit 78\n"
        f'mkdir -p "$HOME/{ROOT}"\n'
        f'mkdir "$HOME/{path}"\n'
    )


def unpack_script(path: str) -> str:
    return (
        f'set -eu\numask 077\ncd "$HOME/{path}"\n'
        "base64 -d < work.b64 > work.bundle\n"
        "git -c core.autocrlf=false -c core.hooksPath=/dev/null clone -q "
        "--template= work.bundle project\n"
        "cd project && git remote remove origin && git rev-parse HEAD > ../base\n"
    )


def github_unpack_script(path: str, workspace: Workspace) -> str:
    """Start from the published commit and apply the reviewed patch there.

    For a project too large to copy. The computer fetches the commit from
    GitHub with its own Git (and its own login for a private repository); only
    the patch travels from here. The checkpoint commit is the review base, and
    the remote is removed so the agent cannot push.
    """
    url = shlex.quote(f"https://github.com/{workspace.repo}.git")
    git_ = "GIT_TERMINAL_PROMPT=0 git -c core.autocrlf=false -c core.hooksPath=/dev/null"
    return (
        f'set -eu\numask 077\ncd "$HOME/{path}"\n'
        f"{git_} clone -q --filter=blob:none --no-checkout --template= {url} project\n"
        f"cd project\n{git_} checkout -q --detach {shlex.quote(workspace.base or workspace.head)}\n"
        "if [ -s ../changes.patch ]; then git -c core.autocrlf=false "
        "apply --index --whitespace=nowarn ../changes.patch; fi\n"
        "git remote remove origin\n"
        f"{git_} -c user.name=Dodaios -c user.email=checkpoint@localhost "
        "commit -q --allow-empty -m 'Reviewed workspace checkpoint'\n"
        "git rev-parse HEAD > ../base\n"
    )


async def launch(
    computer: str,
    job_id: str,
    workspace: Workspace,
    argv: list[str],
    prompt: str,
    *,
    from_github: bool = False,
) -> None:
    """Transmit only a new root commit (or the reviewed patch), the instruction and a launcher."""
    path = directory(job_id)
    if from_github:
        files = [("changes.patch", workspace.patch)]
        unpack, unpack_s = github_unpack_script(path, workspace), 900
    else:
        files = [("work.b64", await asyncio.to_thread(_bundle, workspace))]
        unpack, unpack_s = unpack_script(path), 90
    if workspace.conversation:
        files.append(("conversation.txt", workspace.conversation))
    if not workspace.tree:
        await asyncio.to_thread(workspace.verify_tree)
    try:
        session = await get_service().connect(computer)
    except (ComputerError, ssh.SshError, OSError) as exc:
        raise Refused("offline") from exc
    try:
        host = await remote_os.remote_host(computer, session)
        if not host.home or (host.windows and not host.bash):
            raise Refused("setup")
        preflight = await remote_os.run_script(
            session, host, prepare_script(path, argv[0]), timeout_s=30
        )
        if preflight.exit_status != 0:
            raise Refused("setup")
        script = worker_script(
            host,
            turn_dir=path,
            remote_cwd=f"{host.home}/{path}/project",
            argv=argv,
            env={},
            has_initial_stdin=True,
            keep_stdin=False,
        )
        checks = ""
        for name, data in [*files, ("stdin.init", prompt), ("worker.sh", script)]:
            digest = hashlib.sha1(
                f"blob {len(data.encode())}\0".encode() + data.encode(), usedforsecurity=False
            ).hexdigest()
            checks += f'test "$(git hash-object --no-filters {name})" = {digest}\n'

            await remote_os.upload_text(session, host, f"{path}/{name}", data, private=True)
        verify = (
            f'set -eu\ncd "$HOME/{path}"\n'
            + checks
            + unpack
            + f'test "$(git write-tree)" = {shlex.quote(workspace.tree)}\n'
            "git -c core.autocrlf=false diff --quiet HEAD --\n"
            'test -z "$(git ls-files -o --exclude-standard)"\n'
            "git write-tree > ../verified\n"
        )
        setup = await remote_os.run_script(session, host, verify, timeout_s=unpack_s)
        if setup.exit_status != 0:
            raise Refused("setup")
        started = await remote_os.run_script(
            session, host, start_detached_script(path), timeout_s=30
        )
        if started.exit_status != 0:
            raise RuntimeError("Unconfirmed launch")
    finally:
        ssh.close(session)
        await asyncio.wait_for(session.conn.wait_closed(), timeout=10)


def read_script(job_id: str, *, patch: bool) -> str:
    path = directory(job_id)
    prefix = f'cd "$HOME/{path}" || exit 44\n'
    if patch:
        # Keep the agent's real index intact. Show a patch for review, never apply it here.
        return prefix + (
            "set -eu\n[ -s exit.code ] || exit 45\n"
            "base=$(cat base)\ncd project\n"
            'export GIT_INDEX_FILE="$PWD/../review-$$.index"\n'
            "trap 'rm -f -- \"$GIT_INDEX_FILE\"' EXIT\n"
            'git read-tree "$base"\n'
            "git -c core.hooksPath=/dev/null add -A -- .\n"
            'git diff --cached --no-textconv --no-ext-diff --no-color "$base" -- | head -c 524289\n'
        )
    return prefix + (
        'if test -s verified; then printf "tree %s\\n" "$(cat verified)"; fi\n'
        "if test -s exit.code; then\n"
        '  printf "exit %s\\n" "$(cat exit.code)"\n'
        "  tail -c 16000 stdout.log\n"
        'elif test -s pid && kill -0 "$(cat pid)" 2>/dev/null; then\n'
        "  echo running\n"
        "else echo unknown; fi\n"
    )


async def inspect(computer: str, job_id: str, *, patch: bool = False) -> dict[str, Any]:
    """Always use a fresh connection, including immediately after closing the launch socket."""
    script = read_script(job_id, patch=patch)
    session = await get_service().connect(computer)
    try:
        host = await remote_os.remote_host(computer, session)
        result = await remote_os.run_script(session, host, script, timeout_s=45)
    finally:
        ssh.close(session)
    if result.exit_status != 0:
        raise Refused("missing")
    if patch:
        if result.truncated:
            raise Refused("size")
        return reviewed_patch(result.stdout)
    first, _, output = result.stdout.partition("\n")
    proof = ""
    if first.startswith("tree "):
        proof = first[5:].strip()
        first, _, output = output.partition("\n")
    status = first.strip()
    if status == "running":
        return {"phase": "running", "proof": proof}
    if re.fullmatch("exit [0-9]+", status):
        return {
            "phase": "done" if status == "exit 0" else "failed",
            "answer": redact_secrets(output),
            "proof": proof,
            "exit": status[5:],
        }
    return {"phase": "unknown"}
