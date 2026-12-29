"""Share this PC's GitHub login with the coding agents on one computer.

Portions adapted from pingdotgg/t3code @ 12069ee (apps/web
GitHubRoutingSettings.tsx: per-machine GitHub sharing with the trust warning
next to the switch), MIT License, Copyright (c) 2026 T3 Tools Inc. Full text:
third_party/t3code/LICENSE.

An agent working in tmux on a server has to clone and push without this PC
being on. On an explicit click, :func:`share` writes this PC's GitHub token
(the app's GitHub connection, else the GitHub CLI's login) to
:data:`remote_os.GITHUB_ENV_FILE` on the server — readable by that login
only, sourced by every agent launcher — and points git's credential helper
for ``https://github.com`` at it, so ``git push`` and ``gh`` both work there.
The token itself never enters ``~/.gitconfig``, a command line or a log.

The token carries the user's whole GitHub access; the UI says so beside the
switch. :func:`unshare` deletes the file and the helper again.
"""

from __future__ import annotations

import logging
import shlex
import time

from dodaios.computers import remote_os
from dodaios.computers.models import Computer
from dodaios.computers.service import ComputerError, get_service
from dodaios.computers.ssh import SshError

log = logging.getLogger(__name__)

_HELPER_KEY = "credential.https://github.com.helper"
#: Where the helpers somebody had set there wait until the login is withdrawn.
_SAVED_KEY = "credential.https://github.com.dodaiosReplacedHelper"
#: Reads the token from the environment the launcher set; holds no secret.
HELPER = (
    '!f() { test "$1" = get && echo username=x-access-token && echo "password=${GH_TOKEN}"; }; f'
)


def _local_token() -> tuple[str, str]:
    from dodaios.agentic_ide import github_link

    found = github_link.credential()
    if found is None:
        raise ComputerError(
            "GitHub is not connected on this PC. Connect it under Plugins, GitHub, or log in "
            "with the GitHub CLI (gh auth login), then share it again.",
            status=409,
            kind="github_missing",
        )
    return found.token, found.source


def env_file_body(token: str) -> str:
    quoted = shlex.quote(token)
    return (
        "# Written by Dodaios: the GitHub login this PC shared with the agents here.\n"
        f"export GH_TOKEN={quoted}\n"
        f"export GITHUB_TOKEN={quoted}\n"
    )


def helper_script(on: bool) -> str:
    """The git configuration step; it touches only the helper this module set.

    Whatever helper somebody else set for GitHub waits aside while the login is
    shared, also one that was added meanwhile. Off takes the login away, too; its
    exit status says whether the file is gone.
    """
    key = shlex.quote(_HELPER_KEY)
    saved = shlex.quote(_SAVED_KEY)
    ours = shlex.quote(HELPER)
    shared = f'case "$(git config --global --get-all {key} 2>/dev/null)" in *{ours}*)'

    def move(source: str, target: str, skip: str = "") -> str:
        return (
            f"git config --global --get-all {source} 2>/dev/null | while IFS= read -r v; do\n"
            f"{skip}"
            f'  git config --global --add {target} "$v"\n'
            "done\n"
            f"git config --global --unset-all {source} >/dev/null 2>&1\n"
        )

    set_aside = move(key, saved, f'  case "$ours_too:$v" in 1:|1:{ours}) continue ;; esac\n')
    if on:
        return (
            f"{shared} ours_too=1 ;;\n"
            f"*) ours_too=; git config --global --unset-all {saved} >/dev/null 2>&1 ;;\n"
            "esac\n"
            f"{set_aside}"
            f"git config --global --add {key} ''\n"  # drop helpers inherited from system config
            f"git config --global --add {key} {ours}\n"
        )
    return (
        f"{shared} ours_too=1\n"
        f"{set_aside}"
        f"{move(saved, key)}"
        ";;\n"
        "esac\n"
        f"{tmux_script()}"
        'rm -f "$env_file"\n'
    )


def tmux_script() -> str:
    """Take the login in the file out of a tmux server that started with it (an older launcher)."""
    return (
        f'env_file="$HOME/{remote_os.GITHUB_ENV_FILE}"\n'
        'if [ -f "$env_file" ] && command -v tmux >/dev/null 2>&1; then\n'
        '  . "$env_file"\n'
        "  for name in GH_TOKEN GITHUB_TOKEN; do\n"
        '    [ "$(tmux show-environment -g $name 2>/dev/null)" = "$name=$GH_TOKEN" ] &&\n'
        "      tmux set-environment -gu $name\n"
        "  done\n"
        "fi\n"
    )


async def share(computer_id: str) -> Computer:
    """Write this PC's GitHub login to the computer (explicit user action)."""
    token, source = _local_token()
    service = get_service()
    async with service.session(computer_id) as session:
        try:
            host = await remote_os.remote_host(computer_id, session)
            # Before the file is replaced: afterwards nothing here knows the earlier login.
            await remote_os.run_script(session, host, tmux_script(), timeout_s=30)
            await remote_os.upload_text(
                session, host, remote_os.GITHUB_ENV_FILE, env_file_body(token), private=True
            )
            result = await remote_os.run_script(session, host, helper_script(True), timeout_s=30)
        except SshError as exc:
            raise ComputerError(exc.message, status=502, kind=exc.kind) from exc
    if result.exit_status not in (0, None):
        log.warning(
            "computers: git credential helper not set on %s (exit %s)",
            computer_id,
            result.exit_status,
        )
        raise ComputerError(
            "The GitHub login was saved, but git could not be configured there. "
            "Install git on that computer (Agents tab), then share again.",
            status=502,
            kind="git_missing",
        )
    log.info(
        "computers: shared the GitHub login (%s) with %s at the user's request", source, computer_id
    )
    return _mark(computer_id, time.time())


async def unshare(computer_id: str) -> Computer:
    """Remove the shared login and the helper from the computer again."""
    service = get_service()
    async with service.session(computer_id) as session:
        try:
            host = await remote_os.remote_host(computer_id, session)
            result = await remote_os.run_script(session, host, helper_script(False), timeout_s=30)
        except SshError as exc:
            raise ComputerError(exc.message, status=502, kind=exc.kind) from exc
    if result.exit_status != 0:
        log.warning(
            "computers: the shared GitHub login was not removed from %s (exit %s)",
            computer_id,
            result.exit_status,
        )
        raise ComputerError(
            "The GitHub login could not be removed from that computer, so it is still shared. "
            "Check that its home folder can be written to, then try again.",
            status=502,
            kind="unshare_failed",
        )
    log.info("computers: removed the shared GitHub login from %s", computer_id)
    return _mark(computer_id, None)


def _mark(computer_id: str, when: float | None) -> Computer:
    updated = get_service()._store.update(  # noqa: SLF001 — the service owns the record
        computer_id, lambda row: row.model_copy(update={"github_shared_at": when})
    )
    if updated is None:
        raise ComputerError("This computer does not exist.", status=404)
    return updated
