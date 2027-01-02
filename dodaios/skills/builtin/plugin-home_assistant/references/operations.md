# Native tool operations: discover, read, act, verify

Use this after the Home Assistant plugin is connected and the `home_assistant` tool is available. It guides the tool's actions; it is not authorization to change a home. Do not invoke a change to test this reference. Reviewed 2026-12-12 against `dodaios/plugins/tool/home_assistant_rest.py` and the official [REST API](https://contributors.home-assistant.io/core/internals/rest-api/).

## 1. Resolve a request

Extract the desired outcome, domain hint, device name, room, time window and scope.

1. **Room or floor named:** `list_areas` gives the areas (with aliases and floor). Then `list_entities area: "<id or name>"` (optionally with `domain_filter`) returns only entities in that area, by the entity's own area or its device's area.
2. **Device or name named:** `list_entities query: "<words>"` matches entity ID or friendly name; `list_devices query: …` matches device name, manufacturer or model.
3. **Unclear inventory:** `get_overview` shows what kinds of entities and integrations exist.

`total` counts matches, `returned` counts shown entities (max 60). `returned < total` is a partial list: narrow by area, domain or query instead of presenting it as complete. One plausible match: `get_state`. Several: ask which one. None: say what was searched and suggest the HA name. Do not pick the first result because it is first, and never build an entity ID by concatenating words.

### State interpretation

| Observation | What to say |
| --- | --- |
| `state: "off"`, `0` or `false` | Report the value; this is not missing data. |
| `state: "unknown"` | HA does not currently know the value. |
| `state: "unavailable"` | HA marks it unavailable; diagnose integration/device. |
| 404/no entity | Not found now; renamed, removed or never existed. |
| Network/timeout | The app host did not reach HA. |
| Freshness | Summaries have no timestamp; `get_state full_attributes: true` returns `last_changed` and `last_updated`. |
| Attribute missing | Ask for `full_attributes`; if still absent, the entity does not report it. |

`brightness` is 0–255 while `light.turn_on` accepts `brightness_pct`; convert explicitly. A `binary_sensor` needs its `device_class` (in full attributes) to mean door, motion or moisture. Values need their `unit_of_measurement`. See [state objects](https://www.home-assistant.io/docs/configuration/state_object/).

## 2. Look back in time

- `get_history entity_id: "a,b" hours: N` (default 24, max 168) returns each entity's latest 50 state changes with times. Use it for "when did…", "how long was…", trends.
- `get_logbook hours: N` (optionally `entity_id`) returns the latest 50 human-readable entries, including what triggered changes. Use it for "what happened" and "who/what turned it on".
- Retention depends on the recorder settings; an empty result can mean "nothing changed" or "not recorded". Say which is known.

## 3. Preflight an action

Before `call_service`, complete all of these:

1. The person asked for an action and its effect is clear. A question or a proposed automation is not an action request.
2. One exact `entity_id` came from a current read; domain and friendly name checked; duplicates resolved.
3. `list_services domain: "<domain>"` shows the service and its fields. Use only listed fields, respect `required`, and check the entity's own limits (`supported_color_modes`, `hvac_modes`, `min_temp`/`max_temp`, `effect_list`…) with `get_state full_attributes: true`. A generic example is not proof.
4. The target is bounded: one entity unless the person named several. Never omit `entity_id` to hit everything, and never hide extra targets in `data`.
5. State the expected effect and known side effects (automations listening to that entity: `search_related item_type: entity`). For locks, alarms, garages and access controls, apply the strongest policy and stop if the request is not exact.
6. The app asks the person for confirmation (the tool's `ask` tier). A denied call ends there: no alternative route.

Then call `call_service` with exact `domain`, `service`, `entity_id` and minimal `data`. Never send a speculative service to see whether it works.

Read services that only return data (`weather.get_forecasts`, `calendar.get_events`, `todo.get_items`) run without confirmation when called with `return_response: true`; their data is in `response`.

### Illustrative shapes, not permissions

| Intent | Common action | Check before use |
| --- | --- | --- |
| Light on | `light.turn_on` + `brightness_pct`/`color_temp_kelvin`/`rgb_color` | `supported_color_modes`, exact target; on some Tuya RGBCW bulbs, `rgb_color` switches out of `color_temp` more reliably than `hs_color` alone. |
| Switch off | `switch.turn_off` | Whether it powers something critical. |
| Climate target | `climate.set_temperature` | `hvac_modes`, min/max, units, cost. |
| Cover | `cover.open_cover` / `set_cover_position` | Position support, obstruction risk. |
| Scene | `scene.turn_on` | `get_definition` lists every entity it sets. |
| Script | `script.turn_on` or `script.<name>` | `get_definition` shows its steps first. |
| Lock/alarm/garage | Domain-specific | High risk; the person must name the exact device and effect. |

## 4. Verify and report

`call_service` returns `called` and summarized `changed` states. That list is not an actuator acknowledgement: it can be empty after success or include indirect changes. When the effect shows as state, `get_state` the entity afterwards. Report:

1. **Submitted:** what the tool says it called.
2. **Observed in HA:** `changed` and the follow-up state.
3. **Unverified:** physical movement, cloud completion, automations it may have triggered.

After an uncertain outcome, read the state before any new decision; never auto-retry. A momentary button, script or scene may leave no state change. On cloud integrations (such as Tuya), if the push channel timed out, `get_state` can stay stale after a valid `call_service` until the config entry is reloaded or the person checks physically.

## 5. Response patterns

- Read: "Home Assistant reports **[state]** for **[name]**, last changed at **[time]**."
- Area: "In the **Kitchen** I see 4 entities: …"
- Ambiguous: "I found two matching lights, **A** and **B**. Which one?"
- Partial: "I see 60 of 80 matching entities; tell me a room or type to narrow it."
- Action done: "I called `light.turn_on` for **Desk lamp**; HA now reports it **on** at 30 %."
- Uncertain: "The call was submitted, but the state did not confirm the result. I will not retry automatically."

Adapt wording to the person's language and the actual output; never present these as a report that did not happen.
