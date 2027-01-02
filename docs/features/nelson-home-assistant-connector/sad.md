---
title: Nelson Home Assistant connector expansion architecture
status: implemented-pending-review
updated_at: 2026-12-12
spec: docs/features/nelson-home-assistant-connector/spec.md
---

# Software architecture

## 1. Scope

One native tool, `home_assistant` (entry point
`dodaios.plugins.tool.home_assistant_rest:HomeAssistantRestTool`), gains read and
write actions. The entry point, tool name, connection storage and marketplace
auth stay unchanged, so existing connections keep working without reconnecting.

## 2. Building blocks

```mermaid
flowchart LR
    LLM[Nelson turn] -->|action + args| Tool[HomeAssistantRestTool]
    Tool -->|risk_tier_for_args| Safety[RiskTierEvaluator / ask gate]
    Tool --> REST[HTTP pool: /api/...]
    Tool --> WS[HomeAssistantWebSocket: one connection per action]
    Tool --> Sum[home_assistant_summaries: caps, redaction]
    REST --> HA[(Home Assistant)]
    WS --> HA
```

| Module | Responsibility |
| --- | --- |
| `home_assistant_rest.py` | Schema, action dispatch, per-action risk, REST calls, error explanation. |
| `home_assistant_ws.py` | Opens `ws(s)://<base>/api/websocket`, authenticates, sends one or more commands with increasing ids, returns results, maps HA error codes to `HomeAssistantCommandError`, closes. |
| `home_assistant_summaries.py` | Pure functions that shrink registry, service, history, logbook, trace, log, dashboard and backup payloads; attribute redaction; string truncation. |

Splitting keeps each file reviewable and makes the summaries unit-testable
without any transport.

## 3. Actions and transport

| Action | Transport | HA endpoint / command | Admin | Tier |
| --- | --- | --- | --- | --- |
| `list_entities` | REST (+WS when `area`) | `/api/states`; registries | no | safe |
| `get_state` | REST | `/api/states/<id>` | no | safe |
| `get_overview` | WS + REST | `get_config`, `auth/current_user`, registries, `repairs/list_issues`; `/api/states` | no | safe |
| `list_areas` | WS | floor, area, label registries | no | safe |
| `list_devices` | WS | device + area registries | no | safe |
| `list_services` | REST | `/api/services` | no | safe |
| `get_history` | REST | `/api/history/period/<start>` | no | safe |
| `get_logbook` | REST | `/api/logbook/<start>` | no | safe |
| `get_definition` | WS / REST | `automation/config`, `script/config`; `/api/config/scene/config/<id>` | automation, scene | safe |
| `get_traces` | WS | `trace/list`, `trace/get` | yes | safe |
| `search_related` | WS | `search/related` | no | safe |
| `list_issues` | WS | `repairs/list_issues` | no | safe |
| `get_logs` | WS | `system_log/list` | yes | safe |
| `check_config` | REST | `POST /api/config/core/check_config` (non-mutating) | yes | safe |
| `render_template` | REST | `POST /api/template` (non-mutating) | yes | safe |
| `get_dashboard` | WS | `lovelace/config` | no | safe |
| `list_calendar_events` | REST | `/api/calendars[/<id>]` | no | safe |
| `get_backups` | WS | `backup/info` | yes | safe |
| `call_service` | REST | `POST /api/services/<d>/<s>[?return_response]` | no | ask (safe for read-only response services) |
| `save_automation` / `save_scene` | REST | `POST /api/config/{automation,scene}/config/<id>` | yes | ask |
| `save_script` | REST | `POST /api/config/script/config/<key>` | yes | ask |
| `delete_definition` | REST | `DELETE /api/config/<kind>/config/<id>` | yes | ask |
| `create_backup` | WS | `backup/generate_with_automatic_settings` | yes | ask |

Automation and scene config ids are the `id` attribute of the entity's state, not
the entity id; the tool resolves them by reading the state first. A new automation
or scene without an id gets a millisecond timestamp id, the same scheme the HA
frontend uses. A script key is its object id.

## 4. Runtime: save an automation

```mermaid
sequenceDiagram
    participant N as Nelson
    participant G as Ask gate
    participant T as Tool
    participant H as Home Assistant
    N->>G: save_automation(config)
    G-->>N: echo-confirm to owner
    N->>T: confirmed call
    T->>H: POST /api/config/automation/config/<id>
    alt invalid
        H-->>T: 400 "Message malformed: ..."
        T-->>N: error, nothing saved
    else valid
        H-->>T: {"result": "ok"} then automation.reload
        T-->>N: saved id + entity hint
        N->>T: get_definition / get_state to verify
    end
```

## 5. Cross-cutting concepts

- **Risk.** `risk_tier_for_args` decides per call; unknown actions are `ask`.
  Blacklist/whitelist in the safety layer still win.
- **Redaction.** Attribute keys `access_token`, `entity_picture` and any key
  containing `token` or `password` are dropped. `get_overview` copies an explicit
  allowlist of config keys, so coordinates and URLs cannot leak by addition.
- **Caps.** Lists report `total` and `returned`; strings are truncated with a
  visible ellipsis.
- **Errors.** WebSocket `unauthorized` → admin token needed; `unknown_command` or
  HTTP 404 on an endpoint → not offered by this HA; `not_found` → no such item;
  HTTP 401 or `auth_invalid` → token rejected; connection failures keep the
  existing "cannot reach Home Assistant" text. HA's own validation message is
  passed through on 400.
- **Lifecycle.** Nothing is created at import or boot; the WebSocket opens inside
  the action and closes in `finally`.

## 6. Quality scenarios

| Scenario | Expected |
| --- | --- |
| 400 entities, `list_entities area=kitchen` | Only kitchen entities, cap 60, `total` correct. |
| Non-admin token, `get_traces` | "needs a Home Assistant administrator token". |
| HA without `backup` integration, `get_backups` | "not offered by this Home Assistant". |
| Camera entity `get_state full_attributes` | No `access_token`, no `entity_picture`. |

## 7. Decisions

- ADR 0001: one tool, per-call WebSocket, per-action risk tiers.
