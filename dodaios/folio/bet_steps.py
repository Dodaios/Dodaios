"""The person's steps on a feature bet, as Folio's routes take them, and what a step does
beyond ``folio.db`` (docs/folio.md, "Feature bets").

:mod:`dodaios.folio.bets` holds the bets and their rules, blocking and on ``folio.db``
alone. This module is the asynchronous side: every read and write of ``folio.db`` goes off
the event loop; before a step moves a bet, the run it acts on is asked about once more
(GitHub's pull request, or git), so the step is taken on what is true now; and when a
prototype ends, its pull request, coding thread and worktree are closed, its branch kept,
and each pass looks at it until its end is seen (:func:`watch`).
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Final

from loguru import logger

from dodaios.agentic_ide.github_link import GitHubError
from dodaios.self_build.code import gitcmd

from . import charter, review
from .bets import (
    STEPS,
    Bet,
    Refused,
    _bet_or_refuse,
    _kept,
    _merged_at_close,
    _work_run,
    drop,
    edit_case,
    end_trial,
    go_prototype,
    go_trial,
    note_use,
    open_case,
    page,
    restore,
    set_shares,
    shares_json,
    shelve,
    to_json,
    watched,
)
from .context import Deps
from .store import Project, Run, now_ms

if TYPE_CHECKING:
    from .loop import Folio

#: A stopped prototype's pull request that GitHub does not know (its repository deleted or
#: renamed, the access to it lost) is asked about for this long from the first such answer
#: in a row, then no longer watched: its bet stays as it ended.
UNSEEN_MS: Final[int] = 86_400_000

# ------------------------------------------------------------------ a prototype that ends


def _merged_locally(run: Run) -> bool | None:
    """Blocking: has git merged a prototype's branch into its base on this computer? ``None``
    while the branch is there and not merged (it is looked at again); once the branch is
    gone, whether the head it had is on the base branch. Raises when git cannot read the
    project now (``review._local``): a branch it cannot see is not gone."""
    state, _tip = review._local(run)
    if state in ("merged", "open"):
        return state == "merged" or None
    data = run.data
    head, base, folder = (str(data.get(k) or "") for k in ("head", "base", "folder"))
    if not head or not base or not folder or head == str(data.get("base_sha") or ""):
        return False
    return gitcmd.git(["merge-base", "--is-ancestor", head, f"refs/heads/{base}"], folder).ok


async def _see_end(deps: Deps, run: Run) -> bool:
    """One look at a prototype's run a step stopped, until its end is seen. On GitHub its
    pull request: while it is open it is taken out of the merge queue and closed again (its
    branch stays), and its end is seen at the next look; on this computer its branch: gone,
    or merged by git. A merge seen first ends its bet ``prototype_merged``
    (``bets._merged_at_close``). True when the look read the pull request or the branch;
    False when GitHub is not connected (looked at once it is). Raises when GitHub or git
    cannot say: it is looked at again on the next pass."""
    store, data = deps.store, run.data
    if data.get("host") == "github" and isinstance(data.get("pr"), dict):
        host = deps.host()
        if host is None:
            return False
        number = int(data["pr"].get("number") or 0)
        merged = False
        if number:
            pull = await asyncio.to_thread(host.get, str(data.get("repo") or ""), number)
            if pull.state == "OPEN":
                if pull.queued:  # never merged: out of the merge queue, then closed
                    pull = await asyncio.to_thread(host.dequeue, pull)
                    dequeued = deps.say("journal.pull_dequeued")
                    await asyncio.to_thread(store.write, run.id, "review", dequeued)
                await asyncio.to_thread(host.close, pull)
                return True
            merged = pull.state == "MERGED"
    else:
        found = await asyncio.to_thread(_merged_locally, run)
        if found is None:
            return True
        merged = found
    if merged:
        await asyncio.to_thread(_merged_at_close, store, run, deps.say)
    await asyncio.to_thread(store.save_run_in, run, ("stopped",), watched=False)
    return True


def _unwatch(store: Any, run: Run, why: str) -> None:
    """Blocking: ``run`` is no longer watched, logged once; its bet stays as it ended."""
    if store.save_run_in(run, ("stopped",), watched=False):
        logger.info("folio: stopped prototype {} no longer watched: {}", run.id, why)


def _unseen(store: Any, run: Run, stamp: int) -> None:
    """Blocking: GitHub does not know a stopped prototype's pull request. The first such
    answer is noted on the run (``unseen_ms``, cleared by a look that reads it); once it
    has lasted :data:`UNSEEN_MS`, the run is no longer watched."""
    since = int(run.data.get("unseen_ms") or 0)
    if not since:
        store.save_run_in(run, ("stopped",), unseen_ms=stamp)
    elif stamp - since >= UNSEEN_MS:
        _unwatch(store, run, "GitHub has not known its pull request for a day")


async def watch(deps: Deps) -> None:
    """Each pass: one look at every prototype's run a step stopped whose end is not seen yet
    (:func:`_see_end`), and none once it was. One that cannot be looked at now waits for
    the next pass; the others go on. One whose project left Folio is no longer watched, nor
    one whose pull request GitHub has not known for :data:`UNSEEN_MS` (:func:`_unseen`),
    nor one whose folder git has not read for ``review.UNREAD_MS`` (``review.unread``).
    Only a look that read the pull request or the branch starts those days again."""
    store, stamp = deps.store, now_ms()
    for run in await asyncio.to_thread(watched, store):
        project = await asyncio.to_thread(store.project, run.project)
        if not project or project.gone:
            await asyncio.to_thread(_unwatch, store, run, "its project left Folio")
            continue
        try:
            read = await _see_end(deps, run)
        except GitHubError as exc:
            if exc.code == "not_found":
                await asyncio.to_thread(_unseen, store, run, stamp)
            else:  # GitHub not answering: the next pass looks again
                logger.opt(exception=True).info("folio: stopped prototype {} not seen", run.id)
            continue
        except review.Unreadable:  # logged by review.unread at the first such look, at the end here
            if await asyncio.to_thread(review.unread, store, run, ("stopped",), stamp):
                why = "git has not read its folder for a day"
                await asyncio.to_thread(_unwatch, store, run, why)
            continue
        except Exception:  # noqa: BLE001  # broad-except: git or GitHub not answering: the next pass looks again
            logger.opt(exception=True).info("folio: stopped prototype {} not seen now", run.id)
            continue
        if not read:
            continue
        if run.data.get("unseen_ms"):
            await asyncio.to_thread(store.save_run_in, run, ("stopped",), unseen_ms=0)
        await asyncio.to_thread(review.read_again, store, run, ("stopped",))


async def close_prototype(deps: Deps, run: Run | None) -> None:
    """End a prototype's run, keeping its branch.

    The person's step stopped it in the transaction that moved its bet (``bets.go_trial``,
    ``bets.shelve``); a run still in review is stopped here first, and only while it is.
    Stopped, it counts neither for the level nor in the record, and a pass that read it in
    review before writes nothing back (it no longer settles it as closed, which would
    delete its branch). Then its pull request is closed (:func:`_see_end`), its thread
    stopped and its worktree removed; the branch stays on this computer and on GitHub, so a
    later trial or bet can build on it. Until its end is seen, each pass looks at it again
    (:func:`watch`): a close that failed is tried again, and a merge seen first, here or
    later, ends the bet ``prototype_merged``.
    """
    if run is None or run.state not in ("review", "stopped"):
        return
    store = deps.store
    kept = _kept(deps.say, run)

    def stop() -> bool:
        if run.state == "stopped":  # the person's step stopped it with its bet
            return True
        return store.save_run_in(
            run, ("review",), state="stopped", stage="done", note=kept, watched=True
        ) and (store.update_proposal(run.proposal, state="superseded") is not None)

    if not await asyncio.to_thread(stop):
        return  # a pass settled it meanwhile: it ended as that pass found it
    data = dict(run.data)
    try:
        await _see_end(deps, run)
    except Exception:  # noqa: BLE001  # broad-except: GitHub or git not answering: the next pass looks again
        logger.opt(exception=True).info("folio: prototype {} is closed by a later pass", run.id)
    session_id = str(data.get("session_id") or "")
    if session_id:
        try:
            await deps.thread.stop(session_id)
        except Exception:  # noqa: BLE001  # broad-except: a thread that cannot be stopped ends on its own
            logger.opt(exception=True).debug("folio: thread {} not stopped", session_id)
    worktree, folder = str(data.get("worktree") or ""), str(data.get("folder") or "")
    if data.get("created") and worktree and folder:
        removed = await asyncio.to_thread(
            gitcmd.git, ["worktree", "remove", "--force", worktree], folder
        )
        if not removed.ok:
            logger.info("folio: prototype worktree kept: {}", removed.err[:200])
    await asyncio.to_thread(store.write, run.id, "review", kept)
    deps.changed()


# ------------------------------------------------------------------ for the routes


def _project(folio: Folio, key: str) -> Project:
    """Blocking: the project a route names, or ``bet_no_project``."""
    project = folio.store.project(key)
    if project is None or project.gone:
        raise Refused("bet_no_project")
    return project


def _in_force(folio: Folio, project: str) -> dict[str, list[str]] | None:
    return charter.in_force(folio.store.path, project)


async def read(folio: Folio, key: str) -> dict[str, Any]:
    """The page, each service of a case with the charter's lines that name it."""

    def held() -> dict[str, Any]:
        project = _project(folio, key)
        charter_now = _in_force(folio, project.key)
        return page(folio.store, project.key, in_force=charter_now)

    return await asyncio.to_thread(held)


async def write_case(folio: Folio, key: str, raw: Mapping[str, Any]) -> dict[str, Any]:
    """A case the person (or an agent) wrote. It starts nothing: it waits for the person."""

    def write() -> dict[str, Any]:
        project = _project(folio, key)
        charter_now = _in_force(folio, project.key)
        bet = open_case(folio.store, project.key, raw.get("title"), raw, in_force=charter_now)
        return to_json(bet, charter_now)

    shown = await asyncio.to_thread(write)
    folio.changed()
    return shown


async def change_case(folio: Folio, bet_id: str, raw: Mapping[str, Any]) -> dict[str, Any]:
    current = await asyncio.to_thread(_bet_or_refuse, folio.store, bet_id)
    in_force = await asyncio.to_thread(_in_force, folio, current.project)
    bet = await asyncio.to_thread(
        edit_case, folio.store, bet_id, raw.get("title"), raw, in_force=in_force
    )
    folio.changed()
    return to_json(bet, in_force)


#: The work each of the person's steps acts on, looked at once more before the step.
_ACTS_ON: Final[dict[str, str]] = {
    "trial": "prototype",
    "shelve": "prototype",
    "end": "trial",
    "restore": "removal",
}


async def _look_now(folio: Folio, bet_id: str, step: str) -> None:
    """Before a step moves a bet, the run it acts on is asked about as a pass would ask: one
    merged meanwhile (on GitHub, or by git outside Folio) is settled now, so the step is
    taken on what is true, not on what the last pass saw (``review.look_now``). When GitHub
    does not answer, the step waits for it (``bet_pull_unread``)."""
    work = _ACTS_ON.get(step)
    if work is None:
        return

    def read() -> Run | None:
        bet = _bet_or_refuse(folio.store, bet_id)
        return _work_run(folio.store, str((bet.data.get(work) or {}).get("proposal") or ""))[1]

    run = await asyncio.to_thread(read)
    if run is None:
        return
    try:
        await review.look_now(folio.deps, run)
    except Exception as exc:  # noqa: BLE001  # broad-except: GitHub not answering: the step waits, nothing moved
        logger.info("folio: bet {}: its work could not be read now ({})", bet_id, exc)
        raise Refused("bet_pull_unread") from exc


async def decide(
    folio: Folio, bet_id: str, step: str, services: Sequence[str] = ()
) -> dict[str, Any]:
    """One of :data:`STEPS`, taken by the person at the app's window. A go (``prototype``,
    ``trial``) carries the services the page showed with it (``bets.allow``)."""
    if step not in STEPS:
        raise Refused("bet_unknown_step")
    store = folio.store

    def held() -> tuple[Project, bool]:
        bet = _bet_or_refuse(store, bet_id, unreadable=step == "drop")
        return _project(folio, bet.project), folio.confirmed()

    project, confirmed = await asyncio.to_thread(held)
    try:
        await _look_now(folio, bet_id, step)
        bet = await _step(folio, bet_id, step, project, confirmed, services)
    finally:  # a refused step may have settled the run it looked at: the pass goes on with it
        folio.changed()
        folio.kick()
    return await asyncio.to_thread(_shown, folio, bet)


def _shown(folio: Folio, bet: Bet) -> dict[str, Any]:
    """Blocking: the bet as the page shows it, with the charter's lines on its services."""
    return to_json(bet, _in_force(folio, bet.project))


async def _step(
    folio: Folio,
    bet_id: str,
    step: str,
    project: Project,
    confirmed: bool,
    services: Sequence[str],
) -> Bet:
    store, say = folio.store, folio.deps.say
    if step == "prototype":
        if not confirmed:
            raise Refused("bet_first_visit")
        if project.blocked:
            raise Refused("bet_no_revision")
        in_force = await asyncio.to_thread(_in_force, folio, project.key)
        return await asyncio.to_thread(
            go_prototype,
            store,
            bet_id,
            say=say,
            in_force=in_force,
            services=services,
            folder=project.folder,
        )
    if step == "drop":
        return await asyncio.to_thread(drop, store, bet_id)
    if step == "trial":
        in_force = await asyncio.to_thread(_in_force, folio, project.key)
        _held, prototype = await asyncio.to_thread(
            go_trial, store, bet_id, say=say, in_force=in_force, services=services
        )
        await close_prototype(folio.deps, prototype)
        # As it is after the close, which may have found the prototype merged meanwhile.
        return await asyncio.to_thread(_bet_or_refuse, store, bet_id, unreadable=True)
    if step == "shelve":
        _ended, waiting = await asyncio.to_thread(shelve, store, bet_id, say=say)
        await close_prototype(folio.deps, waiting)
        return await asyncio.to_thread(_bet_or_refuse, store, bet_id, unreadable=True)
    if step == "end":
        return await asyncio.to_thread(end_trial, store, bet_id, say=say)
    in_force = await asyncio.to_thread(_in_force, folio, project.key)
    return await asyncio.to_thread(restore, store, bet_id, say=say, in_force=in_force)


async def use(folio: Folio, bet_id: str) -> dict[str, Any]:
    bet = await asyncio.to_thread(note_use, folio.store, bet_id)
    folio.changed()
    return await asyncio.to_thread(_shown, folio, bet)


async def change_shares(folio: Folio, key: str, raw: Any) -> dict[str, Any]:
    def write() -> dict[str, Any]:
        project = _project(folio, key)
        set_shares(folio.store, project.key, raw)
        return shares_json(folio.store, project.key, now_ms())

    shown = await asyncio.to_thread(write)
    folio.changed()
    return shown
