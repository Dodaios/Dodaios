"""home_assistant tool — read and run the user's smart home.

Home Assistant is the one connector where "assistant" is the literal use case:
lights, heating, doors, scenes. It is wired as a NATIVE tool rather than through
its MCP integration on purpose. Home Assistant has explicitly declined dynamic
client registration, and its MCP server is scoped to its own Assist pipeline —
so it exposes conversation, not the entity and service surface a voice assistant
actually needs. The documented REST and WebSocket APIs do.

Three properties shape everything here:

* **The address is user data.** Home Assistant runs on the user's own network,
  so the base URL is stored per connection (``Tokens.extra['instance_url']``)
  rather than hardcoded. Never assume the ``.local`` hostname — mDNS does not
  resolve inside Docker or over a VPN.
* **The token never expires but carries full rights.** A Long-Lived Access Token
  is valid for ten years with no refresh, which is why this is the most durable
  connection in the catalog; it also inherits every permission of the account
  that created it, which is why the setup text asks for a dedicated non-admin
  user. Admin-only actions explain that need instead of failing opaquely.
* **Reads are free, writes are asked.** ``risk_tier_for_args`` makes every read
  (states, registries, services, history, traces, logs, dashboards, backups)
  ``safe`` and keeps every service call, definition save/delete and backup at
  ``ask``: turning off the wrong light is recoverable, unlocking a door or saving
  an automation that will unlock it tonight is not
  (docs/features/nelson-home-assistant-connector/).
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from dodaios.core.branding import HTTP_USER_AGENT
from dodaios.core.protocols import ExecutionContext, ToolResult

from . import home_assistant_summaries as S
from .home_assistant_ws import HomeAssistantCommandError, HomeAssistantWebSocket

log = logging.getLogger(__name__)

_NOT_CONNECTED = "Home Assistant is not connected — connect it in the Plugins view."
_NEEDS_ADMIN = (
    "Home Assistant refused this: it needs the token of a Home Assistant administrator account."
)
_NOT_OFFERED = (
    "This Home Assistant installation does not offer that "
    "(integration not loaded or version too old)."
)
# Entity attributes worth speaking. The raw state object carries dozens of
# fields (icons, ids, timestamps) that would bury the answer.
_SPOKEN_ATTRS = (
    "friendly_name",
    "brightness",
    "current_temperature",
    "temperature",
    "battery_level",
    "unit_of_measurement",
)
_MAX_HOURS = 168
#: Services that only return data. Called with ``return_response`` they change
#: nothing, so they need no confirmation.
_READ_ONLY_SERVICES = frozenset({"weather.get_forecasts", "calendar.get_events", "todo.get_items"})
#: Config-object kinds and where Home Assistant's config API keeps them.
_DEFINITION_KINDS = ("automation", "script", "scene")
_WRITE_ACTIONS = frozenset(
    {
        "call_service",
        "save_automation",
        "save_script",
        "save_scene",
        "delete_definition",
        "create_backup",
    }
)
_ACTIONS = (
    "list_entities",
    "get_state",
    "get_overview",
    "list_areas",
    "list_devices",
    "list_services",
    "get_history",
    "get_logbook",
    "get_definition",
    "get_traces",
    "search_related",
    "list_issues",
    "get_logs",
    "check_config",
    "render_template",
    "get_dashboard",
    "list_calendar_events",
    "get_backups",
    "call_service",
    "save_automation",
    "save_script",
    "save_scene",
    "delete_definition",
    "create_backup",
)
_DEFINITION_LIMIT = 20_000


class _BadArgs(ValueError):
    """A missing or malformed argument; reported to the model verbatim."""


def _default_connection() -> tuple[str | None, str | None]:
    """Return ``(base_url, token)`` for the connected Home Assistant."""
    from dodaios.core.plugin_token_store import TokenStore

    tokens = TokenStore().load("home_assistant")
    if tokens is None:
        return None, None
    return tokens.extra.get("instance_url"), tokens.access


def default_connection() -> tuple[str | None, str | None]:
    """Return ``(base_url, token)`` for the connected Home Assistant."""
    return _default_connection()


_NAME = re.compile(r"[a-z0-9_]+")
#: One entity, several, or every one of the service's domain.
_ENTITIES = re.compile(r"all|[a-z0-9_]+\.[a-z0-9_]+(?:\s*,\s*[a-z0-9_]+\.[a-z0-9_]+)*")
#: What a service call may be aimed with. ``entities`` sets the state of each (scene.apply).
_TARGET_KEYS = ("entity_id", "area_id", "device_id", "floor_id", "label_id", "target", "entities")
_ONE_ENTITY = re.compile(r"[a-z_][a-z0-9_]*\.[a-z0-9_]+", re.IGNORECASE)


def _aims(value: Any) -> list[str]:
    """What a target field names: one, several with commas, a list, or a state for each."""
    if isinstance(value, list | tuple):
        return [name for one in value for name in _aims(one)]
    if isinstance(value, dict):
        names: list[str] = []
        for key, inner in value.items():
            state = inner.get("state") if isinstance(inner, dict) else inner
            names += _aims(inner) if key in _TARGET_KEYS else [f"{key} {state or ''}".strip()]
        return names
    return [name.strip() for name in str(value or "").split(",") if name.strip()]


def _mentioned(value: Any) -> list[str]:
    """Every entity id anywhere in the rest of the data, such as the speaker of an announcement."""
    if isinstance(value, dict):
        return [name for pair in value.items() for name in _mentioned(list(pair))]
    if isinstance(value, list | tuple):
        return [name for one in value for name in _mentioned(one)]
    return [name for name in _aims(value) if _ONE_ENTITY.fullmatch(name)]


def _joined(entity_id: Any) -> str | None:
    """One entity id or a list of them, the way Home Assistant takes several in one field."""
    return ", ".join(_aims(entity_id)).lower() or None


def _call_problem(
    *, domain: Any, service: Any, entity_id: Any, data: dict[str, Any] | None
) -> str | None:
    """Why a service call must not be sent, or ``None``.

    Domain and service become part of the address, so they are plain names.
    A call that names an entity acts on that entity: what else ``data`` aims at
    would never have been in the question the person answered.
    """
    if not (_NAME.fullmatch(str(domain)) and _NAME.fullmatch(str(service))):
        return "domain and service must be plain names such as light and turn_on"
    if entity_id is None:
        return None
    _vals = entity_id if isinstance(entity_id, (list, tuple)) else [entity_id]
    if not _vals or not all(_ENTITIES.fullmatch(str(e).strip()) for e in _vals):
        return f"{entity_id!r} is not an entity id such as light.kitchen"
    named = set(_aims(entity_id))
    wider = [k for k in _TARGET_KEYS if set(_aims((data or {}).get(k))) - named]
    if wider:
        return f"entity_id already names the target; leave {', '.join(wider)} out of data"
    return None


def _summarize(state: dict[str, Any]) -> dict[str, Any]:
    """Reduce a raw entity state to what is worth reading aloud."""
    attrs = state.get("attributes") or {}
    out: dict[str, Any] = {
        "entity_id": state.get("entity_id"),
        "state": state.get("state"),
    }
    for key in _SPOKEN_ATTRS:
        if key in attrs:
            out[key] = attrs[key]
    return out


def _hours(value: Any, default: int = 24) -> int:
    try:
        hours = int(value) if value is not None else default
    except (TypeError, ValueError):
        raise _BadArgs("hours must be a whole number") from None
    return max(1, min(hours, _MAX_HOURS))


def _since(hours: int) -> str:
    """Percent-encoded UTC ISO timestamp ``hours`` ago, for a path segment."""
    return quote((datetime.now(UTC) - timedelta(hours=hours)).isoformat(), safe="")


def _require(args: dict[str, Any], key: str) -> Any:
    value = args.get(key)
    if value in (None, "", {}):
        raise _BadArgs(f"{key} missing")
    return value


def _kind_of(entity_id: str) -> str:
    kind = entity_id.split(".", 1)[0]
    if kind not in _DEFINITION_KINDS or "." not in entity_id:
        raise _BadArgs("entity_id must be an automation.*, script.* or scene.* entity")
    return kind


class HomeAssistantRestTool:
    name: str = "home_assistant"
    risk_tier: str = "ask"
    description: str = (
        "Read, diagnose and control the user's Home Assistant smart home ('turn the "
        "living room lights off', 'what is in the kitchen', 'why did the porch "
        "automation not run', 'create an automation that...'). Reads: list_entities "
        "(domain_filter/area/query), get_state, get_overview, list_areas, list_devices, "
        "list_services, get_history, get_logbook, get_definition, get_traces, "
        "search_related, list_issues, get_logs, check_config, render_template, "
        "get_dashboard, list_calendar_events, get_backups. Changes (confirmed first): "
        "call_service, save_automation, save_script, save_scene, delete_definition, "
        "create_backup. Needs the Home Assistant plugin connected."
    )
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(_ACTIONS), "default": "list_entities"},
            "domain_filter": {
                "type": "string",
                "description": "list_entities: one domain, e.g. light, climate, sensor, lock",
            },
            "area": {
                "type": "string",
                "description": "area id or name (list_entities, list_devices)",
            },
            "query": {
                "type": "string",
                "description": "substring of name or id (list_entities, list_devices)",
            },
            "entity_id": {
                "type": "string",
                "description": (
                    "e.g. light.living_room; get_history accepts several, comma-separated; "
                    "automation.*/script.*/scene.* for definitions and traces"
                ),
            },
            "full_attributes": {"type": "boolean", "description": "get_state: every attribute"},
            "hours": {
                "type": "integer",
                "description": "history/logbook look-back or calendar look-ahead (max 168)",
            },
            "domain": {
                "type": "string",
                "description": "service domain (call_service, list_services)",
            },
            "service": {
                "type": "string",
                "description": "service name for call_service, e.g. turn_on",
            },
            "data": {
                "type": "object",
                "description": "call_service data, e.g. {'brightness_pct': 30}",
            },
            "return_response": {
                "type": "boolean",
                "description": "call_service: return the service's response data",
            },
            "config": {
                "type": "object",
                "description": "save_automation/save_script/save_scene: the full definition",
            },
            "object_id": {
                "type": "string",
                "description": "save_script: script key, e.g. morning_routine",
            },
            "run_id": {"type": "string", "description": "get_traces: one run in detail"},
            "item_type": {
                "type": "string",
                "description": (
                    "search_related: area, device, entity, automation, script, "
                    "scene, label, floor, integration"
                ),
            },
            "item_id": {"type": "string", "description": "search_related: id of that item"},
            "template": {"type": "string", "description": "render_template: Jinja template"},
            "url_path": {
                "type": "string",
                "description": "get_dashboard: dashboard path; omit for the default",
            },
        },
        "required": ["action"],
    }

    def __init__(
        self,
        connection_provider: Callable[[], tuple[str | None, str | None]] | None = None,
        transport: Any | None = None,
        ws_connect: Callable[[str], Any] | None = None,
    ) -> None:
        from ._http_pool import HttpClientPool

        self._connection = connection_provider or _default_connection
        self._pool = HttpClientPool(transport=transport)
        self._ws = HomeAssistantWebSocket(connect=ws_connect)

    async def aclose(self) -> None:
        """Close the pooled HTTP client."""
        await self._pool.aclose()

    def describe_args(self, args: dict[str, Any]) -> dict[str, str]:
        """What the confirmation question names: the action and everything it is aimed at."""
        args = args if isinstance(args, dict) else {}
        if args.get("action") != "call_service":
            return {"level": "read", "commands": str(args.get("action") or "list_entities")}
        raw = args.get("data")
        data: dict[str, Any] = raw if isinstance(raw, dict) else {}
        aims = [args.get("entity_id"), *(data.get(k) for k in _TARGET_KEYS)]
        rest = [v for k, v in data.items() if k not in _TARGET_KEYS]
        names = list(dict.fromkeys([*_aims(aims), *_mentioned(rest)]))
        target = ", ".join(names) or str(args.get("domain") or "")
        commands = f"{args.get('service') or ''} {target}".strip()
        if len(commands) > 50 and len(names) > 1:
            # A spoken question is cut short: say how many first.
            commands = f"{args.get('service') or ''} {len(names)} targets: {target}"
        extra = ", ".join(f"{k}: {v}" for k, v in data.items() if k not in _TARGET_KEYS)
        return {
            "level": "modify",
            "commands": commands,
            "summary": f"{commands} ({extra})" if extra else commands,
        }

    # -- internal helpers ---------------------------------------------------

    def _resolve(self) -> tuple[str, dict[str, str]] | None:
        base, token = self._connection()
        if not base or not token:
            return None
        return base.rstrip("/"), {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": HTTP_USER_AGENT,
        }

    def _need(self) -> tuple[str, dict[str, str]]:
        resolved = self._resolve()
        if resolved is None:
            raise _BadArgs(_NOT_CONNECTED)
        return resolved

    async def _request(
        self, method: str, path: str, *, params: Any = None, json: Any = None
    ) -> Any:
        base, headers = self._need()
        client = self._pool.client()
        return await client.request(
            method, f"{base}{path}", headers=headers, params=params, json=json
        )

    async def _get_json(self, path: str, params: Any = None) -> Any:
        resp = await self._request("GET", path, params=params)
        resp.raise_for_status()
        return resp.json()

    async def _ws_run(self, commands: list[dict[str, Any]], *, tolerate: bool = False) -> list[Any]:
        base, token = self._connection()
        if not base or not token:
            raise _BadArgs(_NOT_CONNECTED)
        return await self._ws.run(base, token, commands, tolerate=tolerate)

    async def _registries(self, *names: str) -> list[Any]:
        return await self._ws_run([{"type": f"config/{n}_registry/list"} for n in names])

    async def _raw_state(self, entity_id: str) -> dict[str, Any] | None:
        resp = await self._request("GET", f"/api/states/{entity_id}")
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        state = resp.json()
        return state if isinstance(state, dict) else None

    async def _config_id(self, entity_id: str) -> str:
        """The config-API id of an automation/scene entity (its ``id`` attribute)."""
        state = await self._raw_state(entity_id)
        if state is None:
            raise _BadArgs(f"no entity called {entity_id!r} in Home Assistant")
        config_id = (state.get("attributes") or {}).get("id")
        if not config_id:
            raise _BadArgs(
                f"{entity_id} has no editable definition (it is defined in YAML, "
                "not through the Home Assistant UI)"
            )
        return str(config_id)

    # -- entity reads -------------------------------------------------------

    async def list_entities(
        self,
        *,
        domain_filter: str | None = None,
        limit: int = 60,
        area: str | None = None,
        query: str | None = None,
    ) -> dict[str, Any]:
        resolved = self._resolve()
        if resolved is None:
            return {"error": _NOT_CONNECTED}
        states = await self._get_json("/api/states")
        if not isinstance(states, list):
            return {"error": "unexpected response from Home Assistant"}
        if domain_filter:
            prefix = f"{domain_filter.strip().rstrip('.')}."
            states = [s for s in states if str(s.get("entity_id", "")).startswith(prefix)]
        area_of: dict[str, str] = {}
        if area:
            areas, devices, entities = await self._registries("area", "device", "entity")
            wanted = S.match_area_ids(areas, area)
            if not wanted:
                return {"error": f"no area called {area!r}; list_areas shows the areas"}
            names = S.area_names(areas)
            area_of = {
                e: names[a] for e, a in S.entity_area_map(entities, devices).items() if a in wanted
            }
            states = [s for s in states if s.get("entity_id") in area_of]
        if query:
            needle = query.strip().casefold()
            states = [
                s
                for s in states
                if needle in str(s.get("entity_id", "")).casefold()
                or needle in str((s.get("attributes") or {}).get("friendly_name", "")).casefold()
            ]
        # A real home has hundreds of entities. Sending them all would blow the
        # prompt budget and bury the ones the user meant.
        rows = [_summarize(s) for s in states[:limit]]
        for row in rows:
            if row["entity_id"] in area_of:
                row["area"] = area_of[row["entity_id"]]
        return {"total": len(states), "returned": len(rows), "entities": rows}

    async def get_state(self, *, entity_id: str, full_attributes: bool = False) -> dict[str, Any]:
        if not _ENTITIES.fullmatch(str(entity_id)) or "," in entity_id:
            return {"error": f"{entity_id!r} is not an entity id such as light.kitchen"}
        resolved = self._resolve()
        if resolved is None:
            return {"error": _NOT_CONNECTED}
        state = await self._raw_state(entity_id)
        if state is None:
            return {"error": f"no entity called {entity_id!r} in Home Assistant"}
        if not full_attributes:
            return _summarize(state)
        return {
            "entity_id": state.get("entity_id"),
            "state": state.get("state"),
            "last_changed": state.get("last_changed"),
            "last_updated": state.get("last_updated"),
            "attributes": S.redact_attributes(state.get("attributes") or {}),
        }

    async def get_overview(self) -> dict[str, Any]:
        config, user, areas, devices, issues = await self._ws_run(
            [
                {"type": "get_config"},
                {"type": "auth/current_user"},
                {"type": "config/area_registry/list"},
                {"type": "config/device_registry/list"},
                {"type": "repairs/list_issues"},
            ],
            tolerate=True,
        )
        for result in (config, user):
            if isinstance(result, Exception):
                raise result
        states = await self._get_json("/api/states")
        issue_count = None if isinstance(issues, Exception) else S.issues_summary(issues)["total"]
        return S.overview(
            config,
            user,
            states if isinstance(states, list) else [],
            0 if isinstance(areas, Exception) else len(areas),
            0 if isinstance(devices, Exception) else len(devices),
            issue_count,
        )

    async def list_areas(self) -> dict[str, Any]:
        floors, areas, labels = await self._registries("floor", "area", "label")
        return S.areas_summary(floors, areas, labels)

    async def list_devices(self, *, area: str | None, query: str | None) -> dict[str, Any]:
        devices, areas, entities = await self._registries("device", "area", "entity")
        if area and not S.match_area_ids(areas, area):
            return {"error": f"no area called {area!r}; list_areas shows the areas"}
        return S.devices_summary(devices, areas, entities, area=area, query=query)

    async def search_related(self, *, item_type: str, item_id: str) -> dict[str, Any]:
        (result,) = await self._ws_run(
            [{"type": "search/related", "item_type": item_type, "item_id": item_id}]
        )
        return {k: S.capped(list(v), 50) for k, v in (result or {}).items()}

    # -- services -----------------------------------------------------------

    async def list_services(self, *, domain: str | None) -> dict[str, Any]:
        payload = await self._get_json("/api/services")
        return S.services_summary(payload if isinstance(payload, list) else [], domain)

    async def call_service(
        self,
        *,
        domain: str,
        service: str,
        entity_id: str | None = None,
        data: dict[str, Any] | None = None,
        return_response: bool = False,
    ) -> dict[str, Any]:
        problem = _call_problem(domain=domain, service=service, entity_id=entity_id, data=data)
        if problem:
            return {"error": problem}
        resolved = self._resolve()
        if resolved is None:
            return {"error": _NOT_CONNECTED}
        # An empty target field aims at nothing and is only refused by the server.
        payload: dict[str, Any] = {
            k: v for k, v in (data or {}).items() if v or k not in _TARGET_KEYS
        }
        if entity_id:
            payload["entity_id"] = _joined(entity_id)
        path = f"/api/services/{domain}/{service}"
        resp = await self._request(
            "POST", path + ("?return_response" if return_response else ""), json=payload
        )
        if resp.status_code == 400:
            return {
                "error": f"Home Assistant rejected {domain}.{service}: {S.truncate(resp.text, 300)}"
            }
        resp.raise_for_status()
        body = resp.json()
        if return_response and isinstance(body, dict):
            changed = body.get("changed_states") or []
            return {
                "called": f"{domain}.{service}",
                "changed": [_summarize(s) for s in changed],
                "response": S.truncate(body.get("service_response"), 4000),
            }
        # Home Assistant answers with the entities whose state changed. Reading
        # that back is what lets the assistant say what actually happened rather
        # than "done" — the difference between a report and a guess.
        return {
            "called": f"{domain}.{service}",
            "changed": [_summarize(s) for s in body] if isinstance(body, list) else [],
        }

    # -- history ------------------------------------------------------------

    async def get_history(self, *, entity_id: str, hours: int) -> dict[str, Any]:
        ids = ",".join(e.strip() for e in entity_id.split(",") if e.strip())
        payload = await self._get_json(
            f"/api/history/period/{_since(hours)}",
            params={"filter_entity_id": ids, "minimal_response": "", "no_attributes": ""},
        )
        out = S.history_summary(payload if isinstance(payload, list) else [])
        out["hours"] = hours
        return out

    async def get_logbook(self, *, entity_id: str | None, hours: int) -> dict[str, Any]:
        params = {"end_time": datetime.now(UTC).isoformat()}
        if entity_id:
            params["entity"] = entity_id
        payload = await self._get_json(f"/api/logbook/{_since(hours)}", params=params)
        out = S.logbook_summary(payload if isinstance(payload, list) else [])
        out["hours"] = hours
        return out

    async def list_calendar_events(self, *, entity_id: str | None, hours: int) -> dict[str, Any]:
        if not entity_id:
            resp = await self._request("GET", "/api/calendars")
            if resp.status_code == 404:
                # The calendar integration is not loaded: no calendars, not a failure.
                return {
                    "total": 0,
                    "returned": 0,
                    "calendars": [],
                    "note": "no calendar integration",
                }
            resp.raise_for_status()
            calendars = resp.json()
            return S.capped(calendars if isinstance(calendars, list) else [], 50, "calendars")
        now = datetime.now(UTC)
        resp = await self._request(
            "GET",
            f"/api/calendars/{entity_id}",
            params={"start": now.isoformat(), "end": (now + timedelta(hours=hours)).isoformat()},
        )
        if resp.status_code in (400, 404):
            return {"error": f"no calendar called {entity_id!r} in Home Assistant"}
        resp.raise_for_status()
        events = resp.json()
        return S.calendar_events_summary(events if isinstance(events, list) else [])

    # -- automations, scripts, scenes --------------------------------------

    async def get_definition(self, *, entity_id: str) -> dict[str, Any]:
        kind = _kind_of(entity_id)
        if kind == "scene":
            config_id = await self._config_id(entity_id)
            resp = await self._request("GET", f"/api/config/scene/config/{config_id}")
            if resp.status_code == 404:
                return {"error": f"no stored definition for {entity_id}"}
            resp.raise_for_status()
            config = resp.json()
        else:
            (result,) = await self._ws_run([{"type": f"{kind}/config", "entity_id": entity_id}])
            config = (result or {}).get("config")
        text = S.truncate(config, _DEFINITION_LIMIT)
        if len(text) >= _DEFINITION_LIMIT:
            return {"entity_id": entity_id, "kind": kind, "config_truncated": text}
        return {"entity_id": entity_id, "kind": kind, "config": config}

    async def get_traces(self, *, entity_id: str, run_id: str | None) -> dict[str, Any]:
        kind = _kind_of(entity_id)
        if kind == "scene":
            raise _BadArgs("scenes have no traces; use an automation.* or script.* entity")
        item_id = (
            await self._config_id(entity_id) if kind == "automation" else entity_id.split(".", 1)[1]
        )
        if run_id:
            (trace,) = await self._ws_run(
                [{"type": "trace/get", "domain": kind, "item_id": item_id, "run_id": run_id}]
            )
            return S.trace_detail(trace or {})
        (traces,) = await self._ws_run([{"type": "trace/list", "domain": kind, "item_id": item_id}])
        return S.traces_summary(traces or [])

    async def _save(self, kind: str, key: str, config: dict[str, Any]) -> dict[str, Any]:
        body = dict(config)
        if kind != "script":
            body["id"] = key
        resp = await self._request(
            "POST", f"/api/config/{kind}/config/{quote(key, safe='')}", json=body
        )
        if resp.status_code == 400:
            return {"error": f"Home Assistant rejected the {kind}: {S.truncate(resp.text, 500)}"}
        resp.raise_for_status()
        return {
            "saved": True,
            "kind": kind,
            "id": key,
            "note": (
                f"Home Assistant validated and stored it and reloads {kind}s; "
                "read it back with get_definition or list_entities before saying it works."
            ),
        }

    async def save_definition(
        self, kind: str, *, config: dict[str, Any], entity_id: str | None, object_id: str | None
    ) -> dict[str, Any]:
        if kind == "script":
            key = object_id or (entity_id.split(".", 1)[1] if entity_id else None)
            if not key:
                raise _BadArgs("save_script needs object_id (the script key)")
        elif entity_id:
            key = await self._config_id(entity_id)
        else:
            key = str(config.get("id") or int(time.time() * 1000))
        return await self._save(kind, key, config)

    async def delete_definition(self, *, entity_id: str) -> dict[str, Any]:
        kind = _kind_of(entity_id)
        key = entity_id.split(".", 1)[1] if kind == "script" else await self._config_id(entity_id)
        resp = await self._request("DELETE", f"/api/config/{kind}/config/{quote(key, safe='')}")
        if resp.status_code in (400, 404):
            return {"error": f"no stored definition for {entity_id}"}
        resp.raise_for_status()
        return {"deleted": True, "kind": kind, "entity_id": entity_id}

    # -- diagnostics, dashboards, backups ----------------------------------

    async def list_issues(self) -> dict[str, Any]:
        (result,) = await self._ws_run([{"type": "repairs/list_issues"}])
        return S.issues_summary(result or {})

    async def get_logs(self) -> dict[str, Any]:
        (result,) = await self._ws_run([{"type": "system_log/list"}])
        return S.logs_summary(result or [])

    async def check_config(self) -> dict[str, Any]:
        resp = await self._request("POST", "/api/config/core/check_config")
        resp.raise_for_status()
        body = resp.json()
        return {k: body.get(k) for k in ("result", "errors", "warnings")}

    async def render_template(self, *, template: str) -> dict[str, Any]:
        resp = await self._request("POST", "/api/template", json={"template": template})
        if resp.status_code == 400:
            return {"error": f"template error: {S.truncate(resp.text, 500)}"}
        resp.raise_for_status()
        return {"rendered": S.truncate(resp.text, 4000)}

    async def get_dashboard(self, *, url_path: str | None) -> dict[str, Any]:
        try:
            (config,) = await self._ws_run(
                [{"type": "lovelace/config", "url_path": url_path or None, "force": False}]
            )
        except (
            HomeAssistantCommandError
        ) as exc:  # quiet on purpose: a generated dashboard is an answer, not a failure
            if exc.code != "config_not_found":
                raise
            if url_path:
                return {"error": f"no dashboard at {url_path!r} in Home Assistant"}
            # The default dashboard is generated from the entities; nothing is stored.
            return {"auto_generated": True, "views": []}
        return S.dashboard_summary(config or {})

    async def get_backups(self) -> dict[str, Any]:
        (info,) = await self._ws_run([{"type": "backup/info"}])
        return S.backups_summary(info or {})

    async def create_backup(self) -> dict[str, Any]:
        (result,) = await self._ws_run([{"type": "backup/generate_with_automatic_settings"}])
        return {
            "started": True,
            "job": (result or {}).get("backup_job_id"),
            "note": "A backup runs in the background; check get_backups for completion.",
        }

    # -- Tool protocol ------------------------------------------------------

    def risk_tier_for_args(self, args: dict[str, Any]) -> str:
        """Per-action risk tier (consulted by ``RiskTierEvaluator``).

        Reads are ``safe``. Every change is ``ask``: a service call, saving or
        deleting an automation/script/scene, and starting a backup. The only
        exception is a response-only data service (forecasts, calendar events,
        to-do items) called with ``return_response``. An unrecognised action
        stays conservative (``ask``), never silently safe."""
        action = (args.get("action") or "list_entities").strip()
        if action == "call_service":
            name = f"{args.get('domain') or ''}.{args.get('service') or ''}"
            if args.get("return_response") and name in _READ_ONLY_SERVICES:
                return "safe"
            return "ask"
        if action in _ACTIONS and action not in _WRITE_ACTIONS:
            return "safe"
        return "ask"

    def _handlers(self) -> dict[str, Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]]:
        def definition(kind: str) -> Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]:
            def run(a: dict[str, Any]) -> Awaitable[dict[str, Any]]:
                config = _require(a, "config")
                if not isinstance(config, dict):
                    raise _BadArgs("config must be an object")
                return self.save_definition(
                    kind, config=config, entity_id=a.get("entity_id"), object_id=a.get("object_id")
                )

            return run

        return {
            "list_entities": lambda a: self.list_entities(
                domain_filter=a.get("domain_filter"), area=a.get("area"), query=a.get("query")
            ),
            "get_state": lambda a: self.get_state(
                entity_id=_require(a, "entity_id"), full_attributes=bool(a.get("full_attributes"))
            ),
            "get_overview": lambda a: self.get_overview(),
            "list_areas": lambda a: self.list_areas(),
            "list_devices": lambda a: self.list_devices(area=a.get("area"), query=a.get("query")),
            "list_services": lambda a: self.list_services(domain=a.get("domain")),
            "get_history": lambda a: self.get_history(
                entity_id=_require(a, "entity_id"), hours=_hours(a.get("hours"))
            ),
            "get_logbook": lambda a: self.get_logbook(
                entity_id=a.get("entity_id"), hours=_hours(a.get("hours"))
            ),
            "list_calendar_events": lambda a: self.list_calendar_events(
                entity_id=a.get("entity_id"), hours=_hours(a.get("hours"), default=168)
            ),
            "get_definition": lambda a: self.get_definition(entity_id=_require(a, "entity_id")),
            "get_traces": lambda a: self.get_traces(
                entity_id=_require(a, "entity_id"), run_id=a.get("run_id")
            ),
            "search_related": lambda a: self.search_related(
                item_type=_require(a, "item_type"), item_id=_require(a, "item_id")
            ),
            "list_issues": lambda a: self.list_issues(),
            "get_logs": lambda a: self.get_logs(),
            "check_config": lambda a: self.check_config(),
            "render_template": lambda a: self.render_template(template=_require(a, "template")),
            "get_dashboard": lambda a: self.get_dashboard(url_path=a.get("url_path")),
            "get_backups": lambda a: self.get_backups(),
            "call_service": lambda a: self.call_service(
                domain=_require(a, "domain"),
                service=_require(a, "service"),
                entity_id=a.get("entity_id"),
                data=a.get("data") if isinstance(a.get("data"), dict) else None,
                return_response=bool(a.get("return_response")),
            ),
            "save_automation": definition("automation"),
            "save_script": definition("script"),
            "save_scene": definition("scene"),
            "delete_definition": lambda a: self.delete_definition(
                entity_id=_require(a, "entity_id")
            ),
            "create_backup": lambda a: self.create_backup(),
        }

    async def execute(self, args: dict[str, Any], ctx: ExecutionContext) -> ToolResult:
        action = (args.get("action") or "list_entities").strip()
        handler = self._handlers().get(action)
        if handler is None:
            return ToolResult(success=False, output=None, error=f"unknown action {action!r}")
        try:
            out = await handler(args)
        except (
            _BadArgs
        ) as exc:  # quiet on purpose: a bad argument goes back to the model as the error text
            return ToolResult(success=False, output=None, error=str(exc))
        except Exception as exc:  # broad-except: failed; carrying on with the fallback
            log.warning("execute: %s failed; carrying on with the fallback", action, exc_info=True)
            return ToolResult(success=False, output=None, error=self._explain(exc))

        if isinstance(out, dict) and out.get("error"):
            return ToolResult(success=False, output=None, error=out["error"])
        return ToolResult(success=True, output=out)

    @staticmethod
    def _explain(exc: Exception) -> str:
        """Turn a transport failure into something a person can act on.

        Home Assistant lives on the home network, so the common failure is not
        a bad token but an unreachable server — Dodaios running on a different
        machine, a VPN, or a container. "ConnectError" tells the user nothing;
        naming the likely cause tells them what to check.
        """
        import httpx

        if isinstance(exc, HomeAssistantCommandError):
            if exc.code == "auth_invalid":
                return (
                    "Home Assistant rejected the access token. Create a new "
                    "long-lived token in your Home Assistant profile and reconnect "
                    "the plugin."
                )
            if exc.code == "unauthorized":
                return _NEEDS_ADMIN
            if exc.code == "unknown_command":
                return _NOT_OFFERED
            if exc.code == "not_found":
                return f"Home Assistant found no such item ({exc.message or 'not found'})."
            return f"Home Assistant refused the request: {exc.message or exc.code}"
        if isinstance(exc, httpx.ConnectError | httpx.ConnectTimeout | OSError | TimeoutError):
            return (
                "Could not reach Home Assistant. It runs on your home network, "
                "so check that this machine can reach that address (a VPN, a "
                "container or a remote server will not see it)."
            )
        if isinstance(exc, httpx.HTTPStatusError):
            status = exc.response.status_code
            if status == 401:
                return (
                    "Home Assistant rejected the request (401). Either the access "
                    "token is no longer valid — create a new long-lived token and "
                    "reconnect the plugin — or this needs an administrator account."
                )
            if status == 404:
                return _NOT_OFFERED
        return str(exc)
