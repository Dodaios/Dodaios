"""The app-action catalog: one entry per operation of the app's REST surface."""

from __future__ import annotations

import os
import re
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Final
from urllib.parse import quote, unquote

from dodaios.app_actions.route_classes import (
    ASKS_FOR_VALUE,
    AT_THE_WINDOW,
    GONE_FOR_GOOD,
    LIFTS_A_STOP,
    OPEN_SOCKETS,
    PERSONS_FIELDS,
    PERSONS_SOCKETS,
    RUNS_CODE,
    RUNS_FREELY,
    WRITES_FILES,
    route_patterns,
)
from dodaios.core.route_safety import has_dot_segment, is_dangerous, is_mutating

__all__ = [
    "FIND_TOOL",
    "RUN_TOOL",
    "THIS_CHAT",
    "ActionEntry",
    "asks_by_mark",
    "asks_first",
    "asks_for_value",
    "assistant_refusal",
    "build_catalog",
    "call_params",
    "debugged_line",
    "default_tier",
    "deletes_for_good",
    "fill_path",
    "has_route",
    "is_excluded",
    "is_kept",
    "is_secret_field",
    "live_catalog",
    "only_the_person_sets",
    "persons_fields",
    "written_files",
]

#: The two tools that search this catalog and run one entry (``plugins/tool/app_action.py``).
FIND_TOOL: Final[str] = "find-app-action"
RUN_TOOL: Final[str] = "run-app-action"
#: Stands in a parameter for the id of the chat the call comes from. The model is not told
#: its own id: a conversation copied into a new chat would go on naming the old one.
THIS_CHAT: Final[str] = "this_chat"

_METHODS: Final[tuple[str, ...]] = ("get", "post", "put", "patch", "delete")

#: Never offered to the brain: credentials and sign-ins (voice must never carry
#: a secret, AP-2), the raw control plane, webhooks, self-modification, the
#: action policy itself — Jarvis never edits its own permissions — the
#: main-brain switch, which only the person may flip (the provider lock), and
#: consent to spend money: the missions' paid-API fallback switch and a
#: mission's paid-use approval (dodaios/missions/capacity.py) — and the
#: self-building loop's limits and its kill switch (docs/self-build.md, rule 3;
#: undo and reads stay reachable) — and the person's locks on what the assistant learned
#: (docs/self-improvement.md): only the person locks. Last, the chats and chat groups of
#: features the app no longer shows: a search for the sidebar's chats found those and
#: changed nothing anyone sees.
_EXCLUDED: Final[re.Pattern[str]] = re.compile(
    r"(secret|api-?keys?|/keys?(/|$)|install-key|host-key|use-key|token|password|"
    r"credential|oauth|/auth(/|$)|login|signin|sign-in|signout|sign-out|"
    r"/(?:pair|pairing)(?:/|$)|pairing|webhook-connection|/callback|/hooks/|openapi|"
    r"^/api/v1/|^/api/control/|^/api/self-mod|^/api/app-actions|^/api/brain/switch$|"
    r"^/api/mission-billing|/capacity-decision$|"
    r"^/api/self-build/(settings|pause)$|^/api/self-improvement/locks|"
    r"^/api/self-improvement/changes/[^/]+/undo$|"
    r"^/api/mobile/(?:pair|app|whatsapp)|^/api/telephony/(?:config|voice|credentials)$|"
    r"^/api/clipboard/|/tool-approvals/|/approvals/|/proposals/[^/]+/resolve$|"
    r"/kill-switch/release$|^/api/diagnostics/|"
    r"^/api/mcps/(?:config(?:/|$)|import-claude-desktop$)|"
    r"^/api/settings/(?:browser-login|approval-modes|autostart|system-prompt|"
    r"agent-instructions|agent-briefs)(?:/|$)|"
    r"^/api/society/approval-mode$|^/api/soul/|"
    r"^/api/agentic-ide/git/project-scripts/|"
    r"^/api/agentic-ide/workspaces/[^/]+/outside-files(?:/|$)|"
    r"^/api/chat-library/projects/[^/]+/chats(?:/|$)|"
    r"^/api/browser-profile/)",
    re.IGNORECASE,
)

#: The same for single operations (``METHOD path``) of a path that is otherwise
#: offered. A person approves each of these every time, so they have a tool of
#: their own that asks: starting an MCP server, installing from the marketplace,
#: switching on a skill. Answering a proposal, its own included, is never the
#: assistant's. A coding agent opens through ``workspace-orchestrate``, which hands
#: back a delivery receipt. The rest is the person's own click or choice: the button of
#: a draft card, a thread's question card and the Terms; a call with a coding agent, which
#: opens their microphone and takes what is said or typed there as their word; the words
#: of a message they left waiting; which server or program the app talks through,
#: whether it follows main, what a live voice is told and which account pays for it
#: (``core/self_mod/forbidden.py``); a repository's own scripts; what keeps the
#: assistant out (a plugin's read-only switch, the screen privacy rules, the sites and
#: agents of a browser profile with their logins); and a policy that may act alone. A route
#: that is left out for one of these says in ``x-jarvis-instead`` who does it, where people
#: ask for it.
_EXCLUDED_OPERATIONS: Final[re.Pattern[str]] = re.compile(
    r"^(?:POST /api/mcps/[^/]+/(?:enable|start|check)|"
    r"POST /api/marketplace/community/(?:install/[^/]+|plugins/[^/]+/install)|"
    r"POST /api/skills/[^/]+/enable|"
    r"POST /api/society/agents/[^/]+/review/[^/]+/[^/]+|"
    r"POST /api/agentic-ide/(?:session|fanout|terminals(?:/batch|/[^/]+/(?:prompt|cli-voice))?)|"
    r"POST /api/agent-chat/sessions/[^/]+/cli-voice(?:-message|/[^/]+)?|"
    r"POST /api/agent-chat/sessions/[^/]+/(?:drafts/[^/]+|questions/.+|reply-to-question)|"
    r"PATCH /api/agent-chat/sessions/[^/]+/queue/[^/]+|"
    r"PUT /api/agentic-ide/git/scm/follow-main|"
    r"POST /api/onboarding/(?:accept-terms|acknowledge-wake-word)|"
    r"PUT /api/settings/team-proxy|PUT /api/providers/[^/]+/base-url|PUT /api/live/profile|"
    r"POST /api/codex/binary-path|POST /api/agentic-ide/control-plane/call|"
    r"PUT /api/marketplace/plugins/[^/]+/read-only|PUT /api/screen-context/settings|"
    r"PATCH /api/society/browser/profiles/[^/]+|PUT /api/society/browser/profiles/[^/]+/sharing|"
    r"PUT /api/society/agents/[^/]+/browser/profile|"
    r"POST /api/agent-chat/lead/triggers/policies/[^/]+/promote)$",
    re.IGNORECASE,
)
#: What the app refuses other callers too: a login that is copied, stored or deleted, and
#: lifting the owner's stop; and the sockets, which are closed to the assistant's programs only.
_PERSONS_ALONE: Final = route_patterns((*AT_THE_WINDOW, *LIFTS_A_STOP, *PERSONS_SOCKETS))

_SCHEMA_KEYS: Final[tuple[str, ...]] = ("type", "enum", "items", "properties", "required")

#: A field that carries a credential, wherever the URL does not say so: a
#: webhook route returned its token and a computer route took a password, and
#: both were offered to the model (AP-2). Matched on whole field names, so
#: usage counters such as ``tokens_in`` or ``max_tokens`` stay reachable. So does a
#: ``has_credential``: it says whether one is stored, never which.
_SECRET_FIELD: Final[re.Pattern[str]] = re.compile(
    r"^(?!has_)(?:\w+_)?(?:secret|secrets|secret_keys|token|password|passphrase|private_key|"
    r"api_key|client_secret|credential|credentials|pat|header_name)$",
    re.IGNORECASE,
)

#: Fields that widen what an agent may do. Changing them on an existing agent
#: or session asks first, like a deletion (an approval route was able to
#: grant "allow always", a session PATCH could set bypassPermissions).
_PERMISSION_FIELD: Final[re.Pattern[str]] = re.compile(
    r"^(?:permission_mode|approval_mode|approval_modes|approval_rules|grant_mode|"
    r"(?:\w+_)?grants|ceiling|permission_ceiling|decision|app_mode|agent_mode|"
    r"allow_computer_use|autonomy|"
    r"confirm_reversibles|build_mode|custom_whitelist)$",
    re.IGNORECASE,
)

#: Those of them that say how much is asked.
_MODE_FIELDS: Final[frozenset[str]] = frozenset(
    {"permission_mode", "approval_mode", "build_mode", "app_mode", "agent_mode"}
)


@dataclass(frozen=True, slots=True)
class ActionEntry:
    """One app action. ``id`` is the stable OpenAPI operation id."""

    id: str
    method: str
    path: str
    area: str
    title: str
    description: str
    dangerous: bool
    path_params: tuple[str, ...] = ()
    query_params: tuple[str, ...] = ()
    has_body: bool = False
    parameters: dict[str, Any] = field(default_factory=dict)
    #: The tool that does this job better for a model (``x-jarvis-instead``);
    #: the action still runs, the search result says so.
    instead: str = ""

    @property
    def mutating(self) -> bool:
        return self.method != "GET"

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "method": self.method,
            "path": self.path,
            "area": self.area,
            "title": self.title,
            "description": self.description,
            "dangerous": self.dangerous,
            "default_tier": default_tier(self),
        }


@dataclass(frozen=True, slots=True)
class Pointer:
    """An operation that is not an app action, and the tool to use for its job.

    A route can be kept out of the catalog (``x-jarvis-exclude``) because a
    dedicated tool does the same thing with rules the raw route does not have.
    A model that searches for the route by what it does must then find the
    tool, not nothing: with ``x-jarvis-instead`` the search answers with this.
    """

    id: str
    area: str
    title: str
    description: str
    path: str
    instead: str
    method: str = ""


def default_tier(entry: ActionEntry) -> str:
    """Reading is safe, changing is logged, a dangerous change asks first."""
    if entry.dangerous:
        return "ask"
    return "monitor" if entry.mutating else "safe"


def is_excluded(path: str, method: str = "") -> bool:
    """Whether the app keeps ``method path`` from the assistant.

    Without a method: whether it keeps any operation of the path. ``WS``: whether this is
    a WebSocket of the person (``route_classes.PERSONS_SOCKETS``).
    """
    if method != "WS" and _EXCLUDED.search(path):
        return True
    asked = [f"{m.upper()} {path}" for m in ((method,) if method else _METHODS)]
    return any(
        _EXCLUDED_OPERATIONS.match(one) or any(p.fullmatch(one) for p in _PERSONS_ALONE)
        for one in asked
    )


def is_secret_field(name: str) -> bool:
    """Whether a JSON field of this name carries a credential."""
    return bool(_SECRET_FIELD.match(name))


def _field_names(schema: Any, components: dict[str, Any], depth: int = 0) -> set[str]:
    """Every property name a schema can carry, through refs, unions and arrays."""
    if not isinstance(schema, dict) or depth > 6:
        return set()
    ref = schema.get("$ref")
    if isinstance(ref, str):
        schema = components.get(ref.rsplit("/", 1)[-1], {})
    names: set[str] = set()
    for key in ("anyOf", "oneOf", "allOf"):
        for option in schema.get(key) or ():
            names |= _field_names(option, components, depth + 1)
    for key in ("items", "additionalProperties"):
        names |= _field_names(schema.get(key), components, depth + 1)
    for name, value in (schema.get("properties") or {}).items():
        names.add(str(name))
        names |= _field_names(value, components, depth + 1)
    return names


def _json_schemas(operation: dict[str, Any]) -> tuple[Any, list[Any]]:
    """The JSON request body schema and every JSON response schema."""
    body = ((operation.get("requestBody") or {}).get("content") or {}).get("application/json")
    responses = [
        ((response or {}).get("content") or {}).get("application/json", {}).get("schema")
        for response in (operation.get("responses") or {}).values()
        if isinstance(response, dict)
    ]
    return (body or {}).get("schema"), responses


def is_kept(
    method: str, path: str, operation: dict[str, Any], components: dict[str, Any]
) -> bool:
    """Whether the assistant's own CLI is refused this operation.

    What the catalog leaves out on purpose: by its path, by the route's mark, or
    because the request would carry a credential. The catalog also drops what
    only names one in its answer; reading that stays open here.
    """
    body, _ = _json_schemas(operation)
    return bool(
        is_excluded(path, method)
        or operation.get("x-jarvis-exclude")
        or any(is_secret_field(name) for name in _field_names(body, components))
    )


def _carries_secret(operation: dict[str, Any], components: dict[str, Any]) -> bool:
    body, responses = _json_schemas(operation)
    fields = _field_names(body, components)
    for schema in responses:
        fields |= _field_names(schema, components)
    return any(is_secret_field(name) for name in fields)


def persons_fields(method: str, path: str, names: Iterable[str]) -> list[str]:
    """Which of the fields a request sets only the person changes: those of
    ``route_classes``, the provider keys (``core/self_mod/provider_lock.py``) and the step
    of a chat, an agent or the app into Bypass (:func:`_into_bypass`)."""
    from dodaios.core.self_mod.provider_lock import is_provider_lock_path  # lazy: the CLI

    own = PERSONS_FIELDS.get(f"{method} {path}", frozenset())
    section = path.removeprefix("/api/").split("/", 1)[0]
    raised = _into_bypass(method, path, names) if isinstance(names, Mapping) else []
    return sorted(
        n for n in names if n in own or n in raised or is_provider_lock_path(f"{section}.{n}")
    )


def _into_bypass(method: str, path: str, sent: Mapping[str, Any]) -> list[str]:
    """The fields that would put something that exists into a mode where nothing asks. No
    agent does that, to itself or to another. A POST to a path that names nothing makes
    something new, and asks as any other change."""
    if method not in {"PUT", "PATCH"} and not (method == "POST" and "{" in path):
        return []
    from dodaios.agent_chat.permissions import stance_of

    fields = _MODE_FIELDS | ({"mode"} if path == "/api/society/approval-mode" else set())
    return [n for n, value in sent.items() if n in fields and stance_of(str(value or "")) >= 3]


def only_the_person_sets(fields: Iterable[str]) -> str:
    """What the assistant is told when a request sets such a field."""
    return (
        f"Only the person sets {', '.join(fields)}, in the app or in their own terminal. "
        "Nothing was changed; leave it out to set the other fields."
    )


def asks_for_value(method: str, path: str, sent: Mapping[str, Any]) -> bool:
    """Whether a route that otherwise runs freely asks because of what is sent."""
    name, value = ASKS_FOR_VALUE.get(f"{method} {path}", ("", ""))
    given = sent.get(name)
    return bool(name) and (bool(given) if value is None else given == value)


def deletes_for_good(action_id: str) -> bool:
    """Whether what this action removes cannot be had back (``GONE_FOR_GOOD``)."""
    entry = live_catalog().get(action_id)
    return entry is not None and f"{entry.method} {entry.path}" in GONE_FOR_GOOD


def written_files(method: str, path: str, sent: Mapping[str, Any], workspace_id: str) -> list[str]:
    """The files a request writes, moves or replaces in a workspace (``WRITES_FILES``)."""
    values = [sent.get(name) for name in WRITES_FILES.get(f"{method} {path}", ())]
    named = [str(v) for value in values for v in (value if isinstance(value, list) else [value])]
    folder = _workspace_folder(workspace_id) if named else ""
    return [os.path.join(folder, name) for name in named] if folder else []


def _workspace_folder(workspace_id: str) -> str:
    from dodaios.agentic_ide.folder_view import folder_of
    from dodaios.agentic_ide.session import get_registry

    session = get_registry().get(workspace_id)
    return str(session.folder) if session is not None else str(folder_of(workspace_id) or "")


def debugged_line(method: str, path: str, sent: Mapping[str, Any]) -> tuple[str, str]:
    """What a request has the debugger run (``RUNS_CODE``), as the shell line that would do the
    same, and its folder. ``sent``: the fields of the body and of the path."""
    if f"{method} {path}" not in RUNS_CODE:
        return "", ""
    from dodaios.agentic_ide.debugging.manager import shell_line

    line, workspace_id = shell_line(sent)
    return line, _workspace_folder(workspace_id)


def asks_by_mark(
    method: str, path: str, operation: dict[str, Any], components: dict[str, Any] | None = None
) -> bool:
    """Whether the operation says itself that it asks: its mark, its method or its fields."""
    if operation.get("x-jarvis-dangerous"):
        return True
    if method in {"POST", "PUT", "PATCH"}:
        body, _ = _json_schemas(operation)
        if any(_PERMISSION_FIELD.match(n) for n in _field_names(body, components or {})):
            return True
    return is_dangerous(method, path)


def asks_first(
    method: str, path: str, operation: dict[str, Any], components: dict[str, Any] | None = None
) -> bool:
    """Whether the person is asked before the assistant runs this operation.

    A change without a class (``route_classes``) counts as a risky one.
    """
    return asks_by_mark(method, path, operation, components) or (
        is_mutating(method) and f"{method} {path}" not in RUNS_FREELY
    )


def _resolve(schema: Any, components: dict[str, Any], depth: int = 0) -> Any:
    """Inline ``$ref``s and keep only what a model needs to fill arguments."""
    if not isinstance(schema, dict) or depth > 4:
        return {}
    ref = schema.get("$ref")
    if isinstance(ref, str):
        schema = components.get(ref.rsplit("/", 1)[-1], {})
    for key in ("anyOf", "oneOf", "allOf"):
        options = [o for o in schema.get(key) or () if o.get("type") != "null"]
        if options:
            merged = _resolve(options[0], components, depth + 1)
            return {**merged, **_short_description(schema)}
    out: dict[str, Any] = {k: schema[k] for k in _SCHEMA_KEYS if k in schema and k != "properties"}
    out.update(_short_description(schema))
    if "items" in out:
        out["items"] = _resolve(out["items"], components, depth + 1)
    props = schema.get("properties")
    if isinstance(props, dict):
        out["properties"] = {
            name: _resolve(value, components, depth + 1) for name, value in props.items()
        }
    return out


def _short_description(schema: dict[str, Any]) -> dict[str, str]:
    # Pydantic's auto title ("Agent Id") repeats the name; only a written
    # description tells the model something.
    text = str(schema.get("description") or "").strip()
    return {"description": text[:160]} if text else {}


def _entry(
    method: str, path: str, operation: dict[str, Any], components: dict[str, Any]
) -> ActionEntry | None:
    op_id = str(operation.get("operationId") or "")
    if (
        not op_id
        or is_excluded(path, method)
        or operation.get("x-jarvis-exclude")
        or _carries_secret(operation, components)
        # A file upload has no JSON body a model could fill; it only failed.
        or "multipart/form-data" in ((operation.get("requestBody") or {}).get("content") or {})
    ):
        return None
    properties: dict[str, Any] = {}
    required: list[str] = []
    path_params: list[str] = []
    query_params: list[str] = []
    for param in operation.get("parameters") or ():
        where = param.get("in")
        name = str(param.get("name") or "")
        if not name or where not in ("path", "query"):
            continue
        (path_params if where == "path" else query_params).append(name)
        properties[name] = _resolve(param.get("schema") or {}, components)
        if param.get("required"):
            required.append(name)
    body = (
        (operation.get("requestBody") or {}).get("content", {}).get("application/json", {})
    ).get("schema")
    if body:
        properties["body"] = _resolve(body, components)
        if (operation.get("requestBody") or {}).get("required"):
            required.append("body")
    parameters: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        parameters["required"] = required
    description = str(operation.get("description") or "").strip().split("\n\n", 1)[0]
    return ActionEntry(
        id=op_id,
        method=method.upper(),
        path=path,
        area=str((operation.get("tags") or ["app"])[0]),
        title=str(operation.get("summary") or op_id),
        description=" ".join(description.split())[:300],
        dangerous=asks_first(method.upper(), path, operation, components),
        path_params=tuple(path_params),
        query_params=tuple(query_params),
        has_body=bool(body),
        parameters=parameters,
        instead=" ".join(str(operation.get("x-jarvis-instead") or "").split()),
    )


def build_catalog(spec: dict[str, Any]) -> dict[str, ActionEntry]:
    """Every allowed operation of an OpenAPI spec, keyed by operation id."""
    components = (spec.get("components") or {}).get("schemas") or {}
    out: dict[str, ActionEntry] = {}
    for path, item in (spec.get("paths") or {}).items():
        for method in _METHODS:
            operation = (item or {}).get(method)
            if isinstance(operation, dict):
                entry = _entry(method, path, operation, components)
                if entry is not None:
                    out[entry.id] = entry
    return out


def build_pointers(spec: dict[str, Any]) -> dict[str, Pointer]:
    """Every excluded operation that names the tool to use instead, by operation id."""
    out: dict[str, Pointer] = {}
    for path, item in (spec.get("paths") or {}).items():
        for method in _METHODS:
            operation = (item or {}).get(method)
            if not isinstance(operation, dict):
                continue
            op_id = str(operation.get("operationId") or "")
            instead = " ".join(str(operation.get("x-jarvis-instead") or "").split())
            if not (op_id and instead and operation.get("x-jarvis-exclude")):
                continue
            description = str(operation.get("description") or "").strip().split("\n\n", 1)[0]
            out[op_id] = Pointer(
                id=op_id,
                area=str((operation.get("tags") or ["app"])[0]),
                title=str(operation.get("summary") or op_id),
                description=" ".join(description.split())[:300],
                path=path,
                instead=instead,
                method=method.upper(),
            )
    return out


# Multiple desktop tools can ask for the first schema at once. Serialize
# construction and pin its identity so Python cannot reuse a retired id.
_catalog_lock = threading.RLock()
_current_spec: dict[str, Any] | None = None
_cache: dict[int, dict[str, ActionEntry]] = {}
_pointer_cache: dict[int, dict[str, Pointer]] = {}


def live_catalog() -> dict[str, ActionEntry]:
    """The running app's catalog; empty before the web app exists (headless tools)."""
    from dodaios.core import runtime_refs

    app = runtime_refs.get_web_app()
    if app is None:
        return {}
    with _catalog_lock:
        key = _spec_key(app)
        if key not in _cache:
            _cache[key] = build_catalog(_current_spec or {})
        return _cache[key]


def _spec_key(app: Any) -> int:
    global _current_spec
    spec = app.openapi()
    if spec is not _current_spec:
        _cache.clear()
        _pointer_cache.clear()
        _current_spec = spec
    return id(spec)


def _shape(template: str) -> str:
    """A path template without the names of its parameters."""
    return re.sub(r"\{[^}]*\}", "{}", template)


def _route_at(app: Any, method: str, path: str) -> Any | None:
    """The route ``app`` gives ``method path`` to."""
    from fastapi import routing

    # Newer FastAPI keeps an included router as one entry; older ones flatten it.
    each = getattr(routing, "iter_route_contexts", iter)
    for route in each(app.routes):
        pattern = getattr(route, "path_regex", None)
        methods = getattr(route, "methods", None) or ()
        if pattern is not None and method in methods and pattern.match(path):
            return route
    return None


def has_route(app: Any, method: str, path: str) -> bool:
    """Whether ``app`` answers ``method path`` at all."""
    return _route_at(app, method, path) is not None


def assistant_refusal(
    app: Any, method: str, path: str, *, cli: bool, asks: bool = True,
    sent: Mapping[str, Any] | None = None,
) -> str | None:
    """Why ``app`` refuses ``method path`` to the assistant, or ``None``.

    Judged by the route that answers, so no spelling of the path matters, and for a
    few routes by the fields the CLI ``sent``. The
    person's blocks hold for every caller; what is kept, and what asks first, for
    the CLI alone: a tool of the app asked the person before it calls. ``asks`` is
    false for a CLI started in Bypass, where nothing asks.
    """
    if method == "WS":
        return _socket_refusal(app, path, cli=cli, asks=asks)

    from fastapi.openapi.utils import get_openapi

    from dodaios.app_actions.policy import load_policy
    from dodaios.cli_ctl.client import KEPT_FROM_ASSISTANT, NEEDS_A_YES

    policy = load_policy()
    if not cli and "block" not in policy.values():
        return None
    route = _route_at(app, method, path)
    spec = get_openapi(title="one", version="1", routes=[] if route is None else [route])
    components = (spec.get("components") or {}).get("schemas") or {}
    # A route outside the schema has no template: then its path decides.
    paths: dict[str, Any] = spec["paths"] or {path: {}}
    template, item = next(iter(paths.items()))
    operation = item.get(method.lower()) or {}
    if cli and is_kept(method, template, operation, components):
        return KEPT_FROM_ASSISTANT
    mode = policy.get(str(operation.get("operationId")))
    if mode == "block":
        return "The user blocked this action for Dodaios."
    if not cli:
        return None
    if persons := persons_fields(method, template, sent or {}):
        return only_the_person_sets(persons)
    if asks and (
        _asked_about(method, template, operation, components, mode, sent or {})
        or _asked_about_its_content(route, method, template, path, sent or {})
    ):
        return NEEDS_A_YES
    return None


def _socket_refusal(app: Any, path: str, *, cli: bool, asks: bool) -> str | None:
    """The same for a WebSocket, by its class (``route_classes.OPEN_SOCKETS``)."""
    from dodaios.cli_ctl.client import KEPT_FROM_ASSISTANT

    read = OPEN_SOCKETS.get(path)
    if read:
        return assistant_refusal(app, "GET", read, cli=cli, asks=asks)
    return KEPT_FROM_ASSISTANT if cli and read is None else None


def _asked_about(
    method: str, template: str, operation: dict[str, Any], components: dict[str, Any],
    mode: str | None, sent: Mapping[str, Any],
) -> bool:
    """Whether the person is asked first: they set it so, or by the action's class."""
    return mode == "ask" or not mode and (
        asks_first(method, template, operation, components)
        or asks_for_value(method, template, sent)
    )


def _asked_about_its_content(
    route: Any | None, method: str, template: str, path: str, sent: Mapping[str, Any]
) -> bool:
    """Whether a request writes one of the files an agent asks before it changes, or has the
    debugger run what asks in a shell line, also when the person set the action to "allow"."""
    from dodaios.safety.action_policy import shell_risk
    from dodaios.safety.command_limits import changes_a_record

    if route is None or f"{method} {template}" not in {*WRITES_FILES, *RUNS_CODE}:
        return False
    named = route.path_regex.match(path).groupdict()
    line, folder = debugged_line(method, template, {**sent, **named})
    files = written_files(method, template, sent, named.get("workspace_id", ""))
    return any(map(changes_a_record, files)) or shell_risk(line, folder, as_typed=False) is not None


def _served_by(method: str, path: str) -> str | None:
    """The path template of the route the running app gives ``method path`` to.

    ``None`` when it cannot say: the desktop app loads a group of routes with the
    first request to it, and until then only the window's own page matches.
    """
    from dodaios.core import runtime_refs

    app = runtime_refs.get_web_app()
    route = _route_at(app, method, path) if app is not None else None
    if route is None or not getattr(route, "include_in_schema", True):
        return None
    return str(getattr(route, "path_format", ""))


def call_params(args: Mapping[str, Any], *, judged: bool = False) -> dict[str, Any]:
    """The parameters of a :data:`RUN_TOOL` call with :data:`THIS_CHAT` filled in, for what
    judges the call and for what runs it. Raises ``ValueError`` when the call comes from no
    chat, unless it is only ``judged``: then it does not run."""
    from dodaios.society.inherit import calling_chat

    given = args.get("params")
    chat = calling_chat()

    def named(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: named(v) for k, v in value.items()}
        if isinstance(value, list):
            return [named(v) for v in value]
        if value != THIS_CHAT:
            return value
        if not chat and not judged:
            raise ValueError(f"{THIS_CHAT} needs a chat, and this call does not come from one.")
        return chat

    if not isinstance(given, dict):
        if given and not judged:
            raise ValueError("params is not an object of parameters by name; nothing ran.")
        return {}
    return dict(named(given))


def fill_path(method: str, template: str, values: dict[str, Any]) -> str:
    """``template`` with its path parameters, if that is still the same operation.

    An action is judged by its template, but the server judges the finished path:
    ``..``, a slash or a sibling's name in a value led to another route, also one
    that is kept from the assistant or blocked. Raises ``ValueError`` then.
    """
    if not values:
        return template
    path = template
    for name, value in values.items():
        path = path.replace("{" + name + "}", quote(str(value), safe=""))
    if not has_dot_segment(path):
        served = unquote(path)
        landed = _served_by(method.upper(), served)
        if landed is None:
            landed = template if served.count("/") == template.count("/") else ""
        if _shape(landed) == _shape(template):
            return path
    given = ", ".join(f"{name}={value!r}" for name, value in values.items())
    raise ValueError(f"{given} does not name one item of {template}; nothing ran.")


def live_pointers() -> dict[str, Pointer]:
    """The running app's pointers from excluded routes to the tools that replace them."""
    from dodaios.core import runtime_refs

    app = runtime_refs.get_web_app()
    if app is None:
        return {}
    with _catalog_lock:
        key = _spec_key(app)
        if key not in _pointer_cache:
            _pointer_cache[key] = build_pointers(_current_spec or {})
        return _pointer_cache[key]
