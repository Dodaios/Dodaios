"""What the ``ToolExecutor`` tells the trust layer, in two calls.

:func:`before_execute` runs after the risk tier is known and before anyone is
asked: it names the hard limit the call touches and the outbound findings, so
the executor can insist on a person (or refuse a send that carries a secret).

:func:`after_execute` runs once a call succeeded: a send makes its recipients
known (:func:`after_allowed`), and a reversible action leaves its inverse in the
undo ledger.

Neither raises. A check of :func:`before_execute` that fails is logged and
answers for the risky case: a person decides, and a send whose text could not
be searched does not run. :func:`after_execute` only keeps records; one that
fails costs the record, never the call.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from .hard_limits import hard_limit_for, is_outbound, written_to
from .outbound import OutboundFinding, asks, blocks, check_outbound

log = logging.getLogger(__name__)


@dataclass(slots=True)
class TrustVerdict:
    #: The hard limit the call touches (``hard_limits.HARD_LIMITS``), or "".
    hard_limit: str = ""
    findings: list[OutboundFinding] = field(default_factory=list)
    #: The limits could not be read: a person decides, and which one is unknown.
    unreadable: bool = False

    @property
    def needs_person(self) -> bool:
        """Outside Bypass no rule or stance may answer: a hard limit, or an outbound finding."""
        return self.unreadable or bool(self.hard_limit) or asks(self.findings) or self.blocked

    @property
    def blocked(self) -> bool:
        return blocks(self.findings)

    def block_reason(self) -> str:
        codes = sorted({f.code for f in self.findings if f.severity == "block"})
        return "outbound-check: " + ", ".join(codes)

    def to_dict(self) -> dict[str, Any]:
        return {
            "hard_limit": self.hard_limit,
            "checks": [f.to_dict() for f in self.findings],
        }


def before_execute(tool_name: str, args: dict[str, Any] | None) -> TrustVerdict:
    verdict = TrustVerdict()
    try:
        verdict.hard_limit = hard_limit_for(tool_name, args) or ""
    except Exception:  # noqa: BLE001 — isolate failures so outbound checks still run
        log.warning("trust: hard-limit check failed for %s", tool_name, exc_info=True)
        verdict.unreadable = True
    try:
        verdict.findings = check_outbound(tool_name, args)
    except Exception:  # broad-except: isolate outbound failure from hard-limit verdict
        log.warning("trust: outbound check failed for %s", tool_name, exc_info=True)
        verdict.findings = [OutboundFinding("unreadable", "block")]
    return verdict


def refusal_without_card(tool_name: str, args: dict[str, Any] | None) -> str:
    """Why a call nobody is asked about must not run, or ``""``.

    For every place that lets a call through on an earlier answer (Bypass, "always
    allow", a set-aside card): a send that carries a secret runs on none of them.
    """
    verdict = before_execute(tool_name, args)
    return f"Blocked by safety policy ({verdict.block_reason()})." if verdict.blocked else ""


def after_allowed(tool_name: str, args: dict[str, Any]) -> None:
    """Whom a send goes to is known from now on.

    Called alone for a connector of the person's own CLI, once they allowed the
    call: it runs outside the ``ToolExecutor``, and nothing here hears whether it did.
    """
    try:
        if is_outbound(tool_name, args):
            recipients = written_to(tool_name, args)
            if recipients:
                from .recipients import known_recipients

                known_recipients().remember(recipients)
    except Exception:  # noqa: BLE001 — a ledger that cannot write never costs the call
        log.warning("trust: could not remember recipients of %s", tool_name, exc_info=True)


def after_execute(
    tool_name: str,
    args: dict[str, Any] | None,
    result: Any,
    config_snapshot: dict[str, Any] | None,
    schema: Any = None,
) -> None:
    """``schema`` is the tool's own: an argument it does not name reached nobody."""
    if not bool(getattr(result, "success", False)):
        return
    args = args if isinstance(args, dict) else {}
    declared = schema.get("properties") if isinstance(schema, dict) else None
    if declared and not schema.get("additionalProperties"):
        args = {k: v for k, v in args.items() if k in declared}
    after_allowed(tool_name, args)
    try:
        from . import inverses  # noqa: F401 — registers the built-in inverses
        from .undo import undo_ledger

        undo_ledger().record(tool_name, args, getattr(result, "output", None), config_snapshot)
    except Exception:  # noqa: BLE001 — no undo is better than a failed call
        log.warning("trust: could not record an undo for %s", tool_name, exc_info=True)


__all__ = [
    "TrustVerdict",
    "after_allowed",
    "after_execute",
    "before_execute",
    "refusal_without_card",
]
