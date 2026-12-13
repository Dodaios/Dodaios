"""Expanded Home Assistant connector — registries, diagnostics, definitions, risk.

Driven against ``httpx.MockTransport`` and an in-memory WebSocket that speaks Home
Assistant's auth + command protocol; no credentials, network or home mutation.
Each test names the acceptance criterion it covers
(docs/features/nelson-home-assistant-connector/spec.md).
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from dodaios.plugins.tool.home_assistant_rest import HomeAssistantRestTool
from dodaios.plugins.tool.home_assistant_ws import websocket_url

BASE = "http://ha.test:8123"
TOKEN = "llat-secret"  # noqa: S105 - fake token

FLOORS = [{"floor_id": "ground", "name": "Ground floor", "level": 0}]
AREAS = [
    {"area_id": "kitchen", "name": "Kitchen", "floor_id": "ground", "aliases": ["Cozinha"]},
    {"area_id": "bedroom", "name": "Bedroom", "floor_id": None, "aliases": []},
]
LABELS = [{"label_id": "security", "name": "Security"}]
DEVICES = [
    {"id": "dev-lamp", "name": "Lamp", "manufacturer": "Tuya", "model": "L1", "area_id": "kitchen"},
    {
        "id": "dev-tv",
        "name": "TV",
        "name_by_user": "Bedroom TV",
        "manufacturer": "Samsung",
        "model": "Q",
        "area_id": "bedroom",
        "disabled_by": None,
    },
]
ENTITY_REGISTRY = [
    {"entity_id": "light.kitchen", "device_id": "dev-lamp", "area_id": None},
    {"entity_id": "media_player.tv", "device_id": "dev-tv", "area_id": None},
    {"entity_id": "sensor.kitchen_temp", "device_id": None, "area_id": "kitchen"},
]
STATES = [
    {"entity_id": "light.kitchen", "state": "on", "attributes": {"friendly_name": "Kitchen light"}},
    {"entity_id": "media_player.tv", "state": "off", "attributes": {"friendly_name": "TV"}},
    {"entity_id": "sensor.kitchen_temp", "state": "21", "attributes": {"friendly_name": "Temp"}},
    {
        "entity_id": "automation.porch",
        "state": "on",
        "attributes": {"friendly_name": "Porch", "id": "1700000000000"},
    },
    {"entity_id": "automation.yaml_only", "state": "on", "attributes": {"friendly_name": "Y"}},
    {"entity_id": "scene.movie", "state": "unknown", "attributes": {"id": "scene-1"}},
    {
        "entity_id": "camera.door",
        "state": "idle",
        "attributes": {
            "access_token": "cam-secret",
            "entity_picture": "/api/camera_proxy/x?token=t",
            "friendly_name": "Door",
            "model_name": "C" * 500,
            "api_key_hint": "k",
        },
    },
]


class FakeHomeAssistantSocket:
    """In-memory Home Assistant WebSocket: auth handshake, then scripted results."""

    def __init__(self, results: dict[str, Any], *, accept_token: bool = True) -> None:
        self.results = results
        self.accept_token = accept_token
        self.sent: list[dict[str, Any]] = []
        self.urls: list[str] = []
        self._outbox: list[dict[str, Any]] = []

    def __call__(self, url: str) -> FakeHomeAssistantSocket:
        self.urls.append(url)
        self._outbox = [{"type": "auth_required"}]
        return self

    async def __aenter__(self) -> FakeHomeAssistantSocket:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def send(self, text: str) -> None:
        msg = json.loads(text)
        self.sent.append(msg)
        if msg.get("type") == "auth":
            ok = self.accept_token and msg.get("access_token") == TOKEN
            self._outbox.append({"type": "auth_ok" if ok else "auth_invalid"})
            return
        outcome = self.results.get(msg["type"])
        # An unrelated event frame first: the client must skip it.
        self._outbox.append({"id": 999, "type": "event", "event": {}})
        if isinstance(outcome, Exception):
            code = str(outcome)
            self._outbox.append(
                {
                    "id": msg["id"],
                    "type": "result",
                    "success": False,
                    "error": {"code": code, "message": f"{code} msg"},
                }
            )
        elif callable(outcome):
            self._outbox.append(
                {"id": msg["id"], "type": "result", "success": True, "result": outcome(msg)}
            )
        else:
            self._outbox.append(
                {"id": msg["id"], "type": "result", "success": True, "result": outcome}
            )

    async def recv(self) -> str:
        return json.dumps(self._outbox.pop(0))

    def commands(self) -> list[dict[str, Any]]:
        return [m for m in self.sent if m.get("type") != "auth"]


REGISTRIES = {
    "config/floor_registry/list": FLOORS,
    "config/area_registry/list": AREAS,
    "config/label_registry/list": LABELS,
    "config/device_registry/list": DEVICES,
    "config/entity_registry/list": ENTITY_REGISTRY,
}


def _http(seen: list[httpx.Request], routes: dict[tuple[str, str], Any] | None = None):
    routes = routes or {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        for (method, prefix), response in routes.items():
            if request.method == method and path.startswith(prefix):
                return response(request) if callable(response) else response
        if path == "/api/states":
            return httpx.Response(200, json=STATES)
        if path.startswith("/api/states/"):
            entity = path.rsplit("/", 1)[-1]
            for s in STATES:
                if s["entity_id"] == entity:
                    return httpx.Response(200, json=s)
            return httpx.Response(404, json={"message": "Entity not found."})
        return httpx.Response(404, json={"message": "not found"})

    return handler


def _tool(seen: list[httpx.Request] | None = None, routes=None, ws: Any = None):
    seen = seen if seen is not None else []
    return HomeAssistantRestTool(
        connection_provider=lambda: (BASE, TOKEN),
        transport=httpx.MockTransport(_http(seen, routes)),
        ws_connect=ws or FakeHomeAssistantSocket(dict(REGISTRIES)),
    )


async def _run(tool: HomeAssistantRestTool, **args: Any):
    return await tool.execute(args, ctx=None)  # type: ignore[arg-type]


def test_websocket_url_follows_the_scheme() -> None:
    assert websocket_url("http://h:8123/") == "ws://h:8123/api/websocket"
    assert websocket_url("https://h") == "wss://h/api/websocket"


# AC-01
async def test_list_areas_joins_floors_and_returns_labels() -> None:
    result = await _run(_tool(), action="list_areas")
    assert result.success
    kitchen = next(a for a in result.output["areas"] if a["area_id"] == "kitchen")
    assert kitchen["floor"] == "Ground floor"
    assert result.output["labels"] == [{"label_id": "security", "name": "Security"}]


# AC-02
async def test_area_filter_uses_entity_and_device_area_by_name_or_alias() -> None:
    result = await _run(_tool(), action="list_entities", area="cozinha")
    assert result.success
    ids = {e["entity_id"] for e in result.output["entities"]}
    assert ids == {"light.kitchen", "sensor.kitchen_temp"}
    assert all(e["area"] == "Kitchen" for e in result.output["entities"])


async def test_unknown_area_says_how_to_find_areas() -> None:
    result = await _run(_tool(), action="list_entities", area="garage")
    assert not result.success
    assert "list_areas" in result.error


async def test_query_filters_on_name_or_id() -> None:
    result = await _run(_tool(), action="list_entities", query="kitchen light")
    assert [e["entity_id"] for e in result.output["entities"]] == ["light.kitchen"]


# AC-03
async def test_list_devices_filters_by_area_and_counts_entities() -> None:
    result = await _run(_tool(), action="list_devices", area="Bedroom")
    assert result.success
    assert result.output["devices"] == [
        {
            "device_id": "dev-tv",
            "name": "Bedroom TV",
            "manufacturer": "Samsung",
            "model": "Q",
            "area": "Bedroom",
            "disabled": False,
            "entities": 1,
        }
    ]


# AC-04
SERVICES = [
    {
        "domain": "light",
        "services": {
            "turn_on": {
                "description": "Turn on",
                "target": {"entity": {}},
                "fields": {
                    "brightness_pct": {"selector": {"number": {}}, "example": 50},
                    "advanced_fields": {"fields": {"flash": {"selector": {"select": {}}}}},
                },
            },
            "turn_off": {"fields": {}},
        },
    },
    {
        "domain": "weather",
        "services": {
            "get_forecasts": {
                "fields": {"type": {"required": True, "selector": {"select": {}}}},
                "response": {"optional": False},
            },
        },
    },
]


async def test_list_services_catalog_and_domain_detail() -> None:
    routes = {("GET", "/api/services"): httpx.Response(200, json=SERVICES)}
    catalog = await _run(_tool(routes=routes), action="list_services")
    assert catalog.output["services"]["light"] == ["turn_off", "turn_on"]
    detail = await _run(_tool(routes=routes), action="list_services", domain="weather")
    (svc,) = detail.output["services"]
    assert svc["service"] == "weather.get_forecasts"
    assert svc["returns_response"] == "only"
    assert svc["fields"] == [{"name": "type", "required": True, "type": "select"}]
    light = await _run(_tool(routes=routes), action="list_services", domain="light")
    turn_on = next(s for s in light.output["services"] if s["service"] == "light.turn_on")
    assert {f["name"] for f in turn_on["fields"]} == {"brightness_pct", "flash"}
    assert turn_on["accepts_target"] is True


# AC-05, AC-20
async def test_full_attributes_never_include_credentials() -> None:
    result = await _run(_tool(), action="get_state", entity_id="camera.door", full_attributes=True)
    attrs = result.output["attributes"]
    assert "access_token" not in attrs and "entity_picture" not in attrs
    assert "api_key_hint" not in attrs
    assert len(attrs["model_name"]) == 300
    assert "cam-secret" not in json.dumps(result.output)


# AC-06
async def test_history_needs_an_entity_clamps_hours_and_caps_changes() -> None:
    assert not (await _run(_tool(), action="get_history")).success
    series = [
        [{"entity_id": "sensor.t", "state": "1", "last_changed": "a"}]
        + [{"state": str(i), "last_changed": f"t{i}"} for i in range(80)]
    ]
    seen: list[httpx.Request] = []
    routes = {("GET", "/api/history/period/"): httpx.Response(200, json=series)}
    result = await _run(_tool(seen, routes), action="get_history", entity_id="sensor.t", hours=999)
    assert result.output["hours"] == 168
    entry = result.output["entities"]["sensor.t"]
    assert entry["changes_total"] == 81 and len(entry["changes"]) == 50
    assert entry["changes"][-1]["state"] == "79"
    assert seen[-1].url.params["filter_entity_id"] == "sensor.t"
    assert "minimal_response" in seen[-1].url.params


# AC-07
async def test_logbook_caps_and_passes_entity() -> None:
    entries = [
        {"when": f"w{i}", "name": "Porch", "entity_id": "light.p", "state": "on"} for i in range(70)
    ]
    seen: list[httpx.Request] = []
    routes = {("GET", "/api/logbook/"): httpx.Response(200, json=entries)}
    result = await _run(_tool(seen, routes), action="get_logbook", entity_id="light.p")
    assert result.output["total"] == 70 and result.output["returned"] == 50
    assert result.output["entries"][-1]["when"] == "w69"
    assert seen[-1].url.params["entity"] == "light.p"


# AC-08
async def test_traces_resolve_the_automation_id_and_summarize_runs() -> None:
    runs = [
        {
            "run_id": "r1",
            "timestamp": {"start": "2026-12-12T08:00"},
            "state": "stopped",
            "script_execution": "failed_conditions",
            "trigger": "state of sensor.door",
        },
        {
            "run_id": "r2",
            "timestamp": {"start": "2026-12-12T09:00"},
            "state": "stopped",
            "script_execution": "error",
            "error": "Unable to find service light.turnon",
        },
    ]
    detail = {
        "script_execution": "error",
        "trace": {
            "trigger/0": [{"path": "trigger/0"}],
            "action/0": [{"path": "action/0", "error": "Unable to find service light.turnon"}],
        },
    }
    ws = FakeHomeAssistantSocket({"trace/list": runs, "trace/get": detail})
    tool = _tool(ws=ws)
    listing = await _run(tool, action="get_traces", entity_id="automation.porch")
    assert [r["run_id"] for r in listing.output["runs"]] == ["r2", "r1"]
    assert ws.commands()[-1] == {
        "id": 1,
        "type": "trace/list",
        "domain": "automation",
        "item_id": "1700000000000",
    }
    one = await _run(tool, action="get_traces", entity_id="automation.porch", run_id="r2")
    assert one.output["result"] == "error"
    assert {"path": "action/0", "error": "Unable to find service light.turnon"} in one.output[
        "steps"
    ]


async def test_yaml_only_automation_explains_it_is_not_editable() -> None:
    result = await _run(_tool(), action="get_traces", entity_id="automation.yaml_only")
    assert not result.success and "YAML" in result.error


# AC-09
async def test_issues_drop_ignored_and_logs_are_capped() -> None:
    issues = {
        "issues": [
            {"domain": "hacs", "issue_id": "a", "severity": "warning", "ignored": False},
            {"domain": "x", "issue_id": "b", "ignored": True},
            {"domain": "y", "issue_id": "c", "dismissed_version": "2026.1"},
        ]
    }
    logs = [{"level": "ERROR", "name": "custom.lock", "message": ["boom " * 200], "count": 3}] * 30
    ws = FakeHomeAssistantSocket({"repairs/list_issues": issues, "system_log/list": logs})
    tool = _tool(ws=ws)
    result = await _run(tool, action="list_issues")
    assert [i["issue_id"] for i in result.output["issues"]] == ["a"]
    log_result = await _run(tool, action="get_logs")
    assert log_result.output["total"] == 30 and log_result.output["returned"] == 20
    assert len(log_result.output["entries"][0]["message"]) == 300


# AC-10
async def test_check_config_returns_home_assistants_verdict() -> None:
    routes = {
        ("POST", "/api/config/core/check_config"): httpx.Response(
            200, json={"result": "invalid", "errors": "Integration error: foo", "warnings": None}
        )
    }
    result = await _run(_tool(routes=routes), action="check_config")
    assert result.output == {
        "result": "invalid",
        "errors": "Integration error: foo",
        "warnings": None,
    }


# AC-11
async def test_get_definition_for_automation_script_and_scene() -> None:
    ws = FakeHomeAssistantSocket(
        {
            "automation/config": {"config": {"alias": "Porch", "triggers": []}},
            "script/config": {"config": {"alias": "Morning", "sequence": []}},
        }
    )
    routes = {
        ("GET", "/api/config/scene/config/scene-1"): httpx.Response(
            200, json={"id": "scene-1", "entities": {"light.kitchen": "on"}}
        )
    }
    tool = _tool(routes=routes, ws=ws)
    auto = await _run(tool, action="get_definition", entity_id="automation.porch")
    assert auto.output["config"]["alias"] == "Porch"
    script = await _run(tool, action="get_definition", entity_id="script.morning")
    assert script.output["kind"] == "script"
    scene = await _run(tool, action="get_definition", entity_id="scene.movie")
    assert scene.output["config"]["entities"] == {"light.kitchen": "on"}
    bad = await _run(tool, action="get_definition", entity_id="light.kitchen")
    assert not bad.success


# AC-12
async def test_save_automation_posts_to_the_resolved_or_new_id() -> None:
    seen: list[httpx.Request] = []
    routes = {("POST", "/api/config/"): httpx.Response(200, json={"result": "ok"})}
    tool = _tool(seen, routes)
    config = {
        "alias": "Night",
        "triggers": [{"trigger": "sun", "event": "sunset"}],
        "actions": [{"action": "light.turn_on", "target": {"entity_id": "light.kitchen"}}],
    }
    edited = await _run(tool, action="save_automation", entity_id="automation.porch", config=config)
    assert edited.success and edited.output["id"] == "1700000000000"
    assert seen[-1].url.path == "/api/config/automation/config/1700000000000"
    assert json.loads(seen[-1].content)["id"] == "1700000000000"
    new = await _run(tool, action="save_automation", config=config)
    assert new.output["id"].isdigit() and seen[-1].url.path.endswith(new.output["id"])
    script = await _run(tool, action="save_script", object_id="good_night", config={"sequence": []})
    assert script.success and seen[-1].url.path == "/api/config/script/config/good_night"
    assert "id" not in json.loads(seen[-1].content)


async def test_rejected_definition_is_an_error_not_a_save() -> None:
    routes = {
        ("POST", "/api/config/"): httpx.Response(
            400, json={"message": "Message malformed: required key not provided @ data['triggers']"}
        )
    }
    result = await _run(_tool(routes=routes), action="save_scene", config={"name": "x"})
    assert not result.success
    assert "triggers" in result.error


async def test_save_needs_a_config_object() -> None:
    assert not (await _run(_tool(), action="save_automation")).success
    assert not (await _run(_tool(), action="save_script", config={"sequence": []})).success


# AC-13
async def test_delete_definition_targets_kind_and_id() -> None:
    seen: list[httpx.Request] = []
    routes = {("DELETE", "/api/config/"): httpx.Response(200, json={"result": "ok"})}
    tool = _tool(seen, routes)
    assert (await _run(tool, action="delete_definition", entity_id="scene.movie")).success
    assert seen[-1].method == "DELETE" and seen[-1].url.path == "/api/config/scene/config/scene-1"
    assert (await _run(tool, action="delete_definition", entity_id="script.morning")).success
    assert seen[-1].url.path == "/api/config/script/config/morning"


# AC-14
async def test_backups_listed_and_created() -> None:
    info = {
        "backups": [
            {"backup_id": "b1", "name": "Old", "date": "2026-11-01"},
            {"backup_id": "b2", "name": "New", "date": "2026-12-01"},
        ],
        "last_completed_automatic_backup": "2026-12-01",
    }
    ws = FakeHomeAssistantSocket(
        {"backup/info": info, "backup/generate_with_automatic_settings": {"backup_job_id": "j"}}
    )
    tool = _tool(ws=ws)
    listed = await _run(tool, action="get_backups")
    assert [b["backup_id"] for b in listed.output["backups"]] == ["b2", "b1"]
    assert listed.output["last_completed_automatic_backup"] == "2026-12-01"
    created = await _run(tool, action="create_backup")
    assert created.output["started"] and created.output["job"] == "j"


# AC-15, AC-20
async def test_overview_reports_counts_but_no_location_or_url() -> None:
    config = {
        "version": "2026.6.4",
        "location_name": "Home",
        "time_zone": "America/Sao_Paulo",
        "latitude": -23.5,
        "longitude": -46.6,
        "elevation": 760,
        "internal_url": "http://10.0.0.2:8123",
        "external_url": "https://x.example",
        "unit_system": {"temperature": "°C"},
        "components": ["light", "tuya", "light.tuya"],
    }
    ws = FakeHomeAssistantSocket(
        {
            **REGISTRIES,
            "get_config": config,
            "auth/current_user": {"is_admin": True, "name": "Owner"},
            "repairs/list_issues": RuntimeError("unauthorized"),
        }
    )
    result = await _run(_tool(ws=ws), action="get_overview")
    out = result.output
    assert out["version"] == "2026.6.4" and out["token_user_is_admin"] is True
    assert out["areas"] == 2 and out["devices"] == 2 and out["entities"] == len(STATES)
    assert out["integrations"] == ["light", "tuya"]
    assert "active_repairs" not in out
    text = json.dumps(out)
    for leaked in ("-23.5", "-46.6", "760", "10.0.0.2", "x.example", TOKEN):
        assert leaked not in text


# AC-16
async def test_search_related_forwards_type_and_id() -> None:
    ws = FakeHomeAssistantSocket({"search/related": {"automation": ["automation.porch"]}})
    result = await _run(_tool(ws=ws), action="search_related", item_type="area", item_id="kitchen")
    assert result.output["automation"]["items"] == ["automation.porch"]
    assert ws.commands()[-1]["item_type"] == "area"


# AC-17
async def test_template_dashboard_and_calendars() -> None:
    routes = {
        ("POST", "/api/template"): httpx.Response(200, text="x" * 5000),
        ("GET", "/api/calendars/calendar.home"): httpx.Response(
            200,
            json=[
                {"summary": "Trash", "start": {"date": "2026-12-13"}, "end": {"date": "2026-12-14"}}
            ],
        ),
        ("GET", "/api/calendars"): httpx.Response(
            200, json=[{"entity_id": "calendar.home", "name": "Home"}]
        ),
    }
    dashboard = {
        "title": "Home",
        "views": [
            {
                "title": "Main",
                "path": "main",
                "cards": [
                    {"type": "entities"},
                    {"type": "vertical-stack", "cards": [{"type": "tile"}]},
                ],
            },
            {"title": "Sections", "type": "sections", "sections": [{"cards": [{"type": "tile"}]}]},
        ],
    }
    ws = FakeHomeAssistantSocket({"lovelace/config": dashboard})
    tool = _tool(routes=routes, ws=ws)
    rendered = await _run(tool, action="render_template", template="{{ states | count }}")
    assert len(rendered.output["rendered"]) == 4000
    board = await _run(tool, action="get_dashboard")
    assert board.output["views"][0]["card_types"] == {"entities": 1, "vertical-stack": 1, "tile": 1}
    assert board.output["views"][1]["cards"] == 1
    cals = await _run(tool, action="list_calendar_events")
    assert cals.output["calendars"][0]["entity_id"] == "calendar.home"
    events = await _run(tool, action="list_calendar_events", entity_id="calendar.home")
    assert events.output["events"][0] == {
        "summary": "Trash",
        "start": "2026-12-13",
        "end": "2026-12-14",
    }


async def test_generated_dashboard_and_missing_calendar_integration_are_not_failures() -> None:
    ws = FakeHomeAssistantSocket({"lovelace/config": RuntimeError("config_not_found")})
    routes = {("GET", "/api/calendars"): httpx.Response(404, json={"message": "Not found"})}
    tool = _tool(routes=routes, ws=ws)
    board = await _run(tool, action="get_dashboard")
    assert board.success and board.output["auto_generated"] is True
    named = await _run(tool, action="get_dashboard", url_path="energy-x")
    assert not named.success and "energy-x" in named.error
    cals = await _run(tool, action="list_calendar_events")
    assert cals.success and cals.output["total"] == 0


async def test_response_service_returns_its_data() -> None:
    seen: list[httpx.Request] = []
    routes = {
        ("POST", "/api/services/weather/get_forecasts"): httpx.Response(
            200, json={"changed_states": [], "service_response": {"weather.home": {"forecast": []}}}
        )
    }
    result = await _run(
        _tool(seen, routes),
        action="call_service",
        domain="weather",
        service="get_forecasts",
        entity_id="weather.home",
        data={"type": "daily"},
        return_response=True,
    )
    assert result.success and "weather.home" in result.output["response"]
    assert "return_response" in str(seen[-1].url)


# AC-18
@pytest.mark.parametrize(
    ("args", "tier"),
    [
        ({"action": "list_entities"}, "safe"),
        ({"action": "get_state"}, "safe"),
        ({"action": "get_overview"}, "safe"),
        ({"action": "list_areas"}, "safe"),
        ({"action": "list_devices"}, "safe"),
        ({"action": "list_services"}, "safe"),
        ({"action": "get_history"}, "safe"),
        ({"action": "get_logbook"}, "safe"),
        ({"action": "get_definition"}, "safe"),
        ({"action": "get_traces"}, "safe"),
        ({"action": "search_related"}, "safe"),
        ({"action": "list_issues"}, "safe"),
        ({"action": "get_logs"}, "safe"),
        ({"action": "check_config"}, "safe"),
        ({"action": "render_template"}, "safe"),
        ({"action": "get_dashboard"}, "safe"),
        ({"action": "list_calendar_events"}, "safe"),
        ({"action": "get_backups"}, "safe"),
        ({"action": "call_service", "domain": "light", "service": "turn_on"}, "ask"),
        ({"action": "call_service", "domain": "lock", "service": "unlock"}, "ask"),
        ({"action": "call_service", "domain": "weather", "service": "get_forecasts"}, "ask"),
        (
            {
                "action": "call_service",
                "domain": "weather",
                "service": "get_forecasts",
                "return_response": True,
            },
            "safe",
        ),
        (
            {
                "action": "call_service",
                "domain": "light",
                "service": "turn_on",
                "return_response": True,
            },
            "ask",
        ),
        ({"action": "save_automation"}, "ask"),
        ({"action": "save_script"}, "ask"),
        ({"action": "save_scene"}, "ask"),
        ({"action": "delete_definition"}, "ask"),
        ({"action": "create_backup"}, "ask"),
        ({"action": "restart_everything"}, "ask"),
    ],
)
def test_reads_are_safe_and_every_change_asks(args: dict[str, Any], tier: str) -> None:
    assert HomeAssistantRestTool().risk_tier_for_args(args) == tier


def test_every_schema_action_has_a_handler() -> None:
    tool = _tool()
    assert set(tool.schema["properties"]["action"]["enum"]) == set(tool._handlers())


# AC-19
@pytest.mark.parametrize(
    ("code", "needle"),
    [
        ("unauthorized", "administrator"),
        ("unknown_command", "does not offer"),
        ("not_found", "no such item"),
    ],
)
async def test_websocket_errors_are_explained(code: str, needle: str) -> None:
    ws = FakeHomeAssistantSocket({"backup/info": RuntimeError(code)})
    result = await _run(_tool(ws=ws), action="get_backups")
    assert not result.success and needle in result.error


async def test_rejected_token_on_the_websocket() -> None:
    ws = FakeHomeAssistantSocket({}, accept_token=False)
    result = await _run(_tool(ws=ws), action="list_areas")
    assert not result.success and "rejected the access token" in result.error


async def test_unconfigured_plugin_on_websocket_action() -> None:
    tool = HomeAssistantRestTool(
        connection_provider=lambda: (None, None), ws_connect=FakeHomeAssistantSocket({})
    )
    result = await _run(tool, action="list_areas")
    assert not result.success and "not connected" in result.error


# AC-21
def test_the_bundled_skill_names_exactly_the_connector_actions() -> None:
    from pathlib import Path

    from dodaios.skills.builtin import builtin_skill_path

    text = Path(builtin_skill_path("plugin-home_assistant")).read_text(encoding="utf-8")
    boundary = text.split("**The connector surface.**", 1)[1].split("\n", 1)[0]
    for action in HomeAssistantRestTool.schema["properties"]["action"]["enum"]:
        assert f"`{action}`" in boundary, action
