"""The access mode a person set as the default of a coding agent, in that agent's own settings.

A coding agent that an agent starts runs in that mode, whatever the chat it is started from is
set to (docs/risky-actions.md): Claude Code's ``permissions.defaultMode``, Codex's
``sandbox_mode`` with ``approval_policy``, and so on. Every runner declares where it keeps the
setting, or what decides instead (``agent_chat.runner_cli.plans.OWN_MODES``), so nothing here
knows a runner by name.

Only the person's own file counts, in the folder of the login the agent runs on. A file of the
project the agent works in never does; that is why the mode is named on the command line.
Nothing set gives the mode the CLI itself starts a fresh session in (``OwnMode.fresh``). A file
that cannot be read and words nobody here knows give its asking mode (``OwnMode.asks``), never a
wider one. Work an outside event started keeps asking where the person's mode would not.

The files are read when an agent is started, never before. Reading blocks: off the event loop.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from dodaios.safety.bypass import started_outside

log = logging.getLogger(__name__)

#: The mode of a terminal that starts without a flag: the CLI reads the person's setting itself.
#: Only for a CLI whose setting a project cannot change.
OWN_SETTINGS: Final[str] = "own-settings"


class CannotAsk(ValueError):
    """The person's mode asks before more than this CLI can ask about in a chat thread."""


@dataclass(frozen=True, slots=True)
class SettingsFile:
    """One settings file of a coding agent, below the folder its login uses."""

    name: str
    #: The registry entry whose login folder holds it (``agent_accounts``), else a ``folder``.
    login: str = ""
    folder: str = ""
    #: The folder on Windows, when it is another one, and the variable that moves it.
    windows: str = ""
    moved_by: str = ""

    def usual(self) -> Path:
        """The file a CLI reads that nobody pointed at an added login."""
        if self.login:
            from dodaios import agent_accounts

            return agent_accounts.native_dir(self.login) / self.name
        moved = os.environ.get(self.moved_by, "").strip() if self.moved_by else ""
        usual = self.windows if self.windows and os.name == "nt" else self.folder
        return Path(os.path.expandvars(os.path.expanduser(moved or usual))) / self.name

    def read(self, account_id: str) -> Iterator[dict[str, Any]]:
        """The settings of a login, as they count: what it says itself, then the person's main
        file. What the app copied from there into an added login is as old as that login's last
        start, so it is left out and the main file says it."""
        main = self.usual()
        if self.login:
            from dodaios import agent_accounts, agent_config_parity

            account = agent_accounts.resolve(account_id)
            if account is None or account.platform != self.login:
                account = agent_accounts.active_account(self.login)
            own = account.config_dir / self.name
            if own != main and not agent_config_parity.is_copy(account.config_dir, self.name):
                yield from (
                    agent_accounts.without_inherited(self.login, account.config_dir, data)
                    for data in _parsed_at(own)
                )
        yield from _parsed_at(main)

    def shell_path(self) -> str:
        """The same file for a shell of another computer, of the login that is used there."""
        folder, moved_by = self.folder, self.moved_by
        if self.login:
            from dodaios import agent_accounts

            folder = agent_accounts.usual_dir(self.login)
            moved_by = agent_accounts.env_var(self.login) or ""
        usual = folder.replace("~", "$HOME", 1)
        return f"{f'${{{moved_by}:-{usual}}}' if moved_by else usual}/{self.name}"


@dataclass(frozen=True, slots=True)
class Own:
    """An access mode in the words of the runner's ladder (``agent_chat.permissions``)."""

    #: ``""``: a thread of this CLI cannot ask about everything this mode asks about.
    thread: str
    #: The mode of a terminal, where it is another one than the thread's.
    pane: str = ""


@dataclass(frozen=True, slots=True)
class OwnMode:
    """Where one coding agent keeps the mode it starts in, and how to read it."""

    #: In the order they count; the first one that says something wins.
    files: tuple[SettingsFile, ...] = ()
    #: ``None`` when the file sets no mode, ``ValueError`` when nobody here knows its words.
    read: Callable[[Mapping[str, Any]], Own | None] = field(default=lambda _data: None)
    #: Its asking mode: for settings that cannot be read or understood, and for those of another
    #: computer that nobody read, where ``unread`` names no other.
    asks: Own = Own("")
    unread: Own | None = None
    #: The mode it starts a fresh session in when none is set. ``""``: the app's default for it.
    fresh: str = ""
    #: What an organisation or this computer itself lays down for the CLI, as settings, and the
    #: folder it lies in.
    policies: Callable[[], list[Mapping[str, Any]]] = field(default=list)
    policy_folder: Callable[[], Path | None] = field(default=lambda: None)
    #: Whether one of those settings switches a mode off, and the next lower mode of each.
    refuses: Callable[[str, Sequence[Mapping[str, Any]]], bool] = field(
        default=lambda _mode, _layers: False
    )
    lower: Mapping[str, str] = field(default_factory=dict)
    #: What decides instead, for a CLI that has no such setting.
    instead: str = ""


@dataclass(frozen=True, slots=True)
class Found:
    """What the settings of a coding agent say."""

    #: ``None``: nothing is set, and the app's default for this CLI counts.
    own: Own | None = None
    #: The mode the person set, where the CLI would refuse it and starts in a lower one.
    refused: str = ""
    #: Whether the person set a mode themselves.
    is_set: bool = False
    #: Whether the settings could not be read or understood here.
    unusable: bool = False


@dataclass(frozen=True, slots=True)
class Access:
    """The access fields of a new thread."""

    permission_mode: str
    build_mode: str
    #: Of one an agent opens: that coding agent's own mode as it was read, for it to keep.
    own_mode: str = ""
    refused: str = ""


def setting(data: Any, *key: str) -> Any:
    """The value at a nested key, ``None`` when nothing is there."""
    for part in key:
        if data is None:
            return None
        if not isinstance(data, Mapping):
            raise ValueError(f"no settings at {'.'.join(key)}")
        data = data.get(part)
    return data


def known(word: Any, words: Mapping[str, Own | str]) -> Own | None:
    """The mode a vendor's ``word`` stands for, ``None`` when there is none."""
    if word is None:
        return None
    if (mode := words.get(word) if isinstance(word, str) else None) is None:
        raise ValueError(f"the mode {word!r} is not known here")
    return Own(mode) if isinstance(mode, str) else mode


def _parsed(text: str, name: str) -> dict[str, Any]:
    """The settings in ``text``; ``ValueError`` for a broken file."""
    if name.endswith(".toml"):
        import tomllib

        return tomllib.loads(text)
    data = json.loads(text.strip() or "{}")
    if not isinstance(data, dict):
        raise ValueError("not a settings object")
    return data


def _parsed_at(path: Path) -> Iterator[dict[str, Any]]:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (FileNotFoundError, NotADirectoryError):  # nothing set there
        return
    yield _parsed(text, path.name)


def _here(
    spec: OwnMode, account_id: str
) -> tuple[Iterable[Mapping[str, Any]], list[Mapping[str, Any]]]:
    """The settings on this computer, and what is laid down for it."""
    return (data for file in spec.files for data in file.read(account_id)), spec.policies()


#: After each file in the answer of another computer, and the most that is read of one.
_NEXT_FILE: Final[str] = "--dodaios-next-settings-file--"
_MAX_BYTES: Final[int] = 262_144


def script_elsewhere(runner: str) -> str:
    """The shell command that prints the settings files of ``runner`` on another computer. A
    file that is there and cannot be read prints as a broken one."""
    return "\n".join(
        f'[ ! -e "{path}" ] || head -c {_MAX_BYTES} "{path}" || printf "{{"\n'
        f'printf "\\n%s\\n" "{_NEXT_FILE}"'
        for path in (file.shell_path() for file in _declared(runner).files)
    )


def texts_elsewhere(runner: str, answer: str) -> list[tuple[str, str]] | None:
    """What :func:`script_elsewhere` printed, as ``(name, content)``; ``None`` for no answer."""
    files, contents = _declared(runner).files, answer.split(_NEXT_FILE)
    if len(contents) != len(files) + 1:
        return None
    return [
        (file.name, text.strip())
        for file, text in zip(files, contents, strict=False)
        if text.strip()
    ]


def _declared(runner: str) -> OwnMode:
    from dodaios.agent_chat.runner_cli.plans import OWN_MODES

    return OWN_MODES.get(runner) or OwnMode()


def persons_settings() -> tuple[set[Path], set[Path]]:
    """The files and the folders the mode of a coding agent is read from here, of every runner
    and every login, and the list that says which login that is. An agent that writes there asks
    (``safety.command_limits``)."""
    from dodaios import agent_accounts, agent_config_parity
    from dodaios.agent_chat.runner_cli.plans import OWN_MODES

    files, folders = {agent_accounts.store_path()}, set()
    for spec in OWN_MODES.values():
        for file in spec.files:
            files.add(file.usual())
            for account in agent_accounts.list_accounts(file.login) if file.login else ():
                kept = () if account.builtin else agent_config_parity.RECORDS
                files.update(account.config_dir / name for name in (file.name, *kept))
        if (folder := spec.policy_folder()) is not None:
            folders.add(folder)
    return files, folders


def own_mode(
    runner: str,
    *,
    account_id: str = "",
    computer_id: str = "",
    texts: list[tuple[str, str]] | None = None,
) -> Found:
    """The mode ``runner`` starts in by itself: the one the person set, else its own default.

    ``texts``: the settings files of the connected computer ``computer_id``, as
    ``(name, content)``. ``None`` there: nobody read them.
    """
    spec = _declared(runner)
    if computer_id and texts is None and spec.files:
        log.info("own mode: the settings of %s there are not read, so it asks", runner)
        return Found(spec.unread or spec.asks, unusable=True)
    try:
        if texts is None:
            return _found(runner, spec, *_here(spec, account_id))
        return _found(runner, spec, (_parsed(text, name) for name, text in texts), [])
    except (OSError, ValueError) as exc:
        log.warning("own mode: the settings of %s cannot be used, so it asks: %s", runner, exc)
        return Found(spec.asks, unusable=True)


def _found(
    runner: str,
    spec: OwnMode,
    settings: Iterable[Mapping[str, Any]],
    policies: list[Mapping[str, Any]],
) -> Found:
    from dodaios.agent_chat.permissions import allows_more

    layers: list[Mapping[str, Any]] = []
    own = laid = None
    for data in settings:
        layers.append(data)
        if (own := spec.read(data)) is not None:
            break
    is_set = own is not None
    layers += policies
    for data in policies:  # the last file that says something counts
        laid = spec.read(data) or laid
    own = own or laid
    if own is None and spec.fresh:
        own = Own(spec.fresh)
    if own is None:
        log.info("own mode: %s has none set, the app's default counts", runner)
        return Found()
    mode = own.thread
    if laid is not None and allows_more(runner, mode, runner, laid.thread):
        mode = laid.thread
    while mode in spec.lower and spec.refuses(mode, layers):
        mode = spec.lower[mode]
    if mode == own.thread:
        return Found(own, is_set=is_set)
    log.warning("own mode: %s does not start in %s here, so in %s", runner, own.thread, mode)
    return Found(Own(mode), own.thread if is_set else "", is_set)


def thread_access(
    runner: str,
    *,
    plan: bool = False,
    default: str = "",
    account_id: str = "",
    computer_id: str = "",
    standing: bool = False,
) -> Access:
    """The access of a thread an agent opens: the coding agent's own mode (:func:`own_mode`),
    else ``default`` or the ladder's. ``plan``: the order is only to plan, and that mode is where
    an approved plan goes on. ``standing``: what the thread stands in, whoever ordered the turn
    that runs there now. ``ValueError`` when the CLI has no way to ask in a chat and the
    thread would do more unasked than the person set, or than work from outside may."""
    from dodaios.agent_chat.permissions import (
        PLAN_MODES,
        asking_mode,
        default_permission,
        is_permission_mode,
    )

    # The settings of another computer are not read for a thread: that needs a connection.
    found = own_mode(runner, account_id=account_id, computer_id=computer_id)
    if found.own is not None and not found.own.thread:
        raise CannotAsk(
            "This coding agent has to ask before it acts, because the person set it so or "
            "because its settings cannot be read, and it cannot ask in a chat thread. Nothing "
            "was started. In a terminal it asks: the person opens one, or the main assistant "
            "(workspace-orchestrate with mode=grid). Or pick another coding agent."
        )
    start, refused = default or default_permission(runner), found.refused
    if found.own is not None:
        start = found.own.thread
    if not standing and started_outside() and (asks := asking_mode(runner, start)) != start:
        start, refused = asks, ""
    if plan and is_permission_mode(runner, "plan"):
        return Access("plan", "" if start in PLAN_MODES else start, start, refused)
    return Access(start, "", start, refused)


def runner_of_agent(agent: str) -> str:
    """The runner behind a registry entry, ``""`` for a CLI the chat does not drive."""
    from dodaios.agent_chat.catalog import PROVIDER_ROWS

    return next((row.runner for row in PROVIDER_ROWS if row.agent == agent), "")


_OUTSIDE_CANNOT_ASK: Final[str] = (
    "This work came from outside, so it asks before it acts, and nobody can say whether this "
    "coding agent does: its own settings cannot be used. Nothing was started."
)


def pane_start(
    agent: str,
    *,
    plan: str = "",
    account_id: str = "",
    computer_id: str = "",
    texts: list[tuple[str, str]] | None = None,
) -> str:
    """The mode of a terminal an agent opens (``workspace.launch_picks``): the coding agent's
    own. ``plan``: the Plan mode of the terminal it copies, which it keeps."""
    from dodaios.agent_chat.permissions import PLAN_MODES, allows_more
    from dodaios.workspace import launch_picks

    picks = launch_picks.picks_for(agent)
    if picks is None:
        return ""
    if plan in PLAN_MODES and picks.permission_argv(plan) is not None:
        return plan
    runner = runner_of_agent(agent)
    found = own_mode(runner, account_id=account_id, computer_id=computer_id, texts=texts)
    own = found.own
    mode = (own.pane or own.thread) if own is not None else launch_picks.default_permission(agent)
    if mode and picks.permission_argv(mode) is None:
        mode = OWN_SETTINGS  # no flag for it: the CLI reads the same setting itself
    if started_outside():
        if own is not None and own.thread and not own.pane and mode == OWN_SETTINGS:
            # The person's own mode asks, and the lowest one with a flag does more unasked.
            if found.unusable or allows_more(runner, own.thread, "society", "ask"):
                raise ValueError(_OUTSIDE_CANNOT_ASK)
            return mode
        return launch_picks.asking_permission(agent, "" if mode == OWN_SETTINGS else mode)
    return mode


def open_to_outside(
    agent: str, mode: str, *, account_id: str = "", computer_id: str = ""
) -> bool:
    """Whether a terminal that runs in ``mode`` takes an order of work from outside: only one
    that such work could have opened (:func:`pane_start`). Without a flag of its own its mode is
    known only while the person's setting says the same. Blocking."""
    from dodaios.agent_chat.permissions import allows_more
    from dodaios.workspace import launch_picks

    try:
        if mode in ("", OWN_SETTINGS):
            now = pane_start(agent, account_id=account_id, computer_id=computer_id)
            return bool(mode) and mode == now
        asks, runner = launch_picks.asking_permission(agent), runner_of_agent(agent)
        return not allows_more(runner, mode, runner, asks, as_picked=True)
    except ValueError:  # it has no mode that asks
        return False


__all__ = [
    "OWN_SETTINGS",
    "Access",
    "CannotAsk",
    "Found",
    "Own",
    "OwnMode",
    "SettingsFile",
    "known",
    "open_to_outside",
    "own_mode",
    "pane_start",
    "persons_settings",
    "runner_of_agent",
    "script_elsewhere",
    "setting",
    "texts_elsewhere",
    "thread_access",
]
