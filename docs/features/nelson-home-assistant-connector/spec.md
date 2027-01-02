---
title: Nelson Home Assistant connector expansion
status: implemented-pending-review
updated_at: 2026-12-12
feature_size: L
owner: Dodaios plugins
predecessor: docs/features/nelson-home-assistant-expertise/spec.md
---

# Product specification

## 1. Context and evidence

The predecessor feature gave Nelson a detailed `plugin-home_assistant` skill but
kept the native `home_assistant` tool at three actions (`list_entities`,
`get_state`, `call_service`). The skill therefore had to say "knowledge only" for
areas, devices, service discovery, history, logbook, automations, scripts, scenes,
traces, repairs, logs, dashboards, calendars and backups. The owner asked for
Nelson to master the whole installation, which needs connector capabilities, not
more prose.

Evidence reviewed on 2026-12-12:

| Source | Observation | Authority and limit |
| --- | --- | --- |
| `dodaios/plugins/tool/home_assistant_rest.py` on `main` | Three actions, static `risk_tier = "ask"`, REST only, 60-entity cap, small attribute allowlist. | Current contract being extended. |
| Installed Home Assistant `2026.6.4` source (`/usr/src/homeassistant` in the local container) | REST: `/api/config`, `/api/services`, `/api/history/period`, `/api/logbook`, `/api/calendars`, `/api/template` (admin), `/api/config/core/check_config` (admin), `/api/config/{automation,scene}/config/<id>` and `/api/config/script/config/<key>` GET/POST/DELETE (admin; POST validates then reloads). WebSocket: `config/{area,floor,label,device,entity}_registry/list`, `search/related`, `repairs/list_issues`, `auth/current_user`, `get_config` (no admin); `automation/config`, `trace/list`, `trace/get`, `backup/info`, `backup/generate_with_automatic_settings`, `system_log/list` (admin); `script/config`, `lovelace/config`. | Read from source of the running version; a different HA version may differ, so every call handles `unknown_command`/404. |
| Read-only WebSocket probe with the connected token | `auth_ok`; `auth/current_user` reports `is_admin: true`, `is_owner: true`. | Proves admin-only actions are reachable for this owner; another user's token may be non-admin. No token or URL recorded. |
| `dodaios/core/protocols.py` | Tools may define `risk_tier_for_args` to refine the tier per call (`safe`, `monitor`, `ask`, `block`). | Mechanism used for per-action risk. |

## 2. Problem and users

Primary user: the person who owns the connected home and talks to Nelson. Today
Nelson cannot answer "what is in the kitchen", "why did the porch automation not
run", "what changed in the last hour", "which services does this light support",
"show me the automation" or "create an automation that…" from live data. It must
guess or decline. Secondary users: maintainers of the connector and reviewers of
its safety posture.

## 3. Goals

1. Give Nelson live read access to the installation's structure (areas, floors,
   labels, devices, registry entities and their area membership), its service
   catalog, its recent behavior (history, logbook, traces, logs, repairs) and its
   configuration objects (automations, scripts, scenes, dashboards, calendars,
   backups, config check, templates).
2. Give Nelson authorized write access to automation, script and scene
   definitions and to backup creation, in addition to the existing service call.
3. Keep reads frictionless and every write behind the existing `ask` gate.
4. Keep tool output small enough for a voice/chat turn and free of credentials
   and location coordinates.
5. Update the bundled skill so its "available now" language matches the new
   connector exactly.

## 4. Non-goals

- Dashboard editing, backup restore/delete, integration (config entry) setup,
  removal or reload, user management, firing raw events, camera images/streams,
  add-on/Supervisor management. These remain "requires another authorized tool".
- Subscriptions or a persistent WebSocket session; every call is request/response.
- Physical end-to-end validation of devices.
- Changing the marketplace auth flow or token storage.

## 5. User stories and acceptance criteria

US-1 Structure. As the owner I ask what is in a room or on a floor.
- **AC-01** `list_areas` returns floors, areas (with floor) and labels from the
  registries.
- **AC-02** `list_entities` with `area` returns only entities whose registry area,
  or whose device's area, matches the area id or name (case-insensitive); with
  `query` it filters on entity id or friendly name.
- **AC-03** `list_devices` returns devices with manufacturer, model, area and
  disabled flag, filterable by `area` and `query`, capped.

US-2 Know what can be done. As the owner I ask what a device supports.
- **AC-04** `list_services` without `domain` returns the domain → service-name
  catalog; with `domain` it returns each service's description, fields
  (required flag, example) and target information.
- **AC-05** `get_state` with `full_attributes: true` returns every attribute,
  except credential-like keys (`access_token`, `entity_picture`, any key containing
  `token` or `password`), each value truncated.

US-3 What happened. As the owner I ask what changed or why something did not run.
- **AC-06** `get_history` requires at least one entity id, accepts `hours`
  (default 24, max 168) and returns at most 50 most recent state changes per
  entity.
- **AC-07** `get_logbook` accepts optional entity id and `hours` and returns at
  most 50 most recent entries.
- **AC-08** `get_traces` for an automation or script entity lists recent runs
  (time, state, execution result, error); with `run_id` it returns that run's
  per-step results and errors, trimmed.
- **AC-09** `list_issues` returns active repair issues (not ignored/dismissed);
  `get_logs` returns at most 20 system log entries with truncated messages.
- **AC-10** `check_config` returns HA's own validity verdict, errors and warnings.

US-4 Configuration objects. As the owner I ask to see or change an automation.
- **AC-11** `get_definition` returns the stored configuration of an automation,
  script or scene entity.
- **AC-12** `save_automation`, `save_script`, `save_scene` post a configuration
  object; Home Assistant validates and reloads it; a validation failure is
  returned verbatim as an error and nothing is reported as saved.
- **AC-13** `delete_definition` removes an automation, script or scene definition
  by entity id.
- **AC-14** `create_backup` starts a backup with the installation's automatic
  settings; `get_backups` lists existing backups and the last attempt/completion.

US-5 Everything else readable.
- **AC-15** `get_overview` returns HA version, location name, time zone, unit
  system, the token user's admin flag, entity counts per domain, area/device
  counts and the active repair count; never latitude, longitude, elevation or
  URLs.
- **AC-16** `search_related` returns the items related to an area, device,
  entity, automation, script, scene, label, floor or integration.
- **AC-17** `render_template` renders a Jinja template and returns text capped at
  4,000 characters; `get_dashboard` returns a dashboard's views and card types;
  `list_calendar_events` lists calendars or one calendar's events in a window.

US-6 Safety and honesty.
- **AC-18** Per-call risk: every read action is `safe`; `call_service` is `ask`
  except an allowlist of response-only read services (`weather.get_forecasts`,
  `calendar.get_events`, `todo.get_items`) called with `return_response`; every
  save/delete/backup action is `ask`; an unknown action is `ask`.
- **AC-19** An admin-only action called with a non-admin token returns an error
  saying an administrator token is needed, not a generic failure. An
  `unknown_command`/404 says this Home Assistant version or configuration does
  not offer it.
- **AC-20** No action output contains the access token, and `get_overview`
  contains no coordinates or instance URL.
- **AC-21** The bundled skill lists exactly the connector's actions as "available
  now" and keeps the authorization and verify-after-write rules.

## 6. Non-functional requirements

- **NFR-1** One WebSocket connection per action, closed afterwards; 15 s timeout.
- **NFR-2** Every list output is capped and reports `total` and `returned`.
- **NFR-3** No new dependency (`websockets` and `httpx` are already core).
- **NFR-4** Works on Windows, macOS, Linux and headless; nothing on the boot path.
- **NFR-5** The model-facing schema stays compact (one `action` enum and shared
  parameters); snapshot growth is regenerated deliberately.

## 7. Risks

| Risk | Mitigation |
| --- | --- |
| An LLM-authored automation actuates a lock or alarm later. | Save is `ask` with the echo-confirm; skill requires showing the YAML/JSON and its triggers and actions before saving; HA validates before writing. |
| Owner token gives full rights. | Unchanged posture; per-action tiers make every write explicit. |
| History/logbook reveal occupancy patterns. | Output goes only to the owner's turn; skill keeps the sensitive-data rule. |
| Large installations flood the prompt. | Caps on every list, truncation on strings. |
| HA version drift. | Errors mapped to "not offered by this version" instead of crashes. |

## 8. Open questions

None blocking. Dashboard editing and backup restore are intentionally deferred.
