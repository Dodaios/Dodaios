"""After the run: holding a change for review, landing it, and learning from its end.

For every run in ``review`` the loop looks again on each pass:

* **A pull request.** Merged: the run is settled as ``merged`` (and as
  *corrected* when the merged commit is not the one Folio pushed). Closed: the
  run is ``closed``. Still open: in modes 1 and 2 it is held (open for review,
  auto-merge off) until the person approves it; in mode 3, or once approved,
  it is merged when its checks pass. Only checks that passed on the pull
  request's head count: running, waiting, failed or absent checks never do
  (``github.OUTCOMES``). A branch protection rule
  that refuses the merge is never bypassed: the refusal is written down and
  the pull request waits for whoever the rule asks for.
* **A failing check on the pull request** goes back to the coding agent as a
  follow-up order, at most :data:`MAX_CI_FIXES` times.
* **A local branch** (a project that is not on GitHub, or one the person
  cannot push to): merged once it is an ancestor of the default branch,
  closed when the branch is gone.

The person's actions on the page are here too: :func:`approve`,
:func:`reject` and :func:`diff`. A request for changes is a follow-up order
the loop starts (``Folio.changes``).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Final

from loguru import logger

from dodaios.agentic_ide.github_link import GitHubError
from dodaios.self_build.code import builder as code_builder
from dodaios.self_build.code import gitcmd, judge

from . import builder, established
from .context import BuildError, Deps
from .store import Run, now_ms

MAX_CI_FIXES: Final[int] = 2
#: A pull request with no check at all after this long is landed on its local proof,
#: when the project has no CI of its own.
NO_CI_GRACE_MS: Final[int] = 15 * 60_000
#: Between two looks at whether GitHub has worked out that it may merge.
MERGE_STATE_WAIT_S: Final[float] = 2.0
PATCH_CHARS: Final[int] = 400_000
#: A run whose folder git cannot read (moved, a drive not mounted, deleted) is looked at
#: again each pass for this long from the first such look in a row (:func:`unread`), then
#: settled as one whose branch is gone.
UNREAD_MS: Final[int] = 86_400_000
_STATUS: Final[dict[str, str]] = {"A": "added", "M": "modified", "D": "deleted", "R": "renamed"}


def ci_order(failing: tuple[str, ...]) -> str:
    names = ", ".join(failing) or "a check"
    return (
        f"The checks on the pull request of this branch fail: {names}. Find out why (read the "
        "check's log with the tools you have), fix the cause on this branch, run the checks "
        "you can run here, commit, and end with a summary of what was wrong."
    )


# ------------------------------------------------------------------ settling

#: The states a look at a run in review may write over: one that moved on meanwhile (the
#: person stopped, rejected or ended it, a bet kept its prototype) is not written back.
_LOOKED_AT: Final[tuple[str, ...]] = ("review",)
#: The states a run is settled from, once only.
_SETTLES: Final[tuple[str, ...]] = ("review", "building")


async def settle(deps: Deps, run: Run, state: str, *, corrected: bool = False) -> None:
    """The run reached its end: ``merged`` or ``closed``. Once only: a run that ended
    meanwhile (the person, or a bet that kept its prototype) is left as it ended."""
    store = deps.store
    proposal = store.proposal(run.proposal)
    landed: dict[str, str] = {}
    if (
        state == "merged"
        and proposal
        and proposal.dedupe.startswith("investigation:")
        and run.data.get("host") == "local"
    ):
        folder = str(run.data.get("folder") or "")
        base = str(run.data.get("base") or "")
        revision = await asyncio.to_thread(gitcmd.out, ["rev-parse", f"refs/heads/{base}"], folder)
        landed["merged_revision"] = revision
    if not store.save_run_in(
        run, _SETTLES, state=state, stage="done", corrected=corrected, **landed
    ):
        return
    if state == "merged":
        proved = [str(command) for command in run.data.get("proved") or []]
        store.promote_checks(run.id, project=run.project, commands=proved)
        store.update_proposal(run.proposal, state="merged")
        if corrected and proposal is not None:
            store.add_lesson(
                run.project,
                f"{proposal.title}: the person changed the result before merging it",
                run=run.id,
            )
        key = "journal.merged_corrected" if corrected else "journal.merged"
        builder._note(deps, run, "review", deps.say(key))
    else:
        store.update_proposal(run.proposal, state="closed")
        if proposal is not None:
            store.add_lesson(run.project, f"{proposal.title}: closed without a merge", run=run.id)
            established.record(store, run, proposal, end="closed")
        builder._note(deps, run, "review", deps.say("journal.closed"))
    await builder.cleanup(deps, run, force=state != "merged", remote=state != "merged")


# ------------------------------------------------------------------ one look


async def look(deps: Deps, run: Run) -> str:
    """One look at a run in ``review``. Returns a follow-up order to start, or ``""``. A
    local run whose folder git has not read for :data:`UNREAD_MS` is closed, as one whose
    branch is gone (:func:`unread`)."""
    if run.data.get("host") == "github" and run.data.get("pr"):
        return await _look_pull(deps, run)
    try:
        await _look_local(deps, run)
    except Unreadable:
        if await asyncio.to_thread(unread, deps.store, run, _LOOKED_AT, now_ms()):
            logger.info("folio: run {} closed: git has not read its folder for a day", run.id)
            await settle(deps, run, "closed")
        return ""
    await asyncio.to_thread(read_again, deps.store, run, _LOOKED_AT)
    return ""


def unread(store: Any, run: Run, states: tuple[str, ...], stamp: int) -> bool:
    """Blocking: git could not read ``run``'s folder at this look. The first such look in a
    row is noted on the run (``unread_ms``) and logged; True once it has lasted
    :data:`UNREAD_MS`: the caller then settles the run as one whose branch is gone, and
    says so. ``states``: those the run may be in for the note to be written."""
    since = int(run.data.get("unread_ms") or 0)
    if not since:
        if store.save_run_in(run, states, unread_ms=stamp):
            logger.info("folio: git cannot read the folder of run {}: looked at for a day", run.id)
        return False
    return stamp - since >= UNREAD_MS


def read_again(store: Any, run: Run, states: tuple[str, ...]) -> None:
    """Blocking: a look read ``run``'s folder: an earlier unreadable look no longer counts."""
    if run.data.get("unread_ms"):
        store.save_run_in(run, states, unread_ms=0)


def _corrected(run: Run, pull: Any) -> bool:
    """Was the pull request changed after Folio (or its agent) pushed it?"""
    head = str(run.data.get("pr_head") or run.data.get("head") or "")
    return bool(head) and pull.head_oid != head


def refusal_reason(exc: Exception) -> str:
    """Why a merge was refused, as the person may read it.

    GitHub's and git's own refusals are sentences written for people (a
    required review, uncommitted changes). Any other error is named by its
    type only: its text may hold paths or internals.
    """
    from dodaios.agentic_ide.git_ops import GitError

    if isinstance(exc, GitHubError | GitError):
        return " ".join(str(exc).split())[:240] or type(exc).__name__
    return f"the merge failed ({type(exc).__name__})"


def _note_refusal(deps: Deps, run: Run, exc: Exception) -> str:
    """Write down why a merge was refused, once per reason; the reason."""
    reason = refusal_reason(exc)
    if run.data.get("merge_refused") != reason and deps.store.save_run_in(
        run, _LOOKED_AT, merge_refused=reason
    ):
        builder._note(deps, run, "review", deps.say("journal.merge_refused", reason=reason))
    return reason


def _seen(run: Run) -> str:
    """The head of the pull request the person's page is about."""
    data = run.data
    return str(data.get("seen_head") or data.get("pr_head") or data.get("head") or "")


async def _moved(deps: Deps, run: Run, pull: Any) -> bool:
    """An approval covers one commit. This is another: it waits for one of its own.
    False when the run left review while its files were read: then nothing is written."""
    folder = str(run.data.get("folder") or "")
    files = await asyncio.to_thread(code_builder.pull_files, folder, pull.base, pull.head_oid)
    if not deps.store.save_run_in(run, _LOOKED_AT, released="", stage="review"):
        return False
    if files is None:  # the page cannot show it: no approval until a later pass has read it
        _note_refusal(deps, run, GitHubError(deps.say("unmerged.unread")))
        return True
    if not deps.store.save_run_in(
        run, _LOOKED_AT, seen_head=pull.head_oid, changed=files[:60], merge_refused=""
    ):
        return False
    builder._note(deps, run, "review", deps.say("journal.pull_moved"))
    return True


async def _keep_held(deps: Deps, run: Run, host: Any, pull: Any, released: bool) -> Any:
    """Hold a pull request that may not merge yet, and keep the page's copy current.
    ``None`` when the run left review while GitHub was asked: then nothing is written."""
    store = deps.store
    if not released and pull.auto_merge:
        pull = await asyncio.to_thread(host.hold, pull)
        if not run.data.get("hold_noted"):
            if not store.save_run_in(run, _LOOKED_AT, hold_noted=True):
                return None
            builder._note(deps, run, "review", deps.say("journal.pull_held"))
    pull = await _dequeue_prototype(deps, run, host, pull)
    if pull.checks != "none" and run.data.get("ci") is not True:
        if not store.save_run_in(run, _LOOKED_AT, ci=True):  # whatever the project's files say
            return None
    if builder.pull_json(pull) != run.data.get("pr"):
        if not store.save_run_in(run, _LOOKED_AT, pr=builder.pull_json(pull)):
            return None
        deps.changed()
    return pull


def _never_merged(deps: Deps, run: Run) -> bool:
    from . import bets  # bets.py looks at runs through this module: imported where asked

    return bets.never_merges(deps.store, run)


async def _dequeue_prototype(deps: Deps, run: Run, host: Any, pull: Any) -> Any:
    """A feature bet's prototype is never merged: put into the merge queue (on github.com),
    it is taken out again, so GitHub does not merge it at its turn."""
    if pull.state != "OPEN" or not pull.queued or not _never_merged(deps, run):
        return pull
    pull = await asyncio.to_thread(host.dequeue, pull)
    builder._note(deps, run, "review", deps.say("journal.pull_dequeued"))
    return pull


def _ci_follow_up(deps: Deps, run: Run, pull: Any) -> str:
    """The order for a failing check, while the run has follow-ups left; else ``""``."""
    fixes = int(run.data.get("ci_fixes") or 0)
    if fixes >= MAX_CI_FIXES or not run.data.get("session_id"):
        return ""
    if not deps.store.save_run_in(run, _LOOKED_AT, ci_fixes=fixes + 1):
        return ""  # it left review meanwhile: no follow-up for a run that ended
    failing = ", ".join(pull.failing)
    builder._note(deps, run, "nudge", deps.say("journal.ci_failed", checks=failing))
    return ci_order(pull.failing)


def _waited(run: Run) -> bool:
    """Has a check had the time to start?"""
    return now_ms() - int(run.data.get("opened_ms") or run.updated_ms) >= NO_CI_GRACE_MS


def _no_ci(run: Run, pull: Any) -> bool:
    """No check to wait for once the person approved it (unknown counts as has CI). The file
    of a CI service may be left over: then only checks on the base branch are worth a wait."""
    if pull.checks != "none":
        return False
    ci = run.data.get("ci")
    return ci is False or (ci == "file" and (not pull.base_checked or _waited(run)))


def _green(deps: Deps, run: Run, pull: Any, approved: bool) -> bool:
    if pull.passing or approved and _no_ci(run, pull):
        return True
    ci = run.data.get("ci")
    if approved or pull.checks != "none" or ci not in (False, "file") or not _waited(run):
        return False
    if ci:  # nobody but the person can tell
        _note_refusal(deps, run, GitHubError(deps.say("unmerged.unchecked")))
        return False
    # Its local proof is all there is then; one the agent landed itself has none.
    return _tested(deps, run, pull.head_oid)


def _tested(deps: Deps, run: Run, head: str) -> bool:
    """Did the project's tests pass here on this very commit? If not, the page says so."""
    if head and run.data.get("tested") == head:
        return True
    _note_refusal(deps, run, GitHubError(deps.say("unmerged.untested")))
    return False


async def _judge_head(deps: Deps, run: Run, pull: Any) -> bool:
    """Raise unless the head Folio merges by itself is judged: nobody looks at it in mode 3.
    False when the run left review meanwhile: then there is nothing to merge."""
    if pull.head_oid == run.data.get("judged"):
        return True
    files = await asyncio.to_thread(
        code_builder.pull_files, str(run.data.get("folder") or ""), pull.base, pull.head_oid
    )
    if files is None:
        raise GitHubError(deps.say("unmerged.unread"))
    blocked = judge.guard(files)
    if blocked:
        raise GitHubError(deps.say("unmerged.protected", files=", ".join(blocked[:5])))
    return deps.store.save_run_in(run, _LOOKED_AT, judged=pull.head_oid)


async def _land(deps: Deps, run: Run, host: Any, pull: Any) -> None:
    """Mark the pull request ready and merge it; a refusal is written down, never bypassed."""
    try:
        await asyncio.to_thread(host.release, pull)
        pull = await _settled(host, run, pull)
        await asyncio.to_thread(host.merge, pull)
    except Exception as exc:  # noqa: BLE001  # broad-except: a repository rule refuses: wait
        _note_refusal(deps, run, exc)
        return
    await settle(deps, run, "merged", corrected=_corrected(run, pull))


async def _look_pull(deps: Deps, run: Run) -> str:
    host = deps.host()
    if host is None:
        return ""
    number = int((run.data.get("pr") or {}).get("number") or 0)
    pull = await asyncio.to_thread(host.get, str(run.data.get("repo") or ""), number)
    if pull.state == "MERGED":
        await settle(deps, run, "merged", corrected=_corrected(run, pull))
        return ""
    if pull.state == "CLOSED":
        await settle(deps, run, "closed")
        return ""
    approved = run.data.get("released") == pull.head_oid
    if run.mode < 3 and not approved and (run.data.get("released") or pull.head_oid != _seen(run)):
        if not await _moved(deps, run, pull):
            return ""
    released = approved or run.mode >= 3
    pull = await _keep_held(deps, run, host, pull, released)
    if pull is None:
        return ""
    if pull.checks == "failing":
        return _ci_follow_up(deps, run, pull)
    if released and _green(deps, run, pull, approved):
        try:
            if not approved and not await _judge_head(deps, run, pull):
                return ""
        except GitHubError as exc:  # said on the page; the next pass looks again
            _note_refusal(deps, run, exc)
            return ""
        await _land(deps, run, host, pull)
    return ""


class Unreadable(BuildError):
    """git cannot read the project's folder now."""


def _readable(folder: str) -> None:
    """Blocking: :class:`Unreadable` when git cannot read the repository in ``folder`` now
    (the folder moved, a drive is not mounted, git fails): what it says of a branch there
    is then no answer, and nothing is concluded from it."""
    if not gitcmd.git(["rev-parse", "--git-dir"], folder).ok:
        raise Unreadable("git cannot read the project's folder now")


def _local(run: Run) -> tuple[str, str]:
    """Blocking: what git says of a local run's branch now, ``(state, tip)``: ``gone``
    (deleted), ``merged`` (on the default branch) or ``open``; ``("", "")`` unknown. Raises
    when git cannot read the project (:func:`_readable`): a branch it cannot see is not
    gone, and one it cannot compare is not open."""
    folder = str(run.data.get("folder") or "")
    branch, base = str(run.data.get("branch") or ""), str(run.data.get("base") or "")
    if not folder or not branch:
        return "", ""
    tip = gitcmd.out(["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], folder)
    if not tip:
        _readable(folder)
        return "gone", ""
    merged = gitcmd.git(["merge-base", "--is-ancestor", tip, f"refs/heads/{base}"], folder)
    if not merged.ok:
        _readable(folder)
    if merged.ok and tip != str(run.data.get("base_sha") or ""):
        return "merged", tip
    return "open", tip


async def _look_local(deps: Deps, run: Run, *, land: bool = True) -> None:
    state, tip = await asyncio.to_thread(_local, run)
    if state == "gone":
        await settle(deps, run, "closed")
    elif state == "merged":
        head = str(run.data.get("head") or "")
        await settle(deps, run, "merged", corrected=bool(head) and tip != head)
    elif state == "open" and land and run.mode >= 3:
        await land_local(deps, run)


async def look_now(deps: Deps, run: Run) -> None:
    """The person's step on a feature bet decides on what is true now, not on what the
    last pass saw: a run in review is asked about once more, GitHub's pull request or the
    local branch, and settled as a pass would settle it when it merged (or, on this
    computer, when its branch is gone). Nothing else of a pass happens: no hold, no
    follow-up, no merge. Raises when GitHub cannot say (``GitHubError`` or any error of the
    connection): the step then waits for an answer."""
    if run.state != "review":
        return
    if run.data.get("host") == "github" and run.data.get("pr"):
        host = deps.host()
        if host is None:
            raise GitHubError("GitHub is not connected.", code="not_connected")
        number = int((run.data.get("pr") or {}).get("number") or 0)
        pull = await asyncio.to_thread(host.get, str(run.data.get("repo") or ""), number)
        if pull.state == "MERGED":
            await settle(deps, run, "merged", corrected=_corrected(run, pull))
        return
    await _look_local(deps, run, land=False)


async def hold_building(deps: Deps, run: Run) -> None:
    """A run that is still coding: a pull request its agent opened by itself is held too."""
    if run.mode >= 3 or run.data.get("host") != "github" or not run.data.get("branch"):
        return
    host = deps.host()
    if host is None:
        return
    pull = await asyncio.to_thread(
        host.find, str(run.data.get("repo") or ""), str(run.data["branch"])
    )
    if pull is not None and pull.state == "OPEN" and pull.auto_merge:
        pull = await asyncio.to_thread(host.hold, pull)
        builder._note(deps, run, "review", deps.say("journal.pull_held"))
    if pull is not None:
        await _dequeue_prototype(deps, run, host, pull)
    await builder.hold_others(deps, run)


# ------------------------------------------------------------------ the person's actions


async def land_local(deps: Deps, run: Run) -> None:
    """Mode 3 merges a local branch by itself, on the tests that passed here."""
    if _tested(deps, run, str(run.data.get("head") or "")):
        await merge_local(deps, run)


async def merge_local(deps: Deps, run: Run) -> bool:
    """Merge the run's local branch into the default branch; False when git refused."""
    from dodaios.agentic_ide import git_ops

    worktree = str(run.data.get("worktree") or "")

    def merge() -> None:
        if not worktree or not Path(worktree).is_dir():
            raise git_ops.GitError("the run's worktree is gone")
        if gitcmd.out(["rev-parse", "HEAD"], worktree) != run.data.get("head"):
            raise git_ops.GitError(deps.say("unmerged.not_shown"))
        git_ops.merge_back(worktree, into=str(run.data.get("base") or ""))

    try:
        await asyncio.to_thread(merge)
    except git_ops.GitError as exc:  # said on the page; the branch waits as it is
        _note_refusal(deps, run, exc)
        return False
    await settle(deps, run, "merged")
    return True


async def _settled(host: Any, run: Run, pull: Any) -> Any:
    """GitHub works out whether it may merge after each change, a draft made ready included:
    read it again for a few seconds while it has not."""
    for _ in range(2):
        if pull.merge_state not in ("UNKNOWN", "DRAFT"):
            break
        await asyncio.sleep(MERGE_STATE_WAIT_S)
        again = await asyncio.to_thread(host.get, str(run.data.get("repo") or ""), pull.number)
        if again.head_oid != pull.head_oid:
            break  # another commit: the next look sees that this one is not approved
        pull = again
    return pull


async def approve(deps: Deps, run: Run, head: str = "") -> str:
    """The person approves a run in review; ``head`` is the commit their page showed.

    Returns ``""`` when it is merged, else why not yet: ``waits_for_checks``
    (its checks have not passed on the head yet; the loop merges it once they have)
    or ``refused`` (the reason is in the run's journal, not in the answer).
    """
    if run.state != "review":
        raise BuildError("this run is not waiting for a review")
    if head and head != _seen(run):  # the page was read before the journal told of new commits
        return "refused"
    if run.data.get("host") != "github":
        return "" if await merge_local(deps, run) else "refused"
    host = deps.host()
    if host is None:
        raise BuildError("GitHub is not connected")
    number = int((run.data.get("pr") or {}).get("number") or 0)
    pull = await asyncio.to_thread(host.get, str(run.data.get("repo") or ""), number)
    if pull.head_oid != _seen(run):
        await _moved(deps, run, pull)
        return "refused"
    deps.store.save_run(run, released=pull.head_oid, stage="landing")
    builder._note(deps, run, "review", deps.say("journal.approved"))
    try:
        await asyncio.to_thread(host.release, pull)
        pull = await _settled(host, run, pull)
        ready = pull.merge_state not in ("UNKNOWN", "DRAFT")
        if ready and (pull.passing or _no_ci(run, pull)):
            await asyncio.to_thread(host.merge, pull)
            head = str(run.data.get("pr_head") or run.data.get("head") or "")
            await settle(deps, run, "merged", corrected=bool(head) and pull.head_oid != head)
            return ""
    except Exception as exc:  # noqa: BLE001  # broad-except: GitHub refused; the next pass tries again
        _note_refusal(deps, run, exc)
        return "refused"
    return "waits_for_checks"


async def reject(deps: Deps, run: Run) -> None:
    """The person rejects a run: its pull request is closed, its branch and worktree go."""
    store = deps.store
    if run.state == "review" and run.data.get("host") == "github" and run.data.get("pr"):
        host = deps.host()
        if host is None:
            raise BuildError("GitHub is not connected")
        number = int((run.data.get("pr") or {}).get("number") or 0)
        pull = await asyncio.to_thread(host.get, str(run.data.get("repo") or ""), number)
        if pull.state == "MERGED":
            raise BuildError("the pull request is merged already; revert it in the repository")
        if pull.state == "OPEN":
            await asyncio.to_thread(host.close, pull)
    proposal = store.proposal(run.proposal)
    store.save_run(run, state="closed", stage="done", note="rejected")
    store.update_proposal(run.proposal, state="rejected")
    if proposal is not None:
        lesson = f"{proposal.title}: the person rejected the result"
        store.add_lesson(run.project, lesson, run=run.id)
        established.record(store, run, proposal, end="rejected")
    builder._note(deps, run, "review", deps.say("journal.rejected"))
    await builder.cleanup(deps, run, force=True, remote=True)


def _commits(span: str, where: str) -> list[dict[str, Any]]:
    """Commits between base and head, newest first, for the local pull-request view."""
    out = gitcmd.out(
        ["log", "-n", "100", "--format=%H%x1f%h%x1f%s%x1f%an%x1f%at", span],
        where,
    )
    items: list[dict[str, Any]] = []
    for line in out.splitlines():
        parts = line.split("\x1f")
        if len(parts) < 5 or not parts[0]:
            continue
        sha, short_sha, subject, author, ts_raw = parts[:5]
        items.append(
            {
                "sha": sha,
                "short_sha": short_sha or sha[:7],
                "subject": subject,
                "author": author,
                "ts_ms": int(ts_raw) * 1000 if ts_raw.isdigit() else 0,
            }
        )
    return items


def diff(run: Run) -> dict[str, Any]:
    """The run's change as a file list, commits and a unified diff (blocking)."""
    base, head = str(run.data.get("base_sha") or ""), str(run.data.get("head") or "")
    worktree, folder = str(run.data.get("worktree") or ""), str(run.data.get("folder") or "")
    where = worktree if worktree and Path(worktree).is_dir() else folder
    if not where or not base:
        return {"files": [], "patch": "", "truncated": False, "base": "", "head": "", "commits": []}
    now = _seen(run)
    if now != head and gitcmd.git(["cat-file", "-e", f"{now}^{{commit}}"], where).ok:
        # Commits that came after the run; what was merged in from the base is not among them.
        fork = ["merge-base", f"refs/remotes/origin/{run.data.get('base')}", now]
        base, head = gitcmd.out(fork, where) or base, now
    span = f"{base}..{head or 'HEAD'}"
    files: dict[str, dict[str, Any]] = {}
    for line in gitcmd.out(["diff", "--numstat", span, "--"], where).splitlines():
        added, _, rest = line.partition("\t")
        removed, _, path = rest.partition("\t")
        if path:
            files[path] = {
                "path": path,
                "status": "modified",
                "additions": int(added) if added.isdigit() else 0,
                "deletions": int(removed) if removed.isdigit() else 0,
            }
    for line in gitcmd.out(["diff", "--name-status", span, "--"], where).splitlines():
        code, _, path = line.partition("\t")
        path = path.rpartition("\t")[2]
        if path in files:
            files[path]["status"] = _STATUS.get(code[:1], "modified")
    patch = gitcmd.git(["diff", "--no-color", span, "--"], where).out
    return {
        "files": list(files.values()),
        "patch": patch[:PATCH_CHARS],
        "truncated": len(patch) > PATCH_CHARS,
        "base": base[:12],
        "head": (head or "HEAD")[:12],
        "commits": _commits(span, where),
    }


async def watch(deps: Deps) -> list[tuple[str, str]]:
    """Look at every run in review. Returns ``(run id, follow-up order)`` to start."""
    orders: list[tuple[str, str]] = []
    for run in deps.store.runs(states=("review",), limit=50):
        try:
            order = await look(deps, run)
        except Exception:  # noqa: BLE001  # broad-except: one unreadable pull request must not stop the rest
            logger.opt(exception=True).info("folio: look at run {} failed", run.id)
            continue
        if order:
            orders.append((run.id, order))
    return orders
