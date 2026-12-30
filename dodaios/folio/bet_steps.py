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
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Final

from loguru import logger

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
from .words import lang_of

if TYPE_CHECKING:
    from .loop import Folio

# ------------------------------------------------------------------ a prototype that ends


def _merged_locally(run: Run) -> bool | None:
    """Blocking: has git merged a prototype's branch into its base on this computer? ``None``
    while the branch is there and not merged (it is looked at again); once the branch is
    gone, whether the head it had is on the base branch."""
    state, _tip = review._local(run)
    if state in ("merged", "open"):
        return state == "merged" or None
    data = run.data
    head, base, folder = (str(data.get(k) or "") for k in ("head", "base", "folder"))
    if not head or not base or not folder or head == str(data.get("base_sha") or ""):
        return False
    return gitcmd.git(["merge-base", "--is-ancestor", head, f"refs/heads/{base}"], folder).ok


async def _see_end(deps: Deps, run: Run) -> None:
    """One look at a prototype's run a step stopped, until its end is seen. On GitHub its
    pull request: while it is open it is taken out of the merge queue and closed again (its
    branch stays), and its end is seen at the next look; on this computer its branch: gone,
    or merged by git. A merge seen first ends its bet ``prototype_merged``
    (``bets._merged_at_close``). Raises when GitHub or git cannot say: it is looked at
    again on the next pass."""
    store, data = deps.store, run.data
    if data.get("host") == "github" and isinstance(data.get("pr"), dict):
        host = deps.host()
        if host is None:
            return  # GitHub is not connected: looked at once it is
        number = int(data["pr"].get("number") or 0)
        merged = False
        if number:
            pull = await asyncio.to_thread(host.get, str(data.get("repo") or ""), number)
            if pull.state == "OPEN":
                pull = await review._dequeue_prototype(deps, run, host, pull)
                await asyncio.to_thread(host.close, pull)
                return
            merged = pull.state == "MERGED"
    else:
        found = await asyncio.to_thread(_merged_locally, run)
        if found is None:
            return
        merged = found
    if merged:
        await asyncio.to_thread(_merged_at_close, store, run, deps.say)
    await asyncio.to_thread(store.save_run_in, run, ("stopped",), watched=False)


async def watch(deps: Deps) -> None:
    """Each pass: one look at every prototype's run a step stopped whose end is not seen yet
    (:func:`_see_end`), and none once it was. One that cannot be looked at now waits for
    the next pass; the others go on."""
    for run in await asyncio.to_thread(watched, deps.store):
        try:
            await _see_end(deps, run)
        except Exception:  # noqa: BLE001  # broad-except: GitHub or git not answering: the next pass looks again
            logger.opt(exception=True).info("folio: stopped prototype {} not seen now", run.id)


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


def _lang(folio: Folio) -> str:
    """The person's language, in which their charter's lines are read."""
    return lang_of(folio.deps.config())


async def read(folio: Folio, key: str) -> dict[str, Any]:
    def held() -> dict[str, Any]:
        return page(folio.store, _project(folio, key).key)

    return await asyncio.to_thread(held)


async def write_case(folio: Folio, key: str, raw: Mapping[str, Any]) -> dict[str, Any]:
    """A case the person (or an agent) wrote. It starts nothing: it waits for the person."""

    def write() -> Bet:
        project = _project(folio, key)
        return open_case(
            folio.store,
            project.key,
            raw.get("title"),
            raw,
            in_force=_in_force(folio, project.key),
            lang=_lang(folio),
        )

    bet = await asyncio.to_thread(write)
    folio.changed()
    return to_json(bet)


async def change_case(folio: Folio, bet_id: str, raw: Mapping[str, Any]) -> dict[str, Any]:
    current = await asyncio.to_thread(_bet_or_refuse, folio.store, bet_id)
    in_force = await asyncio.to_thread(_in_force, folio, current.project)
    bet = await asyncio.to_thread(
        edit_case, folio.store, bet_id, raw.get("title"), raw, in_force=in_force, lang=_lang(folio)
    )
    folio.changed()
    return to_json(bet)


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


async def decide(folio: Folio, bet_id: str, step: str) -> dict[str, Any]:
    """One of :data:`STEPS`, taken by the person at the app's window."""
    if step not in STEPS:
        raise Refused("bet_unknown_step")
    store = folio.store

    def held() -> tuple[Project, bool]:
        bet = _bet_or_refuse(store, bet_id, unreadable=step == "drop")
        return _project(folio, bet.project), folio.confirmed()

    project, confirmed = await asyncio.to_thread(held)
    try:
        await _look_now(folio, bet_id, step)
        bet = await _step(folio, bet_id, step, project, confirmed)
    finally:  # a refused step may have settled the run it looked at: the pass goes on with it
        folio.changed()
        folio.kick()
    return to_json(bet)


async def _step(folio: Folio, bet_id: str, step: str, project: Project, confirmed: bool) -> Bet:
    store, say, lang = folio.store, folio.deps.say, _lang(folio)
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
            lang=lang,
            folder=project.folder,
        )
    if step == "drop":
        return await asyncio.to_thread(drop, store, bet_id)
    if step == "trial":
        in_force = await asyncio.to_thread(_in_force, folio, project.key)
        _held, prototype = await asyncio.to_thread(
            go_trial, store, bet_id, say=say, in_force=in_force, lang=lang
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
    return await asyncio.to_thread(restore, store, bet_id, say=say)


async def use(folio: Folio, bet_id: str) -> dict[str, Any]:
    bet = await asyncio.to_thread(note_use, folio.store, bet_id)
    folio.changed()
    return to_json(bet)


async def change_shares(folio: Folio, key: str, raw: Any) -> dict[str, Any]:
    def write() -> dict[str, Any]:
        project = _project(folio, key)
        set_shares(folio.store, project.key, raw)
        return shares_json(folio.store, project.key, now_ms())

    shown = await asyncio.to_thread(write)
    folio.changed()
    return shown
