"""Find the pull requests a session opened, from its own record and GitHub's clock.

Whatever opens a pull request prints its address: the GitHub CLI, a landing
script, an MCP tool, a script nobody here has heard of. An address alone proves
nothing, because a session also reads other people's pull requests. What tells
the two apart is when GitHub says the pull request was opened: while the call
that printed the address was running.

That holds for every coding CLI, for any repository, and for a branch whose
name or folder no command of the session spells out.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from loguru import logger

from dodaios.agentic_ide import github_link
from dodaios.agentic_ide.session_calls import ToolRun, commands, tool_runs

_ADDRESS = re.compile(
    r"https://github\.com/([A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+)/pull/([1-9]\d{0,8})(?!\d)"
)
#: A command that opens a pull request. Reading such a script, or searching for
#: its name, is not running it.
_OPENING = re.compile(
    r"""\bgh(?:\.exe)?["']?\s+pr\s+create\b"""
    r"""|\b(?:python[\d.]*|py)(?:\.exe)?["']?\s+(?:-\S+\s+)*["']?[^\s"';&|]*agent_land\.py""",
    re.I,
)
_OPENING_TOOL = re.compile(r"create_?pull_?request", re.I)
#: How long after such a command went to the background a later call may still
#: print its address. Tests that run first can take most of this.
_BACKGROUND_S = 3600
#: An output naming more pull requests than this is a listing, not a receipt.
_MAX_NAMED = 5
#: The newest pull requests of one session that GitHub is asked about.
_MAX_MENTIONS = 60
#: This computer's clock against GitHub's, in seconds.
_SLACK = 5


@dataclass(frozen=True)
class Mention:
    """A pull request a session's record names, and when it must have been opened."""

    repo: str
    number: int
    # (from, to) in seconds; opened inside any of them makes it this session's.
    spans: tuple[tuple[float, float], ...]

    def covers(self, opened_at: float) -> bool:
        return any(since - _SLACK <= opened_at <= until + _SLACK for since, until in self.spans)


_Found = tuple[str, int, float, float]


def _named(text: str) -> set[tuple[str, int]]:
    found = {(repo, int(number)) for repo, number in _ADDRESS.findall(text)}
    return found if len(found) <= _MAX_NAMED else set()


def _opens(run: ToolRun) -> bool:
    """Did this call start opening a pull request?"""
    if _OPENING_TOOL.search(run.tool):
        return True
    return any(_OPENING.search(command.text) for command in commands(run, "", looking_for="gh"))


def _from_calls(
    runs: Iterable[ToolRun],
    *,
    openings: list[float] | None = None,
    singles: list[_Found] | None = None,
) -> Iterator[_Found]:
    opening_since = 0.0
    for run in runs:
        if not run.called_at:
            continue
        found = _named(run.output)
        # A log being read or a background task being waited for: the newest
        # call that started opening a pull request is where this one began.
        # Only an output about one pull request says that much.
        waited = opening_since > 0 and run.ended_at - opening_since <= _BACKGROUND_S
        later = waited and len(found) == 1
        for repo, number in found:
            since = min(opening_since, run.called_at) if later else run.called_at
            yield repo, number, since, run.ended_at
        if singles is not None and len(found) == 1:
            repo, number = next(iter(found))
            singles.append((repo, number, run.called_at, run.ended_at))
        if _opens(run):
            opening_since = run.called_at
            if openings is not None:
                openings.append(run.called_at)


def _from_answers(events: Iterable[dict[str, Any]], not_before: float) -> Iterator[_Found]:
    """Addresses in the answer of a turn whose CLI records no tool calls.

    Such a CLI reports its final message alone. A turn that does record calls
    is judged by them: its prose may name anybody's pull request.
    """
    started, called, text = 0.0, False, ""
    for event in events:
        at = (event.get("ts_ms") or 0) / 1000
        kind = event.get("kind")
        if not_before and at < not_before:
            continue
        if kind == "turn_started":
            started, called, text = at, False, ""
        elif kind == "tool_call":
            called = True
        elif kind == "assistant_text":
            text += f"\n{(event.get('payload') or {}).get('text') or ''}"
        elif kind == "turn_finished":
            if started and not called:
                for repo, number in _named(text):
                    yield repo, number, started, at
            started = 0.0


def mentions(events: list[dict[str, Any]], *, not_before: float = 0) -> list[Mention]:
    """The pull requests a record names, with when each must have been opened."""
    runs = tool_runs(events, not_before=not_before)
    return merged([*_from_calls(runs), *_from_answers(events, not_before)])


def extract_evidence(
    events: list[dict[str, Any]], *, not_before: float = 0
) -> tuple[list[Mention], tuple[float, ...], tuple[_Found, ...]]:
    """Mentions, opening-command timestamps, and single-PR call receipts from one record.

    Keeping opening timestamps and single-PR call receipts lets a caller combine
    several records of the same session (the CLI transcript, the thread's own
    log, and sub-agents) so a background PR-opening command recorded in one
    source still pairs with its receipt printed in another.
    """
    runs = tool_runs(events, not_before=not_before)
    openings: list[float] = []
    singles: list[_Found] = []
    receipts = _from_calls(runs, openings=openings, singles=singles)
    found_mentions = merged([*receipts, *_from_answers(events, not_before)])
    return found_mentions, tuple(openings), tuple(singles)


def combine_evidence(
    parts: Iterable[tuple[list[Mention], tuple[float, ...], tuple[_Found, ...]]],
) -> list[Mention]:
    """Merge mentions across records of one session, pairing background openings across sources."""
    all_mentions: list[Mention] = []
    openings: list[float] = []
    singles: list[_Found] = []
    for part_mentions, part_openings, part_singles in parts:
        all_mentions.extend(part_mentions)
        openings.extend(part_openings)
        singles.extend(part_singles)
    if not openings or not singles:
        return merged(all_mentions)
    openings.sort()
    widened: list[_Found | Mention] = list(all_mentions)
    for repo, number, called_at, ended_at in singles:
        # Find the newest earlier opening command before this receipt started,
        # within the same _BACKGROUND_S window used by _from_calls.
        opening_since = 0.0
        for started in openings:
            if started < called_at:
                opening_since = started
            else:
                break
        if opening_since > 0 and ended_at - opening_since <= _BACKGROUND_S:
            widened.append((repo, number, opening_since, ended_at))
    return merged(widened)


def merged(found: Iterable[_Found | Mention]) -> list[Mention]:
    """One mention per pull request, in the order their first span ended."""
    spans: dict[tuple[str, int], dict[tuple[float, float], None]] = {}
    for item in found:
        if isinstance(item, Mention):
            spans.setdefault((item.repo, item.number), {}).update(dict.fromkeys(item.spans))
        else:
            spans.setdefault(item[:2], {})[item[2:]] = None
    listed = [Mention(repo, number, tuple(when)) for (repo, number), when in spans.items()]
    return sorted(listed, key=lambda item: min(until for _, until in item.spans))


# ------------------------------------------------------------- GitHub's answer


@dataclass(frozen=True)
class OpenedPullRequest:
    repo: str
    number: int
    # GitHub's own address: a renamed repository still has only one.
    url: str


@dataclass(frozen=True)
class _Known:
    read_at: float
    # 0 when GitHub knows no such pull request, or will not show it.
    opened_at: float = 0
    url: str = ""


# When a pull request was opened never changes. Not being shown one can: access
# is granted later, or the number is only given out later.
_UNKNOWN_TTL = 600
_MAX_KNOWN = 4096
_known: dict[tuple[str, int], _Known] = {}
_known_lock = threading.Lock()


def _lookup(key: tuple[str, int]) -> _Known | None:
    with _known_lock:
        known = _known.get(key)
    if known is None or (not known.opened_at and time.monotonic() - known.read_at > _UNKNOWN_TTL):
        return None
    return known


def _parsed(node: Any, now: float) -> _Known:
    if not isinstance(node, dict) or not node.get("createdAt"):
        return _Known(now)
    try:
        opened_at = datetime.fromisoformat(str(node["createdAt"]).replace("Z", "+00:00"))
    except ValueError:
        logger.debug("Session pull requests: malformed pull request creation time")
        return _Known(now)
    return _Known(now, opened_at.timestamp(), str(node.get("url") or ""))


def _ask(token: str, wanted: list[tuple[str, int]]) -> None:
    """Ask GitHub, in one call, when each of ``wanted`` was opened."""
    parts = []
    for index, (repo, number) in enumerate(wanted):
        # Both halves matched _ADDRESS: neither can hold a quote or a brace.
        owner, name = repo.split("/", 1)
        parts.append(
            f'r{index}: repository(owner: "{owner}", name: "{name}") '
            f"{{ pullRequest(number: {number}) {{ url createdAt }} }}"
        )
    try:
        data = github_link.graphql(token, f"query {{ {' '.join(parts)} }}").get("data") or {}
    except github_link.GitHubError as exc:
        # No answer is no evidence either way: the next read asks again.
        logger.debug("Session pull requests: GitHub did not answer: {}", exc)
        return
    now = time.monotonic()
    with _known_lock:
        if len(_known) >= _MAX_KNOWN:
            _known.clear()
        for index, key in enumerate(wanted):
            _known[key] = _parsed((data.get(f"r{index}") or {}).get("pullRequest"), now)


def opened(token: str, named: list[list[Mention]]) -> list[list[OpenedPullRequest]]:
    """Of the pull requests each session names, the ones it opened, newest first."""
    named = [listed[-_MAX_MENTIONS:] for listed in named]
    keys = dict.fromkeys((item.repo, item.number) for listed in named for item in listed)
    wanted = [key for key in keys if _lookup(key) is None]
    for start in range(0, len(wanted), _MAX_MENTIONS):
        _ask(token, wanted[start : start + _MAX_MENTIONS])
    result = []
    for listed in named:
        found: dict[str, tuple[float, OpenedPullRequest]] = {}
        for item in listed:
            known = _lookup((item.repo, item.number))
            if known is None or not known.opened_at or not item.covers(known.opened_at):
                continue
            address = _ADDRESS.fullmatch(known.url)
            if address is not None:
                pull = OpenedPullRequest(address[1], int(address[2]), known.url)
                found[known.url] = (known.opened_at, pull)
        newest = sorted(found.values(), key=lambda entry: entry[0], reverse=True)
        result.append([pull for _, pull in newest])
    return result
