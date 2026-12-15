"""Build the exact, reviewable export for a coding thread, without touching its index."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.core.redact import redact_secrets

MAX_BYTES = 32 * 1024 * 1024
MAX_PATCH = 48 * 1024


class Refused(ValueError):
    """Stable reason for the localized recovery action."""


def git(root: Path, *args: str, isolated: bool = False, diff: bool = False) -> bytes:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_NO_LAZY_FETCH"] = "1"
    if isolated:
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    proc = subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=" + os.devnull, *args],
        cwd=root,
        env=env,
        timeout=40,
        capture_output=True,
        check=False,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    if proc.returncode and not (diff and proc.returncode == 1):
        raise Refused("repository")
    return proc.stdout


def sensitive(value: str) -> bool:
    return redact_secrets(value) != value or bool(
        re.search(
            r"(?i)://[^/\s]+:[^/\s]+@|github_pat_|(?:AKIA|ASIA)[A-Z0-9]{16}|"
            r"(?:password|passwd|secret|token|api[_-]?key|authorization)['\"]?\s*[:=]\s*['\"]?[^\s'\"]{4,}",
            value,
        )
    )


def safe_name(name: str) -> bool:
    from dodaios.agentic_ide.remote import is_secret_name

    parts = name.lower().split("/")
    return (
        not any(
            p
            in {
                "",
                ".",
                "..",
                ".git",
                ".gitconfig",
                ".config",
                ".azure",
                ".pki",
                ".vault-token",
                ".bash_history",
                ".zsh_history",
                ".local",
                ".secrets",
                "secrets.json",
                "secrets.yaml",
                "secrets.yml",
                ".ssh",
                ".aws",
                ".gnupg",
                ".kube",
                ".claude",
                ".codex",
                ".npmrc",
                ".netrc",
                ".pypirc",
                ".docker",
                ".mcp.json",
                "auth.json",
                "credentials",
                "credentials.json",
                "jarvis.toml",
                "accounts.json",
                ".git-credentials",
            }
            or p.startswith(".env")
            for p in parts
        )
        and not re.search(r"[\x00-\x1f\\:]", name)
        and not is_secret_name(name)
        and not sensitive(name)
    )


def reviewed_patch(text: str) -> dict[str, str]:
    if len(text.encode()) > 524288:
        raise Refused("size")
    if sensitive(text) or any(
        not safe_name(name)
        for name in re.findall(r"^(?:\+\+\+ b/|--- a/)(.+)$", text, re.MULTILINE)
    ):
        raise Refused("unsafe")
    return {"patch": text}


@dataclass
class Workspace:
    head: str
    files: dict[str, tuple[bytes, bool]]
    omitted: list[str]
    repo: str = ""
    branch: str = ""
    patch: str = ""

    def describe(self) -> dict[str, Any]:
        return {
            "head": self.head,
            "files": sorted(self.files),
            "omitted": sorted(self.omitted),
            "bytes": sum(len(data) for data, _ in self.files.values()),
            "repo": self.repo,
            "branch": self.branch,
            "patch": self.patch,
        }

    def fingerprint(self, metadata: dict[str, Any]) -> str:
        manifest = [
            (name, hashlib.sha256(data).hexdigest(), executable)
            for name, (data, executable) in sorted(self.files.items())
        ]
        return hashlib.sha256(
            json.dumps([metadata, self.describe(), manifest], sort_keys=True).encode()
        ).hexdigest()

    def materialize(self, root: Path) -> None:
        """One synthetic root commit. No original remotes, hooks, reflogs or ancestors."""

        def run(*args: str) -> bytes:
            return git(root, *args, isolated=True)

        run("init", "--quiet", "--initial-branch=checkpoint", "--template=")
        run("config", "core.autocrlf", "false")
        for name, (data, _) in self.files.items():
            dest = root / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as file:
                file.write(data)
        run("add", "--force", "--all", "--", ".")
        for name, (_, executable) in self.files.items():
            if executable:
                run("--literal-pathspecs", "update-index", "--chmod=+x", "--", name)
        run(
            "-c",
            "user.name=Dodaios",
            "-c",
            "user.email=checkpoint@localhost",
            "commit",
            "-qm",
            "Reviewed workspace checkpoint",
        )


def _names(data: bytes) -> list[str]:
    return [s.decode("utf-8") for s in data.split(b"\0") if s]


def _cloud_delta(root: Path, head: str) -> Workspace:
    origin = git(root, "config", "--get", "remote.origin.url").decode().strip()
    match = re.fullmatch(
        r"(?:https://github\.com/|git@github\.com:)"
        r"([A-Za-z0-9_-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?",
        origin,
    )
    branch = git(root, "branch", "--show-current").decode().strip()
    if not match or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_./-]*", branch):
        raise Refused("publish")
    try:
        published = git(root, "rev-parse", "--verify", "refs/remotes/origin/" + branch)
    except Refused as exc:
        raise Refused("publish") from exc
    if published.decode().strip() != head:
        raise Refused("publish")
    flags = ["--no-ext-diff", "--no-textconv", "--no-renames", "--no-color"]
    names = _names(git(root, "diff", *flags, "--name-only", "-z", head, "--"))
    new = _names(git(root, "ls-files", "-oz", "--exclude-standard"))
    if any(not safe_name(name) for name in names + new) or len(new) > 80:
        raise Refused("unsafe")
    for name in names + new:
        path = root / name
        if (
            path.is_symlink()
            or path.resolve() != path
            or (path.exists() and (not path.is_file() or path.stat().st_size > MAX_BYTES))
        ):
            raise Refused("unsafe")
    body = git(root, "diff", *flags, "--full-index", head, "--")
    for name in new:
        if (root / name).stat().st_size > MAX_PATCH:
            raise Refused("size")
        body += git(
            root, "diff", "--no-index", *flags, "--full-index", "--", "/dev/null", name, diff=True
        )
    if len(body) > MAX_PATCH:
        raise Refused("size")
    patch = body.decode("utf-8")
    if sensitive(patch) or re.search(
        r"(?m)^(Binary files |Submodule |.*mode (120000|160000))", patch
    ):
        raise Refused("unsafe")
    return Workspace(head, {}, [], match[1], branch, patch)


def collect(folder: str, *, delta: bool) -> Workspace:
    root = Path(folder).resolve(strict=True)
    if (
        not folder
        or Path(git(root, "rev-parse", "--show-toplevel").decode().strip()).resolve() != root
    ):
        raise Refused("repository")
    head = git(root, "rev-parse", "--verify", "HEAD").decode().strip()
    if git(root, "ls-files", "-u"):
        raise Refused("repository")
    if delta:
        return _cloud_delta(root, head)
    paths = _names(git(root, "ls-files", "-coz", "--exclude-standard"))
    if len(paths) > 25000:
        raise Refused("size")
    result = Workspace(head, {}, [])
    size = 0
    for name in paths:
        path = root / name
        if not safe_name(name) or path.is_symlink() or path.resolve() != path:
            result.omitted.append(name)
            continue
        if not path.exists():
            continue  # Tracked deletion, intentionally absent in the snapshot.
        if not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
            result.omitted.append(name)
            continue
        data = path.read_bytes()
        try:
            content = data.decode("utf-8")
        except UnicodeDecodeError:  # Binary files are explicitly listed in the review as omitted.
            result.omitted.append(name)
            continue
        if "\x00" in content or sensitive(content):
            result.omitted.append(name)
            continue
        size += len(data)
        if size > MAX_BYTES:
            raise Refused("size")
        result.files[name] = (data, bool(path.stat().st_mode & 0o111))
    if not result.files:
        raise Refused("unsafe")
    return result
