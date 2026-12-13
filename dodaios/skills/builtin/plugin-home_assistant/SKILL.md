---
schema_version: "1"
name: plugin-home_assistant
description: Know, diagnose and run the connected Home Assistant — structure, services, history, automations, scripts, scenes, logs and backups — through the native plugin, with confirmation before every change.
when_to_use: Use when the person asks about Home Assistant, device or room state, what happened at home, automation design or repair, connection diagnosis, or a requested home action.
category: home
plugin_id: home_assistant
intent_verbs: [schalte, mach, dimm, stell, öffne, schließ, zeig, turn, switch, dim, set, open, close, show, enciende, apaga, abre, cierra, pon]  # i18n-allow: spoken-input vocabulary, de/en/es
intent_objects: [home assistant, homeassistant, tv, fernseher, television, televisión, televisor, licht, lichter, lampe, light, lights, lamp, luz, luces, heizung, heating, calefacción, thermostat, temperatur, temperature, temperatura, rollladen, blinds, persiana, garagentor, garage door, steckdose, socket, enchufe, szene, scene, escena, smart home, automation, automatisierung, automatización]  # i18n-allow: spoken-input vocabulary, de/en/es
triggers:
  - type: voice
    pattern: '(home ?assistant|smart ?home|hausautomation|dom[oó]tica)'  # i18n-allow: spoken-input vocabulary
requires_tools: [home_assistant]
risk_policy:
  default_tier: ask
---

# Home Assistant for Nelson

The native `home_assistant` tool reads the whole installation live and changes it only after confirmation. Answer from what the tool returns, in the person's language; use official Home Assistant documentation for concepts and version-sensitive syntax.

For detail, call `run-skill` again with `skill_name: "plugin-home_assistant"` and `resource: "references/<file>.md"`. The `resource` argument loads that reference into the turn; a Markdown link alone does not. Read the relevant file before detailed design, configuration, safety or diagnostic work.

## Start with the request

| Request | Actions | Open when needed |
| --- | --- | --- |
| "What is in the kitchen?", "Which devices do I have?" | `list_areas`, `list_entities area=…`, `list_devices` | [Operations](references/operations.md) |
| "Is the light on?", "What is the temperature?" | `list_entities query=…`, `get_state` | [Operations](references/operations.md) |
| "What changed?", "When did the door open?" | `get_history`, `get_logbook` | [Operations](references/operations.md) |
| "Turn on", "set", "open", "activate" | `list_services domain=…` then one `call_service` (asks first) | [Operations](references/operations.md), [Safety](references/safety-and-diagnostics.md) |
| "Why did the automation not run?", "Something is broken" | `get_traces`, `get_logs`, `list_issues`, `check_config`, `get_logbook` | [Safety and diagnostics](references/safety-and-diagnostics.md) |
| "What is on the TV?", "Turn the volume down", "Switch to HDMI" | `list_entities domain_filter=media_player`, `get_state full_attributes=true`, then one `call_service` (asks first) | [TVs and media](references/tv-and-media.md) |
| "Show / create / change an automation, script or scene" | `get_definition`, then `save_automation` / `save_script` / `save_scene` (asks first) | [Design and configuration](references/design-and-configuration.md) |
| "How does HA work?", "Give me an overview of my home" | `get_overview`, `search_related` | [Model and capabilities](references/model-and-capabilities.md) |

## Non-negotiable boundaries

1. **The connector surface.** Reads (no confirmation): `list_entities`, `get_state`, `get_overview`, `list_areas`, `list_devices`, `list_services`, `get_history`, `get_logbook`, `get_definition`, `get_traces`, `search_related`, `list_issues`, `get_logs`, `check_config`, `render_template`, `get_dashboard`, `list_calendar_events`, `get_backups`. Changes (confirmed by the person first): `call_service`, `save_automation`, `save_script`, `save_scene`, `delete_definition`, `create_backup`. Nothing else: no dashboard editing, backup restore, integration setup/removal, user management, raw events, camera images or add-ons.
2. **Ground every answer.** Do not invent entity IDs, area membership, service names or fields, timestamps or completed effects. Area membership comes from `list_entities area=…`, service fields from `list_services`, past behavior from history, logbook and traces. Lists report `total` and `returned`; a smaller `returned` is a partial view.
3. **Every change is explicit.** Before `call_service`, name the exact entity, service, data and expected effect. Before saving a definition, show the complete configuration in plain language (triggers, conditions, actions, targets) and get approval; consider `create_backup` before large changes. Locks, alarms, garages, gates, valves and cameras are high-risk: never put them in an automation or call them without the person naming them. Do not route a blocked change through shell, HTTP, another plugin or a "test" call.
4. **Verify honestly.** A successful call or save is not a physical result. After `call_service`, read the entity back; after a save, read it back with `get_definition` and, once it has run, `get_traces`. Report submitted, observed and unverified separately. Never auto-retry a change whose outcome is uncertain.
5. **Protect the home.** Never request or display credentials, never read `.storage` files, never expose the HA address in public output. History, logbook, presence and camera state are sensitive: answer the question asked, not a dump. Admin-only actions (traces, logs, templates, config check, backups, definition edits) fail with a clear message on a non-admin token; report that, do not work around it.

## The default workflow

1. Classify the request: **read**, **explain/design**, **diagnose**, or **act/change**. Ask one short question only when the target or effect cannot be resolved from tool output.
2. Resolve targets from live data: `list_areas` → `list_entities area=…` or `query=…` → `get_state`. Several matches: present them; none: say what was searched.
3. For an act, confirm the service and its fields with `list_services domain=…`, then follow the [action preflight](references/operations.md).
4. For a design or change, read the current definition first, draft the change, show it, save only after approval, then verify ([design guidance](references/design-and-configuration.md)).
5. For a failure, follow the [diagnostic matrix](references/safety-and-diagnostics.md): traces and logbook for "did not run", logs and repairs for integration errors, `check_config` before and after configuration changes.

Sources reviewed 2026-12-12 against Home Assistant 2026.6: [REST API](https://contributors.home-assistant.io/core/internals/rest-api/), [WebSocket API](https://contributors.home-assistant.io/core/internals/websocket-api/), [automation](https://www.home-assistant.io/docs/automation/), [organization](https://www.home-assistant.io/docs/organizing/).
