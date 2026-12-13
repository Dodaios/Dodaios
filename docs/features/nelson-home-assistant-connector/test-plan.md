---
title: Nelson Home Assistant connector expansion test plan
status: implemented-pending-review
updated_at: 2026-12-12
---

# Test plan

Unit tests drive the tool against `httpx.MockTransport` and a fake WebSocket
connection; no credentials, network or home mutation. File:
`tests/unit/plugins/tool/test_home_assistant_connector.py` (new) plus the
existing `tests/unit/plugins/tool/test_home_assistant_rest.py` (regression).

| AC | Scenario |
| --- | --- |
| 01 | `list_areas` joins floors to areas and returns labels. |
| 02 | `list_entities area=` matches entity area and device area, by id and name; `query` filters. |
| 03 | `list_devices` filters by area and query and caps. |
| 04 | `list_services` without domain → catalog; with domain → fields with required flag. |
| 05 | `get_state full_attributes` drops `access_token`, `entity_picture`, `*token*`, `*password*`; truncates long values. |
| 06 | `get_history` rejects missing entity, clamps hours to 168, keeps last 50 changes. |
| 07 | `get_logbook` caps at 50 and passes `entity`. |
| 08 | `get_traces` resolves automation id from state; lists runs; `run_id` returns step summary. |
| 09 | `list_issues` drops ignored/dismissed; `get_logs` caps 20 and truncates. |
| 10 | `check_config` returns result/errors. |
| 11 | `get_definition` for automation (WS), script (WS), scene (REST by state id). |
| 12 | `save_automation` posts to the resolved/generated id; 400 message surfaces as error. |
| 13 | `delete_definition` sends DELETE to the right kind/id. |
| 14 | `create_backup` sends the generate command; `get_backups` summarizes. |
| 15, 20 | `get_overview` has version/admin/counts and no latitude, longitude, elevation, URL or token. |
| 16 | `search_related` forwards item type and id. |
| 17 | `render_template` caps 4,000 chars; `get_dashboard` lists views/card types; calendars list and events. |
| 18 | `risk_tier_for_args` table for every action, allowlisted response services, unknown action. |
| 19 | WS `unauthorized` → admin message; `unknown_command` → not offered; `auth_invalid` → token rejected. |
| 21 | Existing skill pattern tests (`tests/unit/skills`) pass with the updated skill; skill names every action in the schema enum. |

Snapshot tests in `tests/unit/model_texts` are regenerated deliberately for the
new description and schema.

A read-only live smoke against the local Home Assistant (`get_overview`,
`list_areas`, `list_services domain=light`, `list_issues`) is recorded in
`validation.md` with counts only. No write action runs live.
