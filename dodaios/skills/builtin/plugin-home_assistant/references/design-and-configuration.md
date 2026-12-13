# Design, create and change Home Assistant configuration

Use for explanatory, planning and configuration requests. Nelson can read and save automations, scripts and scenes through the connector, after the person approves the exact definition. It cannot create helpers, import blueprints, edit dashboards, set up integrations or restore backups; for those a design remains a proposal. Reviewed 2026-12-12.

## Choose the right HA object

| Need | Usually use | Why / key distinction |
| --- | --- | --- |
| React when a state, time, location or event occurs | Automation | Trigger + optional conditions + actions; choose a mode. |
| Run a reusable sequence on demand | Script | Starts when invoked; no trigger. |
| Apply a known set of states together | Scene | Multi-entity target state, no branching. Activation is a physical action. |
| Reuse a design across rooms | Blueprint | An automation can use an installed blueprint (`use_blueprint`). |
| Store a toggle, choice, number, timer | Helper | Created in the HA UI; Nelson can read and set it. |
| Present and control devices | Dashboard | `get_dashboard` reads it; editing is in the HA UI. |
| Integrate a device or cloud service | Integration | HA UI; Nelson sees the result in `get_overview`. |

Source: [which tool to use](https://www.home-assistant.io/docs/automation/which-tool-to-use/), [configuration overview](https://www.home-assistant.io/docs/configuration/overview/).

## Change workflow: read, draft, show, save, verify

1. **Read the current state.** For an existing object: `get_definition entity_id: automation.…`. Resolve every target entity live (`list_entities area/query`, `get_state full_attributes`) and every action's fields with `list_services`. YAML-defined objects are read-only; say so.
2. **Draft.** Build the definition in the HA storage format (the same structure the HA UI editor saves): automation `alias`, `description`, `triggers`, `conditions`, `actions`, `mode`; script `alias`, `sequence`, `mode`, optional `fields`; scene `name`, `entities` with target states. Use current syntax (`triggers`/`trigger:`, `actions`/`action:`) for HA 2024.10 and later; check `get_overview` for the version.
3. **Show it.** Explain in plain language what will happen, when, to which exact entities, with which mode, and what happens when an entity is unavailable. Mention any lock, alarm, garage, gate, valve, siren or camera explicitly. Offer the configuration text.
4. **Save after approval.** `save_automation config: {…}` (add `entity_id` to replace an existing one), `save_script object_id: "<key>" config: {…}`, `save_scene config: {…}`. The app asks for confirmation. Before a large or risky change, offer `create_backup` first. HA validates the definition; a rejection comes back as an error with HA's message: fix and show again, never report it saved.
5. **Verify.** After a save, `get_definition` shows what HA stored; `list_entities query: …` shows the new entity after the reload; `check_config` confirms configuration validity. Once the automation has run, `get_traces` shows whether triggers, conditions and actions behaved. Do not call it "working" before a trace or an observed effect.

Deleting (`delete_definition entity_id: …`) is a change: show what will be lost and confirm. Prefer disabling (`automation.turn_off` through `call_service`) when the person may want it back.

## Draft an automation

Identify before drafting:

1. **Trigger:** what changes or time occurs; thresholds and `for:` durations. A condition does not start an automation. Handle noisy sensors and `unavailable`.
2. **Conditions:** time, presence, state, safety constraints; evaluated at trigger time unless inside actions.
3. **Actions:** exact targets and order; delays, waits, `choose`/`if` branches, notifications. A script reduces duplication.
4. **Mode:** `single`, `restart`, `queued` or `parallel` for overlapping triggers.
5. **Scope and failure:** affected devices, network/cloud dependence, behavior when an entity is unavailable, double runs.
6. **Validation:** what trace or observation will prove it works.

Official references: [automation basics](https://www.home-assistant.io/docs/automation/basics/), [triggers](https://www.home-assistant.io/docs/automation/trigger/), [conditions](https://www.home-assistant.io/docs/scripts/conditions/), [actions](https://www.home-assistant.io/docs/automation/action/), [modes](https://www.home-assistant.io/docs/automation/modes/), [traces](https://www.home-assistant.io/docs/automation/troubleshooting/).

## Scripts, scenes, helpers and templates

- **Script:** inputs/fields, order, error and timeout handling, whether repeated runs are safe. Running it is a change. [Scripts](https://www.home-assistant.io/docs/script/).
- **Scene:** every entity and its target state; activation affects all of them at once. Read an unknown scene with `get_definition` instead of activating it. [Scenes](https://www.home-assistant.io/docs/scene/).
- **Blueprint:** an installed blueprint can back a saved automation via `use_blueprint` with its `inputs`. [Blueprints](https://www.home-assistant.io/docs/automation/using_blueprints/).
- **Helper:** created in the HA UI; changing its value with `call_service` can alter automation behavior. [Helpers](https://www.home-assistant.io/docs/configuration/helpers/).
- **Template:** test it with `render_template` before putting it in a definition; handle `unknown`/`unavailable` and units. [Templating](https://www.home-assistant.io/docs/templating/).

## Entity and integration organization

Renaming entities, changing areas, labels, floors, Assist exposure or integration options are done in the HA UI; Nelson can tell the person exactly where and what to change. A rename can break definitions that refer to the old entity ID: `search_related item_type: entity` lists the automations, scripts and scenes that use it. An entity can override its device's area. [Areas/floors/labels](https://www.home-assistant.io/docs/organizing/), [devices and services](https://www.home-assistant.io/docs/configuration/integration/).

For vendor-specific behavior, find the integration in `get_overview` and the device in `list_devices`, then use that integration's official HA page. Custom integrations can differ from official ones.

## Dashboards, history, energy, notifications and voice

- **Dashboard:** `get_dashboard` (optionally `url_path`) returns views and card types; an auto-generated default dashboard has no stored layout. Propose layout changes for the HA UI. [Dashboards](https://www.home-assistant.io/dashboards/).
- **History/logbook:** `get_history` and `get_logbook` answer "what happened" within recorder retention. [History](https://www.home-assistant.io/integrations/history/), [Logbook](https://www.home-assistant.io/integrations/logbook/).
- **Energy:** distinguish power (W) from energy (kWh); read the sensors and their history. [Energy](https://www.home-assistant.io/docs/energy/).
- **Notifications, calendar, to-do:** `list_calendar_events` reads calendars; `todo.get_items` with `return_response` reads lists; sending a notification is a real message and a change. [Notifications](https://www.home-assistant.io/integrations/notify/).
- **Voice/Assist:** HA Assist is separate from Nelson's voice. [Voice control](https://www.home-assistant.io/voice_control/).
- **Backups, updates, repairs:** `get_backups`, `create_backup`, `list_issues`; installing an update or restarting is a `call_service` change with side effects; restore happens in the HA UI.

## Design response contract

State the goal, assumptions, objects involved, the flow, exact targets, failure modes and how it will be verified. Distinguish **observed configuration** (from tool output) from **proposed change**. Never claim a definition is saved, active or working without the tool result and a verification read.
