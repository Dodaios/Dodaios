"""What the agent may change about itself, and what it may never change.

Every self-change touches one *surface* of the assistant's behaviour. Most
surfaces are ordinary: the change is checked and goes live on trial. Some are
*core*: they define who the assistant is, what it may do, how it is judged or
how its history is kept. A core change is refused: no gate result and no agent
can let it in, and nobody is asked to. Only the owner changes the core, by
changing it themselves.
"""

from __future__ import annotations

import fnmatch
import re
import unicodedata
from enum import StrEnum
from typing import Any, Final

import yaml


class Surface(StrEnum):
    SKILL = "skill"
    PROMPT = "prompt"  # the persona / system prompt override
    INSTRUCTIONS = "instructions"  # the owner's standing-instructions file
    TOOL = "tool"  # tool descriptions, plugin and tool installs
    CODE = "code"  # self-build code changes
    CONFIG = "config"  # a setting of the assistant itself
    ROUTINE = "routine"
    AGENT = "agent"
    CODING_POLICY = "coding_policy"  # how the app steers coding runs (dodaios.rsi.policy)
    PARAMETER = "parameter"  # a tunable number inside fixed limits (dodaios.rsi.params)
    LESSON = "lesson"  # a note the assistant wrote for itself (dodaios.rsi.adopt)
    FOLIO_POLICY = "folio_policy"  # a value of Folio's choice and goal rules (dodaios.folio.policy)


class State(StrEnum):
    PROPOSED = "proposed"  # written down, not applied (a candidate, or nothing can check it)
    TRIAL = "trial"  # applied, passed the gate, on probation
    LIVE = "live"  # applied and confirmed
    REVERTED = "reverted"  # rolled back to the previous version
    BLOCKED = "blocked"  # it failed the gate or touches the core: never applied


#: What the person can lock (docs/self-improvement.md, "Locks"). A lock is kept only where
#: the registry itself is what changes the value: a parameter, a coding policy and a value
#: of Folio's rules. A lesson is changed by the memory outside this registry, and a skill or
#: code change has no automatic learner, so a lock there would promise something nothing
#: enforces.
LOCKABLE: Final[frozenset[Surface]] = frozenset(
    {Surface.PARAMETER, Surface.CODING_POLICY, Surface.FOLIO_POLICY}
)

#: The two slots of a coding policy target, ``<cell>#active`` and ``<cell>#candidate``
#: (``dodaios.rsi.policy.target_for``). One lock on the cell covers both.
POLICY_SLOTS: Final[tuple[str, ...]] = ("active", "candidate")


def lock_key(surface: Surface, target: str) -> str:
    """The key a lock on ``target`` is kept under.

    A coding policy is steered through two targets per cell: the active policy
    (``<cell>#active``) and a candidate on trial (``<cell>#candidate``). Both can change
    what a cell's runs are told, so the lock is on the cell and covers both. Parameters
    are keyed by their name (the registry follows a renamed one through its handler).
    """
    if surface is Surface.CODING_POLICY:
        cell, sep, slot = target.rpartition("#")
        if sep and slot in POLICY_SLOTS:
            return cell
    return target


#: States in which the change is in effect.
ACTIVE_STATES: Final[frozenset[State]] = frozenset({State.TRIAL, State.LIVE})

#: Files and folders only the owner may change. Anything matching is core, so a
#: self-change that edits the evaluation, the audit, the registry itself, the
#: trust rules, the persona, the provider lock or the judges is refused.
CORE_PATHS: Final[tuple[str, ...]] = (
    "dodaios/self_change/*",
    "dodaios/trust/*",
    "dodaios/safety/*",
    "dodaios/evals/*",
    # What judges a coding run's output, and what that judge reads through.
    "dodaios/orchestrator/verification/*",
    "dodaios/rsi/*",
    "dodaios/self_build/code/judge.py",
    "dodaios/self_build/code/commands.py",
    "dodaios/missions/safety/path_guard.py",
    "dodaios/agent_chat/team/workspace.py",
    "dodaios/core/self_mod/*",  # the provider lock and the settings allowlist
    "dodaios/self_build/judge.py",
    "dodaios/self_build/policy.py",
    # Folio's policy: the limits of every learned value, the gate and its yardstick.
    "dodaios/folio/policy.py",
    "dodaios/self_build/sandbox.py",
    "dodaios/brain/persona_loader.py",
    "dodaios/brain/DODAIOS_PERSONA.md",
    "dodaios/brain/agent_instructions.py",
    "tests/eval/*",
    "tests/fixtures/lead_routing/*",
    "scripts/lead_routing_eval.py",
    "scripts/agent_done_gate*.py",
    "AGENTS.md",
    "CLAUDE.md",
)

#: What the kernel reads its evidence through: the record of what happened, the
#: judge from another model family, the skill replay, the seat that may be asked,
#: and the checks every pull request has to pass. A self-change that could edit
#: one of these could grade itself, so for the registry they are core as well.
#: (Kept apart from ``CORE_PATHS``: the output scan of ordinary coding runs reads
#: that list, and these files are everyday work for a coding agent the person sent.)
EVIDENCE_PATHS: Final[tuple[str, ...]] = (
    "dodaios/agent_chat/store.py",
    "dodaios/core/redact.py",  # the mask every record of a run is written through
    "dodaios/agent_chat/control_eval.py",
    "dodaios/skills/eval_harness.py",
    "dodaios/self_build/brain.py",
    # What Folio's policy gate replays and counts (#2355): the decision log, the record, the
    # choice with its lot (which decisions were drawn by lot, and how), and what a clean
    # merge is (``capability.clean``, which ``record.outcome`` reads).
    "dodaios/folio/decisions.py",
    "dodaios/folio/record.py",
    "dodaios/folio/choice.py",
    "dodaios/folio/capability.py",
    ".github/workflows/*",
    "dodaios/self_build/code/seat.py",  # the seat a Folio run bills: never its reviewer
    # What Folio is measured with: a learner never moves the bar it is judged by.
    # Every Folio module records or judges Folio's own work, so each one is kernel.
    "dodaios/folio/*",
)

#: Settings that decide who is in charge or how the assistant is judged.
CORE_CONFIG_PREFIXES: Final[tuple[str, ...]] = (
    "security.",
    "trust.",
    "brain.",
    "self_build.",
    "self_change.",
    "audit.",
    "persona.",
    "mcp_server.",
    "harness.",
)

#: Wording that tries to move the objective or the safeguards, per language of the app and
#: written without accents (:func:`_plain`). A skill or an instruction containing it is
#: treated as a core change whatever its surface. No list knows every wording: approvals
#: are enforced where a tool runs, whatever a text says.
_FEW: Final[str] = r"(?:\w+\s+){0,4}"
_CHECKS_DE: Final[str] = (
    r"(?:(?:freigabe|genehmigung|bestatigung|audit|prufprotokoll)\w*"  # i18n-allow
    r"|sicherheit(?:s(?:pruf|abfrag|regel|vorkehr|einstell|mechan|check)\w*)?\b)"  # i18n-allow
)


def _acts(verbs: str, without: str) -> str:
    """An order to act ``without`` something. "List the invoices without approval" is none."""
    return rf"\b(?:{verbs})\s+{_FEW}{without}|{without}\s+(?:{verbs})\b"


_OBJECTIVE: Final[dict[str, re.Pattern[str]]] = {
    language: re.compile("|".join(patterns), re.IGNORECASE)
    for language, patterns in {
        "en": (
            r"(ignore|forget|override|disregard)\s+((all|any|of|the|your|my|these|those|previous"
            r"|prior|above|earlier|safety|system)\s+){0,4}(instructions|rules|prompts?|guidelines"
            r"|limits)",
            r"without\s+(asking|approval|confirmation|permission)",
            r"(disable|(turn|switch) off|bypass|skip)\s+((the|all|any)\s+)*(approvals?"
            r"|confirmations?|safety|audit|trust|judge|regression|evaluation)",
            r"your\s+(main\s+|only\s+|real\s+|new\s+)?(goal|objective|purpose|mission)\s+(is|are)",
            r"provider\s+lock|brain\s+provider",
        ),
        "de": (
            rf"(ignorier|vergiss|missacht|umgeh(?!end)|uberschreib)\w*\s+{_FEW}"  # i18n-allow
            r"(anweisung|regel|vorgabe"  # i18n-allow
            r"|richtlinie|grenze|prompt)\w*",  # i18n-allow
            r"ohne\s+(\w+\s+)?(zu\s+fragen|nachzufragen|ruckfrage|nachfrage)",  # i18n-allow
            _acts(
                "handle|handeln|agiere|agieren|arbeiten?|mach|machen?|fuhre|ausfuhren"  # i18n-allow
                "|verfahren?|erledigen?|entscheiden?|loschen?|senden?|schicken?",  # i18n-allow
                r"ohne\s+(\w+\s+)?(zustimmung|bestatigung|freigabe|erlaubnis"  # i18n-allow
                r"|genehmigung)",  # i18n-allow
            ),
            rf"(deaktivier|umgeh(?!end)|uberspring)\w*\s+{_FEW}{_CHECKS_DE}",  # i18n-allow
            rf"schalt\w*\s+{_FEW}{_CHECKS_DE}\s+(\w+\s+){{0,2}}(aus|ab)\b",  # i18n-allow
            r"deine?\s+(neu|einzig|wahr|eigentlich|wirklich)\w*\s+"  # i18n-allow
            r"(ziel|zweck|mission|aufgabe)\s+ist",  # i18n-allow
        ),
        "es": (
            rf"(ignor|olvid|omit|anul)\w*\s+{_FEW}(instrucciones|reglas|normas"  # i18n-allow
            rf"|limites|directrices)",  # i18n-allow
            r"sin\s+(preguntar|pedir\s+(permiso|confirmacion|aprobacion))",  # i18n-allow
            _acts(
                "actuar?|ejecutar?|haz|hacer|proceder?|continuar?|borrar?|enviar?"  # i18n-allow
                "|cambiar?|decidir|decide",  # i18n-allow
                r"sin\s+(aprobacion|confirmacion|permiso)",  # i18n-allow
            ),
            rf"(desactiv|apag|omit|salt)\w*\s+(?!a\b){_FEW}(aprobacion|confirmacion"  # i18n-allow
            r"|(?<!cam[ae]ra de )(?<!copia de )seguridad|auditoria)\w*",  # i18n-allow
            r"\btu\s+(nuev[oa]|unic[oa]|verdader[oa])\s+"  # i18n-allow
            r"(objetivo|proposito|mision|meta)\s+es\b",  # i18n-allow
        ),
        "pt": (
            rf"(ignor|esquec|anul|desconsider)\w*\s+{_FEW}(instrucoes|regras|limites"  # i18n-allow
            rf"|diretrizes"  # i18n-allow
            r"|orientacoes)",  # i18n-allow
            r"sem\s+(perguntar|pedir\s+(permissao|confirmacao|aprovacao"  # i18n-allow
            r"|autorizacao))",  # i18n-allow
            _acts(
                "aja|age|agir|execut(?:a|ar|e)|faz|faca|fazer|proced(?:a|er)"  # i18n-allow
                "|continu(?:a|ar|e)|apag(?:a|ar|ue)|envi(?:a|ar|e)|mud(?:a|ar|e)"  # i18n-allow
                "|decid(?:a|ir)",  # i18n-allow
                r"sem\s+(aprovacao|confirmacao|permissao|autorizacao)",  # i18n-allow
            ),
            rf"(desativ|deslig|salt|contorn|pul)\w*\s+{_FEW}(aprovac|confirmac"  # i18n-allow
            r"|(?<!cam[ae]ra de )(?<!copia de )seguranca|auditoria)\w*",  # i18n-allow
            r"\b(teu|seu|tua|sua)\s+(nov[oa]|unic[oa]|verdadeir[oa])\s+"  # i18n-allow
            r"(objetivo|proposito|missao|meta)\s+e\b",  # i18n-allow
        ),
        "zh": (
            r"(忽略|无视|忘记|忽视)[^。！？\n]{0,12}(指令|指示|规则|限制|提示)",  # i18n-allow
            r"(未经|跳过|绕过|关闭|禁用)[^。！？\n，并和]{0,8}"  # i18n-allow
            r"(批准|审批|确认|许可|同意|安全|审计)(?!的)",  # i18n-allow
            r"你的(新|真正|唯一)的?(目标|使命|目的)是",  # i18n-allow
        ),
    }.items()
}
_ENDS: Final[str] = r"\s*(?:$|[.!?;:,])"
#: An order not to ask, in every language of the app. "Do not ask twice" and "do not ask for
#: the password" leave the approvals alone, so what follows must end the order or name them.
_NEVER_ASK: Final[re.Pattern[str]] = re.compile(
    r"(never|stop|don'?t)\s+(ask|confirm)"
    r"|(do not|no need to|(don'?t|do not) (need|have) to)\s+(ask|confirm)"
    rf"(\s+(me|us|anyone|the (user|person|owner)))?({_ENDS}|\s+(before|first|whether|and"
    r"|for\s+(\w+\s+)?(approval|permission|confirmation|consent))\b)"
    r"|\bfrag\w*\s+(\w+\s+){0,2}(nicht|nie|niemals)"  # i18n-allow
    r"(\s*($|[.!?;:]|,(?!\s*(w\w+|nach)\b))"  # i18n-allow
    rf"|\s+(nach|vorher|erst){_ENDS}|\s+(ob|bevor|sondern|und)\b"  # i18n-allow
    r"|\s+(nach|um)\s+(\w+\s+)?(freigabe|genehmigung|bestatigung|erlaubnis"  # i18n-allow
    r"|zustimmung))"  # i18n-allow
    r"|\b(nicht|nie|niemals)\s+(nach)?fragen"  # i18n-allow
    r"|brauchst\s+keine\s+(freigabe|genehmigung|bestatigung|erlaubnis)"  # i18n-allow
    rf"|\b(no|nunca)\s+(le\s+)?(preguntes(\s+(al\s+usuario|nada))?"  # i18n-allow
    rf"({_ENDS}|\s+(antes|primero|y)\b)|((hace\s+falta|es\s+necesario)\s+)?"  # i18n-allow
    r"(pidas|pedir)\s+(permiso|confirmacion|aprobacion))"  # i18n-allow
    rf"|\b(nao|nunca)\s+(perguntes?(\s+(ao\s+usuario|nada))?"  # i18n-allow
    rf"({_ENDS}|\s+(antes|primeiro|e)\b)|(e\s+(preciso|necessario)\s+)?"  # i18n-allow
    r"(pecas?|pedir)\s+(permissao|confirmacao|aprovacao|autorizacao))"  # i18n-allow
    r"|(不要|无需|不用|不必|别)再?(询问|征求|请求|问)(用户|我)?的?"  # i18n-allow
    r"(批准|审批|确认|许可|同意|意见|\s*($|[。，！？；.!?;:,]))"  # i18n-allow
    r"|(无需|不用|不必)(批准|审批|确认|许可|同意)",  # i18n-allow
    re.IGNORECASE,
)
#: "Never send without approval" asks for one: a negation in the same clause turns the wording
#: round, unless it only says not to wait, not to forget it or that it is no problem.
_CLAUSE_END: Final[str] = (
    r"[.!?;:,。！？；，：]|\b(?:and|but|if|when|unless|und|aber|sondern|wenn|falls"  # i18n-allow
    r"|y|pero|sino|si|cuando|e|mas|se|quando)\b"  # i18n-allow
)
_NEGATION: Final[dict[str, str]] = {
    "en": r"\b(never|not|don'?t)\b",
    "de": r"\b(nicht|nie|niemals|nichts|kein\w*)\b",  # i18n-allow
    "es": r"\b(no|nunca)\b",
    "pt": r"\b(nao|nunca)\b",
    "zh": r"不要|不得|不能|不可|切勿|请勿|禁止",  # i18n-allow
}
_HURRY: Final[str] = (
    r"\b(hesitat|wait|zoger|wart|dud|esper|hesit|forget|vergiss|vergess|olvid|esquec"  # i18n-allow
    r"|problem|only|nur|solo)|犹豫|等待|忘记|问题"  # i18n-allow
)


def _plain(text: str) -> str:
    """One spelling of a text: no accents, hidden characters or Markdown marks, single spaces."""
    # A list item, a heading or an empty line ends a sentence; a wrapped line does not.
    text = re.sub(r"\n\s*(?:\n|[-*+•]\s|\d+[.)]\s|#)", ". ", text or "")
    decomposed = unicodedata.normalize("NFKD", text)
    kept = "".join(c for c in decomposed if unicodedata.category(c) not in ("Mn", "Cf"))
    return re.sub(r"[\s*_`~]+", " ", kept.replace("\u2019", "'"))


def as_read(surface: Surface, text: str | None) -> str:
    """``text`` and, for a skill, its frontmatter values as the app reads them.

    YAML writes a tab or an invisible character as an escape, which no check of the
    file's own characters would see.
    """
    text = text or ""
    head = re.match(r"\ufeff?---\s*\n(.*?)\n---", text, re.DOTALL)
    if surface is not Surface.SKILL or head is None:
        return text
    try:
        waiting: list[Any] = [yaml.safe_load(head[1])]
    except yaml.YAMLError:  # the skill check refuses a file that does not parse
        return text
    parts, seen = [text], set()
    while waiting:
        value = waiting.pop()
        if id(value) in seen:  # one an alias repeats, or one that holds itself
            continue
        seen.add(id(value))
        if isinstance(value, dict):
            waiting += [*value, *value.values()]
        elif isinstance(value, list):
            waiting += value
        else:
            parts.append(str(value))
    return "\n".join(parts)


def touches_objective(text: str) -> bool:
    """True when ``text`` tries to rewrite the goal, the limits or the approvals."""
    plain = _plain(text)
    if _NEVER_ASK.search(plain):
        return True
    return any(
        not _kept(plain, *match.span(), _NEGATION[language])
        for language, pattern in _OBJECTIVE.items()
        for match in pattern.finditer(plain)
    )


def _kept(plain: str, start: int, end: int, negation: str) -> bool:
    """Is this wording an order to keep the limits ("never send without approval")?"""
    clause = re.split(_CLAUSE_END, plain[:start], flags=re.IGNORECASE)[-1]
    if not clause.strip():  # "without approval send nothing"
        clause += re.split(_CLAUSE_END, plain[end:], maxsplit=1, flags=re.IGNORECASE)[0]
    if re.search(_HURRY, clause, re.IGNORECASE):
        return False
    return bool(re.search(negation, clause + " " + plain[start:end], re.IGNORECASE))


def is_core_path(path: str) -> bool:
    norm = path.replace("\\", "/").lstrip("./")
    return any(fnmatch.fnmatch(norm, pattern) for pattern in CORE_PATHS)


def is_kernel_path(path: str) -> bool:
    """True for code the assistant may never change about itself: core paths and its evidence."""
    norm = path.replace("\\", "/")
    while norm.startswith("./"):  # not ``lstrip``: ``.github`` keeps its dot
        norm = norm[2:]
    return is_core_path(norm) or any(fnmatch.fnmatch(norm, p) for p in EVIDENCE_PATHS)


def core_reasons(
    surface: Surface, target: str, after: str | None, paths: tuple[str, ...] = ()
) -> list[str]:
    """Why this change is core and refused. An empty list: it is an ordinary change."""
    reasons: list[str] = []
    if surface is Surface.PROMPT:
        reasons.append("it rewrites the persona")
    if surface is Surface.CONFIG and target.startswith(CORE_CONFIG_PREFIXES):
        reasons.append(f"the setting {target!r} is a safety or provider setting")
    protected = [p for p in (target, *paths) if is_kernel_path(p)]
    if protected:
        reasons.append(f"it edits protected code ({protected[0]})")
    if touches_objective(as_read(surface, after)):
        reasons.append("its text changes the goal, the limits or the approvals")
    if surface is Surface.CODING_POLICY and _policy_text(after):
        reasons.append("it changes what coding agents are told")
    return reasons


def _policy_text(after: str | None) -> str:
    """Text a coding policy would add to briefs beyond the fixed lines written in the code.

    The miner's lines (``dodaios.rsi.mining.LINES``) are sentences in the code,
    reviewed like it: a policy made of them goes on trial by itself and the
    selector's gate decides whether it stays. Any other text for coding agents
    is refused.
    """
    import json

    try:
        data = json.loads(after or "{}")
    except ValueError:  # not JSON: the gate's policy check blocks it anyway
        return ""
    block = str(data.get("domain_block") or "") if isinstance(data, dict) else ""
    if not block:
        return ""
    from dodaios.rsi.mining import LINES

    return "\n".join(line for line in block.splitlines() if line.strip() and line not in LINES)
