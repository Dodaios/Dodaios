# Home Assistant model and Nelson capability map

Read this for conceptual questions, an overview of the installation, or when a request crosses an HA object boundary. Reviewed against the official documentation and the Home Assistant 2026.6 source on 2026-12-12. HA evolves: use the linked official pages for version-sensitive details.

## The hierarchy

| Object | Meaning | Common mistake to avoid |
| --- | --- | --- |
| Installation | One HA server with its own users, configuration and integrations. | A "connected" plugin card does not mean every entity is reachable. |
| Integration / config entry | Connects a protocol, vendor, cloud or local service to HA. It can create devices and entities. | One integration is not one physical device. |
| Device | A physical or logical unit, often with several entities. | A device is not necessarily controllable; some are read-only. |
| Entity | A single observable or controllable function with `domain.object_id`, state and attributes. | An entity ID is not a permanent human-readable room label. |
| Domain | Namespace such as `light`, `switch`, `sensor`, `climate`, `cover` or `lock`. | A domain does not guarantee every service or feature for every entity. |
| State | Current HA representation of one entity's value. | `unknown`, `unavailable`, `off`, false, zero and missing entity differ. |
| Attributes | Additional state data such as unit, brightness, supported modes. | The summary omits most; ask `get_state full_attributes: true`. |
| Action/service | Operation registered by an integration under a domain. | Fields differ per integration; read them with `list_services`. |
| Event | An occurrence on the HA event bus; automations can react to events. | Nelson cannot subscribe to or fire events; the logbook shows their effects. |

HA's [entity overview](https://www.home-assistant.io/docs/configuration/entities_domains/) and [REST state contract](https://contributors.home-assistant.io/core/internals/rest-api/) are the source of truth for terminology and payloads. An entity inherits its device's area unless it has its own; `list_entities area=…` applies exactly that rule. See [areas, floors and labels](https://www.home-assistant.io/docs/organizing/).

## Organization and user-facing surfaces

| Feature | Role | Nelson native connector |
| --- | --- | --- |
| Area, floor, label | Rooms, floors and free tags. | `list_areas`; `list_entities area=…`; `list_devices area=…`; `search_related item_type=area`. |
| Category | Organizes items within a settings table. | Not exposed. |
| Group | Several entities as one logical entity. | Read its state; `search_related item_type=entity` shows what refers to it. |
| Helper | User-created logical entity (toggle, timer, input, schedule…). | Read and use through services; creating helpers is not supported. |
| Dashboard/card | Presents states and controls. | `get_dashboard` reads views and card types; no editing. |
| History/logbook | Past state changes and human-readable activity. | `get_history` (state changes per entity), `get_logbook` (events), up to 7 days back within recorder retention. |
| Calendar | Events from calendar integrations. | `list_calendar_events`. |
| Energy | Consumption and production analysis. | Read energy sensors and their history; the Energy dashboard's statistics are not exposed. |
| People/zones/presence | Person and location state, privacy sensitive. | Read only when needed; never infer exact location. |
| Assist/voice | HA's voice and conversation stack. | Separate from Nelson's own voice. |
| Repairs, logs, config check | Health of the installation. | `list_issues`, `get_logs`, `check_config`. |
| Backups | Snapshots of configuration and data. | `get_backups`, `create_backup` (asks first); no restore or delete. |

Official anchors: [organizing](https://www.home-assistant.io/docs/organizing/), [helpers](https://www.home-assistant.io/docs/configuration/helpers/), [dashboards](https://www.home-assistant.io/dashboards/), [energy](https://www.home-assistant.io/docs/energy/), [voice](https://www.home-assistant.io/voice_control/).

## Automation objects

| Object | Typical purpose | Core behavior | Nelson |
| --- | --- | --- | --- |
| Automation | React to a trigger with optional conditions and actions. | Mode controls concurrent runs; a trigger is not a continuously true condition. | Read, save, delete, trace. |
| Script | Reusable ordered actions started on demand. | No trigger; may have fields, waits and branches. | Read, save, delete, trace; run with `call_service`. |
| Scene | Apply a saved set of target states. | Activation can change several devices at once. | Read, save, delete; activate with `call_service`. |
| Blueprint | Template for an automation or script. | Requires inputs; review imported ones. | Can save an automation that uses an installed blueprint; cannot import blueprints. |
| Template | Compute values from HA state with Jinja. | Version-sensitive. | `render_template` evaluates it live. |

Only automations, scripts and scenes created in the UI (stored with an `id`) are editable. A YAML-defined one is read-only for the connector, which says so. Use [which tool to use](https://www.home-assistant.io/docs/automation/which-tool-to-use/), [automations](https://www.home-assistant.io/docs/automation/), [scripts](https://www.home-assistant.io/docs/script/), [scenes](https://www.home-assistant.io/docs/scene/), [blueprints](https://www.home-assistant.io/docs/automation/using_blueprints/) and [templating](https://www.home-assistant.io/docs/templating/).

## Domain families

A map for reasoning, not a promise that an entity or service exists in this installation. Confirm the exact entity with `get_state full_attributes: true` and its services with `list_services`. Vendor behavior lives on the [integration page](https://www.home-assistant.io/integrations/).

| Family | Examples | Typical questions and constraints |
| --- | --- | --- |
| Environment and sensors | `sensor`, `binary_sensor`, `weather`, `sun`, `air_quality` | Unit, device class, freshness, thresholds. `weather.get_forecasts` returns forecasts with `return_response: true`. |
| Lighting and power | `light`, `switch`, `number`, `select`, `button` | On/off, brightness, color, energy. A button press may be non-idempotent. |
| Climate and water | `climate`, `fan`, `humidifier`, `water_heater`, `valve` | Target versus current value, modes, range, physical side effects. |
| Openings and security | `cover`, `lock`, `alarm_control_panel`, `siren` | High-risk actions. Never infer safe access from a friendly name. |
| Media and imagery | `media_player`, `camera`, `image`, `remote` | Playback/source/privacy. No camera frames or streams. |
| Presence and movement | `person`, `device_tracker`, `zone`, `proximity` | Sensitive occupancy/location. |
| Scheduling and communication | `calendar`, `todo`, `notify`, `event` | `calendar.get_events` and `todo.get_items` are read services with `return_response: true`; `notify` sends a real message. |
| Maintenance | `update`, `backup`, repairs, integrations | Read updates as entities, repairs with `list_issues`; installing an update is a `call_service` change. |
| Connected ecosystems | Matter, MQTT, Zigbee, Z-Wave, Thread, Bluetooth, cloud and custom integrations | The integration determines capabilities. `get_overview` lists the loaded integrations. |

## What each action returns

- `list_entities`: `total`, `returned` and up to 60 summaries (`entity_id`, `state`, a few spoken attributes, `area` when filtered by area).
- `get_state`: the summary, or with `full_attributes: true` every attribute plus `last_changed`/`last_updated`; credential-like attributes are always removed.
- `get_overview`: HA version, location name, time zone, units, whether the token's user is an admin, entity counts per domain, area/device counts, loaded integrations, active repairs. No coordinates or URLs.
- `list_services`: without `domain`, every domain's service names; with `domain`, each service's description, fields (`required`, `example`, type) and whether it accepts a target or returns a response.
- `get_history`: per entity, the latest 50 state changes in the window (default 24 h, max 168 h). `get_logbook`: the latest 50 entries.
- `get_traces`: recent runs with result and error; with `run_id`, each step's result or error.
- `get_definition`: the stored configuration. `save_*` return `saved` and the `id`; HA validated it and reloads.

## Capability classification for answers

- **Available now:** every action listed in the entry point, with changes confirmed first.
- **Requires another authorized tool:** dashboard editing, backup restore/delete, integration setup/removal/reload, user and permission management, helper creation, blueprint import, firing events, camera images, add-ons/Supervisor.
- **Knowledge only:** concepts, comparisons and drafts for anything above. Label a draft as not installed.

Never store a snapshot of one person's real home inside this packaged skill. Observe the installation live and state the time and completeness of the observation.
