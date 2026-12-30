"""Cross-platform safe ``git`` invocation helpers.

A repository's own config can name programs git starts: filters, hooks, diff and merge
drivers, ``core.fsmonitor``, an ssh command. A coding agent, an unpacked archive or a
repository nested in a clone can write that config, so a call has one of two modes:

* :func:`passive_git`: what the app does by itself (status, diff, log, a snapshot into
  a private index). Starts nothing the repository names. Filters from the person's own
  config, such as Git LFS, still run, so the answers stay right;
  :func:`unchecked_files` names the changed files behind any other filter, and a result
  without them has to say so. Git runs a filter in the repository's folder. ``python -m``
  in one takes no module from there, but only from Python 3.11 on, and a script that
  imports a file next to itself fails.
* :func:`person_git_prefix`: what the person asked for (commit, checkout, merge, push).
  The repository's own filters, drivers and signing are part of that request.

``safe_git_prefix`` alone stops hooks, ``core.fsmonitor`` and ``ext::`` remotes, but no
filter and no diff driver. Callers also pass ``NO_WINDOW_CREATIONFLAGS`` and decode
UTF-8 with ``errors="replace"``.
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Final, NamedTuple

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

#: A folder for hooks that no system can have: on POSIX the null device holds nothing, and
#: Windows, where git would look for ``nul`` in the work tree, takes no "?" in a file name.
NO_HOOKS: Final = "/dev/null/?"

_BASE_SAFE_CONFIG: Final[tuple[str, ...]] = (
    "core.fsmonitor=false",
    "protocol.ext.allow=never",
    "core.quotePath=false",
)

# Settings that turn a plain call into one that verifies signatures, merges again, enters
# a submodule or collects garbage, each of which starts further programs.
_PASSIVE_CONFIG: Final[tuple[str, ...]] = (
    "log.showSignature=false",
    "format.pretty=medium",
    "log.diffMerges=separate",
    "diff.submodule=short",
    "submodule.recurse=false",
    "maintenance.auto=false",
    # Who reads a diff, `git apply` and the path guard included, counts on git's own form of it.
    "color.ui=false",
    "color.diff=false",
    "diff.context=3",
    "diff.noprefix=false",
    "diff.mnemonicPrefix=false",
    "diff.srcPrefix=a/",
    "diff.dstPrefix=b/",
)

# What passive_git accepts: each command with its options, as the app's own calls and the
# plain readings of its shell tools need them and nothing more, because one more option can
# start a program (``status -v``, ``ls-files -m``). "=" at the end takes any value; ``-U3``
# is listed as ``-U`` and ``-1`` as ``-``. tests/unit/core/test_git_safe.py runs each entry
# against the canary repository.
#
# These need nothing beyond the fixed settings.
_QUIET: Final[dict[str, str]] = {
    "cat-file": "-e -s --batch --batch-check --batch-check=",
    "check-attr": "-z --stdin",
    "check-ignore": "-z --stdin",
    "check-ref-format": "--branch --normalize",
    "config": "--bool --get --get-regexp",
    "for-each-ref": "--count= --format= --merged= --sort=",
    "grep": "-E -F -I -P -c -e -i -l -m -n -w -z --no-textconv",
    "hash-object": "-w --stdin",
    "hash-object --no-filters": "-w --stdin-paths",
    "ls-files": "-coz -cz -oz -sz -u -v -z --cached --directory --exclude-standard "
    "--ignored --others",
    "ls-tree": "-l -r -z --full-tree --name-only",
    "merge-base": "--is-ancestor",
    "reflog show": "--format= --max-count=",
    "remote": "-v",
    "remote get-url": "--push",
    "rev-list": "- -n --all --author= --before= --count --first-parent --fixed-strings "
    "--ignore-missing --max-count= --not --parents --remotes= --since= --topo-order",
    "rev-parse": "-q --abbrev-ref --git-common-dir --git-dir --git-path "
    "--is-inside-work-tree --is-shallow-repository --path-format= --quiet --short "
    "--show-object-format --show-prefix --show-toplevel --symbolic-full-name --verify",
    "show-ref": "--quiet --verify",
    "stash list": "--format=",
    "symbolic-ref": "-q --quiet --short",
    "worktree list": "-z --porcelain",
    "worktree prune": "",
    "worktree remove": "--force",
}
# Quiet as well, once no diff driver may run.
_HISTORY: Final[dict[str, str]] = {
    "diff-tree": "-M -r -z --diff-filter= --name-only --name-status --no-abbrev --no-commit-id "
    "--no-ext-diff --no-renames --no-textconv --raw --root",
    "log": "- -F -g -m -n --all --author= --branches --date= --decorate= --first-parent "
    "--fixed-strings --format= --graph --grep= --max-count= --name-only --name-status "
    "--no-decorate --no-renames --no-show-signature --no-walk --no-walk= --numstat --oneline "
    "--remotes --reverse --since= --skip= --stat --stdin --tags --topo-order",
    "show": "-s --format= --name-only --name-status --no-renames --relative --shortstat --stat",
}
# These use the programs a repository names, but only its own.
_OUTER: Final[dict[str, str]] = {
    "apply": "--whitespace=",
    "branch": "-D --show-current",
    "commit-tree": "-m -p",
    "merge-tree": "--write-tree",
    "read-tree": "-m -u",
    "update-index": "-z --add --assume-unchanged --force-remove --index-info "
    "--no-assume-unchanged --remove --stdin",
    "update-ref": "-d -z --stdin",
    "worktree add": "-b --detach --no-checkout",
    "write-tree": "",
}
# These also run git inside every checked-out submodule, with that submodule's config.
_NESTED: Final[dict[str, str]] = {
    "add": "-A --all --ignore-errors --pathspec-file-nul --pathspec-from-file=",
    "commit": "-m",
    "diff": "-M -R -U -z --binary --cached --diff-filter= --full-index --name-only "
    "--name-status --no-color --no-ext-diff --no-index --no-renames --no-textconv --numstat "
    "--quiet --raw --relative --shortstat --staged --stat --stat=",
    "stash create": "",
    "status": "-b -s -sb -z --branch --find-renames --ignore-submodules= --no-ahead-behind "
    "--no-renames --porcelain --porcelain= --short --untracked-files=",
}
_FORMS: Final = {**_QUIET, **_HISTORY, **_OUTER, **_NESTED}
# How many names these may get: one more would write, fetch or read a file through a filter.
_MOST_NAMES: Final = {
    "config": 1, "hash-object": 0, "hash-object --no-filters": 0, "remote": 0, "symbolic-ref": 1,
}  # fmt: skip
# Without this option git works in the other folder with a config nobody looked at.
_NEEDS: Final = {"worktree add": "--no-checkout", "worktree remove": "--force"}
# The next argument is free text, also when it starts with a dash.
_FREE_TEXT: Final = frozenset((("commit", "-m"), ("commit-tree", "-m"), ("grep", "-e")))
# These put the content of files into an index.
_INTO_INDEX: Final = frozenset(("add", "commit", "stash create", "update-index"))
_SETTINGS: Final = frozenset(
    ("color.ui=false", "core.longpaths=true", "diff.autoRefreshIndex=false")
)
# An empty filter starts nothing.
_FILTER_OFF: Final = re.compile(r"^filter\.[^=]+\.(clean=|required=false)")
_VARIABLES: Final = ("GIT_INDEX_FILE", "GIT_AUTHOR_", "GIT_COMMITTER_")

# A remote helper needs a protocol from this list, and a repository could answer to any
# word it knows, the empty one included.
_NO_PROTOCOL: Final = secrets.token_hex(16)

# A section that names a program or leads to more config, and a work tree somewhere else.
# Section names and keys cannot be escaped, so a file without a match has none.
_SECTION: Final = re.compile(
    rb'\[\s*(include|submodule|gpg|(?:filter|hook|lfs|merge)(?=\s*[".]))|(worktree)\s*=',
    re.IGNORECASE,
)
_WORK_TREE: Final = re.compile(rb"worktree\s*=\s*([^\r\n]*)", re.IGNORECASE)
_NO_PROGRAM: Final = frozenset((b"submodule", b"worktree"))
_MAX_CONFIG_BYTES: Final = 1024 * 1024
# The program behind the filter name Git LFS uses, however a repository spells it.
_GIT_LFS: Final[dict[str, str]] = {
    "filter.lfs.clean": "git-lfs clean -- %f",
    "filter.lfs.smudge": "git-lfs smudge -- %f",
    "filter.lfs.process": "git-lfs filter-process",
}
# Where a setting is the person's own, in git's words.
_PERSON: Final = frozenset(("system", "global", "command"))
_SCAN_TIMEOUT_S: Final = 15.0
# A file this young can change again without a new time stamp.
_SETTLED_S: Final = 2.0
_USAGE_ERROR: Final = 129
# What ``ls-files --debug`` says about one file: when it changed, was written, and its size.
_RECORDED: Final = re.compile(
    r"([^\0]+)\0  ctime: (\d+):(\d+)\n  mtime: (\d+):(\d+)\n.*\n.*\n  size: (\d+)\tflags: .*\n?"
)
# Room for names in one command line, below what the system takes: 32,767 characters on
# Windows, 1 MiB with the environment on macOS.
_MOST_CHARACTERS: Final = 24_000 if os.name == "nt" else 500_000
_NAMES_SHOWN: Final = 20
_MOST_BYTES: Final = 50_000_000


class RepositoryProgramError(subprocess.SubprocessError):
    """Git cannot do this faithfully without a program only the repository names."""


def safe_git_prefix(*, allow_network: bool = False) -> list[str]:
    """Return a hardened ``git`` argv prefix that disables repo-config code execution."""
    argv: list[str] = [
        "git",
        "--no-pager",
        "-c",
        f"core.hooksPath={NO_HOOKS}",
    ]
    for item in _BASE_SAFE_CONFIG:
        argv.extend(("-c", item))
    if not allow_network:
        argv.extend(("-c", "core.sshCommand=false"))
    return argv


def safe_git_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Return an environment dictionary suitable for non-interactive safe git calls."""
    env = dict(os.environ if base_env is None else base_env)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.setdefault("GCM_INTERACTIVE", "never")
    env.pop("GIT_EXTERNAL_DIFF", None)
    return env


def person_git_prefix(*, hooks: bool) -> list[str]:
    """The argv prefix for an action the person just asked for.

    Everything the repository configures runs as in their terminal, Git LFS included.
    ``hooks=False`` leaves out the hook folder, ``core.fsmonitor`` and ``ext::`` remotes.
    """
    return ["git"] if hooks else safe_git_prefix(allow_network=True)


def passive_git(
    folder: str | Path,
    args: Sequence[str],
    *,
    env: Mapping[str, str] | None = None,
    exact: bool = False,
) -> tuple[list[str], dict[str, str]]:
    """``(argv, env)`` for a git call the app makes by itself in ``folder``; run both as they are.

    ``args`` is the command with its options, all from the short lists above; a setting from
    ``_SETTINGS`` and ``--literal-pathspecs`` may come before it. ``env`` adds a private
    ``GIT_INDEX_FILE`` or an identity. The call starts no program the repository names and
    never uses the network; an object that a partial clone lacks is an error. A polled
    ``diff`` also needs ``-c diff.autoRefreshIndex=false``: git takes the index lock for it
    even so.

    A filter only the repository defines is skipped, and git can then call an untouched file
    behind it modified: ask :func:`unchecked_files`. ``add``, ``commit`` and ``stash create``
    would store them unfiltered, so they need a private index, or ``exact`` when the result
    is committed. ``exact`` raises :class:`RepositoryProgramError` if there is such a file.

    ``worktree add`` needs ``--no-checkout``, as the new folder can have other config. Fill
    it with ``passive_git(new_folder, ["read-tree", "-m", "-u", "HEAD"])``. That folder is
    for reading only: Git LFS files stay pointers, and a file behind a skipped filter stays
    in its filtered form, which the next commit there would filter once more. Where somebody
    will commit, use :func:`person_git_prefix`.

    The look at the config and git's own read are two steps, so a process that rewrites
    the config in between can still get past. Git has no setting that closes this.

    Raises ``ValueError`` for a call nobody checked, else ``OSError`` or
    ``subprocess.SubprocessError``, as starting git does.
    """
    args = list(args)
    end, form = _checked(args)
    if form in _INTO_INDEX and not exact and "GIT_INDEX_FILE" not in (env or {}):
        raise ValueError(f"git {form} needs a private GIT_INDEX_FILE, or exact=True")
    child = _passive_env(env)
    root = str(Path(folder).absolute())
    options = ["--no-ext-diff", "--no-textconv"] if form in ("diff", *_HISTORY) else []
    harmless: dict[str, str] = {}
    if form in _OUTER:
        harmless = _look(root, child, "none").harmless
    elif form in _NESTED:
        everywhere = form not in ("diff", "status") or any(
            arg.startswith("--ignore-submodules") for arg in args
        )
        harmless, entered = _look_everywhere(root, child, "all" if everywhere else "set up")
        if not entered and not everywhere:
            # No submodule is set up here: do not let git enter one that was slipped in.
            options.append("--ignore-submodules=dirty")
    if exact and "" in harmless.values() and _behind(root, child, _files(root, child)):
        raise RepositoryProgramError(
            "This repository sets up its own content filter, so its files cannot be "
            "stored without running that program."
        )

    argv = [*safe_git_prefix(), "-C", root]
    for item in (*_PASSIVE_CONFIG, *(f"{key}={value}" for key, value in harmless.items())):
        argv.extend(("-c", item))
    return [*argv, *args[:end], *options, *args[end:]], child


def can_add_worktree(folder: Path) -> bool:
    """A writable automatic checkout must not start a program named by this repository.

    Unlike a snapshot a writable worktree needs the person's normal filters.
    Refuse repositories that can introduce filters or hooks in the new folder,
    including conditional includes that activate only on its new branch.
    """
    unsafe = re.compile(
        r"^(?:filter\..*\.(?:process|smudge|clean)|hook\..*\.command|extensions\.partialclone|"
        r"remote\..*\.promisor|include(?:if\..*)?\.path|lfs\.extension\..*)$",
        re.IGNORECASE,
    )
    if (folder / ".worktrees").is_symlink():
        return False
    rows = _config(str(folder), _passive_env(None))
    return not any(scope not in _PERSON and unsafe.fullmatch(key) for scope, _, key, _ in rows)


def unchecked_files(
    folder: str | Path,
    names: Iterable[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> set[str]:
    """The files git lists as changed that :func:`passive_git` cannot check.

    They are behind a filter only the repository defines. Without it git compares what is
    on disk with the filtered form, so "modified" means nothing for them, and what is on
    disk may be the very text the filter keeps out of the repository. Leave them out of
    snapshots, diffs and text for a model, do not count them as modified, and name them as
    not checked where a person sees a list. Only the second letter of a ``status`` line says
    nothing here: a staged or a new one is a change, and a deleted one is not in the answer.
    A folder that holds one is not known to be clean: do not delete it for that.

    A file git does not list is as it was last staged. A call that reads one without asking
    git first, as ``update-index`` with an empty index does, needs the answer for its own
    ``names``. ``env`` is for a caller with an index of its own. A file that is written
    after this answer is read as it is by the next call.

    The paths count from the top of the work tree, wherever ``folder`` is, as those of
    ``status -z`` and ``diff -z`` do; :func:`all_but` leaves them out of a call.
    ``ls-files`` and ``--relative`` count from ``folder``.
    """
    root = str(Path(folder).absolute())
    child = _passive_env(None)
    if not _skipped(root, child):
        return set()
    return _behind(root, child, _changed(root, env) if names is None else names)


def unchecked_edits(
    folder: str | Path,
    listed: set[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> dict[str, tuple[int, int]]:
    """Those of :func:`unchecked_files` that may hold an edit, with size and time (ns).

    ``listed`` is the answer of :func:`unchecked_files`, for a caller that has it.

    Git also lists a file that was written in the same second as its index, so many in a
    new worktree. Such a file is as git left it when size and time are the recorded ones to
    the nanosecond. Name the others wherever somebody acts on a result without them.
    A result that compares with a commit can lack a staged or committed change of any.
    """
    if listed is None:
        listed = unchecked_files(folder, env=env)
    if not listed:
        return {}
    root, child = str(Path(folder).absolute()), _passive_env(env)
    top = _top(root, child)
    entries = "\0".join(_ask(top, child, "ls-files", "-z", "--debug"))
    recorded = {name: tuple(map(int, rest)) for name, *rest in _RECORDED.findall(entries)}
    edits = {}
    for name in sorted(listed):
        try:
            info = os.stat(os.path.join(top, name))
        except FileNotFoundError:  # deleted since, which git sees
            continue
        changed, written = (divmod(ns, 10**9) for ns in (info.st_ctime_ns, info.st_mtime_ns))
        # A file system that counts in seconds cannot tell.
        if not written[1] or recorded.get(name) != (*changed, *written, info.st_size):
            edits[name] = info.st_size, info.st_mtime_ns
    return edits


def leave_out(folder: str | Path, names: set[str], env: Mapping[str, str]) -> list[str]:
    """The pathspecs for an ``add -A`` that reads nothing behind a filter it has to skip.

    ``names`` is the answer of :func:`unchecked_files`, ``env`` has the private index. Every
    file there that is behind such a filter gets the mark "assume unchanged", so it stays as
    it was last staged, also when somebody writes it right now. Only new files are left for
    pathspecs: git compares each with every file, which takes long with thousands of both.
    Without one there is no pathspec.

    A file still in conflict there gets our side first: git 2.56 adds one all the same, and
    an older git leaves the conflict open and then writes no tree at all.
    """
    root, own = str(Path(folder).absolute()), _passive_env(None)
    if not _skipped(root, own):
        return []
    top = _top(root, own)
    staged, conflicts = set(), {}
    for mode, blob, stage, name in _staged(top, env):
        staged.add(name)
        if stage == "2" or stage != "0" and name not in conflicts:  # one side may lack the file
            conflicts[name] = f"{mode} {blob}\t{name}\0"
    if conflicts:
        argv, child = passive_git(top, ["update-index", "-z", "--index-info"], env=env)
        _answer(argv, top, child, "".join(conflicts.values()))
    if behind := _behind(top, own, staged):
        mark = ["update-index", "-z", "--assume-unchanged", "--stdin"]
        argv, child = passive_git(top, mark, env=env)
        _answer(argv, top, child, "".join(f"{name}\0" for name in behind))
    new = names - behind
    return all_but(new) if new else []


def keep_whole(folder: str | Path, env: Mapping[str, str] | None = None) -> list[str]:
    """The settings for an ``add -A`` or ``apply`` that has to bring every file back as it is.

    They switch off each filter that only strips, as the outputs from notebooks: nothing puts
    that text back. For an ``add``, ``env`` has the private index. Git then has to read the
    files behind such a filter of the person once more, as it calls one unchanged that it has
    looked at with the filter. For one of the repository, see :func:`stripped`.
    """
    root, own = str(Path(folder).absolute()), _passive_env(None)
    strips = _strips(root, own)
    if any(map(_not_for_an_option, strips)):
        raise RepositoryProgramError("Git cannot switch off a filter with this name.")
    if env and (looked := strips - _skipped(root, own)):
        top = _top(root, own)
        staged = {
            name: f"{mode} {blob}\t{name}\0"
            for mode, blob, stage, name in _staged(top, env)
            if stage == "0" and _is_plain_file(os.path.join(top, name))
        }
        behind = _filtered(top, own, staged, looked)
        # By the rules they were staged with as well, which the folder may not have any more.
        behind |= _filtered(top, {**own, **env}, staged, looked, "--cached")
        if behind:
            argv, child = passive_git(top, ["update-index", "-z", "--index-info"], env=env)
            _answer(argv, top, child, "".join(staged[name] for name in behind))
    return [
        arg
        for name in sorted(strips)
        for off in ("clean=", "required=false")
        for arg in ("-c", f"filter.{name}.{off}")
    ]


def stripped(folder: str | Path, names: Iterable[str] | None = None) -> set[str]:
    """Those of ``names``, or of all files, behind a filter of the repository that only strips.

    No snapshot has what it strips, also when git calls the file unchanged or it is deleted.
    """
    root, child = str(Path(folder).absolute()), _passive_env(None)
    skipped = _skipped(root, child)
    if not skipped or not (skipped := skipped & _strips(root, child)):
        return set()
    names = _files(root, child) if names is None else names
    return _filtered(_top(root, child), child, names, skipped)


def reshaped(top: str | Path, names: Iterable[str], tree: str) -> set[str]:
    """Those of ``names`` of which the snapshot ``tree`` has another text than the disk had.

    By its own rules they are behind a filter, but not one that :func:`keep_whole` switches off.
    """
    root, own = str(Path(top).absolute()), _passive_env(None)
    keys = _ask(root, own, "config", "--list", "-z", "--name-only")
    filters = {key[7:].rpartition(".")[0] for key in keys if key.startswith("filter.")}
    filters -= _strips(root, own) - _skipped(root, own)
    if not names or not filters:
        return set()
    with tempfile.TemporaryDirectory(prefix="git-rules-") as scratch:
        env = {"GIT_INDEX_FILE": os.path.join(scratch, "index")}
        argv, child = passive_git(root, ["read-tree", tree], env=env)
        _answer(argv, root, child)
        return _filtered(root, child, names, filters, "--cached")


def last_staged(
    folder: str | Path, names: Iterable[str], env: Mapping[str, str]
) -> dict[str, tuple[str, bytes | None]]:
    """Mode and :func:`object_texts` of those ``names`` that the index of ``env`` has as a file."""
    top, wanted = _top(str(Path(folder).absolute()), _passive_env(None)), set(names)
    files = [row for row in _staged(top, env) if row[3] in wanted and row[0].startswith("100")]
    texts = object_texts(top, [blob for _mode, blob, _stage, _name in files])
    return {row[3]: (row[0], text) for row, text in zip(files, texts, strict=True)}


def object_texts(folder: str | Path, objects: Sequence[str]) -> list[bytes | None]:
    """What each of ``objects`` holds, None for one that is not here or has no room any more.

    All together have 50 MB, as thousands of files can be asked for at once.
    """
    root = str(Path(folder).absolute())

    def ask(option: str, names: Iterable[str]) -> bytes:
        argv, child = passive_git(root, ["cat-file", option])
        return _output(argv, root, child, "".join(f"{name}\n" for name in names))

    texts: list[bytes | None] = [None] * len(objects)
    sizes: dict[int, int] = {}
    room = _MOST_BYTES
    try:
        for number, line in enumerate(ask("--batch-check", objects).split(b"\n")[:-1]):
            last = line.rpartition(b" ")[2]  # "<id> <type> <size>", or "<name> missing"
            if last.isdigit() and int(last) <= room:
                sizes[number] = int(last)
                room -= int(last)
        data = ask("--batch", [objects[number] for number in sizes])
    except subprocess.CalledProcessError:  # some versions stop at one a partial clone lacks
        return texts
    at = 0
    for number, size in sizes.items():
        at = data.index(b"\n", at) + 1
        texts[number] = data[at : at + size]
        at += size + 1
    return texts


def all_but(names: Iterable[str]) -> list[str]:
    """The pathspecs for every file but ``names``, counted from the top of the work tree."""
    return [":/", *(f":(top,exclude,literal){name}" for name in sorted(names))]


def all_but_args(names: Iterable[str]) -> list[str]:
    """:func:`all_but` as arguments; :class:`RepositoryProgramError` when they are too many."""
    paths = all_but(names)
    if sum(len(path) + 3 for path in paths) > _MOST_CHARACTERS:
        raise RepositoryProgramError(
            f"{len(paths) - 1} files behind a filter only this repository defines look changed, "
            "too many to leave out. A plain `git status` there in a terminal checks them."
        )
    return ["--", *paths]


def printable(names: Iterable[str]) -> list[str]:
    """``names`` in order, with "?" for what is no UTF-8: JSON and a text file refuse that."""
    return sorted(name.encode("utf-8", "replace").decode() for name in names)


def not_checked(names: Iterable[str]) -> str:
    """The sentence that names the files a text leaves out, empty when there is none."""
    names = printable(names)
    if not names:
        return ""
    more = f" and {len(names) - _NAMES_SHOWN} more" if len(names) > _NAMES_SHOWN else ""
    shown = ", ".join(names[:_NAMES_SHOWN])
    return f"Not checked, behind a filter only this repository defines: {shown}{more}"


def _skipped(root: str, env: Mapping[str, str]) -> set[str]:
    """The names of the filters that :func:`passive_git` leaves out."""
    return {
        key.removeprefix("filter.").rpartition(".")[0]
        for key, value in _look(root, env, "none").harmless.items()
        if not value and key.endswith((".clean", ".process"))
    }


def _strips(root: str, env: Mapping[str, str]) -> set[str]:
    """The names of the filters, whoever set them up, with nothing that puts the text back."""
    entries = _ask(root, env, "config", "--list", "-z")
    value = {key: text for key, _, text in (entry.partition("\n") for entry in entries)}
    names = {key[7:-6] for key in value if key.startswith("filter.") and key.endswith(".clean")}
    return {
        name
        for name in names
        if value.get(f"filter.{name}.smudge", "cat") in ("", "cat")
        and not value.get(f"filter.{name}.process")
    }


def _behind(root: str, env: Mapping[str, str], names: Iterable[str]) -> set[str]:
    """The files on disk of ``names``, counted from the top, that are behind a skipped filter."""
    top = _top(root, env)
    names = [name for name in names if _is_plain_file(os.path.join(top, name))]
    return _filtered(top, env, names, _skipped(root, env)) if names else set()


def _filtered(
    top: str, env: Mapping[str, str], names: Iterable[str], filters: set[str], *options: str
) -> set[str]:
    listed = "".join(f"{name}\0" for name in names)
    if not listed or not filters:
        return set()
    answer = _ask(top, env, "check-attr", "-z", *options, "--stdin", "filter", stdin=listed)
    return {path for path, name in zip(answer[::3], answer[2::3], strict=False) if name in filters}


def _top(root: str, env: Mapping[str, str]) -> str:
    prefix = _ask(root, env, "rev-parse", "--show-prefix")[0]
    return os.path.join(root, *[".."] * prefix.count("/"))


def _files(root: str, env: Mapping[str, str]) -> list[str]:
    """Every file of the work tree that git would store."""
    kinds = ("--cached", "--others", "--exclude-standard")
    return _ask(_top(root, env), env, "ls-files", "-z", *kinds)[:-1]


def _changed(root: str, env: Mapping[str, str] | None) -> list[str]:
    """What git would read to store it: listed as changed on disk or as new."""
    line = ("status", "--porcelain", "-z", "--no-renames", "--untracked-files=all")
    argv, child = passive_git(root, line, env=env)
    return [row[3:] for row in _answer(argv, root, child) if row[1:2].strip()]


def _staged(top: str, env: Mapping[str, str]) -> list[tuple[str, str, str, str]]:
    """``(mode, blob, stage, name)`` of every entry in the index of ``env``."""
    argv, child = passive_git(top, ["ls-files", "-sz"], env=env)
    entries = []
    for row in _answer(argv, top, child)[:-1]:
        stored, _, name = row.partition("\t")
        mode, blob, stage = stored.split(" ")
        entries.append((mode, blob, stage, name))
    return entries


def _is_plain_file(path: str) -> bool:
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except (FileNotFoundError, NotADirectoryError):  # absent is an answer
        return False


def _checked(args: list[str]) -> tuple[int, str]:
    """Where the options begin, and the command; ``ValueError`` for what nobody checked."""
    at = 0
    while args[at : at + 1] == ["--literal-pathspecs"] or (
        args[at : at + 1] == ["-c"]
        and all(arg in _SETTINGS or _FILTER_OFF.fullmatch(arg) for arg in args[at + 1 : at + 2])
    ):
        at += 2 if args[at] == "-c" else 1
    end = at + 2 if " ".join(args[at : at + 2]) in _FORMS else at + 1
    form = " ".join(args[at:end])
    if form not in _FORMS:
        raise ValueError(f"git {form or '(nothing)'} is not checked for passive use")
    names, before, given = 0, "", set()
    rest = iter(args[end:])
    for arg in rest:
        if (form, before) in _FREE_TEXT:
            before = ""
            continue
        if arg == "--":
            names += len(list(rest))
            break
        before = arg
        if arg == "-" or not arg.startswith("-"):
            names += 1
        elif not _is_listed(form, arg):
            raise ValueError(f"git {form} {arg} is not checked for passive use")
        given.add(arg)
    if names > _MOST_NAMES.get(form, names):
        raise ValueError(f"git {form} with {names} names is not checked for passive use")
    if form in _NEEDS and _NEEDS[form] not in given:
        raise ValueError(
            f"git {form} needs {_NEEDS[form]}, and the other folder a passive call of its own"
        )
    return end, form


def _is_listed(form: str, arg: str) -> bool:
    option, equals, value = arg.partition("=")
    if not arg.startswith("--"):
        option = option.rstrip("0123456789")
    if option in ("--format", "--sort"):
        # Git verifies a signature that a format or an order asks for, with a program. A
        # format without a "%" is a name, which the repository can have given to such a one.
        named = option == "--format" and value and "%" not in value
        if named or re.search("%[-+ ]?G|signature", value):
            return False
    return option + equals in _FORMS[form].split()


def _passive_env(extra: Mapping[str, str] | None) -> dict[str, str]:
    for name in extra or ():
        if not name.startswith(_VARIABLES):
            raise ValueError(f"{name} is not checked for passive use")
    env = safe_git_env()
    for name in (
        "GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY", "GIT_CONFIG", "PWD",
    ):  # fmt: skip
        env.pop(name, None)
    env.update(
        GIT_OPTIONAL_LOCKS="0",
        GIT_NO_LAZY_FETCH="1",
        GIT_ALLOW_PROTOCOL=_NO_PROTOCOL,
        GIT_LFS_SKIP_SMUDGE="1",
        PYTHONSAFEPATH="1",
    )
    env.update(extra or {})
    return env


class _Look(NamedTuple):
    """What one repository brings along, and what that was read from."""

    state: object
    person: dict[str, object]
    #: What to set over each program the repository names.
    harmless: dict[str, str]
    #: Where its index has submodules; None when nobody asked or none is set up.
    submodules: list[str] | None


_looks: dict[tuple[str, str, bool], _Look] = {}


def _look_everywhere(root: str, env: Mapping[str, str], enter: str) -> tuple[dict[str, str], bool]:
    """What to set for ``root`` and every submodule git enters from it, and if it enters any."""
    first = _look(root, env, enter)
    harmless = dict(first.harmless)
    # Git enters a submodule this way: its own .git, and not the caller's index.
    inside = {k: v for k, v in env.items() if k != "GIT_INDEX_FILE"} | {"GIT_DIR": ".git"}
    pending, seen = list(first.submodules or ()), {os.path.realpath(root)}
    while pending:
        folder = os.path.realpath(pending.pop())
        if folder not in seen and os.path.lexists(os.path.join(folder, ".git")):
            seen.add(folder)
            look = _look(folder, inside, "all", inner=True)
            harmless = {**look.harmless, **harmless}
            pending.extend(look.submodules or ())
    return harmless, first.submodules is not None


def _look(folder: str, env: Mapping[str, str], enter: str, *, inner: bool = False) -> _Look:
    """What the repository at ``folder`` brings along; from memory while its files are the same.

    ``enter`` asks for its submodules: ``none``, ``all``, or only if one is ``set up``.
    """
    key = (folder, enter, inner)
    state, sections = _state(folder, env, inner)
    kept = _looks.get(key)
    if kept and kept.state == state and kept.person == _stamps(kept.person):
        return kept

    rows = _config(folder, env) if sections - _NO_PROGRAM else []
    person = _stamps(_person_files(rows, env))
    # Which file is included can depend on the branch or on one still to come, and a
    # repository git refuses now can be fine later.
    included = any(
        name.startswith("include") and scope not in _PERSON for scope, _, name, _ in rows
    )
    if included or (rows and not any(scope in ("local", "worktree") for scope, *_ in rows)):
        state = object()
    set_up = b"submodule" in sections or any(
        name.startswith("submodule.") for _, _, name, _ in rows
    )
    submodules = None
    if state != [] and (enter == "all" or (enter == "set up" and set_up)):
        submodules = _submodules(folder, env, moved=bool(sections & {b"worktree", b"include"}))
    if len(_looks) >= 1000:
        _looks.clear()
    harmless = _harmless(rows) if rows else {}
    look = _looks[key] = _Look(state, person, harmless, submodules)
    return look


def _person_files(rows: list[tuple[str, str, str, str]], env: Mapping[str, str]) -> set[str]:
    """The person's config files, also those that are not there yet."""
    if not rows:
        return set()
    home = env.get("HOME") or os.path.expanduser("~")
    further = env.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    files = {os.path.join(home, ".gitconfig"), os.path.join(further, "git", "config")}
    for scope, origin, name, value in rows:
        if scope in _PERSON and origin.startswith("file:"):
            file = origin.removeprefix("file:")
            files.add(file)
            if name.startswith("include"):
                files.add(os.path.join(os.path.dirname(file), os.path.expanduser(value)))
    return files


def _state(folder: str, env: Mapping[str, str], inner: bool) -> tuple[object, set[bytes]]:
    """All that git's answers in ``folder`` depend on, and the sections of interest there.

    A plain ``object()`` stands for what cannot be told: it equals nothing, so the next call
    looks again.
    """
    try:
        found = _repositories(folder, inner)
    except (OSError, ValueError):  # unreadable or not a plain small file: git decides
        return object(), {b"include"}
    sections = {(a or b).lower() for text, _ in found for a, b in _SECTION.findall(text)}
    return (object() if found and "GIT_INDEX_FILE" in env else found), sections


def _repositories(folder: str, inner: bool) -> list[tuple[bytes, object]]:
    """The config of every repository git could choose for ``folder``, and what else counts.

    Looks at each one from ``folder`` upwards rather than guess which one git takes: that
    costs a few file reads, and most calls then need no second process.
    """
    if inner:
        places = [os.path.join(folder, ".git")]
    else:
        here = Path(os.path.realpath(folder))
        places = [str(place) for top in (here, *here.parents) for place in (top / ".git", top)]
    return [found for place in places if (found := _repository(place))]


def _repository(git_dir: str) -> tuple[bytes, object] | None:
    pointer = _small_file(git_dir)
    if pointer is not None:
        git_dir = _path(pointer.removeprefix(b"gitdir: "), at=os.path.dirname(git_dir))
    head = os.path.join(git_dir, "HEAD")
    if not os.path.lexists(head):  # may be a dangling symlink
        return None
    shared = _path(_small_file(git_dir, "commondir") or b".", at=git_dir)
    text = (_small_file(shared, "config") or b"") + b"\n"
    text += _small_file(git_dir, "config.worktree") or b""
    # Git passes over a folder without these and takes the next repository upwards.
    needed = [
        os.readlink(head) if os.path.islink(head) else _small_file(head),
        *(os.access(os.path.join(shared, part), os.X_OK) for part in ("objects", "refs")),
    ]
    index = [Path(git_dir, "index"), *Path(git_dir).glob("sharedindex.*")]
    work_trees = [
        # Quotes, escapes and comments are for git to read.
        object()
        if set(value) & set(b'"\\#;')
        else os.path.realpath(_path(value.strip(), at=git_dir))
        for value in _WORK_TREE.findall(text)
    ]
    return text, (git_dir, needed, work_trees, _stamps(map(str, index)))


def _stamps(paths: Iterable[str]) -> dict[str, object]:
    return {path: _stamp(path) for path in paths}


def _stamp(path: str) -> object:
    """Equal to an earlier stamp only if the file is still the same one."""
    content = b""
    try:
        info = os.stat(path)
        settled = time.time() - max(info.st_mtime, info.st_ctime) > _SETTLED_S
        if os.name == "nt":  # there both times can be set back, the second is that of creation
            with open(path, "rb") as handle:
                content = hashlib.file_digest(handle, "sha256").digest()
    except FileNotFoundError:  # absent is an answer
        return None
    except OSError:  # in use just now, so nothing is known
        settled = False
    if not settled:
        return object()
    return info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino, content


def _path(raw: bytes, *, at: str) -> str:
    """The path a file inside a git folder names, seen from ``at``."""
    path = os.fsdecode(raw.rstrip(b"\r\n"))
    drive, rest = os.path.splitdrive(path)
    # Git reads up to the NUL. On Windows "C:x" and "/x" count from where git itself is.
    if "\0" in path or (os.name == "nt" and bool(drive) != rest.startswith(("/", "\\"))):
        raise ValueError(raw)
    return os.path.join(at, path)


def _small_file(*parts: str) -> bytes | None:
    """The content of a regular file, None when there is no file."""
    path = os.path.join(*parts)
    try:
        info = os.stat(path)
        if stat.S_ISDIR(info.st_mode):
            return None
        if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_CONFIG_BYTES:
            raise ValueError(path)
        with open(path, "rb") as handle:
            return handle.read()
    except (FileNotFoundError, NotADirectoryError):  # absent is an answer
        return None


def _ask(folder: str, env: Mapping[str, str], *args: str, stdin: str = "") -> list[str]:
    """The NUL-separated answer of a git query that starts nothing."""
    argv, child = [*safe_git_prefix(), *args], {**env, "GIT_LITERAL_PATHSPECS": "0"}
    if args[0] == "config":  # any setting can be something else than UTF-8, a name for one
        answer = _output(argv, folder, child, stdin)
        return answer.decode(sys.getfilesystemencoding(), "surrogateescape").split("\0")
    return _answer(argv, folder, child, stdin)


def _answer(argv: list[str], folder: str, env: Mapping[str, str], stdin: str = "") -> list[str]:
    try:
        return os.fsdecode(_output(argv, folder, env, stdin)).split("\0")
    except UnicodeDecodeError as exc:  # only on Windows, where the file has another name
        raise RepositoryProgramError("Git cannot check a file name that is not UTF-8.") from exc


def _output(argv: list[str], folder: str, env: Mapping[str, str], stdin: str) -> bytes:
    return subprocess.run(
        argv,
        cwd=folder,
        env=env,
        input=os.fsencode(stdin),
        capture_output=True,
        timeout=_SCAN_TIMEOUT_S,
        check=True,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    ).stdout


def _config(folder: str, env: Mapping[str, str]) -> list[tuple[str, str, str, str]]:
    """``(scope, origin, name, value)`` of every setting git reads in ``folder``."""
    try:
        fields = _ask(folder, env, "config", "--list", "-z", "--show-scope", "--show-origin")
    except subprocess.CalledProcessError as exc:
        if exc.returncode != _USAGE_ERROR:
            raise
        raise RepositoryProgramError(
            "This repository has settings that only Git 2.26 or newer can check. Update Git."
        ) from exc
    entries = [entry.partition("\n") for entry in fields[2::3]]
    return [
        (scope, origin, name, value)
        for scope, origin, (name, _, value) in zip(fields[::3], fields[1::3], entries, strict=False)
    ]


def _harmless(rows: list[tuple[str, str, str, str]]) -> dict[str, str]:
    """What to set over each program the repository config names.

    The person's own value where they have one, else one that starts nothing (filters) or
    fails (signing, a merge driver, a Git LFS extension).
    """
    person: dict[str, str] = {}
    named: dict[str, str] = {}
    for scope, _, key, value in rows:
        (person if scope in _PERSON else named)[key] = value

    lfs = _GIT_LFS if shutil.which("git-lfs") else {}
    found: dict[str, str] = {}
    for key, value in named.items():
        # Switched off, maybe over the person's own; ``cat`` and ``true`` do nothing by themselves.
        if value in ("", "cat", "true"):
            continue
        section, _, rest = key.partition(".")
        name, _, variable = rest.rpartition(".")
        if section == "filter" and variable in ("clean", "smudge", "process"):
            found[key] = person.get(key) or lfs.get(key, "")
            if not found[key]:
                found[f"filter.{name}.required"] = "false"
        elif (
            (section == "merge" and variable == "driver")
            or (section == "gpg" and variable in ("program", "defaultkeycommand"))
            or (section == "lfs" and name.lower().startswith("extension."))
        ):
            found[key] = person.get(key, "false")
        elif section == "hook" and name:
            found[f"hook.{name}.enabled"] = "false"
    if any(map(_not_for_an_option, found)):
        raise RepositoryProgramError("This repository names a program git cannot switch off.")
    return found


def _not_for_an_option(key: str) -> bool:
    """``git -c`` cuts a name at the first "=", and Windows passes no name on that is not UTF-8."""
    return "=" in key or (os.name == "nt" and any("\udc80" <= char <= "\udcff" for char in key))


def _submodules(folder: str, env: Mapping[str, str], *, moved: bool) -> list[str]:
    """Where the index of ``folder`` has a submodule, checked out or not."""
    # Names are relative to folder, unless the work tree may be somewhere else.
    listed = _ask(folder, env, "ls-files", "-s", "-z", *(["--full-name"] if moved else []), ":/")
    names = [
        entry.partition("\t")[2]
        for entry in listed
        # The kind of an entry, whatever other bits a hand-made index sets.
        if entry and int(entry.partition(" ")[0], 8) & 0o170000 == 0o160000
    ]
    if names and moved:
        folder = _ask(folder, env, "rev-parse", "--show-toplevel")[0][:-1]
    return [os.path.join(folder, name) for name in names]


def reject_option_arg(value: str, *, label: str = "git argument") -> str:
    """Reject empty or leading-dash values that could be parsed as git flags."""
    cleaned = (value or "").strip()
    if not cleaned or cleaned.startswith("-") or "\x00" in cleaned:
        raise ValueError(f"Invalid {label}: {value!r}")
    return cleaned


__all__ = [
    "NO_HOOKS",
    "RepositoryProgramError",
    "all_but",
    "all_but_args",
    "keep_whole",
    "last_staged",
    "leave_out",
    "not_checked",
    "object_texts",
    "passive_git",
    "person_git_prefix",
    "printable",
    "reject_option_arg",
    "reshaped",
    "safe_git_env",
    "safe_git_prefix",
    "stripped",
    "unchecked_edits",
    "unchecked_files",
]
