"""Find the pull requests a session opened or published changes to.

Creation tools report a web address, a REST resource or a number. Match
GitHub's creation time to the originating call because a session also reads
other people's pull requests.

A later thread can also push to an existing pull request. Its landing receipt
must identify the actual remote, branch and number, verified against GitHub.
Reading a pull request or approving it is not such a push.

A forked session starts with a copy of its source's calls. The pull requests
named there become its own once it goes on with one of them (:func:`_continued`).
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from loguru import logger

from dodaios.agentic_ide import github_link
from dodaios.agentic_ide.session_calls import (
    ToolRun,
    commands,
    git_calls,
    runs_landing,
    tool_runs,
)

_REPO = r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+"
_NUMBER = r"[1-9]\d{0,8}"
_ADDRESS = re.compile(rf"https://github\.com/({_REPO})/pull/({_NUMBER})(?!\d)")
_API_ADDRESS = re.compile(rf"https://api\.github\.com/repos/({_REPO})/pulls/({_NUMBER})(?!\d)")
_PUSH = re.compile(
    rf"^To (?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)({_REPO})\n"
    r"[ \t]*(?:[0-9a-f]{4,64}\.\.[0-9a-f]{4,64}|\* \[new branch\])"
    r"[ \t]+HEAD -> (\S+)[ \t]*\n+"
    rf"(?:Draft )?PR #({_NUMBER}) updated\b",
    re.MULTILINE,
)
#: A command that opens a pull request. Reading such a script, or searching for
#: its name, is not running it.
_OPENING = re.compile(r"""\bgh(?:\.exe)?["']?\s+pr\s+create\b""", re.I)
_OPENING_TOOL = re.compile(r"create[-_ ]?pull[-_ ]?request", re.I)
#: What a landing that ran in the background left in its log.
_LOGGED_PUSH = re.compile(
    r"([0-9a-f]{4,64}\.\.[0-9a-f]{4,64})[ \t]+HEAD -> (\S+)[ \t]*\n+"
    rf"(?:Draft )?PR #({_NUMBER}) updated\b"
)
#: Git's own line about a commit: ``[branch 1234abc] subject``.
_COMMITTED = re.compile(r"^\[(\S+) [0-9a-f]{7,64}\] ", re.MULTILINE)
_APPROVING = re.compile(r"\bagent_land\.py\b[^\n;|&]*\s--approve\b")
_APPROVED = re.compile(rf"^PR #({_NUMBER}) joins the merge queue\b", re.MULTILINE)
_MERGING = re.compile(
    rf"""\bgh(?:\.exe)?["']?\s+pr\s+(?:merge|ready)\s+(?:https://\S+/pull/)?({_NUMBER})\b""", re.I
)
_MERGING_TOOL = re.compile(r"merge[-_ ]?pull[-_ ]?request", re.I)
_NUMBER_KEYS = ("pull_number", "pullNumber", "pr_number")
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
    """A pull request named by a session, with possible creation and update times."""

    repo: str
    number: int
    # (from, to) in seconds; opened inside any of them makes it this session's.
    spans: tuple[tuple[float, float], ...]
    # (head branch, push receipt time). Keep these separate from creation
    # spans so a later contributor never becomes the original author.
    updates: tuple[tuple[str, float], ...] = ()

    def covers(self, opened_at: float) -> bool:
        return any(since - _SLACK <= opened_at <= until + _SLACK for since, until in self.spans)


_Found = tuple[str, int, float, float]


def _named(text: str) -> set[tuple[str, int]]:
    found = {(repo, int(number)) for repo, number in _ADDRESS.findall(text)}
    return found if len(found) <= _MAX_NAMED else set()


def _created_by_tool(run: ToolRun) -> set[tuple[str, int]]:
    """Some structured tools return a REST address or just a PR number."""
    if run.is_error or not _OPENING_TOOL.search(run.tool):
        return set()
    urls = {(repo, int(number)) for repo, number in _API_ADDRESS.findall(run.output)}
    if urls:
        return urls if len(urls) == 1 else set()
    repo = f"{run.arguments.get('owner', '')}/{run.arguments.get('repo', '')}"
    if not re.fullmatch(_REPO, repo) or len(run.output) > 100_000:
        return set()
    try:
        result = json.loads(run.output)
    except (ValueError, RecursionError):
        return set()  # A plain-text tool result has no typed number.
    number = str(result.get("number")) if isinstance(result, dict) else ""
    return {(repo, int(number))} if re.fullmatch(_NUMBER, number) else set()


def _landed(run: ToolRun) -> Mention | None:
    """Keep the publishing step separate from any PR links printed by tests."""
    _, marker, tail = run.output.rpartition("== 4/4 push PR for CI")
    if not marker or not any(
        runs_landing(cmd.text) for cmd in commands(run, "", looking_for="agent_land.py")
    ):
        return None
    push = _PUSH.search(tail.replace("\r", ""))
    if not push:
        urls = _named(tail)
        if len(urls) == 1 and "Draft PR opened (" in tail:
            repo, number = next(iter(urls))
            return Mention(repo, number, ((run.called_at, run.ended_at),))
        return None
    remote, branch, number = push.groups()
    # A subsequent CI failure does not undo a successful push.
    return Mention(remote.removesuffix(".git"), int(number), (), ((branch, run.ended_at),))


def _opens(run: ToolRun) -> bool:
    """Did this call start opening a pull request?"""
    if _OPENING_TOOL.search(run.tool):
        return True
    return any(
        _OPENING.search(command.text) or runs_landing(command.text)
        for command in commands(run, "", looking_for="gh")
    )


def _from_calls(
    runs: Iterable[ToolRun],
    *,
    openings: list[float] | None = None,
    singles: list[_Found] | None = None,
) -> Iterator[_Found | Mention]:
    opening_since = 0.0
    for run in runs:
        if not run.called_at:
            continue
        landed = _landed(run)
        if landed is not None:
            yield landed
            continue
        found = _named(run.output) or _created_by_tool(run)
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


def _pushes(run: ToolRun) -> set[tuple[str, str, int]]:
    """The pushes to a pull request this output reports: commits, branch and number."""
    if "HEAD -> " not in run.output:
        return set()
    found = _LOGGED_PUSH.findall(run.output.replace("\r", ""))
    return {(commits, branch, int(number)) for commits, branch, number in found}


def _committed(run: ToolRun) -> set[str]:
    """The branches this call committed to."""
    branches = set(_COMMITTED.findall(run.output))
    if branches and any(
        args[:1] == ["commit"]
        for command in commands(run, "", looking_for="commit")
        for _, args, _ in git_calls(command.text, None)
    ):
        return branches
    return set()


def _finished(run: ToolRun) -> set[int]:
    """The pull requests this call marked ready, approved or merged."""
    if run.is_error:
        return set()
    if _MERGING_TOOL.search(run.tool):
        named = {str(run.arguments.get(key)) for key in _NUMBER_KEYS}
        return {int(number) for number in named if re.fullmatch(_NUMBER, number)}
    numbers: list[str] = []
    for command in commands(run, "", looking_for="gh"):
        numbers += _MERGING.findall(command.text)
        if _APPROVING.search(command.text):
            numbers += _APPROVED.findall(run.output.replace("\r", ""))
    return {int(number) for number in numbers}


def _continued(copied: list[dict[str, Any]], runs: list[ToolRun]) -> Iterator[Mention]:
    """The pull requests of a fork's source that the fork itself went on with.

    ``copied`` is the source's record up to the fork, ``runs`` the fork's own
    calls. A push or a commit counts for the pull request GitHub knows under
    that branch. Marking one ready or merging it names no branch, so it counts
    only if the source opened or published it. Copied calls alone never count:
    a fork may turn to something else entirely.
    """
    inherited = mentions(copied) if copied else []
    if not inherited:
        return
    # A log may still show a push the source had already seen.
    known = {push for run in tool_runs(copied) for push in _pushes(run)}
    commits: dict[str, float] = {}
    for run in runs:
        commits.update(dict.fromkeys(_committed(run), run.ended_at))
        finished = _finished(run)
        pushed = {(number, branch) for _, branch, number in _pushes(run) - known}
        for item in inherited:
            if item.number in finished:
                yield item
            for number, branch in pushed:
                if number == item.number:
                    yield Mention(item.repo, number, (), ((branch, run.ended_at),))
    if commits:
        for item in inherited:
            yield Mention(item.repo, item.number, (), tuple(commits.items()))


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
    return extract_evidence(events, not_before=not_before)[0]


def extract_evidence(
    events: list[dict[str, Any]], *, not_before: float = 0
) -> tuple[list[Mention], tuple[float, ...], tuple[_Found, ...]]:
    """Mentions, opening-command timestamps, and single-PR call receipts from one record.

    Keeping opening timestamps and single-PR call receipts lets a caller combine
    several records of the same session (the CLI transcript, the thread's own
    log, and sub-agents) so a background PR-opening command recorded in one
    source still pairs with its receipt printed in another.
    """
    runs = list(tool_runs(events, not_before=not_before))
    copied = [event for event in events if (event.get("ts_ms") or 0) < not_before * 1000]
    openings: list[float] = []
    singles: list[_Found] = []
    receipts = _from_calls(runs, openings=openings, singles=singles)
    found_mentions = merged(
        [*receipts, *_from_answers(events, not_before), *_continued(copied, runs)]
    )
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
    """One mention per pull request, ordered by the first receipt."""
    spans: dict[tuple[str, int], dict[tuple[float, float], None]] = {}
    updates: dict[tuple[str, int], dict[tuple[str, float], None]] = {}
    for item in found:
        if isinstance(item, Mention):
            key = (item.repo, item.number)
            spans.setdefault(key, {}).update(dict.fromkeys(item.spans))
            updates.setdefault(key, {}).update(dict.fromkeys(item.updates))
        else:
            spans.setdefault(item[:2], {})[item[2:]] = None
    listed = [
        Mention(*key, tuple(when), tuple(updates.get(key, ()))) for key, when in spans.items()
    ]
    return sorted(listed, key=lambda item: min(t for _, t in (*item.spans, *item.updates)))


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
    head_repo: str = ""
    branch: str = ""

    def verifies(self, item: Mention) -> bool:
        if not self.opened_at:
            return False
        if item.covers(self.opened_at):
            return True
        return self.head_repo.casefold() == item.repo.casefold() and any(
            self.branch == branch and self.opened_at <= at + _SLACK
            for branch, at in item.updates
        )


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
    return _Known(
        now,
        opened_at.timestamp(),
        str(node.get("url") or ""),
        str((node.get("headRepository") or {}).get("nameWithOwner") or ""),
        str(node.get("headRefName") or ""),
    )


def _ask(token: str, wanted: list[tuple[str, int]]) -> None:
    """Ask GitHub, in one call, when each of ``wanted`` was opened."""
    parts = []
    for index, (repo, number) in enumerate(wanted):
        # All receipt formats validate both halves against _REPO.
        owner, name = repo.split("/", 1)
        parts.append(
            f'r{index}: repository(owner: "{owner}", name: "{name}") '
            f"{{ pullRequest(number: {number}) {{ url createdAt headRefName "
            "headRepository { nameWithOwner } } }"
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
    """Return each session's verified creations and updates, newest first."""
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
            if known is None or not known.verifies(item):
                continue
            address = _ADDRESS.fullmatch(known.url)
            if address is not None:
                pull = OpenedPullRequest(address[1], int(address[2]), known.url)
                found[known.url] = (known.opened_at, pull)
        newest = sorted(found.values(), key=lambda entry: entry[0], reverse=True)
        result.append([pull for _, pull in newest])
    return result
