"""Plain git readings that a shell tool runs through ``passive_git``, without the shell.

``git status`` in a shell starts whatever the folder's own config names: hooks, filters,
diff drivers. Only a command that :func:`passive_args` accepts counts as reading, and the
tool that rates it so has to run what :func:`passive_call` returns.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess

from dodaios.core.git_safe import (
    all_but_args,
    not_checked,
    passive_git,
    unchecked_edits,
    unchecked_files,
)

_READS = frozenset({"status", "log", "diff", "show", "ls-files", "rev-parse"})
#: Text without anything a shell acts on. A word that starts with "~" is a home folder to it.
_PLAIN = re.compile(r"git (?!.* ~)[\w ./:=@%+^~,'\"-]+")
#: No repository is here, so :func:`passive_git` has only the arguments to judge.
_NOWHERE = os.path.join(os.path.abspath(os.sep), "no-such-folder")


def passive_args(command: str | list[str]) -> list[str] | None:
    """The arguments if ``command`` is one git reading ``passive_git`` takes, else ``None``.

    A text is for a shell. A list is for a caller that starts the program without one.
    """
    if isinstance(command, str) and not _PLAIN.fullmatch(command.strip()):
        return None
    try:
        words = shlex.split(command) if isinstance(command, str) else command
        if words[0] != "git":
            return None
        args = words[2:] if words[1:2] == ["--no-pager"] else words[1:]  # it never has one
        passive_git(_NOWHERE, args)
    except ValueError:  # an open quote, or a call the helper does not take
        return None
    except (OSError, subprocess.SubprocessError):  # it takes the call; the disk has a repository
        pass
    return args if args[0] in _READS else None


def passive_call(
    command: str | list[str], folder: str
) -> tuple[list[str], dict[str, str], str] | None:
    """``(argv, env, note)`` that run ``command`` in ``folder``, or ``None`` for the shell.

    ``note`` names the files left out: their text on disk is what a filter only the
    repository defines keeps out of it.
    """
    args = passive_args(command)
    if args is None:
        return None
    argv, env = passive_git(folder, args)
    # The other commands show what is committed.
    skipped = unchecked_files(folder) if args[0] in ("status", "diff") else set()
    if args[0] != "diff":  # a status names them all, so the note has to as well
        return argv, env, not_checked(skipped)
    argv += all_but_args(skipped)[2:]  # what to show is in the command
    # Next to a commit, one that was only staged or committed can be missing as well.
    if not any(arg in ("--cached", "--staged") or not arg.startswith("-") for arg in args[1:]):
        skipped = set(unchecked_edits(folder, skipped))
    return argv, env, not_checked(skipped)


__all__ = ["passive_args", "passive_call"]
