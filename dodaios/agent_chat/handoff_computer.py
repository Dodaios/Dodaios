"""Independent, single-use SSH checkouts. A reader never starts or stops a worker."""

from __future__ import annotations

import asyncio
import base64
import re
import shlex
import tempfile
from pathlib import Path
from typing import Any

from dodaios.agent_chat.handoff_workspace import Refused, Workspace, git, safe_name, sensitive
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
    return (
        "set -eu\numask 077\n"
        f"command -v git >/dev/null && command -v {shlex.quote(binary)} >/dev/null || exit 78\n"
        f'mkdir -p "$HOME/{ROOT}"\n'
        f'mkdir "$HOME/{path}"\n'
    )


def unpack_script(path: str) -> str:
    return (
        f'set -eu\numask 077\ncd "$HOME/{path}"\n'
        "base64 -d < work.b64 > work.bundle\n"
        "git -c core.hooksPath=/dev/null clone -q --template= work.bundle project\n"
        "cd project && git remote remove origin && git rev-parse HEAD > ../base\n"
    )


async def launch(
    computer: str,
    job_id: str,
    workspace: Workspace,
    argv: list[str],
    prompt: str,
) -> None:
    """Transmit only a new root commit, the reviewed instruction and a fixed launcher."""
    path = directory(job_id)
    bundle = await asyncio.to_thread(_bundle, workspace)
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
        for name, data in [("work.b64", bundle), ("stdin.init", prompt), ("worker.sh", script)]:
            await remote_os.upload_text(session, host, f"{path}/{name}", data, private=True)
        setup = await remote_os.run_script(session, host, unpack_script(path), timeout_s=90)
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
        if result.truncated or len(result.stdout.encode()) > 524288:
            raise Refused("size")
        if sensitive(result.stdout) or any(
            not safe_name(name)
            for name in re.findall(r"^\+\+\+ b/(.+)$", result.stdout, re.MULTILINE)
        ):
            raise Refused("unsafe")
        return {"patch": result.stdout}
    first, _, output = result.stdout.partition("\n")
    status = first.strip()
    if status == "running":
        return {"phase": "running"}
    if re.fullmatch("exit [0-9]+", status):
        return {
            "phase": "done" if status == "exit 0" else "failed",
            "answer": redact_secrets(output),
            "exit": status[5:],
        }
    return {"phase": "unknown"}
