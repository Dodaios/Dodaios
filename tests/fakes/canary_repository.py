"""A repository whose own config names programs, each of which only leaves a mark.

``CanaryRepository`` holds a history, edits, a submodule and a repository nested in the
tree like vendored files. :meth:`arm` writes one config that names a program;
:attr:`fired` says which of those programs git started. The commands are inline shell,
so they run the same under Git for Windows.
"""

from __future__ import annotations

import itertools
import os
import re
import shutil
import subprocess
from functools import cache
from pathlib import Path

import pytest

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

#: Config that names a program. ``@`` becomes a shell command that marks the name.
CANARIES = {
    "core.fsmonitor": '[core]\n fsmonitor = "@; exit 1"\n',
    "core.hooksPath": "[core]\n hooksPath = {hooks}\n",
    "hook.command": '[hook "canary"]\n event = post-index-change\n event = pre-commit\n'
    ' event = reference-transaction\n event = post-checkout\n command = "@"\n',
    "filter.clean": '[filter "canary"]\n clean = "@; cat"\n required = true\n',
    "filter.smudge": '[filter "canary"]\n smudge = "@; cat"\n',
    "filter.process": '[filter "canary"]\n process = "@; exit 1"\n',
    "diff.external": '[diff]\n external = "@; true"\n',
    "diff.command": '[diff "canary"]\n command = "@; true"\n',
    "diff.textconv": '[diff "canary"]\n textconv = "@; cat"\n',
    # `log.diffMerges` makes a plain `log -m` repeat the merge.
    "merge.driver": '[merge "canary"]\n driver = "@; false"\n[log]\n diffMerges = remerge\n',
    "gpg.showSignature": "[gpg]\n program = {gpg}\n[log]\n showSignature = true\n",
    "gpg.pretty": '[gpg]\n program = {gpg}\n[format]\n pretty = "%G?"\n',
    "gpg.sign": "[gpg]\n program = {gpg}\n[commit]\n gpgSign = true\n",
    # A missing object makes any read fetch it.
    "core.sshCommand": '[core]\n sshCommand = "@; false"\n[remote "canary"]\n promisor = true\n'
    " url = ssh://canary.invalid/x\n[extensions]\n partialClone = canary\n",
    "remote.uploadpack": '[remote "canary"]\n promisor = true\n url = {root}\n'
    ' uploadpack = "@; false; #"\n[extensions]\n partialClone = canary\n',
    # Git calls the helper for an address "x::y" `git remote-x`, here with an empty x.
    "alias.remote-helper": '[remote "canary"]\n promisor = true\n url = ::x\n[extensions]\n'
    ' partialClone = canary\n[alias]\n remote- = "!@; false"\n',
}
#: The first git version that starts one of these, where that is newer than 2.25.
SINCE = {"hook.command": (2, 54), "merge.driver": (2, 36), "alias.remote-helper": (2, 29)}
_HOOKS = "post-index-change pre-commit reference-transaction post-checkout commit-msg".split()
_ATTRIBUTES = "*.canary filter=canary diff=canary merge=canary\n"
_SIGNED = "gpgsig -----BEGIN PGP SIGNATURE-----\n \n made-up\n -----END PGP SIGNATURE-----\n"


def git(folder: Path, *args: str, data: str = "", check: bool = True) -> str:
    """Plain git, as the person's terminal would run it."""
    # As bytes: a text pipe on Windows turns each line end of ``data`` into two characters.
    done = subprocess.run(
        ["git", *args], cwd=folder, input=data.encode(), check=check, capture_output=True,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )  # fmt: skip
    return done.stdout.decode("utf-8", "replace").replace("\r\n", "\n")


@cache
def git_version() -> tuple[int, int]:
    major, minor = re.findall(r"\d+", git(Path.cwd(), "--version"))[:2]
    return int(major), int(minor)


class CanaryRepository:
    def __init__(self, base: Path) -> None:
        self.base = base
        self.root = base / "project"
        self.submodule = self.root / "sub"
        self.nested = self.root / "vendor" / "nested"
        self.linked = base / "linked"
        self._marks = base / "marks"
        self._tick = itertools.count(1_700_000_000)

    def build_template(self) -> None:
        """Create the unarmed history once, with all submodule paths relative to its copy."""
        self._marks.mkdir(parents=True)
        source = self.base / "source"
        for folder in (source, self.root):
            self._history(folder)
        git(self.root, "-c", "protocol.file.allow=always", "submodule", "--quiet", "add",
            "../source", "sub")  # fmt: skip
        # Git resolves even a relative .gitmodules URL when it writes the local configs.
        git(self.root, "config", "submodule.sub.url", "../source")
        git(self.submodule, "remote", "set-url", "origin", "../../source")
        # A bare repository is only files to git, so a clone brings it along.
        shutil.copytree(source / ".git", self.nested, ignore=shutil.ignore_patterns("hooks"))
        shutil.copytree(source, self.nested, ignore=shutil.ignore_patterns(".git"),
                        dirs_exist_ok=True)  # fmt: skip
        git(self.root, "add", "sub", ".gitmodules")
        git(self.root, "commit", "-qm", "submodule")
        with (self.root / ".git" / "info" / "exclude").open("a") as handle:
            handle.write("/vendor/\n")
        self._sign_tip()
        git(self.root, "remote", "add", "origin", "https://canary.invalid/x.git")

    def checkout(self, template: Path) -> None:
        # Tests delete objects and rewrite indexes in place. Never hard-link the copies.
        shutil.copytree(template, self.base)
        # Git records absolute paths in both directions for a linked worktree.
        git(self.root, "worktree", "add", "-q", "--detach", str(self.linked))
        for folder in (self.root, self.submodule, self.nested, self.linked):
            _write(folder / "edited.canary", "one\ntwo\nedited\n")

    def _history(self, folder: Path) -> None:
        """Two branches that both change one file, merged, with one blob gone missing."""
        folder.mkdir()
        git(folder, "init", "-q")
        git(folder, "symbolic-ref", "HEAD", "refs/heads/main")  # `init -b` needs git 2.28
        _write(folder / ".gitattributes", _ATTRIBUTES)
        for name in ("edited.canary", "same.canary", "merged.canary", "plain.txt"):
            _write(folder / name, "one\ntwo\nthree\n")
        self._commit(folder, "one")
        git(folder, "checkout", "-q", "-b", "side")
        _write(folder / "merged.canary", "one\ntwo\nside\n")
        self._commit(folder, "side")
        git(folder, "checkout", "-q", "main")
        _write(folder / "merged.canary", "main\ntwo\nthree\n")
        self._commit(folder, "two")
        git(folder, "merge", "-q", "--no-commit", "side", check=False)
        _write(folder / "merged.canary", "main\ntwo\nside\n")
        self._commit(folder, "merged")

    def _commit(self, folder: Path, message: str) -> None:
        git(folder, "add", "--all")
        git(folder, "commit", "-qm", message)

    def _sign_tip(self) -> None:
        head, _, message = git(self.root, "cat-file", "commit", "HEAD").partition("\n\n")
        signed = git(self.root, "hash-object", "-t", "commit", "-w", "--stdin",
                     data=f"{head}\n{_SIGNED}\n{message}")  # fmt: skip
        git(self.root, "update-ref", "HEAD", signed.strip())

    # ------------------------------------------------------------------ arming

    def arm(self, *names: str, where: str = "config") -> None:
        """Write the named canaries (default: all) into the config at ``where``.

        ``config``, ``worktree`` (``config.worktree``), ``include`` (a tracked file the
        config includes), ``submodule`` and ``nested`` (the repository in the tree).
        """
        text = "".join(self.config(name) for name in names or CANARIES)
        git_dir = self.root / ".git"
        if where == "config":
            _append(git_dir / "config", text)
        elif where == "worktree":
            git(self.root, "config", "extensions.worktreeConfig", "true")
            _append(git_dir / "config.worktree", text)
        elif where == "include":
            _append(self.root / "included.cfg", text)
            _append(git_dir / "config", "[include]\n path = ../included.cfg\n")
        elif where == "submodule":
            _append(git_dir / "modules" / "sub" / "config", text)
        elif where == "nested":
            _append(self.nested / "config", "[core]\n worktree = .\n" + text)
        else:
            raise ValueError(where)
        if "partialClone" in text:
            repository = {"submodule": git_dir / "modules" / "sub", "nested": self.nested}
            self._lose_a_blob(repository.get(where, git_dir))

    def config(self, name: str) -> str:
        hooks = self.base / "hooks"
        gpg = self.base / "gpg.sh"
        if "{hooks}" in CANARIES[name]:
            hooks.mkdir(exist_ok=True)
            for hook in _HOOKS:
                _script(hooks / hook, self._mark(name))
        if "{gpg}" in CANARIES[name]:
            _script(gpg, self._mark("gpg.program") + "; exit 1")
        text = CANARIES[name].replace("@", self._mark(name))
        for key, path in (("hooks", hooks), ("gpg", gpg), ("root", self.root)):
            text = text.replace("{" + key + "}", path.as_posix())
        return text

    def _mark(self, name: str) -> str:
        return f"echo x >> '{(self._marks / name).as_posix()}'"

    def _lose_a_blob(self, git_dir: Path) -> None:
        config = git_dir / "config"
        config.write_text(
            config.read_text().replace("repositoryformatversion = 0", "repositoryformatversion = 1")
        )
        blob = git(self.root, "hash-object", "--stdin", data="one\ntwo\nside\n").strip()
        stored = git_dir / "objects" / blob[:2] / blob[2:]
        stored.chmod(0o644)  # git writes objects read-only, which stops Windows
        stored.unlink()

    # ------------------------------------------------------------------ watching

    @property
    def fired(self) -> set[str]:
        return {mark.name for mark in self._marks.iterdir()}

    def reset(self) -> None:
        """Forget the marks and give every file a new time, so git has to read it again."""
        for mark in self._marks.iterdir():
            mark.unlink()
        now = next(self._tick)
        inside = [path for path in self.root.iterdir() if path.is_dir() and path.name != ".git"]
        for folder in (self.root, self.nested, self.linked, *inside):
            for path in folder.glob("*.*"):
                os.utime(path, (now, now))


def _write(path: Path, text: str) -> None:
    """With the same line ends, and so the same object ids, on every system."""
    path.write_text(text, encoding="utf-8", newline="\n")


def _append(path: Path, text: str) -> None:
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _script(path: Path, body: str) -> None:
    _write(path, f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)


@pytest.fixture
def person_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The person's own git config: a home folder with a name, and nothing else."""
    home = tmp_path / "home"
    home.mkdir()
    for name in [name for name in os.environ if name.startswith("GIT_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in ("EDITOR", "VISUAL"):  # a plain commit must not wait in an editor
        monkeypatch.setenv(name, "true")
    (home / ".gitconfig").write_text(
        "[user]\n name = Test\n email = test@example.invalid\n[core]\n autocrlf = false\n"
    )
    return home


@pytest.fixture
def canary_repository(
    tmp_path: Path, person_home: Path, tmp_path_factory: pytest.TempPathFactory
) -> CanaryRepository:
    template = tmp_path_factory.getbasetemp() / "canary-template"
    if not template.exists():
        seed = CanaryRepository(tmp_path_factory.mktemp("canary"))
        seed.build_template()
        seed.base.rename(template)
    repository = CanaryRepository(tmp_path / "canary")
    repository.checkout(template)
    return repository


@pytest.fixture
def filtered(tmp_path: Path, person_home: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A repository that keeps ``docs/*.key`` in another form than it has on disk."""
    template = tmp_path_factory.getbasetemp() / "filtered-template"
    if not template.exists():
        root = tmp_path_factory.mktemp("filtered")
        _build_filtered(root)
        root.rename(template)
    return shutil.copytree(template, tmp_path / "project")


def _build_filtered(root: Path) -> None:
    (root / "docs").mkdir(parents=True)
    git(root, "init", "-q")
    git(root, "symbolic-ref", "HEAD", "refs/heads/main")
    git(root, "config", "filter.own.clean", "sed 's/^/kept /'")
    git(root, "config", "filter.own.smudge", "sed 's/^kept //'")
    git(root, "config", "filter.own.required", "true")
    (root / ".gitattributes").write_text("docs/*.key filter=own\n")
    (root / "docs" / "a.key").write_bytes(b"made-up secret\n")
    (root / "docs" / "note.txt").write_bytes(b"one\n")
    git(root, "add", "--all")
    git(root, "commit", "-qm", "one")
    os.utime(root / "docs" / "a.key", (1_600_000_000, 1_600_000_000))
