"""How far an action can be taken back, and who started it.

Autonomy is chosen per action by two facts: how reversible the action is and
how much it can cost when it is wrong. The risk tier (safe / monitor / ask /
block) already carries the second. This module supplies the first and the
origin of the call, so the executor can apply one rule outside Bypass, where
nothing asks (``safety.bypass``):

* an action the owner started directly keeps today's behaviour (the tier and
  the owner's rules decide; nothing new is asked);
* an action that runs without the owner (a routine, an event trigger, a
  watchdog repair, an agent's own initiative) may run when it is
  **reversible**; a **recoverable** or **irreversible** one needs an approval
  unless the owner's whitelist or a standing rule already covers it.

Classes:

``reversible``    nothing changes, or an undo exists (a draft, a label, a
                  calendar entry the app can delete again, a saved memory).
``recoverable``   it can be put right with effort (a file written, a message
                  moved to the trash, an event changed).
``irreversible``  it cannot be taken back: a send, a payment, a post, a share,
                  a delete without a trash, a credential change.

A tool may declare ``reversibility`` or ``reversibility_for_args(args)``. For
a tool that did not, a table maps the app's own tools; a call that only reads
(by the tool's own declaration, or by the name a connected service gave it)
changes nothing; anything else is read from the effect class the origin record
already derives (ADR-0040).
"""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Final

from dodaios.core.chat_turn import current_chat_turn

from .command_look import is_look
from .origin import canonical, tool_effect

log = logging.getLogger(__name__)

REVERSIBILITY: Final[tuple[str, ...]] = ("reversible", "recoverable", "irreversible")

#: ``tool -> action -> class``; ``"*"`` covers a tool without actions or any
#: action not listed. Canonical tool names. The table speaks only for tools
#: whose actions are known; the rest fall back to the effect class.
_DECLARED: Final[dict[str, dict[str, str]]] = {
    "gmail": {
        "send_message": "irreversible",
        "reply": "irreversible",
        "forward": "irreversible",
        "delete_message": "irreversible",
        "trash_message": "recoverable",
        "modify_message": "reversible",
        "create_draft": "reversible",
        "*": "reversible",
    },
    "google_calendar": {
        "create_event": "reversible",
        "update_event": "recoverable",
        "delete_event": "recoverable",
        "respond_to_event": "irreversible",
        "*": "reversible",
    },
    "google_drive": {
        "create_file": "reversible",
        "create_folder": "reversible",
        "update_file": "recoverable",
        "share_file": "irreversible",
        "delete_file": "irreversible",
        "*": "reversible",
    },
    "slack": {"post_message": "irreversible", "*": "reversible"},
    "backtest": {"*": "reversible"},
    # Its other actions start or steer a coding agent.
    "coding_session": dict.fromkeys(
        ("agents", "projects", "threads", "read", "files"), "reversible"
    ),
    "remember": {"*": "reversible"},
    "memory_forget": {"*": "irreversible"},  # the memory and all its versions
    "search_web": {"*": "reversible"},
    "call_contact": {"*": "irreversible"},
    "society_browser": {"*": "recoverable"},
    "home_assistant": {
        "list_entities": "reversible",
        "get_state": "reversible",
        "*": "recoverable",
    },
    "vercel": {"*": "reversible"},  # it only lists
    # Music plays, stops and lands on a list; the next call takes it back.
    "spotify": {"*": "reversible"},
    "youtube_music": {"*": "reversible"},
    **dict.fromkeys(
        (
            # Dodaios' own pages, notes and records: they stay in the app, which keeps
            # an earlier version or lets the person change the entry.
            "clip", "contact_upsert", "create_artifact", "create_skill", "follow_thread",
            "living_page", "node", "project", "society_wiki_note", "update_profile",
            "watchdog_act", "whiteboard", "write_report",
            # A look at the screen, or the text of a skill.
            "run_skill", "screen_snapshot", "screenshot", "society_run_skill", "take_appshot",
            # Work handed to a teammate or a routine: every call it makes passes this gate.
            "delegate_to_agent", "society_invoke_routine",
        ),
        {"*": "reversible"},
    ),
}

#: What a worker with a shell of its own builds. Taken back easily, but a brief that an event
#: from outside can steer waits for the person.
_BUILT_BY_A_WORKER: Final[frozenset[str]] = frozenset({"create_artifact"})

#: The verbs a tool's name leads with when it only looks (``list_issues``, ``notion-search``,
#: ``searchJiraIssuesUsingJql``, ``maps_directions``), and the ones that never mean anything
#: else, for the app's own tools (``memory_search``, ``status``) and where a server says that
#: its tool is not read-only.
_LOOKS: Final[frozenset[str]] = frozenset(
    "list get read search find fetch lookup describe count show view directions forecast "
    "geocode query retrieve whoami".split()
)
_PLAIN_LOOKS: Final[frozenset[str]] = frozenset(
    "list get read search find lookup describe status recall".split()
)
#: Words that say it also changes something, wherever they stand (``get_or_create_label``).
_CHANGES: Final[frozenset[str]] = frozenset(
    "add apply approve archive assign buy cancel clear close complete copy create delete "
    "disable dismiss drop edit enable erase execute forward generate insert install invite mark "
    "modify move pay publish purge push put remove rename replace reset resolve restore revoke "
    "save send set share start stop submit subscribe toggle trash truncate unsubscribe update "
    "upload upsert wipe write".split()
)
#: Words that are a change as the verb (``merge_request``, ``join_waiting_list``) and a thing
#: that is looked at as the object (``list_merge_requests``, ``read_post``, ``get_commit``).
_CHANGE_OR_THING: Final[frozenset[str]] = frozenset(
    "append ban block book charge commit deploy follow import join leave make merge mute order "
    "post reply reserve run schedule sign store sync transfer trigger unfollow".split()
)
#: Look-only tools of well-known services whose names have none of the verbs above.
_LOOKS_BY_NAME: Final[frozenset[str]] = frozenset(
    "ask_question browser_snapshot browser_take_screenshot conversations_history "
    "conversations_replies convert_currency convert_time directory_tree firecrawl_extract "
    "firecrawl_map firecrawl_scrape git_diff git_diff_staged git_diff_unstaged git_log git_status "
    "maps_distance_matrix maps_elevation maps_place_details open_nodes perplexity_ask "
    "perplexity_reason perplexity_research resolve_library_id sequentialthinking stock_price "
    "suggest_time tavily_crawl tavily_extract tavily_map".split()
)
#: Looks of the app's own tools that no such verb names: ``tool -> actions``, ``""`` for a
#: tool without actions.
_OWN_LOOKS: Final[dict[str, str]] = {
    "coding_session": "agents files projects threads",
    "costs_summary": "",
    "spotify": "now_playing",
    "trace_explain": "",
    "youtube_music": "liked_songs now_playing playlist_tracks",
}
#: Arguments that say where a result is stored (``savePath``, ``output_dir``): the call then
#: writes there. A word of the second kind says so only with one of the third behind it, or with
#: a path as its value (``destination`` is also where a journey ends).
_STORES: Final[frozenset[str]] = frozenset({"save", "write"})
_TARGETS: Final[frozenset[str]] = frozenset(
    "dest destination download export local out output response".split()
)
_PLACES: Final[frozenset[str]] = frozenset(
    "bucket dataset dir directory file filename folder path table uri uris url".split()
)
#: What a service hands over as a file: any path on this machine beside it is where it goes.
_HANDED_OVER: Final[frozenset[str]] = frozenset("attachment attachments export screenshot".split())
#: What an argument like ``method`` says of a request that sends something.
_METHOD_CHANGES: Final[frozenset[str]] = _CHANGES | _CHANGE_OR_THING | {"patch"}
_LOCAL_PATH: Final[re.Pattern[str]] = re.compile(r"\s*(~|\.{0,2}[/\\]|[A-Za-z]:[/\\]|file:)")

#: Services and tools that take a statement of a database, and arguments that hold one.
_DATABASE: Final[re.Pattern[str]] = re.compile(
    r"sql|postgres|query_?language|big_?query|redshift|snowflake|clickhouse|mariadb|oracle|duckdb"
    r"|supabase|neo4j|databricks|cypher|(?<![a-z])(database|db|gql|graph|neon|table|warehouse)"
    r"(?![a-z])",
    re.IGNORECASE,
)
_STATEMENTS: Final[frozenset[str]] = frozenset("cypher gql graphql soql sql statement".split())
#: How a statement begins that looks, in SQL, Cypher and GraphQL.
_STATEMENT_LOOKS: Final[re.Pattern[str]] = re.compile(
    r"(\s|\(|--[^\n]*\n|/\*(?!M?!)[^*]*\*+([^/*][^*]*\*+)*/)*"
    r"((select|with|show|explain|describe|desc|values|from|match|optional|unwind|return|query"
    r"|fragment)\b|\{)",
    re.IGNORECASE | re.DOTALL,
)
#: What makes any statement more than a look: these words, a second statement behind it, a
#: comment that MySQL runs, a function whose own name says it changes something.
_STATEMENT_CHANGES: Final[re.Pattern[str]] = re.compile(
    r"\b(alter|attach|backup|call|copy|create|dbcc|delete|deny|detach|disable|do|drop|enable|exec"
    r"|execute|export|foreach|grant|import|insert|into|kill|load|lock|merge|mutation|pragma|purge"
    r"|put|reconfigure|refresh|reindex|remove|rename|replace(?!\s*\()|reset|restore|revoke|set"
    r"|shutdown|subscription|truncate|unload|update|upsert|vacuum"
    r"|(xp|sp)_\w+|dblink\w*|open(query|rowset|datasource)|(next|set)val)\b"
    r"|;\s*[^\s;]|/\*M?!",
    re.IGNORECASE,
)
#: Anchored on its left edge, so a long run of letters is read once.
_FUNCTION: Final[re.Pattern[str]] = re.compile(
    r"(?<![\w$])[^\WA-Za-z_]*([A-Za-z_$][\w$]*)\s*\("
)
_FUNCTION_CHANGES: Final[frozenset[str]] = _CHANGES | frozenset(
    "exec export import kill load lock post reload run schedule terminate unlink unschedule".split()
)
_PURE_FUNCTIONS: Final[frozenset[str]] = frozenset(
    "array_remove array_replace date_add datetime_add generate_array generate_date_array "
    "generate_series regexp_replace replace time_add timestamp_add".split()
)

#: Effect class (``origin.EFFECTS``) to reversibility, for tools nobody listed.
_FROM_EFFECT: Final[dict[str, str]] = {
    "read": "reversible",
    "modify": "recoverable",
    "outbound": "irreversible",
    "destructive": "irreversible",
    "spend": "irreversible",
}

#: Hard limits of the trust layer: none of these can be taken back.
_IRREVERSIBLE_LIMITS: Final[frozenset[str]] = frozenset(
    {"money", "credentials", "permanent_delete", "new_recipient"}
)


def _into_the_trash(args: dict[str, Any]) -> bool:
    """Gmail's ``TRASH`` and ``SPAM`` labels take a message out of the mailbox."""
    labels = args.get("add_labels")
    names = labels if isinstance(labels, (list, tuple)) else str(labels or "").split(",")
    return bool({"TRASH", "SPAM"} & {str(name).strip().upper() for name in names})


def _only_reads(tool: Any, args: dict[str, Any]) -> bool:
    """Whether this call looks and changes nothing, as far as that is declared."""
    from dodaios.core.tool_read_only import allows_read

    if allows_read(tool, args):
        return True
    describe = getattr(tool, "describe_args", None)
    if callable(describe):
        try:
            described = describe(args)
        except Exception as exc:  # broad-except: a tool's broken hook declares nothing
            log.warning("describe_args on %r raised %r", getattr(tool, "name", "?"), exc)
            described = None
        level = described.get("level") if isinstance(described, dict) else None
        shell = getattr(tool, "whitelist_command_arg", "")
        if level and shell:
            # A shell's level is an estimate for the card, not a proof (``command_impact``).
            command, windows = str(args.get(shell) or ""), sys.platform == "win32"
            # It rates a git line as read only when it runs it without the shell.
            return is_look(command, powershell=windows, passive_git=level == "read")
        if level == "read":
            # A custom API says so of every GET, and some services send on one.
            return not hasattr(tool, "custom_api_id") or _service_looks(tool, args)
    return bool(getattr(tool, "is_mcp_tool", False)) and _service_looks(tool, args)


def _words(name: str) -> list[str]:
    """``searchJiraIssues`` and ``notion-search`` as their words, lower case."""
    return re.findall(r"[a-z0-9]+", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower())


def _arguments(value: Any, key: str = "") -> Iterator[tuple[str, Any]]:
    """Every single value in a call's arguments, with the name it stands under."""
    if isinstance(value, dict):
        for name, inner in value.items():
            yield from _arguments(inner, str(name))
    elif isinstance(value, (list, tuple)):
        for inner in value:
            yield from _arguments(inner, key)
    else:
        yield key, value


def _service_looks(tool: Any, args: dict[str, Any]) -> bool:
    """Whether a connected service's tool only looks, as far as it says, its name agrees and
    its arguments ask for no more."""
    from dodaios.plugins.tool.connected_operations import OPERATIONS

    called = getattr(tool, "service_call", None)
    full = called(args) if callable(called) else str(getattr(tool, "name", "") or "")
    service, _, name = full.rpartition("/")
    own = next((entry for entry in OPERATIONS.get(service, ()) if entry.name == name), None)
    if own is not None and own.method == "GET":
        return True  # one of the app's own connectors: the request itself is known
    words = _words(name)
    given = list(_arguments(args))
    statement = _statement_looks(full, own is not None, given)
    if statement is False or any(_asks_for_more(key, value) for key, value in given):
        return False
    if _HANDED_OVER.intersection(words) and any(_LOCAL_PATH.match(str(v)) for _, v in given):
        return False
    changes = (_CHANGES | _CHANGE_OR_THING).intersection(words)
    says = getattr(tool, "says_read_only", None)
    if statement and changes <= {"execute", "run"}:
        return True  # what it runs is the statement, and that only looks
    if says and changes <= {"run"}:
        return True
    if says is False:
        # Some server kits write this on every tool nobody described, so it is no proof of a
        # change, but only the plainest name still counts beside it.
        return _named_for_a_look(words, _PLAIN_LOOKS)
    return "_".join(words) in _LOOKS_BY_NAME or _named_for_a_look(words, _LOOKS)


def _statement_looks(full: str, own: bool, given: list[tuple[str, Any]]) -> bool | None:
    """Whether the database statement among a call's arguments only looks: ``False`` when one
    may do more, ``None`` when there is none that can be told for sure."""
    name = full.rpartition("/")[2]
    words = _words(name)
    takes = bool(_STATEMENTS.intersection(words)) or (
        "query" in words and (own or words[-1] == "query" or bool(_DATABASE.search(name)))
    )
    database = own or bool(_DATABASE.search(full))
    looks = None
    for key, text in given:
        spoken = bool(_STATEMENTS.intersection(_words(key)))
        if not isinstance(text, str) or not (spoken or takes):
            continue
        if _statement_changes(text):
            return False
        if spoken or (database and key.lower() in ("query", "q")):
            if not _STATEMENT_LOOKS.match(text):
                return False
            looks = True
    return looks


def _asks_for_more(key: str, value: Any) -> bool:
    """Whether an argument makes a call write its result somewhere, or send instead of read."""
    words = set(_words(key))
    if words & {"method", "verb"} and _METHOD_CHANGES.intersection(_words(str(value))[:1]):
        return True
    if not value or not (words & (_STORES | _TARGETS)):
        return False
    return bool(words & (_STORES | _PLACES)) or bool(_LOCAL_PATH.match(str(value)))


def _statement_changes(text: str) -> bool:
    """Whether a database statement does more than look, as far as its words say."""
    if not re.search(r"[\\$\"`#]|--|/\*|'''|\bn?q'", text, re.IGNORECASE):
        text = re.sub(r"'[^']*'", "''", text)  # what is only compared with; no second reading
    if _STATEMENT_CHANGES.search(text):
        return True
    return any(
        _FUNCTION_CHANGES.intersection(_words(name))
        for name in _FUNCTION.findall(text)
        if name.lower() not in _PURE_FUNCTIONS
    )


def _named_for_a_look(words: list[str], looks: frozenset[str]) -> bool:
    """A name whose verb is a look: the first of ``looks``, behind at most two words that say
    whose or what (``brave_web_search``, ``pull_request_read``). A second verb behind an "and"
    has to be a look too."""
    at = next((i for i, word in enumerate(words[:3]) if word in looks), None)
    if at is None or _CHANGES.intersection(words) or _CHANGE_OR_THING.intersection(words[:at]):
        return False
    return not any(
        joint in ("and", "or", "then") and word not in looks
        for joint, word in zip(words[at:], words[at + 1 :], strict=False)
    )


def only_looks(tool: Any, args: dict[str, Any], *, own_tools: bool = False) -> bool:
    """Whether a call is a look, for a run that may do nothing else (:data:`LOOK_ONLY`).

    Stricter than ``reversible``: a draft, a calendar entry or a saved note can be taken back
    and is still a change. The verb counts only where the tool's schema has one. With
    ``own_tools`` no tool of a connected service counts (:data:`OWN_TOOLS`).
    """
    connected = getattr(tool, "is_mcp_tool", False) or hasattr(tool, "custom_api_id")
    if not (connected and own_tools) and _only_reads(tool, args):
        return True
    if connected:
        return False
    properties = (getattr(tool, "schema", None) or {}).get("properties") or {}
    verb = next((key for key in ("action", "operation") if key in properties), "")
    name = canonical(str(getattr(tool, "name", "") or ""))
    word = canonical(str(args.get(verb) or "")) if verb else name
    own = _OWN_LOOKS.get(name)
    if own is not None and (word in own.split() if verb else not own):
        return True
    return _named_for_a_look(word.split("_"), _PLAIN_LOOKS)


def reversibility_of(
    tool: Any,
    args: dict[str, Any],
    *,
    tier: str = "",
    hard_limit: str = "",
) -> str:
    """The reversibility class of this call: one of :data:`REVERSIBILITY`.

    Never raises. A call nobody can classify is ``reversible`` when its tier is
    ``safe`` (a tool that already says it is harmless) and ``recoverable``
    otherwise: unknown never reads as the most permissive class for a tool that
    can change something.
    """
    args = args if isinstance(args, dict) else {}
    hook = getattr(tool, "reversibility_for_args", None)
    if callable(hook):
        try:
            answer = hook(args)
        except Exception as exc:  # noqa: BLE001 — a broken hook means "undeclared"
            log.warning("reversibility_for_args on %r raised %r", getattr(tool, "name", "?"), exc)
            answer = None
        if answer in REVERSIBILITY:
            return str(answer)
    declared = getattr(tool, "reversibility", None)
    if declared in REVERSIBILITY:
        return str(declared)
    if hard_limit in _IRREVERSIBLE_LIMITS:
        return "irreversible"
    name = canonical(str(getattr(tool, "name", "") or ""))
    if name in _BUILT_BY_A_WORKER and unattended_origin(None) == "trigger":
        return "recoverable"
    table = _DECLARED.get(name)
    if table is not None:
        action = str(args.get("action") or "").strip()
        if action == "modify_message" and _into_the_trash(args):
            action = "trash_message"
        found = table.get(action) or table.get("*")
        if found:
            return found
    if _only_reads(tool, args):
        return "reversible"
    effect = tool_effect(tool, args)
    if effect in _FROM_EFFECT:
        return _FROM_EFFECT[effect]
    return "reversible" if tier == "safe" else "recoverable"


# ------------------------------------------------------------------- origin

#: Origins that run without the owner. Declared by the calling layer.
UNATTENDED_ORIGINS: Final[frozenset[str]] = frozenset({"routine", "trigger", "watchdog", "agent"})
#: ``config_snapshot`` key a layer uses to declare the origin of its calls.
AUTONOMY_ORIGIN_KEY: Final[str] = "autonomy_origin"
#: A ref of :func:`autonomy_origin`: the owner told this work, in their own words, to make
#: changes itself (a standing task at the level ``act``). It covers everything but a hard limit.
OWNER_MANDATE: Final[str] = "owner_mandate"
#: Another one: this run may only look (a preparation, a ritual's gathering), so whatever is
#: not a look needs an approval, reversible or not, and no rule covers it.
LOOK_ONLY: Final[str] = "look_only"
#: Its value in a routine the app built itself: nobody ordered that one, and nothing says for
#: sure which tools of a connected service only read, so none of them counts as a look.
OWN_TOOLS: Final[str] = "own_tools"

#: The kind, its refs, and the chat turn that was running when the block began.
_origin_var: ContextVar[tuple[str, dict[str, str], Any]] = ContextVar(
    "dodaios.autonomy_origin", default=("", {}, None)
)


@contextmanager
def autonomy_origin(kind: str, **refs: str):
    """Mark every tool call made inside this block (and the tasks it starts).

    For layers that start a whole agent turn, where the tool context is built
    further down: the routine runner wraps its ``send`` in this. ``refs`` are
    the stop-hold references of the work (``task_id``, ``agent_id``,
    ``trigger_id``, ``job_id``, ``session_id``).
    """
    if kind not in UNATTENDED_ORIGINS:
        raise ValueError(f"unknown autonomy origin: {kind!r}")
    token = _origin_var.set(
        (kind, {k: str(v) for k, v in refs.items() if v}, current_chat_turn.get())
    )
    try:
        yield
    finally:
        _origin_var.reset(token)


def _enclosing() -> tuple[str, dict[str, str]]:
    """The enclosing block's kind and refs; empty in a turn the owner typed since.

    A service that was first started inside a block keeps its context for good, and a later
    message of the owner may pass through it.
    """
    kind, refs, began_in = _origin_var.get()
    turn = current_chat_turn.get()
    if turn is not None and turn.direct_user and turn is not began_in:
        return "", {}
    return kind, dict(refs)


def origin_refs() -> dict[str, str]:
    """The stop-hold references of the enclosing :func:`autonomy_origin` block."""
    return _enclosing()[1]


def unattended_origin(config_snapshot: Mapping[str, Any] | None) -> str:
    """``routine`` / ``trigger`` / ``watchdog`` / ``agent``, or ``""`` for a
    call the owner started directly.

    Read from the snapshot the calling layer built in code (never from tool
    arguments, which the model writes), then from the block marker.
    """
    declared = str((config_snapshot or {}).get(AUTONOMY_ORIGIN_KEY) or "").strip().lower()
    if declared in UNATTENDED_ORIGINS:
        return declared
    return _enclosing()[0]


__all__ = [
    "AUTONOMY_ORIGIN_KEY",
    "LOOK_ONLY",
    "OWNER_MANDATE",
    "OWN_TOOLS",
    "REVERSIBILITY",
    "UNATTENDED_ORIGINS",
    "autonomy_origin",
    "only_looks",
    "origin_refs",
    "reversibility_of",
    "unattended_origin",
]
