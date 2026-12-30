"""What each cell of a feature bet's row holds, as the one place that writes it writes it
(docs/folio.md, "Feature bets", one writer at a time).

``bets.py`` reads a row through :func:`cell` and :func:`damaged_data`: a cell that is no JSON
object, or a key of a bet's data of another shape than its writer's, makes the bet
unreadable with that cell or key named, so the pass, the page, the steps and the drop never
read it as something else.
"""

from __future__ import annotations

import json
from typing import Any, Final


def _not_json(constant: str) -> Any:
    raise ValueError(f"{constant} is not JSON")


def cell(raw: Any) -> dict[str, Any] | None:
    """A JSON object cell as it is on disk; ``None`` when it is no JSON object (NaN and
    Infinity are no JSON)."""
    try:  # a page that held NaN could not be answered
        value = json.loads(raw or "{}", parse_constant=_not_json)
    except (TypeError, ValueError):  # damaged on disk: the caller marks the bet unreadable
        return None
    return value if isinstance(value, dict) else None


_Kinds = tuple[type, ...]
#: The keys of a bet's data, each as the one place that writes it writes it: the fields of
#: a record (``_queue``, ``_note_prototype``, ``_land_trial``, ``_queue_removal``, ...) and
#: their types, the items of a list, a whole number. A key of any other shape makes the bet
#: unreadable with that key named (``data.<key>``), so nothing reads it as something else.
_RECORDS: Final[dict[str, dict[str, _Kinds]]] = {
    "prototype": {
        "proposal": (str,),
        "ready": (bool,),
        "run": (str,),
        "branch": (str,),
        "host": (str,),
        "pr": (dict, type(None)),
        "established": (str,),
    },
    "trial": {
        "proposal": (str,),
        "run": (str,),
        "baseline": (int,),
        "landed_ms": (int,),
        "deadline_ms": (int,),
    },
    "reading": {"count": (int,), "at_ms": (int,)},
    "removal": {"proposal": (str,), "tries": (int,), "trial_run": (str,), "waits": (str,)},
    "measured": {
        "count": (int,),
        "at_least": (int,),
        "days": (int,),
        "kind": (str,),
        "code": (str,),
        "day": (int,),
    },
    "removed": {
        "count": (int,),
        "at_least": (int,),
        "days": (int,),
        "kind": (str,),
        "code": (str,),
        "day": (int,),
        "removal_run": (str,),
    },
    "restore": {"proposal": (str,), "ended": (str,)},
}
#: The fields a record always holds once written, beside the ones it may lack.
_HOLDS: Final[dict[str, tuple[str, ...]]] = {"measured": ("count", "at_least", "days")}
_LISTS: Final[dict[str, dict[str, _Kinds] | _Kinds]] = {
    "decisions": {"step": (str,), "at_ms": (int,)},
    "work": (str,),
    "uses": (int,),
    "allowed": (str,),
}
_NUMBERS: Final[tuple[str, ...]] = ("asked_ms", "unreadable")


def _is(value: Any, kinds: _Kinds) -> bool:
    """``value`` is of one of ``kinds``; a JSON true or false is no number."""
    return isinstance(value, kinds) and (bool in kinds or not isinstance(value, bool))


def _fits(value: Any, fields: dict[str, _Kinds], holds: tuple[str, ...] = ()) -> bool:
    return (
        isinstance(value, dict)
        and all(name in value for name in holds)
        and all(_is(value[name], kinds) for name, kinds in fields.items() if name in value)
    )


def damaged_data(data: dict[str, Any]) -> list[str]:
    """The keys of ``data`` that are not of the shape their writer writes (:data:`_RECORDS`)."""
    damaged = [
        key
        for key, fields in _RECORDS.items()
        if key in data and not _fits(data[key], fields, _HOLDS.get(key, ()))
    ]
    for key, item in _LISTS.items():
        held = data.get(key, [])
        if not isinstance(held, list) or not all(
            _fits(one, item, tuple(item)) if isinstance(item, dict) else _is(one, item)
            for one in held
        ):
            damaged.append(key)
    damaged += [key for key in _NUMBERS if key in data and not _is(data[key], (int,))]
    trial, measured = data.get("trial"), data.get("measured")
    if "trial" not in damaged and isinstance(trial, dict):
        if ("landed_ms" in trial) != ("deadline_ms" in trial):  # written together
            damaged.append("trial")
    if "measured" not in damaged and isinstance(measured, dict):
        if measured.get("code") == "ended" and "day" not in measured:  # ended on its day
            damaged.append("measured")
    return damaged
