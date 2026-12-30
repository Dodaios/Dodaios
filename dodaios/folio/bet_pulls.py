"""What the IDE asks of a feature bet's prototype: is this pull request one, which is never
merged (docs/folio.md, "Feature bets")?

It reads only Folio's runs (``FolioStore.runs_of``), never the ``bets`` table, and creates
nothing in ``folio.db``; when Folio's file cannot be read, the IDE goes on as if the pull
request were none (:func:`never_merged`).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from loguru import logger

from . import bets
from .store import FolioStore

#: Kinds of failure the IDE was told of, once each.
_UNREAD: set[str] = set()


def prototype_pull(store: FolioStore, repo: str, number: int, branch: str = "") -> bool:
    """Blocking, and it reads only: is ``repo#number`` (whose head is ``branch``, when it
    is known) the pull request of a bet's prototype? Such a pull request is never merged,
    wherever the merge is asked for (the IDE's Pull request tab asks here,
    ``code_review_routes``). Every run of every prototype counts, in any state: the pull
    request Folio opened (``pr``), the one its agent opened and Folio adopted (``adopt``),
    and any opened from the run's branch, also before Folio saw it."""
    wanted = repo.casefold()
    for run in store.runs_of(source=bets.SOURCE, kind=bets.KINDS["prototype"]):
        data = run.data
        if str(data.get("repo") or "").casefold() != wanted:
            continue
        pull = data.get("pr")
        shown = _whole(pull.get("number")) if isinstance(pull, dict) else 0
        if number in (shown, _whole(data.get("adopt"))) or (
            branch and data.get("branch") == branch
        ):
            return True
    return False


def own_branch(repo: str, pull: Mapping[str, Any]) -> str:
    """The head branch of a pull request as GitHub has it (``headRefName``), when it lives in
    ``repo`` itself; ``""`` for a fork's, whose branch of the same name is not a run's. The
    IDE asks it of the detail it shows and of the revision it merges alike."""
    head = str((pull.get("headRepository") or {}).get("nameWithOwner") or repo)
    return str(pull.get("headRefName") or "") if head.casefold() == repo.casefold() else ""


def _whole(value: Any) -> int:
    """A number a run's data holds, 0 for anything else (a damaged cell blinds no other run)."""
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def never_merged(store: FolioStore, repo: str, number: int, branch: str = "") -> bool:
    """Blocking: :func:`prototype_pull` for the IDE, which must show and merge every pull
    request whatever Folio's file holds. When Folio cannot read its runs, the IDE goes on as
    if the pull request were none (logged once per kind of failure): a prototype merged that
    way is one merged anyway, and its bet ends ``prototype_merged`` (docs/folio.md)."""
    try:
        return prototype_pull(store, repo, number, branch)
    except Exception as exc:  # noqa: BLE001  # broad-except: Folio's damaged file must never break the IDE
        kind = type(exc).__name__
        if kind not in _UNREAD:
            _UNREAD.add(kind)
            logger.opt(exception=True).warning("folio: prototypes not read for the IDE")
        return False
