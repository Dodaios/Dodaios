"""Build the exact, reviewable export for a coding thread, without touching its index."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dodaios.core.git_safe import (
    NO_HOOKS,
    all_but_args,
    passive_git,
    unchecked_edits,
    unchecked_files,
)
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.core.redact import redact_secrets

log = logging.getLogger(__name__)
MAX_BYTES = 32 * 1024 * 1024
MAX_PATCH = 48 * 1024
MAX_NEW_FILES = 80
#: Read before any file is opened: a project this large never fits an upload,
#: and reading it all only to refuse took about a minute on a large checkout.
_BINARY_SUFFIXES = frozenset(
    ".7z .a .avi .bin .bmp .dll .dylib .eot .exe .gif .glb .gz .ico .jar .jpeg .jpg .lib "
    ".mkv .mov .mp3 .mp4 .o .obj .ogg .otf .pdf .png .psd .pyc .so .tar .tgz .ttf .uasset "
    ".umap .wasm .wav .webm .webp .whl .woff .woff2 .xz .zip".split()
)
#: A refusal names at most this many files, the ones the person has to act on.
MAX_NAMED = 20


class Refused(ValueError):
    """Stable reason for the localized recovery action.

    ``files`` names what caused it (a sensitive file, the largest folders) so the
    person can fix exactly that instead of guessing.
    """

    def __init__(self, reason: str, files: list[str] | None = None) -> None:
        super().__init__(reason)
        self.files = list(files or [])[:MAX_NAMED]


def git(root: Path, *args: str, isolated: bool = False, diff: bool = False) -> bytes:
    """``isolated`` is for the temporary repositories made here, anything else a passive read."""
    if isolated:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(
            GIT_OPTIONAL_LOCKS="0",
            GIT_NO_LAZY_FETCH="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
        )
        off = ["-c", "core.fsmonitor=false", "-c", "core.hooksPath=" + NO_HOOKS]
        argv = ["git", *off, *args]
    else:
        try:
            argv, env = passive_git(root, args)
        except subprocess.SubprocessError as exc:
            raise Refused("repository") from exc
    proc = subprocess.run(
        argv,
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
            r"(?i)-----BEGIN [A-Z ]*PRIVATE KEY-----|\bBearer\s+[A-Za-z0-9_.-]{8,}|://[^/\s]+:[^/\s]+@|github_pat_|(?:AKIA|ASIA)[A-Z0-9]{16}|"
            r"(?:password|passwd|secret|token|api[_-]?key|authorization)['\"]?\s*[:=]\s*['\"]?[^\s'\"]{4,}",
            value,
        )
    )


def safe_name(name: str) -> bool:
    from dodaios.agentic_ide.secret_paths import LOCAL_SECRET_PATTERNS, is_secret_name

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
        and not is_secret_name(name, LOCAL_SECRET_PATTERNS)  # one hit refuses the hand-off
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
    base: str = ""
    tree: str = ""
    changes: str = ""
    staged: str = ""
    conversation: str = ""

    def verify_tree(self) -> None:
        """Compute the destination tree independently, without writing the source index."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.materialize(root)
            self.tree = git(root, "write-tree", isolated=True).decode().strip()

    def describe(self) -> dict[str, Any]:
        return {
            "head": self.head,
            "base": self.base,
            "tree": self.tree,
            "changes": self.changes,
            "staged": self.staged,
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
            "--allow-empty",
            "-qm",
            "Reviewed workspace checkpoint",
        )


def _names(data: bytes) -> list[str]:
    return [s.decode("utf-8") for s in data.split(b"\0") if s]


def _largest_folders(sizes: dict[str, int]) -> list[str]:
    """The top-level folders that hold most of ``sizes``, as "name (12 MiB)"."""
    folders: dict[str, int] = {}
    for name, size in sizes.items():
        top = name.split("/", 1)[0] + ("/" if "/" in name else "")
        folders[top] = folders.get(top, 0) + size
    ranked = sorted(folders.items(), key=lambda item: -item[1])[:MAX_NAMED]
    return [
        f"{name} ({round(size / 1048576)} MiB)"
        if size >= 1048576
        else f"{name} ({-(-size // 1024)} KiB)"
        for name, size in ranked
    ]


def _by_folder(names: list[str]) -> list[str]:
    """Files in the project root by name, others as "folder/ (N files)", most first."""
    counts: dict[str, int] = {}
    for name in names:
        key = name.split("/", 1)[0] + "/" if "/" in name else name
        counts[key] = counts.get(key, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return [f"{key} ({count} files)" if key.endswith("/") else key for key, count in ranked]


def worktree_root(folder: str) -> str:
    """The Git root above ``folder``, or "" when it is not in a repository."""
    try:
        return git(Path(folder), "rev-parse", "--show-toplevel").decode().strip()
    except (Refused, OSError, subprocess.SubprocessError) as exc:
        log.info("Handoff: %s is not a Git checkout (%s)", folder, type(exc).__name__)
        return ""


def same_repository(first: str, second: str) -> bool:
    """Whether two checkouts are worktrees of one repository (one shared Git store)."""

    def common(folder: str) -> Path | None:
        try:
            out = git(Path(folder), "rev-parse", "--path-format=absolute", "--git-common-dir")
        except (Refused, OSError, subprocess.SubprocessError) as exc:
            log.info("Handoff: no Git store for %s (%s)", folder, type(exc).__name__)
            return None
        return Path(out.decode().strip()).resolve()

    left = common(first)
    return left is not None and left == common(second)


def published_checkout(source: str, work: Workspace, root: Path) -> Path:
    """A clean checkout of the published commit, for a CLI that starts from GitHub.

    It shares the source's objects (``--shared``) and writes no project files
    (an empty sparse checkout), so nothing local travels with it: only what
    GitHub already has, plus the reviewed patch in the prompt. The source
    repository is only read.
    """
    project = root / "project"

    def run(*args: str, cwd: Path = project) -> bytes:
        return git(cwd, *args, isolated=True)

    run("clone", "--quiet", "--shared", "--no-checkout", "--", source, str(project), cwd=root)
    run("sparse-checkout", "set", "--no-cone", "/.dodaios-handoff-empty")
    run("remote", "set-url", "origin", f"https://github.com/{work.repo}.git")
    run("update-ref", "refs/remotes/origin/" + work.branch, work.base or work.head)
    run("checkout", "--quiet", "-B", work.branch, work.base or work.head)
    run("branch", "--quiet", "--set-upstream-to=origin/" + work.branch)
    if run("status", "--porcelain"):
        raise Refused("repository")
    return project


def _published(root: Path, head: str) -> tuple[str, str, str]:
    """The GitHub repository and branch at a known ancestor of the local HEAD."""
    origin = git(root, "config", "--get", "remote.origin.url").decode().strip()
    match = re.fullmatch(
        r"(?:https://github\.com/|git@github\.com:)"
        r"([A-Za-z0-9_-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?",
        origin,
    )
    branch = git(root, "branch", "--show-current").decode().strip()
    if not match:
        raise Refused("publish")
    refs = git(
        root, "for-each-ref", "--format=%(refname:strip=3) %(objectname)", "refs/remotes/origin/"
    )
    tips = dict(line.split(" ", 1) for line in refs.decode().splitlines())
    for name in dict.fromkeys((branch, "main", "master")):
        tip = tips.get(name)
        if not tip or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_./-]*", name):
            continue
        if tip == head or git(root, "merge-base", tip, head).decode().strip() == tip:
            return match[1], name, tip
    raise Refused("publish")


def _check_changed(root: Path, names: list[str], new: list[str]) -> None:
    """Refuse links, folders, secrets and oversized files among the changed paths."""
    if len(new) > MAX_NEW_FILES:
        raise Refused("untracked", _by_folder(new))
    unsafe = [name for name in names + new if not safe_name(name)]
    for name in names + new:
        path = root / name
        if (
            path.is_symlink()
            or path.resolve() != path
            or (path.exists() and (not path.is_file() or path.stat().st_size > MAX_BYTES))
        ):
            unsafe.append(name)
    if unsafe:
        raise Refused("unsafe", sorted(set(unsafe)))


#: What a patch must not carry: bytes nobody read, a submodule, a link's target. A mode that
#: stays the same is in the ``index`` line: on Windows a file in place of a link has its mode.
_UNREADABLE_PATCH = re.compile(
    r"(?m)^(Binary files |Submodule |(.*mode|index [0-9a-f.]+) (120000|160000))"
)

_DIFF_FLAGS = ("--no-ext-diff", "--no-textconv", "--no-renames", "--no-color")


def _patch(root: Path, head: str, names: list[str], new: list[str], hidden: set[str]) -> str:
    try:
        shown = all_but_args(hidden)
    except subprocess.SubprocessError as exc:
        raise Refused("size", sorted(hidden)) from exc
    body = git(root, "diff", *_DIFF_FLAGS, "--full-index", "--binary", head, *shown)
    for name in new:
        if (root / name).stat().st_size > MAX_PATCH:
            raise Refused("size", [name])
        added = ("--full-index", "--binary", "--", "/dev/null", name)
        body += git(root, "diff", "--no-index", *_DIFF_FLAGS, *added, diff=True)
    if len(body) > MAX_PATCH:
        raise Refused("size", sorted(names + new))
    try:
        patch = body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise Refused("unsafe", sorted(names + new)) from exc
    if sensitive(patch) or _UNREADABLE_PATCH.search(patch):
        raise Refused("unsafe", sorted(names + new))
    return patch


def _cloud_delta(
    root: Path, head: str, new_files: bool, hidden: set[str], edits: set[str]
) -> Workspace:
    repo, branch, base = _published(root, head)
    names = _names(git(root, "diff", *_DIFF_FLAGS, "--name-only", "-z", base, "--"))
    untracked = _names(git(root, "ls-files", "-oz", "--exclude-standard"))
    new = untracked if new_files else []
    # Behind a filter only the repository defines: what is on disk is not what Git stores.
    left_out = hidden.intersection(names + new)
    names, new = ([n for n in listed if n not in hidden] for listed in (names, new))
    _check_changed(root, names, new)
    for name in names + new:
        if (root / name).exists() and _readable(root, name) is None:
            raise Refused("unsafe", [name])
    patch = _patch(root, base, names, new, left_out)
    # Nobody wrote these since they were staged or committed, but the base lacks that too.
    stored = _names(git(root, "diff", *_DIFF_FLAGS, "--cached", "--name-only", "-z", base, "--"))
    edits = edits.union(stored)
    omitted = sorted((left_out & edits).union([] if new_files else untracked))
    work = Workspace(head, {}, omitted, repo, branch, patch, base)
    with tempfile.TemporaryDirectory() as folder:
        dest = Path(folder) / "check"
        git(
            root,
            "clone",
            "--shared",
            "--no-checkout",
            "--template=",
            "--",
            str(root),
            str(dest),
            isolated=True,
        )
        git(dest, "read-tree", base, isolated=True)
        if patch:
            (dest / "changes.patch").write_bytes(patch.encode())
            git(dest, "apply", "--cached", "--whitespace=nowarn", "changes.patch", isolated=True)
        work.tree = git(dest, "write-tree", isolated=True).decode().strip()
    return work


def _likely_text(root: Path, paths: list[str]) -> dict[str, int]:
    """Sizes of the files a snapshot may read, from the file system alone."""
    likely: dict[str, int] = {}
    for name in paths:
        if Path(name).suffix.lower() in _BINARY_SUFFIXES:
            continue
        path = root / name
        if not path.exists():
            continue  # A tracked deletion: nothing to read.
        size = path.lstat().st_size
        if size <= 2 * 1024 * 1024:
            likely[name] = size
    return likely


def _readable(root: Path, name: str) -> bytes | None:
    """Inspect binary content before encoding it in a patch or bundle."""
    path = root / name
    if not safe_name(name) or path.is_symlink() or path.resolve() != path:
        return None
    if not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
        return None
    data = path.read_bytes()
    content = data.decode("utf-8", errors="replace")
    return None if sensitive(content.replace("\x00", "")) or sensitive(content) else data


def _snapshot(root: Path, head: str, new_files: bool) -> Workspace:
    from dodaios.agentic_ide.secret_paths import is_secret_name

    listed = "-coz" if new_files else "-cz"
    paths = _names(git(root, "ls-files", listed, "--exclude-standard"))
    if len(paths) > 25000:
        raise Refused("size")
    likely = _likely_text(root, paths)
    if sum(likely.values()) > MAX_BYTES:
        raise Refused("size", _largest_folders(likely))
    omitted = [] if new_files else _names(git(root, "ls-files", "-oz", "--exclude-standard"))
    result = Workspace(
        head, {}, omitted, branch=git(root, "branch", "--show-current").decode().strip()
    )
    mode = {row.split("\t", 1)[1]: row[:6] for row in _names(git(root, "ls-files", "-sz"))}
    # Without ``core.symlinks``, so on Windows, a link is a file that holds its target.
    links = {name for name, kind in mode.items() if kind == "120000"}
    if links:  # but for those a real file has replaced
        retyped = git(root, "diff", *_DIFF_FLAGS, "--name-only", "-z", "--diff-filter=T")
        links.difference_update(_names(retyped))
    size = 0
    for name in paths:
        path = root / name
        if not path.exists() and not path.is_symlink():
            continue  # Tracked deletion, intentionally absent in the snapshot.
        # The longer list of names costs nothing here: such a file stays out and is named.
        data = None if name in links or is_secret_name(name) else _readable(root, name)
        if data is None:
            result.omitted.append(name)
            continue
        size += len(data)
        if size > MAX_BYTES:
            raise Refused("size", _largest_folders(likely))
        result.files[name] = (
            data,
            mode.get(name) == "100755" if os.name == "nt" else bool(path.stat().st_mode & 0o111),
        )
    if not result.files:
        raise Refused("unsafe", sorted(result.omitted))
    return result


def _change_list(status: bytes, unchanged: set[str]) -> str:
    """The rows of ``status -z``, one a line, without the files that are not edited."""
    text = ""
    rows = iter(_names(status))
    for row in rows:
        if "R" in row[:2] or "C" in row[:2]:
            row = f"{row[:3]}{next(rows)} -> {row[3:]}"
        if not (row.startswith(" M ") and row[3:] in unchanged):
            text += f"{row}\n"
    return text


def collect(folder: str, *, delta: bool, new_files: bool = True) -> Workspace:
    """The export. ``new_files`` False leaves files Git does not track yet here."""
    root = Path(folder).resolve(strict=True)
    if (
        not folder
        or Path(git(root, "rev-parse", "--show-toplevel").decode().strip()).resolve() != root
    ):
        raise Refused("repository")
    head = git(root, "rev-parse", "--verify", "HEAD").decode().strip()
    if git(root, "ls-files", "-u") or any(
        name.startswith(("S ", "s ")) for name in _names(git(root, "ls-files", "-v", "-z"))
    ):
        raise Refused("repository")
    before = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    index = git(root, "ls-files", "-sz")
    hidden = unchecked_files(root)
    edits = set(unchecked_edits(root, hidden))
    result = (
        _cloud_delta(root, head, new_files, hidden, edits)
        if delta
        else _snapshot(root, head, new_files)
    )
    # A delta leaves these files here; a snapshot has their edits.
    left = hidden if delta else hidden - edits
    result.changes = _change_list(before, left)
    # The checkpoint has the final bytes. Preserve staged versions that a later
    # unstaged edit would otherwise overwrite, as a separately reviewed patch.
    staged = set(_names(git(root, "diff", *_DIFF_FLAGS, "--cached", "--name-only", "-z")))
    working = set(_names(git(root, "diff", *_DIFF_FLAGS, "--name-only", "-z")))
    overlap = sorted(staged & working - left)
    if overlap:
        _check_changed(root, overlap, [])
        for name in overlap:
            data = git(root, "show", ":" + name)
            # The patch holds both versions, a binary one in a form no pattern
            # reads: what the snapshot leaves out must not travel in here.
            if (
                name in result.omitted
                or sensitive(data.decode(errors="replace").replace("\x00", ""))
                or ((root / name).exists() and _readable(root, name) is None)
            ):
                raise Refused("unsafe", [name])
        raw = git(
            root, "--literal-pathspecs", "diff", *_DIFF_FLAGS, "-R", "--binary", "--", *overlap
        )
        if len(raw) > MAX_PATCH:
            raise Refused("size", overlap)
        result.staged = raw.decode()
        if sensitive(result.staged) or _UNREADABLE_PATCH.search(result.staged):
            raise Refused("unsafe", overlap)
    if index != git(root, "ls-files", "-sz"):
        raise Refused("changed")
    if git(root, "rev-parse", "HEAD").decode().strip() != head or before != git(
        root, "status", "--porcelain=v1", "-z", "--untracked-files=all"
    ):
        raise Refused("changed")
    return result
