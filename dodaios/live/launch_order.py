"""A spoken request to start a coding agent, from final caption to tool receipt."""

from __future__ import annotations

import re
from contextvars import ContextVar
from dataclasses import dataclass, field

from dodaios.agentic_ide.dispatch_intent import is_coding_agent_inspection

# A missing provider delegation can be recovered only for an unambiguous order.
# Keep the requested object next to its verb. An agent in a report title or in
# "a list of agents" cannot authorize opening a new thread.
_PREFACE = (
    r"^[¿¡]?(?:(?:please|actually|instead|now|hey|okay|ok|bitte|jetzt|por favor)[,\s]+)*"
    r"(?:(?:(?:can|could|would|will) you|i(?:'d| would) like you to|i want you to|"
    r"(?:kannst|könntest|würdest) du|ich möchte(?: bitte)?(?: kurz)?,? dass du|"  # i18n-allow: spoken requests
    r"puedes|podrías|podes|poderias|poderia)[,\s]+)?"
    r"(?:(?:please|bitte|mal|por favor|mir)[,\s]+)*"
)
_VERB = re.compile(
    r"(?:start(?:e|en)?|launch|spawn|create|open|send(?: out)?|put|"
    r"erstelle?|öffne|schick(?:e|en)?|env[ií]\w*|manda\w*|"  # i18n-allow: spoken requests
    r"cr(?:e(?:a|ar)|i(?:a|ar|e))|lan[czç]\w*|inici\w*)\s+", re.IGNORECASE,
)
_SUBJECT = re.compile(
    r"(?P<modifiers>(?:[\w-]+[\s,]+){0,14}?)(?:agents?|agenten?|agentes?|threads?)\b",
    re.IGNORECASE,
)
_MODIFIERS = re.compile(
    r"\b(?:a|an|one|another|new|fresh|small|little|please|like|um+|uh+|erm|ähm?|"  # i18n-allow
    r"ein(?:en|e|em)?|neu(?:en|e|er|es)?|mal|mir|bitte|un[oa]?|um[a]?|nuev[oa]|nov[oa]|"
    r"coding|software|testing|test|research|documentation|docs|data analysis|"
    r"doku|recherche|teste|código)\b|,", re.IGNORECASE,
)
_AFTER_AGENT = re.compile(
    r"^(?:$|[,.!?:;…]|(?:to|for|that|who|on|with|and|please|"
    r"für|der|die|das|mit|los|zum|para|que|por)\b)", re.IGNORECASE,  # i18n-allow
)
_FINAL_VERBS = ("losschick", "los schick", "start", "erstell")
_OPENING = re.compile(_PREFACE, re.IGNORECASE)
_PREPARATION = re.compile(
    r"(?:open|bring up|pull up|navigate|go|switch|select|look|describe (?!how\b)|"
    r"öffne|geh|wechsle|abre|vai|muda)\b", re.IGNORECASE,  # i18n-allow
)
_CONJUNCTION = re.compile(
    r" (?:and(?: then)?|und(?: dann)?|y(?: luego)?|e(?: depois)?) ",
    re.IGNORECASE,
)
_CONDITIONAL = re.compile(
    r"\b(?:if|unless|only after|when i|once i|not yet|hold off|falls|wenn|erst nach|"  # i18n-allow
    r"si|solo después|se|só depois|ainda não)\b|"
    r"(?:[,.!?]\s*| \bbut )(?:no\b|don't|do not|never mind|nein\b|doch nicht|não\b)",  # i18n-allow
    re.IGNORECASE,
)
_WITHDRAW = re.compile(
    _PREFACE + r"(?:(?:no|nein|não)[,\s]+)?(?:"
    r"never\s?mind|scratch that|forget (?:it|that)|hold off|lass das|vergiss (?:es|das)|"
    r"esquece (?:isso|isto)|olvida eso|don't (?:launch|start|create)|"
    r"do not (?:launch|start|create)|nicht starten|não (?:inicies|lances|cries)|"  # i18n-allow
    r"(?:cancel|stop|stopp?|wart[e]?|wait|brich|cancel[ae]\w*|para)"
    r"(?:\s+(?:(?:the|that|this|den|die|o|a|el|la)\s+)?"  # i18n-allow
    r"(?:agent(?:en)?|launch|request|start|auftrag|pedido|tarea|agente|it|that)\b|"
    r"\s*(?:$|[.,!?])))", re.IGNORECASE,
)  # i18n-allow: spoken cancellation
_ADDITIVE = re.compile(
    r"\b(?:while|meanwhile|in the meantime|also|as well|besides|"
    r"während\w*|in der zwischenzeit|nebenbei|außerdem|zusätzlich|parallel|"  # i18n-allow
    r"mientras|también|entretanto|enquanto|também)\b", re.IGNORECASE,
)
_STATUS = re.compile(
    r"\b(?:status|progress|working on|doing|busy|idle|running|up to|stand|wie weit|"
    r"woran|fortschritt|estado|progreso|haciendo|progresso|andamento|como estão)\b",
    re.IGNORECASE,
)  # i18n-allow: spoken status questions
_AGENT_GROUP = re.compile(r"\b(?:agents|agenten|agentes|threads|panes)\b", re.IGNORECASE)
_ASKS_FOR_STATUS = re.compile(
    r"\b(?:what|which|who|how|are|is|check|tell me|give me|show me|"
    r"wie|welche|was|woran|zeig|sag|qué|cómo|dime|diz|como|quais|quem)\b", re.IGNORECASE,
)
_REPLACE = re.compile(
    r"\b(?:instead|rather than|stattdessen|anstatt|lieber|en vez|en lugar|em vez|ao invés)\b",
    re.IGNORECASE,
)


def _spoken_runner(modifier: str, words: str, action: str, tail: str) -> bool:
    from dodaios.agentic_ide.intent import canonical_agent

    if canonical_agent(modifier) is not None:
        return True
    # A runner name can be repeated or misheard. A request to spawn an agent
    # with a task still reaches reasoning, which resolves the selection.
    if action != "spawn" or not re.match(r"(?:a|an|one|another)\b", words, re.I):
        return False
    if not re.match(r"(?:to|that|who|which)\s", tail.lstrip(" ,–—-"), re.I):
        return False
    if re.search(r"\b(?:of|about|for|with|that|the|without|than|or|not|from)\b", modifier, re.I):
        return False
    names = modifier.split()
    return any(word[0].isupper() for word in names) and sum(
        word.islower() and len(word) > 1 for word in names
    ) <= 1


def _launch_clause(clause: str) -> bool:
    action = _VERB.match(clause)
    target = clause[action.end():] if action else clause
    subject = _SUBJECT.match(target)
    if not subject:
        return False
    tail = target[subject.end():].lstrip()
    if not action and not tail.casefold().startswith(_FINAL_VERBS):
        return False
    if action and not _AFTER_AGENT.match(tail):
        return False
    if action and action[0].strip().lower() == "put" and not tail.lower().startswith("on "):
        return False
    modifier = " ".join(_MODIFIERS.sub(" ", subject["modifiers"]).split())
    if (not action and clause.casefold().startswith("einen ")
            and tail.casefold().rstrip(".!") in {"startest", "starten", "starten sollst"}
            and 1 <= len(modifier.split()) <= 3
            and all(part[0].isupper() for part in modifier.split())):
        return True
    if not modifier:
        return True
    return _spoken_runner(modifier, target, action[0].strip().lower() if action else "", tail)


def requests_launch(text: str) -> bool:
    text = " ".join(text.replace("’", "'").split())
    if _CONDITIONAL.search(text) or re.search(r'["“”«»]', text) or withdraws_launch(text):
        return False
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        order = _OPENING.sub("", sentence, count=1)
        if _launch_clause(order):
            return True
        # A preparatory action and a launch can be one request. An explanation
        # or quotation about how to perform those actions is still conversation.
        if _PREPARATION.match(order) and any(
            _launch_clause(part) for part in _CONJUNCTION.split(order)[1:]
        ):
            return True
    return False


def withdraws_launch(text: str) -> bool:
    text = text.replace("’", "'").strip()
    last = re.split(r"(?<=[.!?])\s+", text)[-1]
    if _WITHDRAW.match(last):
        return True
    return bool(_WITHDRAW.match(text) and not _launch_clause(_OPENING.sub("", last, count=1)))


def replaces_launch(text: str) -> bool:
    return bool(_REPLACE.search(text) or re.match(
        r"^\s*(?:actually|i meant|ich meinte|mejor dicho|quer dizer)\b", text, re.IGNORECASE,
    ))


def is_additive_request(text: str) -> bool:
    return bool(_ADDITIVE.search(text) and not (replaces_launch(text) or withdraws_launch(text)))


def is_status_aside(text: str) -> bool:
    if not _AGENT_GROUP.search(text) or replaces_launch(text) or withdraws_launch(text):
        return False
    if _STATUS.search(text) and _ASKS_FOR_STATUS.search(text):
        return True
    return bool(_ADDITIVE.search(text) and is_coding_agent_inspection(text))


@dataclass(slots=True)
class LaunchOrder:
    segment: str
    text: str
    owner: str = ""
    receipt: dict | None = None
    creates: dict[str, dict] = field(default_factory=dict)
    finished: bool = False
    creating: bool = False
    replan: bool = False

    def needs_new_plan(self, final: str) -> bool:
        """A spelling/punctuation final is the same order. A changed brief is not."""
        before = re.findall(r"\w+", self.text.casefold())
        after = re.findall(r"\w+", final.casefold())
        return bool(self.owner and not self.finished and not self.creating and before != after)

    def created_ids(self) -> set[str]:
        receipt = self.receipt or {}
        output = receipt.get("output")
        if (receipt.get("verified") is False or not isinstance(output, dict)
                or output.get("status") not in {"created", "opened"}):
            return set()
        rows = output.get("agents")
        agents = [output, *(rows if isinstance(rows, list) else [])]
        return {agent["terminal_id"] for agent in agents if isinstance(agent, dict)
                and isinstance(agent.get("terminal_id"), str) and agent["terminal_id"]}

    def required_reply(self, language: str) -> str | None:
        """Supply a localized receipt when the speaker cannot claim that work started."""
        from dodaios.i18n.catalog import t

        if not self.text and self.receipt is None:
            return None
        receipt = self.receipt or {}
        output = receipt.get("output") or {}
        created = self.created_ids()
        if created and isinstance(output, dict):
            deliveries = output.get("deliveries")
            deliveries = deliveries if isinstance(deliveries, list) else []
            accepted = {
                delivery.get("terminal_id") or _target_id(delivery)
                for delivery in deliveries if isinstance(delivery, dict)
                and delivery.get("status") == "accepted" and not delivery.get("queued")
                and delivery.get("submitted") is not False
            }
            if receipt.get("success") and created <= accepted:
                return None
            return t("speech.launch_delivery_unconfirmed" if deliveries
                     else "speech.launch_created", language)
        if receipt.get("confirmation_required"):
            return t("speech.launch_confirm", language)
        if isinstance(output, dict) and output.get("status") == "needs_clarification":
            return t("speech.launch_clarify", language)
        return t("speech.launch_unconfirmed", language)


def _target_id(delivery: dict) -> str:
    target = delivery.get("target")
    return str(target.get("terminal_id") or "") if isinstance(target, dict) else ""


# The side question and the launch can both be inside the gateway at once.
# Only the launch's own create receives the caption that authorized it.
workspace_order: ContextVar[tuple[str, str]] = ContextVar("live_workspace_order", default=("", ""))


def spoken_agent_status(result: dict, language: str) -> str:
    """Render only workspace states in the fresh status receipt."""
    from dodaios.i18n.catalog import t

    board = result.get("coding_agents")
    if not result.get("success") or not isinstance(board, dict) or not isinstance(
        board.get("counts"), dict
    ):
        return t("speech.agent_status_unavailable", language)
    lines = _agent_state_lines(board, language)
    counts = board.get("counts") or {}
    if not lines:
        state = "needs_help"
        if counts.get("needs_input") and not counts.get("needs_attention"):
            state = "needs_input"
        elif counts.get("needs_attention") and not counts.get("needs_input"):
            state = "needs_attention"
        lines.extend(t("speech.agent_state." + state, language, name=name)
                     for name in board.get("needs_you") or [] if isinstance(name, str))
    if not lines and any(counts.values()):
        return t("speech.agent_status_counts", language, busy=counts.get("busy", 0),
                 waiting=counts.get("needs_input", 0), attention=counts.get("needs_attention", 0),
                 idle=counts.get("idle", 0) + counts.get("empty", 0))
    return " ".join(lines) or t("speech.agent_status_empty", language)


def _agent_state_lines(board: dict, language: str) -> list[str]:
    from dodaios.i18n.catalog import t

    rows = list(board.get("threads") or [])
    for workspace in board.get("workspaces") or []:
        if isinstance(workspace, dict):
            rows.extend(workspace.get("agents") or [])
    states = {"busy", "needs_input", "idle", "needs_attention", "empty"}
    return [t("speech.agent_state." + row["state"], language, name=row["name"])
            for row in rows if isinstance(row, dict) and row.get("name")
            and row.get("state") in states]
