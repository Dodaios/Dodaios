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
  cannot push to): merged once the default branch holds its tip, as it is or
  squashed or rebased (:func:`merged_locally`), closed when the branch is gone.

Every merge of a run's commit is settled once, against that commit, by
:func:`settle_merge`, whichever path sees it: a run can be merged more than once,
when the person merges its pull request or its branch while a follow-up is being
built and the follow-up becomes a change of its own.

The person's actions on the page are here too: :func:`approve`,
:func:`reject` and :func:`diff`. A request for changes is a follow-up order
the loop starts (``Folio.changes``).
"""

from __future__ import annotations

import asyncio
import hashlib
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
_STATUS: Final[dict[str, str]] = {"A": "added", "M": "modified", "D": "deleted", "R": "renamed"}


def ci_order(failing: tuple[str, ...]) -> str:
    names = ", ".join(failing) or "a check"
    return (
        f"The checks on the pull request of this branch fail: {names}. Find out why (read the "
        "check's log with the tools you have), fix the cause on this branch, run the checks "
        "you can run here, commit, and end with a summary of what was wrong."
    )


# ------------------------------------------------------------------ settling


async def settle(deps: Deps, run: Run, state: str, *, head: str = "") -> None:
    """The run reached its end: ``merged`` (``head`` is the commit that was merged) or
    ``closed``. A merge is *corrected* when ``head`` is not the commit Folio, or its agent,
    handed over. It is settled, and the run written down merged, in one transaction
    (:func:`settle_merge`); the rest follows (:func:`_end_merged`)."""
    store = deps.store
    proposal = store.proposal(run.proposal)
    if (
        state == "merged"
        and proposal
        and proposal.dedupe.startswith("investigation:")
        and run.data.get("host") == "local"
    ):
        folder = str(run.data.get("folder") or "")
        base = str(run.data.get("base") or "")
        landed = await asyncio.to_thread(gitcmd.out, ["rev-parse", f"refs/heads/{base}"], folder)
        store.save_run(run, merged_revision=landed)
    if state == "merged":
        handed = str(run.data.get("pr_head") or run.data.get("head") or "")
        settle_merge(deps, run, head, ends=True, corrected=bool(handed) and head != handed)
        await _end_merged(deps, run)
        return
    store.save_run(run, state=state, stage="done", corrected=False)
    store.update_proposal(run.proposal, state="closed")
    if proposal is not None:
        store.add_lesson(run.project, f"{proposal.title}: closed without a merge", run=run.id)
        established.record(store, run, proposal, end="closed")
    builder._note(deps, run, "review", deps.say("journal.closed"))
    await builder.cleanup(deps, run, force=True, remote=True)


#: The runs whose end this process is going through now (:func:`_end_merged`).
_ENDING: set[str] = set()


async def _end_merged(deps: Deps, run: Run) -> None:
    """What follows the merge that ended ``run``, once it is settled and the run written down
    merged, still ``landing``: its proposal, lesson, journal line and cleanup, then
    ``done``. A process that ends before this is through leaves the run so, and
    :func:`watch` does it again at its next pass; never twice at once in one process, and
    never for a run that is through."""
    store = deps.store
    now = store.run(run.id)
    if run.id in _ENDING or now is None or (now.state, now.stage) != ("merged", "landing"):
        return
    _ENDING.add(run.id)
    try:
        proposal = store.proposal(run.proposal)
        corrected = bool(run.data.get("corrected"))
        store.update_proposal(run.proposal, state="merged")
        if corrected and proposal is not None:
            store.add_lesson(
                run.project,
                f"{proposal.title}: the person changed the result before merging it",
                run=run.id,
            )
        key = "journal.merged_corrected" if corrected else "journal.merged"
        builder._note(deps, run, "review", deps.say(key))
        await builder.cleanup(deps, run, force=False, remote=False)
        store.save_run(run, stage="done")
    finally:
        _ENDING.discard(run.id)


def settle_merge(
    deps: Deps, run: Run, head: str, *, ends: bool = False, corrected: bool = False
) -> bool:
    """A merge of ``head``, a commit of ``run``, was seen: keep the checks the judge passed
    on that very commit (:func:`_kept`), once. The only place a check is kept; every path
    that sees a commit of a run merged comes here: the run's end (:func:`settle`), and a
    merge the person made while a follow-up was built, which the follow-up's own pull
    request (``builder._pull_for``) or the run's local branch (:func:`merged_locally`, at
    :func:`_look_local` and :func:`merge_local`) shows. The store writes the merge down in
    the transaction that keeps its checks, so a run merged twice keeps what each merged
    commit passed, and a merge seen again, by a later pass or another process, keeps
    nothing again. With ``ends`` the merge ends the run: the same transaction writes the
    run down merged (``corrected`` when ``head`` is not the commit handed over), so a
    failure leaves it in review for the next look to settle. True when this call settled
    the merge."""
    passed, area = _kept(run, head)
    store = deps.store
    settled = store.keep_merged(
        run.id,
        head,
        project=run.project,
        commands=passed,
        trigger=area,
        ends=run if ends else None,
        corrected=corrected,
    )
    if settled:
        logger.info("folio: run {} merged at {}: merge settled", run.id, head[:12])
    return settled


def _kept(run: Run, head: str) -> tuple[list[str] | None, str | None]:
    """The checks a merge of ``head`` keeps, and the folder they guard from then on: what
    the judge passed on that very commit (``proofs``), none when it never passed it. A run
    judged before Folio wrote ``proofs`` down keeps what Folio kept then: ``None`` is the
    candidates it named first, and no folder leaves each the folder it was noted for."""
    proofs = run.data.get("proofs")
    if proofs is not None:
        proof = proofs.get(head, {"proved": [], "area": None})
        return [str(command) for command in proof["proved"]], proof["area"]
    proved = run.data.get("proved")
    passed = None if proved is None else [str(command) for command in proved]
    if passed and run.data.get("proved_on") != head:
        passed = []  # it passed on another commit, or on one not written down: not this one
    return passed, run.data.get("area")


# ------------------------------------------------------------------ one look


async def look(deps: Deps, run: Run) -> str:
    """One look at a run in ``review``. Returns a follow-up order to start, or ``""``. On
    GitHub only the pull request says whether, and at which commit, it was merged."""
    if run.data.get("host") == "github":
        return await _look_pull(deps, run) if run.data.get("pr") else ""
    await _look_local(deps, run)
    return ""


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
    if run.data.get("merge_refused") != reason:
        deps.store.save_run(run, merge_refused=reason)
        builder._note(deps, run, "review", deps.say("journal.merge_refused", reason=reason))
    return reason


def _seen(run: Run) -> str:
    """The head of the pull request the person's page is about."""
    data = run.data
    return str(data.get("seen_head") or data.get("pr_head") or data.get("head") or "")


async def _moved(deps: Deps, run: Run, pull: Any) -> None:
    """An approval covers one commit. This is another: it waits for one of its own."""
    folder = str(run.data.get("folder") or "")
    files = await asyncio.to_thread(code_builder.pull_files, folder, pull.base, pull.head_oid)
    deps.store.save_run(run, released="", stage="review")
    if files is None:  # the page cannot show it: no approval until a later pass has read it
        _note_refusal(deps, run, GitHubError(deps.say("unmerged.unread")))
        return
    deps.store.save_run(run, seen_head=pull.head_oid, changed=files[:60], merge_refused="")
    builder._note(deps, run, "review", deps.say("journal.pull_moved"))


async def _keep_held(deps: Deps, run: Run, host: Any, pull: Any, released: bool) -> Any:
    """Hold a pull request that may not merge yet, and keep the page's copy current."""
    if not released and pull.auto_merge:
        pull = await asyncio.to_thread(host.hold, pull)
        if not run.data.get("hold_noted"):
            deps.store.save_run(run, hold_noted=True)
            builder._note(deps, run, "review", deps.say("journal.pull_held"))
    if pull.checks != "none" and run.data.get("ci") is not True:
        deps.store.save_run(run, ci=True)  # whatever the files of the project say
    if builder.pull_json(pull) != run.data.get("pr"):
        deps.store.save_run(run, pr=builder.pull_json(pull))
        deps.changed()
    return pull


def _ci_follow_up(deps: Deps, run: Run, pull: Any) -> str:
    """The order for a failing check, while the run has follow-ups left; else ``""``."""
    fixes = int(run.data.get("ci_fixes") or 0)
    if fixes >= MAX_CI_FIXES or not run.data.get("session_id"):
        return ""
    deps.store.save_run(run, ci_fixes=fixes + 1)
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


async def _judge_head(deps: Deps, run: Run, pull: Any) -> None:
    """Raise unless the head Folio merges by itself is judged: nobody looks at it in mode 3."""
    if pull.head_oid == run.data.get("judged"):
        return
    files = await asyncio.to_thread(
        code_builder.pull_files, str(run.data.get("folder") or ""), pull.base, pull.head_oid
    )
    if files is None:
        raise GitHubError(deps.say("unmerged.unread"))
    blocked = judge.guard(files)
    if blocked:
        raise GitHubError(deps.say("unmerged.protected", files=", ".join(blocked[:5])))
    deps.store.save_run(run, judged=pull.head_oid)


async def _land(deps: Deps, run: Run, host: Any, pull: Any) -> None:
    """Mark the pull request ready and merge it; a refusal is written down, never bypassed."""
    try:
        await asyncio.to_thread(host.release, pull)
        pull = await _settled(host, run, pull)
        await asyncio.to_thread(host.merge, pull)
    except Exception as exc:  # noqa: BLE001  # broad-except: a repository rule refuses: wait
        _note_refusal(deps, run, exc)
        return
    await settle(deps, run, "merged", head=pull.head_oid)


async def _look_pull(deps: Deps, run: Run) -> str:
    host = deps.host()
    if host is None:
        return ""
    number = int((run.data.get("pr") or {}).get("number") or 0)
    pull = await asyncio.to_thread(host.get, str(run.data.get("repo") or ""), number)
    if pull.state == "MERGED":
        await settle(deps, run, "merged", head=pull.head_oid)
        return ""
    if pull.state == "CLOSED":
        await settle(deps, run, "closed")
        return ""
    approved = run.data.get("released") == pull.head_oid
    if run.mode < 3 and not approved and (run.data.get("released") or pull.head_oid != _seen(run)):
        await _moved(deps, run, pull)
    released = approved or run.mode >= 3
    pull = await _keep_held(deps, run, host, pull, released)
    if pull.checks == "failing":
        return _ci_follow_up(deps, run, pull)
    if released and _green(deps, run, pull, approved):
        try:
            if not approved:
                await _judge_head(deps, run, pull)
        except GitHubError as exc:  # said on the page; the next pass looks again
            _note_refusal(deps, run, exc)
            return ""
        await _land(deps, run, host, pull)
    return ""


async def _look_local(deps: Deps, run: Run) -> None:
    folder, branch = str(run.data.get("folder") or ""), str(run.data.get("branch") or "")
    if not folder or not branch:
        return
    tip = await asyncio.to_thread(
        gitcmd.out, ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], folder
    )
    if not tip:
        await settle(deps, run, "closed")
        return
    default = await asyncio.to_thread(
        gitcmd.out, ["rev-parse", "--verify", "--quiet", _ref(run)], folder
    )
    seen = f"{default} {tip}"
    if _LOOKED.get((folder, run.id)) != seen:  # else nothing moved, and nothing was merged
        merged = await _settle_local(deps, run, tip)
        if tip in merged:
            await settle(deps, run, "merged", head=tip)
            return
        if not run.data.get("undecided"):
            _LOOKED[(folder, run.id)] = seen
    if run.mode >= 3:
        await land_local(deps, run)


#: Per run's folder and id, the default branch's commit and the run branch's tip at the
#: last look that decided everything: while neither moves, nothing can have been merged.
_LOOKED: dict[tuple[str, str], str] = {}


def _ref(run: Run) -> str:
    return f"refs/heads/{run.data.get('base') or ''}"


async def _settle_local(deps: Deps, run: Run, tip: str) -> list[str]:
    """Settle the merges of the run's local branch :func:`merged_locally` finds, but for
    ``tip``'s (that ends the run, :func:`settle`); write down what it could not decide.
    Returns the merged commits."""
    merged, undecided = await asyncio.to_thread(merged_locally, run, tip)
    if undecided != run.data.get("undecided", []):
        deps.store.save_run(run, undecided=undecided)
        if undecided:
            logger.info("folio: run {}: merge of {} undecided", run.id, ", ".join(undecided))
    for commit in merged:
        if commit != tip:  # the person merged it while a follow-up was built
            settle_merge(deps, run, commit)
    return merged


def merged_locally(run: Run, tip: str) -> tuple[list[str], list[str]]:
    """``(merged, undecided)``: the commits of the run's local branch, up to its ``tip``,
    that the default branch holds, and those git could not decide.

    The run's commits are :func:`_run_commits`. A commit is merged when the default branch
    holds it (ancestry) or its change in another form, a squash or a rebase (:func:`_ways`).
    One that another merged the same way holds (by ancestry, or both rebased) came with it:
    two merges between two looks are one (:func:`_own_merges`). ``merged`` is in the order
    the judge saw them, ``tip`` last. A commit that is gone, or whose change git cannot
    compare, is undecided and never settled; when git cannot tell whether the default
    branch holds one that exists, nothing is settled this time, and all are undecided."""
    folder = str(run.data.get("folder") or "")
    commits = _run_commits(run, tip)
    default = gitcmd.out(["rev-parse", "--verify", "--quiet", _ref(run)], folder)
    found = _ways(run, commits, default) if default else None
    merged = None if found is None else _own_merges(folder, found[0])
    if found is None or merged is None:
        return [], commits  # git failed: whether one is merged, and what came with it, unknown
    return sorted(merged, key=lambda commit: commit == tip), found[1]


def _run_commits(run: Run, tip: str) -> list[str]:
    """The run's commits, in the order the judge saw them: those the judge judged, passed or
    not (``judgements``, ``proofs``), the one Folio handed over (``head``), and the branch's
    ``tip`` when it is that commit or came after it (a commit of the person's own); never a
    commit of the default branch the branch merged in."""
    data = run.data
    folder, start = str(data.get("folder") or ""), str(data.get("base_sha") or "")
    handed = str(data.get("head") or "")
    named = [*(data.get("judgements") or []), *(data.get("proofs") or {}), handed]
    if handed and (tip == handed or _holds(folder, tip, handed)):
        named.append(tip)
    return [commit for commit in dict.fromkeys(named) if commit and commit != start]


def _ways(run: Run, commits: list[str], default: str) -> tuple[dict[str, str], list[str]] | None:
    """How the default branch holds each of ``commits`` it holds (``ancestry``, or by
    :func:`_landed`), and the commits it cannot tell of (gone, or a patch unread); ``None``
    when git fails on whether it holds one that exists."""
    folder, start = str(run.data.get("folder") or ""), str(run.data.get("base_sha") or "")
    how: dict[str, str] = {}
    undecided: list[str] = []
    theirs: list[set[str] | None] = []  # read once, when a commit is not held as it is
    for commit in commits:
        known = gitcmd.git(["cat-file", "-e", commit], folder)
        held = _holds(folder, default, commit) if known.ok else False
        if known.code not in (0, 1) or held is None:
            return None
        if held:
            how[commit] = "ancestry"
            continue
        if known.ok and not theirs:
            theirs.append(_patches_since(folder, default, start))
        landed = _landed(folder, commit, default, theirs[0], list(how)) if known.ok else None
        if landed is None:
            undecided.append(commit)
        elif landed:
            how[commit] = landed
    return how, undecided


def _own_merges(folder: str, how: dict[str, str]) -> list[str] | None:
    """The merged commits that came with no other (another merged the same way holds them,
    by ancestry or both rebased; a squash comes with none); ``None`` when git failed."""
    merged = []
    for commit, way in how.items():
        later = [other for other, kind in how.items() if other != commit and kind == way]
        came = [_holds(folder, other, commit) for other in later if way != "squash"]
        if None in came:
            return None
        if not any(came):
            merged.append(commit)
    return merged


def _holds(folder: str, newer: str, older: str) -> bool | None:
    """Does ``newer`` hold ``older`` (``older`` is its ancestor, or it)? ``None``: git failed."""
    done = gitcmd.git(["merge-base", "--is-ancestor", older, newer], folder)
    return None if done.code not in (0, 1) else done.ok


#: The newest commits of the default branch the change of a commit is compared with.
PATCHES_COMPARED: Final[int] = 1_000
#: Patches read, by the commits they lie between (a commit never changes): each once.
_PATCHES: dict[tuple[str, str], str] = {}
_PATCHES_KEPT: Final[int] = 20_000


def _patch(folder: str, start: str, end: str) -> str | None:
    """The patch identity of what ``end`` changes against ``start``, as ``git patch-id``
    reads it: the diff without its line numbers, ``index`` lines and whitespace, hashed;
    ``""`` when it changes nothing, ``None`` when git cannot read it."""
    if (start, end) in _PATCHES:
        return _PATCHES[(start, end)]
    done = gitcmd.git(
        ["diff", "--no-color", "--no-ext-diff", "--no-textconv", "--full-index", "--binary"]
        + [start, end, "--"],
        folder,
    )
    if not done.ok:
        return None
    lines = (
        "@@" if line.startswith("@@") else "".join(line.split())
        for line in done.out.splitlines()
        if not line.startswith("index ")
    )
    found = hashlib.sha256("\n".join(lines).encode()).hexdigest() if done.out else ""
    if len(_PATCHES) >= _PATCHES_KEPT:
        _PATCHES.clear()
    _PATCHES[(start, end)] = found
    return found


def _rev_list(folder: str, *span: str, most: int = 0) -> list[tuple[str, list[str]]] | None:
    """``(commit, parents)`` of ``rev-list span``, newest first; ``None`` when git failed."""
    limit = [f"--max-count={most}"] if most else []
    done = gitcmd.git(["rev-list", "--parents", *limit, *span], folder)
    if not done.ok:
        return None
    return [(line.split()[0], line.split()[1:]) for line in done.out.splitlines() if line]


def _patches_since(folder: str, default: str, start: str) -> set[str] | None:
    """The patches of the default branch's own commits since the run's ``start`` (its
    newest :data:`PATCHES_COMPARED`); ``None`` when git cannot read them, or there are more."""
    commits = (
        _rev_list(folder, default, "--not", start, most=PATCHES_COMPARED + 1) if start else None
    )
    if commits is None or len(commits) > PATCHES_COMPARED:
        return None
    patches = {
        _patch(folder, parents[0], commit) for commit, parents in commits if len(parents) == 1
    }
    return None if None in patches else {str(patch) for patch in patches if patch}


def _landed(
    folder: str, commit: str, default: str, theirs: set[str] | None, since: list[str]
) -> str | None:
    """How the change of the run's branch up to ``commit`` landed on the default branch in
    another form, by patch identity against ``theirs`` (:func:`_patches_since`): ``rebase``
    (every commit of the branch's own up to it has one of the same patch there; a branch of
    one commit squashed too), ``squash`` (one commit there changes what the branch changed
    up to it, since it forked or since an earlier merged commit of the run, ``since``),
    ``""`` for neither; ``None`` when git cannot tell."""
    if theirs is None:
        return None
    if not theirs:
        return ""
    fork = gitcmd.git(["merge-base", commit, default], folder)
    own = _rev_list(folder, commit, "--not", default)
    if fork.code not in (0, 1) or own is None:
        return None
    patches = [_patch(folder, parents[0], one) for one, parents in own if len(parents) == 1]
    if None in patches:
        return None
    if patches and all(patch in theirs for patch in patches):
        return "rebase"
    for start in dict.fromkeys([fork.out.strip()] * fork.ok + since):
        squash = _patch(folder, start, commit)
        if squash is None:
            return None
        if squash and squash in theirs:
            return "squash"
    return ""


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
        await asyncio.to_thread(host.hold, pull)
        builder._note(deps, run, "review", deps.say("journal.pull_held"))
    await builder.hold_others(deps, run)


# ------------------------------------------------------------------ the person's actions


async def land_local(deps: Deps, run: Run) -> None:
    """Mode 3 merges a local branch by itself, on the tests that passed here."""
    if _tested(deps, run, str(run.data.get("head") or "")):
        await merge_local(deps, run)


async def merge_local(deps: Deps, run: Run) -> bool:
    """Merge the run's local branch into the default branch; False when git refused."""
    from dodaios.agentic_ide import git_ops

    worktree, head = str(run.data.get("worktree") or ""), str(run.data.get("head") or "")
    if head:  # an earlier version the person merged while a follow-up was built, first
        await _settle_local(deps, run, head)

    def merge() -> None:
        if not worktree or not Path(worktree).is_dir():
            raise git_ops.GitError("the run's worktree is gone")
        if gitcmd.out(["rev-parse", "HEAD"], worktree) != head:
            raise git_ops.GitError(deps.say("unmerged.not_shown"))
        git_ops.merge_back(worktree, into=str(run.data.get("base") or ""))

    try:
        await asyncio.to_thread(merge)
    except git_ops.GitError as exc:  # said on the page; the branch waits as it is
        _note_refusal(deps, run, exc)
        return False
    await settle(deps, run, "merged", head=head)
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
            await settle(deps, run, "merged", head=pull.head_oid)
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
    """Look at every run in review, and end every merged run still ``landing`` (the process
    ended before :func:`_end_merged` was through). Returns ``(run id, follow-up order)`` to
    start."""
    for run in deps.store.runs(states=("merged",), stages=("landing",), limit=50):
        try:
            await _end_merged(deps, run)
        except Exception:  # noqa: BLE001  # broad-except: the next pass tries again; the rest goes on
            logger.opt(exception=True).info("folio: end of merged run {} failed", run.id)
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
