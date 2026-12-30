"""One Folio run: worktree, coding agent, supervision, judge, critic, pull request.

A run turns one proposal into a change:

1. a fresh worktree and a new branch ``dodaios/<topic>-<id>`` from the
   project's default branch; the person's checkout is never touched;
2. a coding thread on a subscription CLI in that worktree, with the proposal's
   prompt, the project's brief, what earlier runs taught and established, and
   the rules;
3. the :class:`~dodaios.folio.supervisor.Supervisor` keeps the agent going
   until its work is finished, and hands every "done" to the judge
   (:mod:`.checks`) and once to the critic (:mod:`.critic`);
4. the result leaves the worktree as the mode says:

   * a project on GitHub the person may push to: the branch is pushed and a
     pull request opened (or the one the agent opened itself is adopted). In
     modes 1 and 2 it is a normal open pull request, held with auto-merge off
     for the person's review; in mode 3 it is merged once its checks pass on
     its head (:mod:`.review`);
   * any other project: the branch stays local and is reviewed on the page;
     mode 3 merges it into the default branch.

Every step first writes what it is about to create into the run's ``data``,
so a stop, a pause or a restart at any point knows what exists. A failed run
leaves a lesson and removes what it made. So does a run the coding agent
*declined*: it finished, changed nothing and said why. That is a result of its
own (:func:`decline`), counted against where the proposal came from and not
against the project's level.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
from pathlib import Path
from typing import Any, Final

from loguru import logger

from dodaios.agentic_ide.github_link import GitHubError
from dodaios.self_build.code import builder as code_builder
from dodaios.self_build.code import commands, gitcmd, judge
from dodaios.self_build.code.github import fenced
from dodaios.self_build.code.seat import SEATS

from . import checks, critic, established
from .context import BRANCH_PREFIX, META_HOLD_UNTIL, BuildError, Declined, Deps, Held
from .github import CAN_PUSH, Pull
from .store import Project, Proposal, Run, now_ms
from .supervisor import Supervisor

HOLD_MS: Final[int] = 30 * 60_000
#: How far GitHub's clock and this computer's may be apart.
_CLOCKS_APART_MS: Final[int] = 60 * 60_000
_SUMMARY_CHARS: Final[int] = 3_000
#: How much of the agent's explanation a declined run keeps as its note.
_DECLINE_CHARS: Final[int] = 900
_PULL_URL: Final[re.Pattern[str]] = re.compile(
    r"https://github\.com/(?P<repo>[\w.-]+/[\w.-]+)/pull/(?P<number>\d+)"
)
#: The lines of git's log of HEAD that made a commit; others only went to one.
_MADE: Final[re.Pattern[str]] = re.compile(
    r"(?m)^(\w+) (?:(?:commit|cherry-pick|revert|am)\b|"
    # "pull --rebase origin main (pick): ..." as well
    r"(?:rebase|pull)\b.* \((?:pick|reword|edit|squash|fixup|continue)\):)"
)
_MENTION: Final[re.Pattern[str]] = re.compile(r"(?<![\w`/])@([A-Za-z0-9][A-Za-z0-9-]*)")


def branch_for(proposal: Proposal) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", proposal.title.lower()).strip("-")[:36].strip("-")
    return f"{BRANCH_PREFIX}{slug or 'work'}-{proposal.id[:6]}"


def fingerprint(worktree: str) -> str:
    """What the worktree holds right now: its commit and its uncommitted changes."""
    head = gitcmd.out(["rev-parse", "HEAD"], worktree)
    status = gitcmd.out(["status", "--porcelain"], worktree)
    stat = gitcmd.out(["diff", "HEAD", "--shortstat"], worktree)
    return head + ":" + hashlib.sha256(f"{status}\n{stat}".encode()).hexdigest()[:16]


def _has_ci(brief: Any) -> bool:
    """Does the project's CI run its tests? (the brief's ``commands.ci`` lines)"""
    parts = getattr(brief, "parts", None) or {}
    return bool((parts.get("commands") or {}).get("ci"))


def _ci_at(run: Run) -> bool | str:
    """Has the project CI of its own, at the commit the run started from? Unreadable: yes.

    ``"file"``: nothing but the file of a service beside GitHub, which may be left over.
    """
    if run.data.get("host") != "github":
        return False
    args = ["ls-tree", "-r", "--name-only", str(run.data["base_sha"])]
    listing = gitcmd.git(args, str(run.data["folder"]))
    files = listing.out.splitlines()
    if not listing.ok or any(map(judge.WORKFLOWS.match, files)):
        return True
    return "file" if any(map(judge.CI_FILES.search, files)) else False


def goal_of(proposal: Proposal) -> str:
    return f"{proposal.title}\n\n{proposal.prompt}"


# ------------------------------------------------------------------ worktree


def make_local_worktree(folder: str, branch: str, base_branch: str) -> dict[str, str]:
    """A fresh worktree on a NEW ``branch`` from the local ``base_branch`` (no remote)."""
    from dodaios.agentic_ide import git_ops

    root = Path(folder)
    if gitcmd.git(["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"], root).ok:
        raise BuildError(f"the branch {branch} already exists here")
    base_sha = gitcmd.out(["rev-parse", f"refs/heads/{base_branch}^{{commit}}"], root)
    if not base_sha:
        raise BuildError(f"the branch {base_branch} has no commit to start from")
    try:
        prepared = git_ops.prepare(root, "new_worktree", branch=branch, base=base_sha)
    except git_ops.GitError as exc:  # re-raised as the run's lesson
        raise BuildError(f"no worktree: {exc}") from exc
    return {"worktree": prepared.folder, "base_sha": base_sha, "base": base_branch}


def local_default_branch(folder: str, brief: Any) -> str:
    named = str(getattr(brief, "default_branch", "") or "")
    if named and gitcmd.git(["show-ref", "--verify", "--quiet", f"refs/heads/{named}"], folder).ok:
        return named
    return gitcmd.out(["rev-parse", "--abbrev-ref", "HEAD"], folder) or "main"


async def target(deps: Deps, project: Project, brief: Any) -> tuple[str, str]:
    """``(host, base branch)``: ``github`` only where the person's account may push."""
    if project.repo:
        host = deps.host()
        if host is not None:
            try:
                permission = await asyncio.to_thread(host.permission, project.repo)
                snap = await asyncio.to_thread(host.snapshot, project.repo)
            except Exception as exc:  # noqa: BLE001  # broad-except: GitHub not answering holds the run
                raise Held(f"GitHub could not be asked ({type(exc).__name__})") from exc
            if permission in CAN_PUSH:
                base = str(getattr(snap, "default_branch", "") or "")
                return "github", base or str(getattr(brief, "default_branch", "") or "main")
    return "local", await asyncio.to_thread(local_default_branch, project.folder, brief)


# ------------------------------------------------------------------ prompt


def landing_rule(host: str, mode: int) -> str:
    if host != "github":
        return (
            "- Commit your work on this branch. Do not push and do not merge: the branch is "
            "reviewed on this computer."
        )
    if mode >= 3:
        return (
            "- Commit your work on this branch. If the repository's own instructions define "
            "how work is landed (a script, a pull request procedure), follow them. Otherwise "
            "do not push: Dodaios checks your work, opens the pull request and merges it."
        )
    return (
        "- Commit your work on this branch. Do not merge anything and never enable "
        "auto-merge. If the repository's own instructions require you to push or open a pull "
        "request yourself, open a normal pull request ready for review, not a draft. "
        "Otherwise do not push: Dodaios checks your work and opens the pull request, which "
        "its owner reviews before anything merges."
    )


def compose_prompt(
    *,
    proposal: Proposal,
    project: Project,
    worktree: str,
    branch: str,
    base: str,
    host: str,
    mode: int,
    brief_text: str,
    lessons: list[str],
    known_checks: list[str],
    tests: list[str],
    facts: list[str] | None = None,
) -> str:
    where = project.repo or project.name or Path(project.folder).name
    # An issue's title is its author's text: the agent reads it in the fence of the prompt.
    task = proposal.title if proposal.source != "issue" else proposal.dedupe.replace(":", " #")
    parts = [
        f"You work on your own on one task in {where}. Nobody is at the computer to answer "
        "questions, so decide open choices yourself and follow the repository's conventions.",
        f"You are in {worktree}: a fresh git worktree on branch {branch}, made from {base} for "
        "this task alone. It satisfies any repository rule about working in a worktree or "
        "branch of your own: do not create another worktree or branch, and stay in this folder.",
        "",
        f"## Task: {task}",
        proposal.prompt.strip(),
    ]
    if proposal.hypothesis:
        parts += [
            "",
            "## This is an experiment",
            f"Hypothesis: {proposal.hypothesis}",
            f"What is measured: {proposal.measure or '(decide a measure before you start)'}",
            "Fix the measure before you change anything, measure the current state as the "
            "control, then your change, more than once where the result can vary. Report the "
            "numbers plainly, also when they refute the hypothesis: a refuted hypothesis is a "
            "valid result. Then keep only what the measurement supports.",
        ]
    if proposal.objection:
        parts += [
            "",
            "## The strongest objection raised against this task",
            proposal.objection,
            "Take it seriously. If it turns out to be right, change nothing and say so.",
        ]
    parts += ["", "## Project brief", brief_text]
    if lessons:
        parts += ["", "## What earlier runs in this project taught"]
        parts += [fenced("\n".join(f"- {lesson}" for lesson in lessons))]
    if facts:
        # Not warnings: what runs that did not merge still showed. Kept apart so that a
        # fact ("this exists already") is not read as something that went wrong.
        parts += ["", "## What earlier runs in this project established"]
        parts += [fenced("\n".join(f"- {fact}" for fact in facts))]
    if known_checks:
        parts += ["", "## Checks that proved earlier changes here (Dodaios runs them again)"]
        parts += [f"- {command}" for command in known_checks]
    test_rule = (
        "- Run the checks before you finish. Dodaios judges the change with the repository's "
        "test command: " + "; ".join(tests) + "."
        if tests
        else "- This repository has no test command yet; check your change as well as it allows."
    )
    parts += [
        "",
        "## Rules",
        "- Finish the whole task in this run: every step of your own plan, not only the first "
        "ones. Do not stop to ask whether to continue, and do not hand back a list of what "
        "is left.",
        "- Add or update tests for what you change.",
        "- Follow the repository's own instruction files shown in the brief.",
        "- Do not touch CI config (.github and the like), deployment, secrets, .env files or "
        "the instruction files. A change that does is thrown away.",
        landing_rule(host, mode),
        test_rule,
        "- If the task cannot be done safely, change nothing and say why in one paragraph.",
        "- End with a short summary of what you changed and how you checked it, written for "
        "a reviewer: no paths on this computer, no notes about its tools or shell. After the "
        "summary, name each command you checked the change with on a line of its own, as "
        "`CHECK: <command>`, runnable from the repository root.",
    ]
    return "\n".join(parts)


def pr_body(*, proposal: Proposal, run: Run, summary: str, worktree: str) -> str:
    text = re.sub(r"(?m)^\s*(?:[-*]\s*)?CHECK:.*$", "", summary).strip()
    text = _MENTION.sub(r"`@\1`", text)
    lines: list[str] = []
    if proposal.source == "issue" and proposal.dedupe.startswith("issue:"):
        lines += [f"Closes #{proposal.dedupe.partition(':')[2]}", ""]
    lines += [text[:_SUMMARY_CHARS] or "(no summary)", "", "### Checked"]
    lines += [f"- {line}" for line in str(run.data.get("tests") or "").splitlines() if line]
    changed = [str(path) for path in run.data.get("changed") or []]
    shown = ", ".join(f"`{path}`" for path in changed[:15])
    lines.append(f"- Changed files: {shown}" + (" …" if len(changed) > 15 else ""))
    judged = run.data.get("critic")
    verdict: dict[str, Any] = judged if isinstance(judged, dict) else {}
    if verdict.get("verdict") == "pass":
        lines.append("- An independent review of the diff found nothing to object to.")
    elif verdict.get("verdict") == "object":
        lines.append("- An independent review of the diff raised these points, sent back once:")
        lines += [f"  - {finding}" for finding in verdict.get("findings") or []]
    else:
        lines.append("- No independent review ran (no model was free for it).")
    held = (
        " It stays open for review: nothing merges until its owner approves it in Dodaios or here."
        if run.mode < 3
        else ""
    )
    lines += [
        "",
        f"Opened by Dodaios on its own initiative (Folio run `{run.id}`, mode {run.mode}).{held}",
    ]
    return code_builder.scrub("\n".join(lines), worktree)


# ------------------------------------------------------------------ the run


def _note(deps: Deps, run: Run, kind: str, text: str) -> None:
    deps.store.write(run.id, kind, text)
    deps.changed()


async def execute(deps: Deps, run_id: str, *, first: str = "") -> None:
    """Run ``run_id`` to ``review``, ``merged``, ``failed``, ``declined`` or back to the queue.

    ``first``: an order for a run whose thread already exists (the person asked
    for changes, or a check on the pull request failed).
    """
    store = deps.store
    run = store.run(run_id)
    if run is None:
        return
    proposal = store.proposal(run.proposal)
    project = store.project(run.project)
    if proposal is None or project is None:
        store.save_run(run, state="failed", stage="done", note="its proposal or project is gone")
        return
    try:
        try:
            await _execute(deps, run, proposal, project, first=first)
        except Exception:  # broad-except: raised again, for the handlers below
            await _others(deps, run)  # before the worktree goes, and git's log of it
            raise
        await _others(deps, run)
    except Held as exc:  # hold() writes the reason into the run's journal and its note
        await hold(deps, run, proposal, str(exc))
    except Declined as exc:  # decline() writes the agent's explanation down as the result
        await decline(deps, run, proposal, str(exc))
    except (BuildError, code_builder.BuildError) as exc:  # fail() logs it and keeps the lesson
        await fail(deps, run, proposal, str(exc))
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001  # broad-except: an unexpected error fails this run only
        logger.opt(exception=exc).warning("folio: run {} crashed", run.id)
        await fail(deps, run, proposal, f"unexpected error: {type(exc).__name__}")
    finally:
        session_id = str(run.data.get("session_id") or "")
        if session_id:
            deps.thread.release(session_id)
        deps.stopping.discard(run.id)
        deps.changed()


async def _start(deps: Deps, run: Run, proposal: Proposal, project: Project, brief: Any) -> str:
    """Make the worktree, open the thread and send the prompt; the turn's id."""
    store = deps.store
    if run.data.get("created"):
        await asyncio.to_thread(remove_local, run, force=True)
    chosen, why = await deps.seat()
    if chosen is None:
        raise Held(f"no coding CLI is free: {why}")
    host, base = await target(deps, project, brief)
    branch = branch_for(proposal)
    planned = await asyncio.to_thread(code_builder.planned_worktree, project.folder, branch)
    store.save_run(
        run,
        stage="worktree",
        folder=project.folder,
        repo=project.repo,
        host=host,
        branch=branch,
        base=base,
        worktree=planned,
        provider=str(chosen.provider),
        # The background seat whose plan its coding CLI bills: never the reviewer of a goal
        # this run misses (``autopsy.Case.builders``).
        seat=SEATS.get(str(getattr(chosen, "runner", "")), ("",))[0],
        agent=str(getattr(chosen, "label", "") or chosen.provider),
        drop_env=list(getattr(chosen, "drop_env", ()) or ()),
    )
    make = code_builder.make_worktree if host == "github" else make_local_worktree
    made = await asyncio.to_thread(make, project.folder, branch, base)
    store.save_run(run, created=True, **made)
    if proposal.dedupe.startswith("investigation:"):
        base_ref = f"refs/remotes/origin/{base}" if host == "github" else f"refs/heads/{base}"
        if store.revisit_if_stale(proposal, made["base_sha"], base_ref):
            await cleanup(deps, run, force=True, remote=False)
            store.save_run(run, state="stopped", stage="done")
            return ""
    _note(deps, run, "stage", deps.say("journal.worktree", branch=branch))
    tests = list(getattr(brief, "test_commands", []) or [])
    prompt = compose_prompt(
        proposal=proposal,
        project=project,
        worktree=str(run.data["worktree"]),
        branch=branch,
        base=base,
        host=host,
        mode=run.mode,
        brief_text=brief.render(),
        lessons=store.recall(project.key, goal_of(proposal)),
        facts=store.recall(project.key, goal_of(proposal), kind=established.KIND),
        known_checks=[c.command for c in store.checks(project.key, states=("active",))[:5]],
        tests=[commands.runnable(cmd) for cmd in tests],
    )
    session_id = deps.thread.open(
        provider=str(chosen.provider),
        folder=str(run.data["worktree"]),
        title=proposal.title,
        drop_env=tuple(run.data["drop_env"]),
    )
    store.save_run(run, stage="coding", session_id=session_id)
    turn_id = str(await deps.thread.send(session_id, prompt))
    _note(deps, run, "stage", deps.say("journal.coding", agent=str(run.data["agent"])))
    return turn_id


async def _execute(
    deps: Deps, run: Run, proposal: Proposal, project: Project, *, first: str
) -> None:
    store = deps.store
    session_id = str(run.data.get("session_id") or "")
    turn_id = ""
    brief = await asyncio.to_thread(deps.brief, project.folder, project.repo)
    if not session_id or not deps.thread.known(session_id):
        turn_id = await _start(deps, run, proposal, project, brief)
        if not turn_id:
            return  # the base moved; the investigation resumed before any agent turn
        session_id = str(run.data["session_id"])
        first = ""
    else:
        deps.thread.keep_env(session_id, tuple(run.data.get("drop_env") or ()))
    worktree = str(run.data["worktree"])

    def note(kind: str, detail: str) -> None:
        if kind == "answer":
            _note(deps, run, "answer", deps.say(f"journal.answer_{detail}"))
        else:
            _note(deps, run, "nudge", deps.say("journal.nudge", reason=detail))

    def count(counters: dict[str, int]) -> None:
        store.save_run(run, nudges=counters.get("nudges", 0), answers=counters.get("answers", 0))

    async def check(text: str) -> str:
        return await _check(deps, run, proposal, project, brief, text)

    supervisor = Supervisor(
        deps.thread,
        assess=deps.assess,
        note=note,
        should_stop=lambda: run.id in deps.stopping or deps.paused(),
        fingerprint=lambda: fingerprint(worktree),
        counters={
            "nudges": int(run.data.get("nudges") or 0),
            "answers": int(run.data.get("answers") or 0),
        },
        on_count=count,
    )
    outcome = await supervisor.care(
        session_id, goal=goal_of(proposal), check=check, turn_id=turn_id, first=first
    )
    if outcome.held:
        raise Held(outcome.error)
    if not outcome.ok:
        raise BuildError(outcome.error or "the coding run did not finish")
    store.save_run(run, summary=outcome.summary[:6_000])
    await publish(deps, run, proposal, project)


async def _check(
    deps: Deps, run: Run, proposal: Proposal, project: Project, brief: Any, text: str
) -> str:
    """Judge and critic of work the agent calls finished: ``""`` or the next order."""
    store = deps.store
    worktree, branch = str(run.data["worktree"]), str(run.data["branch"])
    named = sorted({*(run.data.get("named") or []), *_pulls_in(text, project.repo)})
    store.save_run(run, stage="judging", ci=await asyncio.to_thread(_ci_at, run), named=named)
    message = f"{proposal.kind}: {proposal.title.strip()[:64]}"
    changed = await asyncio.to_thread(
        code_builder.collect,
        worktree,
        branch,
        str(run.data["base_sha"]),
        message,
        pushed=str(run.data.get("head") or "") if run.data.get("pushed") else "",
    )
    if not changed:
        adopted = await _adopt(deps, run, project, text)
        if adopted is not None:  # the agent landed its work from a branch of its own
            return adopted
        # The supervisor took the work as finished and nothing changed: the agent declined.
        raise Declined(" ".join(text.split())[:_DECLINE_CHARS])
    judged = await asyncio.to_thread(gitcmd.out, ["rev-parse", "HEAD"], worktree)
    store.save_run(run, judgements=_judgements(run, judged))
    said = code_builder.scrub(text, worktree)  # a check is kept, the worktree in it is not
    passed, detail = await asyncio.to_thread(
        checks.judge_change,
        store,
        project=project.key,
        run_id=run.id,
        worktree=worktree,
        changed=changed,
        summary=said,
        tests=list(getattr(brief, "test_commands", []) or []),
        setup=list(getattr(brief, "setup_commands", []) or []),
        ci_runs_suite=run.data.get("host") == "github" and _has_ci(brief),
    )
    if passed and await asyncio.to_thread(gitcmd.out, ["rev-parse", "HEAD"], worktree) != judged:
        passed, detail = False, "The branch moved while the checks ran. A check must not commit."
    first_line = detail.splitlines()[0][:200] if detail else ""
    if not passed:
        _note(deps, run, "judge", deps.say("journal.judge_failed", detail=first_line))
        return detail + "\n\nFix this, run the checks again and end with the summary."
    tested = checks.tested(list(getattr(brief, "test_commands", []) or []), detail)
    store.save_run(
        run,
        judged=judged,  # the one commit that is pushed or merged (publish)
        tested=judged if tested else "",  # and the one that merges without CI (review._green)
        tests=detail[:2_000],
        changed=changed[:60],
        proofs=_proven(run, judged, checks.proved(said, detail), checks.area(changed)),
    )
    _note(deps, run, "judge", deps.say("journal.judge_passed", count=len(changed)))
    if run.data.get("critic_done"):
        return ""
    store.save_run(run, stage="critic")
    diff = await asyncio.to_thread(critic.diff_of, worktree, str(run.data["base_sha"]))
    verdict = await deps.review(
        deps.config(),
        goal=goal_of(proposal),
        hypothesis=proposal.hypothesis,
        measure=proposal.measure,
        diff=diff,
    )
    store.save_run(run, critic=verdict, critic_done=True)
    if verdict.get("verdict") == "object":
        findings = [str(f) for f in verdict.get("findings") or []]
        _note(deps, run, "critic", deps.say("journal.critic_object", count=len(findings)))
        return critic.order_for(findings)
    key = "journal.critic_pass" if verdict.get("verdict") == "pass" else "journal.critic_none"
    _note(deps, run, "critic", deps.say(key))
    return ""


def _judgements(run: Run, commit: str) -> list[str]:
    """Every commit the judge judged, passed or not, ``commit`` last: each is the run's own,
    so a local merge of any of them is a merge of the run (``review.merged_locally``)."""
    return list(dict.fromkeys([*(run.data.get("judgements") or []), commit]))


def _proven(run: Run, commit: str, proved: list[str], area: str) -> dict[str, Any]:
    """The run's ``proofs`` with what the judge passed on ``commit``: per commit it passed,
    its checks and the folder they guard from then on. A merge keeps what its own commit
    passed (review.settle), so a later version that never reaches the pull request takes
    nothing from the one that did; a commit judged again keeps what it passed both times."""
    proofs = dict(run.data.get("proofs") or {})
    earlier = proofs.get(commit, {}).get("proved", [])
    proofs[commit] = {"proved": list(dict.fromkeys([*earlier, *proved])), "area": area}
    return proofs


def _pulls_in(text: str, repo: str) -> list[int]:
    """The numbers of the pull requests of ``repo`` that ``text`` links to, in order."""
    found = (m for m in _PULL_URL.finditer(text) if m.group("repo").lower() == repo.lower())
    return list(dict.fromkeys(int(m.group("number")) for m in found))


def _made_here(worktree: str, pull: Pull) -> bool:
    """Was a commit of ``pull`` made in ``worktree``? One only looked at there is not."""
    log = gitcmd.out(["log", "-g", "--format=%H %gs", "HEAD", "--"], worktree)
    span = f"refs/remotes/origin/{pull.base}..{pull.head_oid}"
    commits = gitcmd.out(["log", "--format=%H", span, "--"], worktree).split()
    return any(made[1] in commits for made in _MADE.finditer(log))


def _older(run: Run, pull: Pull) -> bool:
    return pull.created_ms < run.started_ms - _CLOCKS_APART_MS


async def _adopt(deps: Deps, run: Run, project: Project, text: str) -> str | None:
    """Adopt and judge the pull request the agent opened in this run and names in ``text``.

    ``""`` or the next order; ``None`` when it opened none. A finished agent also names
    somebody else's, or an older one that settles the task.
    """
    host = deps.host() if run.data.get("host") == "github" else None
    named = _pulls_in(text, project.repo)
    if host is None or not named:
        return None
    login = str(await asyncio.to_thread(host.login)).lower()
    for number in named[:5]:
        try:
            pull: Pull = await asyncio.to_thread(host.get, project.repo, number)
        except GitHubError as exc:
            if exc.code != "not_found":
                raise
            continue  # the text names a pull request that does not exist
        if pull.fork or not login or pull.author.lower() != login or _older(run, pull):
            continue
        files = await asyncio.to_thread(
            code_builder.pull_files, project.folder, pull.base, pull.head_oid
        )
        if not await asyncio.to_thread(_made_here, str(run.data["worktree"]), pull):
            continue  # opened meanwhile from another checkout: the person's (hold_others)
        blocked = judge.guard(files or []) if pull.state == "OPEN" else []
        if blocked:
            detail = f"Pull request #{number} touches files Dodaios never ships: "
            detail += ", ".join(blocked[:8])
            _note(deps, run, "judge", deps.say("journal.judge_failed", detail=detail[:200]))
            return (
                f"{detail}\n\nTake them out of its branch, out of its earlier commits too, "
                "push it again and end with the summary and the link."
            )
        # Unread files: adopted and held, and judged before a merge (review._judge_head).
        # The judge ran none of its checks: its head has no proof, so its merge keeps no
        # check, not one an earlier, refused version of the change passed (review.settle).
        judged = "" if files is None else pull.head_oid
        deps.store.save_run(run, adopt=number, judged=judged, proofs=run.data.get("proofs") or {})
        return ""
    return None


async def hold_others(deps: Deps, run: Run) -> list[int]:
    """Let no other pull request with commits of this run merge unseen (modes 1 and 2).

    The agent may push them under a name of its own and open one there in any turn, beside
    the one the run ends with. Returns those opened meanwhile that nobody holds back: what
    the agent only named (the person's, from another checkout), and in mode 3 all of them.
    """
    host = deps.host() if run.data.get("host") == "github" else None
    if host is None:
        return []
    own = (run.data.get("adopt"), (run.data.get("pr") or {}).get("number"))
    left: list[int] = []
    for pull in await asyncio.to_thread(host.mine, str(run.data["repo"])):
        if pull.number in own or _older(run, pull):
            continue
        here = await asyncio.to_thread(_made_here, str(run.data["worktree"]), pull)
        if not here or run.mode >= 3:
            left += [pull.number] if here or pull.number in run.data.get("named", []) else []
        elif pull.auto_merge:
            await asyncio.to_thread(host.hold, pull)
            _note(deps, run, "review", deps.say("journal.pull_other", number=pull.number))
    return left


async def _others(deps: Deps, run: Run) -> None:
    """The last look for such pull requests, when the run ends."""
    try:
        left = await hold_others(deps, run)
    except Exception:  # noqa: BLE001  # broad-except: the run ends as it does; GitHub did not answer
        logger.opt(exception=True).info("folio: open pull requests of run {} unread", run.id)
        return
    for number in left:
        _note(deps, run, "note", deps.say("journal.pull_left", number=number))
    run.data["left"] = left  # for decline(); a run in review is the loop's to write by now


# ------------------------------------------------------------------ after the run


def pull_json(pull: Pull) -> dict[str, Any]:
    return pull.to_json()


async def _push(deps: Deps, run: Run, head: str) -> str:
    deps.store.save_run(run, stage="pushing", pushed=True, head=head)
    return await asyncio.to_thread(
        code_builder.push,
        str(run.data["worktree"]),
        str(run.data["branch"]),
        str(run.data["repo"]),
        head,
    )


async def _pull_for(
    deps: Deps, host: Any, run: Run, proposal: Proposal, head: str
) -> tuple[Pull, bool, str]:
    """``(pull request, adopted, pushed head)``: the one the agent opened, or a new one."""
    repo, branch = str(run.data["repo"]), str(run.data["branch"])
    adopt = int(run.data.get("adopt") or 0)
    if adopt:
        landed: Pull = await asyncio.to_thread(host.get, repo, adopt)
        if landed.state == "CLOSED":
            raise BuildError("the pull request the coding agent opened was closed")
        return landed, True, head
    found: Pull | None = await asyncio.to_thread(host.find, repo, branch)
    if found is not None and found.state == "OPEN":
        if found.head_oid != head:
            head = await _push(deps, run, head)
        return found, True, head
    if found is not None and found.state == "MERGED" and not _older(run, found):
        from .review import settle_merge

        # The person merged the run's pull request while this follow-up was built: that
        # merge keeps what its own commit passed, before the follow-up gets one of its own.
        settle_merge(deps, run, found.head_oid)
    head = await _push(deps, run, head)
    worktree = str(run.data["worktree"])
    summary = str(run.data.get("summary") or "")
    made: Pull = await asyncio.to_thread(
        host.create,
        repo,
        head=branch,
        base=str(run.data["base"]),
        title=code_builder.scrub(proposal.title.strip(), worktree)[:120],
        body=pr_body(proposal=proposal, run=run, summary=summary, worktree=worktree),
        draft=False,
    )
    return made, False, head


async def _publish_local(deps: Deps, run: Run, proposal: Proposal, head: str) -> None:
    branch = str(run.data["branch"])
    deps.store.save_run(run, state="review", stage="review", head=head, reviewing=True)
    deps.store.update_proposal(proposal.id, state="review")
    _note(deps, run, "review", deps.say("journal.local_review", branch=branch))
    if run.mode >= 3:
        from .review import land_local

        await land_local(deps, run)


async def publish(deps: Deps, run: Run, proposal: Proposal, project: Project) -> None:
    """Hand the accepted change over: a pull request, or a local branch for review."""
    store = deps.store
    head = await asyncio.to_thread(gitcmd.out, ["rev-parse", "HEAD"], str(run.data["worktree"]))
    landed_itself = bool(run.data.get("adopt"))
    if not landed_itself and head != run.data.get("judged"):
        raise BuildError("the branch moved after it was checked")
    if run.data.get("host") != "github":
        await _publish_local(deps, run, proposal, head)
        return
    host = deps.host()
    if host is None:
        raise Held("GitHub is not connected")
    pull, adopted, head = await _pull_for(deps, host, run, proposal, head)
    # What "as built" means on GitHub: the agent's own branch when it landed itself.
    pr_head = (pull.head_oid if landed_itself else "") or head
    if run.mode < 3 and run.data.get("released") != pr_head:
        pull = await asyncio.to_thread(host.hold, pull)
    # A normal open pull request: the person reviews it and its CI runs on the head.
    pull = await asyncio.to_thread(host.ready, pull)
    store.save_run(
        run,
        state="review",
        stage="review" if run.mode < 3 else "landing",
        head=head,
        pr_head=pr_head,
        seen_head=pr_head,
        pr=pull_json(pull),
        pr_id=pull.id,
        reviewing=True,
        opened_ms=int(run.data.get("opened_ms") or now_ms()),
    )
    store.update_proposal(proposal.id, state="review")
    key = "journal.pull_adopted" if adopted else "journal.pull_opened"
    _note(deps, run, "review", deps.say(key, number=pull.number))


def remove_local(run: Run, *, force: bool = False) -> bool:
    """Remove the run's worktree and local branch (only a ``dodaios/`` branch it made)."""
    data = run.data
    if not data.get("created") or not data.get("folder") or not data.get("branch"):
        return False
    return code_builder.remove_local(
        str(data["folder"]),
        str(data.get("worktree") or ""),
        str(data["branch"]),
        head="" if force else str(data.get("head") or ""),
        force=force,
    )


async def cleanup(deps: Deps, run: Run, *, force: bool, remote: bool) -> None:
    """Remove what the run made on this computer and, with ``remote``, its pushed branch."""
    session_id = str(run.data.get("session_id") or "")
    if session_id:
        try:
            await deps.thread.stop(session_id)
        except Exception:  # noqa: BLE001  # broad-except: a thread that cannot be stopped ends on its own
            logger.opt(exception=True).debug("folio: thread {} not stopped", session_id)
    try:
        if remote and run.data.get("pushed") and run.data.get("head"):
            await asyncio.to_thread(
                code_builder.remove_remote,
                str(run.data["folder"]),
                str(run.data["branch"]),
                str(run.data["head"]),
                str(run.data["repo"]),
            )
        await asyncio.to_thread(remove_local, run, force=force)
    except Exception:  # noqa: BLE001  # broad-except: leftovers are named in the run's data and harmless
        logger.opt(exception=True).info("folio: cleanup of run {} incomplete", run.id)


async def fail(deps: Deps, run: Run, proposal: Proposal, error: str) -> None:
    store = deps.store
    lesson = " ".join(error.split())[:400] or "the run failed"
    logger.info("folio: run {} failed: {}", run.id, lesson)
    store.add_lesson(run.project, f"{proposal.title}: {lesson}", run=run.id)
    if run.data.get("reviewing"):
        # A follow-up on a change that is already in review failed: the review
        # stands as it was, with what went wrong written beside it.
        store.save_run(run, state="review", stage="review", merge_refused=lesson)
        store.update_proposal(proposal.id, state="review")
        _note(deps, run, "note", deps.say("journal.failed", reason=lesson))
        return
    established.record(store, run, proposal, end="failed")
    await cleanup(deps, run, force=True, remote=True)
    store.save_run(run, state="failed", stage="done", note=lesson)
    store.update_proposal(proposal.id, state="failed", note=lesson)
    _note(deps, run, "note", deps.say("journal.failed", reason=lesson))


async def decline(deps: Deps, run: Run, proposal: Proposal, explanation: str) -> None:
    """The agent finished, changed nothing and said why: the run ends as ``declined``.

    The proposal was wrong, not the run: the explanation is kept as the note,
    as a lesson and as what the run established (:mod:`.established`), the
    worktree and branch go, and the record counts it
    against where the proposal came from (:mod:`.record`), not against the
    project's level.
    """
    if run.data.get("reviewing"):
        # A follow-up on a change that is already in review changed nothing more:
        # the review stands as it was, with that written beside it.
        await fail(deps, run, proposal, "the coding agent changed nothing: " + explanation[:300])
        return
    store = deps.store
    logger.info("folio: run {} declined by the coding agent", run.id)
    lesson = f"{proposal.title}: the coding agent changed nothing and said why: {explanation}"
    store.add_lesson(run.project, lesson, run=run.id)
    # Looked up before the worktree goes: the files the explanation points at.
    files = await asyncio.to_thread(
        established.named_files, explanation, str(run.data.get("worktree") or "")
    )
    established.record(store, run, proposal, end="declined", explanation=explanation, files=files)
    await cleanup(deps, run, force=True, remote=True)
    left = [deps.say("journal.pull_left", number=n) for n in run.data.get("left") or []]
    store.save_run(run, state="declined", stage="done", note=" ".join([*left, explanation]).strip())
    store.update_proposal(proposal.id, state="declined", note=explanation[:300])
    key = "journal.declined" if explanation else "journal.declined_silent"
    _note(deps, run, "note", deps.say(key, reason=explanation))


async def hold(deps: Deps, run: Run, proposal: Proposal, reason: str) -> None:
    """The run stopped for a reason that is not its own: offer the proposal again."""
    store = deps.store
    by_person = run.id in deps.stopping
    if run.data.get("reviewing"):
        # A follow-up on a pull request that exists: the review stands as it was.
        store.save_run(run, state="review", stage="review")
        store.update_proposal(proposal.id, state="review")
        _note(deps, run, "note", deps.say("journal.held", reason=reason))
        return
    await cleanup(deps, run, force=True, remote=True)
    store.save_run(run, state="stopped", stage="done", note=reason)
    if by_person:
        store.update_proposal(proposal.id, state="proposed", sealed=False, note=reason)
    else:
        state = "queued" if proposal.sealed else "proposed"
        store.update_proposal(proposal.id, state=state, note=reason)
        if not deps.paused():
            store.set_meta(META_HOLD_UNTIL, str(now_ms() + HOLD_MS))
    _note(deps, run, "note", deps.say("journal.held", reason=reason))
