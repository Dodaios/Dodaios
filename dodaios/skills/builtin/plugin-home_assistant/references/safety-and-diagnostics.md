# Safety, privacy and troubleshooting

Read for any change, sensitive state, connection failure or uncertain outcome. This reference complements the app's safety engine; it never weakens an approval requirement. Reviewed 2026-12-12 against the native tool, [HA authentication guidance](https://www.home-assistant.io/docs/authentication/) and the [REST API](https://contributors.home-assistant.io/core/internals/rest-api/).

## Classify the effect before acting

| Class | Examples | Required behavior |
| --- | --- | --- |
| Read-only | States, registries, history, logbook, traces, logs, services, definitions, templates | No confirmation; answer the question asked, no dumps. |
| Reversible comfort | One light or fan | Exact entity and service fields; confirmation; verify. |
| Expensive or disruptive | Climate target, power plug, water heater, multi-device scene, restart | Name cost and secondary effects; narrow; verify. |
| Security/access/safety | Lock, garage, gate, alarm, siren, valve, camera privacy | High risk. The person names the exact device and effect; stop on any ambiguity. |
| Persistent | Saving or deleting an automation/script/scene, creating a backup | Changes future behavior. Show the full definition, confirm, offer a backup first for big changes, verify with `get_definition`/`get_traces`. |

A service call can trigger existing automations (`search_related item_type: entity` shows them). A scene or script can affect several devices. Never use a test call on live hardware to learn parameters; read `list_services` instead.

## Authorization and retries

- Explain target, effect, parameters and side effects at action time; the app's `ask` gate and any stronger safety rule apply. A request to discuss or design is not approval to change.
- Respect denial and cancellation. Do not change the target or route through shell, browser, another tool or raw HTTP to get a blocked effect.
- A timeout after a change is **uncertain**: HA may have done it. Read the state (or `get_definition` after a save) before deciding anything. Never auto-retry a change.
- `changed: []` after `call_service` is not proof of failure; read the entity.
- An automation saved but never run is not "working"; a trace or an observed effect is the proof.

## Privacy and credential handling

The plugin token is outside the skill. Never ask for it in chat or voice, retrieve it, put it in an example or log it. The tool removes credential-like attributes (camera access tokens, picture URLs) and the overview omits coordinates and URLs; keep it that way in answers. A long-lived token inherits its account's rights; the connected one may be an administrator's, which is why every change asks. Revoking the token in HA and removing the plugin credential in Dodaios are separate steps.

Household data reveals presence, routines and access state. History, logbook and person/zone entities answer specific questions; do not volunteer movement patterns or who was home. Logs can contain addresses and device identifiers: quote only the relevant line.

## Diagnostic matrix

| Observation | Likely layer | Next check with the tool | Do not infer |
| --- | --- | --- | --- |
| "not connected" | Dodaios connection | Plugins card; native tool Live. | HA is down. |
| Cannot reach Home Assistant | Network or HA host | Address reachable from the app host; HA running. | Token is wrong. |
| Token rejected / 401 | Authentication | Reconnect with a new long-lived token. | Device failed. |
| "needs an administrator token" | Permission | Admin-only action on a non-admin account; owner decides. | Bug in HA. |
| "does not offer that" | Integration or version | `get_overview` integrations and version. | Feature missing in HA generally. |
| 404 on an entity | Entity identity | `list_entities query: …` for a rename. | Device is off. |
| `unknown` / `unavailable` | Integration or device | `get_logs` and `list_issues` for that integration; `get_history` for when it dropped. | A service call will fix it. |
| Automation did not run | Trigger, condition or mode | `get_traces` (no run = trigger never fired; `failed_conditions`; `error` with the failing step); `get_logbook` for the trigger entity; `get_history` for its states. | The automation is broken. |
| Automation ran but nothing happened | Action, target or device | `get_traces run_id: …` step errors; `list_services` fields; entity state after. | The device is broken. |
| Service call fails | Service, fields, target | `list_services domain: …`; `get_state full_attributes` limits. | Retrying is safe. |
| Configuration problem after a change | Config validity | `check_config`; `list_issues`; `get_logs`. | The last save is the cause without evidence. |
| Integration errors | Integration | `get_logs` (logger name), `list_issues`, `list_devices` for disabled devices. | Network is fine. |
| `changed: []` or stale state after `call_service` | Cloud push/MQTT timeout | `get_logs` for `TimeoutError` (e.g. `tuya_sharing`) | Assume the physical device ignored the command; ask the person or reload the entry before retrying. |
| List count exceeds 60 | Truncation | Narrow by area, domain or query. | Other entities do not exist. |

Official guides: [troubleshooting](https://www.home-assistant.io/docs/configuration/troubleshooting/), [automation troubleshooting](https://www.home-assistant.io/docs/automation/troubleshooting/).

## Installation-specific caution

Do not assume the user's HA runs in Docker, at `localhost:8123`, on Windows, or with a particular integration; `get_overview` tells the version and integrations. A reachable UI proves web reachability; a valid token proves API access; a state read proves one software response; none proves hardware behavior or production readiness. A local `smart-home` project may have its own Home Assistant client and governance; do not merge its capabilities with Nelson's plugin.

## Escalation

Dashboard editing, backup restore or delete, integration setup or removal, users and permissions, helper creation, blueprint import, events, cameras and add-ons are outside the connector. Explain the HA UI path for them (for Tuya reauth: copy the app's **User Code** in *Settings → Account and Security* first so the QR code step appears, and note that OEM brand apps are separate accounts from Tuya Smart/Smart Life even with the same email). If the person wants Nelson to do them in future, that is a new connector capability with its own design, tests and approval, not something a skill text grants.
