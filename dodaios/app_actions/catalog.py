"""The app-action catalog: one entry per operation of the app's REST surface."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from typing import Any, Final

__all__ = [
    "FIND_TOOL",
    "RUN_TOOL",
    "ActionEntry",
    "build_catalog",
    "default_tier",
    "is_excluded",
    "live_catalog",
]

#: The two tools that search this catalog and run one entry (``plugins/tool/app_action.py``).
FIND_TOOL: Final[str] = "find-app-action"
RUN_TOOL: Final[str] = "run-app-action"

_METHODS: Final[tuple[str, ...]] = ("get", "post", "put", "patch", "delete")

#: Never offered to the brain: credentials and sign-ins (voice must never carry
#: a secret, AP-2), the raw control plane, webhooks, self-modification, the
#: action policy itself — Jarvis never edits its own permissions — the
#: main-brain switch, which only the person may flip (the provider lock), and
#: consent to spend money: the missions' paid-API fallback switch and a
#: mission's paid-use approval (dodaios/missions/capacity.py) — and the
#: self-building loop's limits and its kill switch (docs/self-build.md, rule 3;
#: undo and reads stay reachable) — and the person's locks on what the assistant learned
#: (docs/self-improvement.md): only the person locks — and what stands for the
#: person's click: sending a draft card, which goes out as approved by them, and the
#: control-plane call, which runs the project scripts left out above under another path —
#: and what only the person may say yes to: lifting their stop on everything, the terms,
#: a policy that acts alone. Last, the chats and chat groups of features the app no longer
#: shows: a search for the sidebar's chats found those and changed nothing anyone sees.
_EXCLUDED: Final[re.Pattern[str]] = re.compile(
    r"(secret|api-?keys?|/keys?(/|$)|install-key|host-key|use-key|token|password|"
    r"credential|oauth|/auth(/|$)|login|signin|sign-in|signout|sign-out|"
    r"/(?:pair|pairing)(?:/|$)|pairing|webhook-connection|/callback|/hooks/|openapi|/ws$|"
    r"^/api/v1/|^/api/control/|^/api/self-mod|^/api/app-actions|^/api/brain/switch$|"
    r"^/api/mission-billing|/capacity-decision$|"
    r"^/api/self-build/(settings|pause)$|^/api/self-improvement/locks|"
    r"^/api/self-improvement/changes/[^/]+/undo$|"
    r"^/api/mobile/(?:pair|app|whatsapp)|^/api/telephony/(?:config|voice|credentials)$|"
    r"^/api/clipboard/|/tool-approvals/|/approvals/|/proposals/[^/]+/resolve$|"
    r"/kill-switch/release$|^/api/diagnostics/|"
    r"^/api/mcps/(?:config(?:/|$)|enable$|start$|check$|import-claude-desktop$)|"
    r"^/api/settings/(?:browser-login|approval-modes|autostart|system-prompt|"
    r"agent-instructions|agent-briefs)(?:/|$)|"
    r"^/api/society/approval-mode$|^/api/soul/|"
    r"^/api/agentic-ide/(?:git/project-scripts/|control-plane/call$)|"
    r"^/api/agent-chat/sessions/[^/]+/drafts/|"
    r"^/api/agentic-ide/workspaces/[^/]+/outside-files(?:/|$)|"
    r"^/api/trust/resume-everything$|^/api/onboarding/accept-terms$|"
    r"^/api/agent-chat/lead/triggers/policies/[^/]+/promote$|"
    r"^/api/society/chat-groups(?:/|$)|^/api/chat-library/projects/[^/]+/chats(?:/|$)|"
    r"^/api/browser-profile/)",
    re.IGNORECASE,
)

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
    r"grants|ceiling|permission_ceiling|decision|app_mode|agent_mode|"
    r"confirm_reversibles|build_mode|custom_whitelist)$",
    re.IGNORECASE,
)

#: Text put into a chat arrives there as the person's own words, starts a turn and
#: carries their authority, so writing or rewording such a message asks first.
_SPEAKS_AS_PERSON: Final[re.Pattern[str]] = re.compile(
    r"^/api/agent-chat/sessions/[^/]+/(?:messages|queue/[^/]+)$"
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


def default_tier(entry: ActionEntry) -> str:
    """Reading is safe, changing is logged, a dangerous change asks first."""
    if entry.dangerous:
        return "ask"
    return "monitor" if entry.mutating else "safe"


def is_excluded(path: str) -> bool:
    return bool(_EXCLUDED.search(path))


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


def _carries_secret(operation: dict[str, Any], components: dict[str, Any]) -> bool:
    body, responses = _json_schemas(operation)
    fields = _field_names(body, components)
    for schema in responses:
        fields |= _field_names(schema, components)
    return any(_SECRET_FIELD.match(name) for name in fields)


def _dangerous(
    method: str, path: str, operation: dict[str, Any], components: dict[str, Any] | None = None
) -> bool:
    if operation.get("x-jarvis-dangerous"):
        return True
    if method != "GET" and _SPEAKS_AS_PERSON.match(path):
        return True
    if method in {"POST", "PUT", "PATCH"}:
        body, _ = _json_schemas(operation)
        if any(_PERMISSION_FIELD.match(n) for n in _field_names(body, components or {})):
            return True
    from dodaios.core.route_safety import is_dangerous

    return is_dangerous(method, path)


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
        or is_excluded(path)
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
        dangerous=_dangerous(method.upper(), path, operation, components),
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
