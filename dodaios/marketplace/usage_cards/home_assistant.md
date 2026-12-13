---
plugin_id: home_assistant
keywords: home assistant, homeassistant, licht, lichter, light, lights, luz, luces, lampe, lamp, lámpara, heizung, heating, calefacción, temperatur, temperature, temperatura, thermostat, termostato, steckdose, socket, plug, enchufe, rollladen, blinds, persiana, garage, garagentor, garage door, puerta, tür, door, puerta, schloss, lock, cerradura, szene, scene, escena, sensor, schalte, switch, smart home, hausautomation, domótica  # i18n-allow: spoken-input matching vocabulary (de/en/es), not prose
---
Use the home_assistant tool to read, diagnose and control the user's smart home.

- Find the right `entity_id` before acting, never guess one: `list_areas` then `list_entities` with `area`, or `list_entities` with `query` or `domain_filter`.
- Read a state before reporting it; say the friendly name, not the raw entity id. `get_state` with `full_attributes` shows limits and `last_changed`.
- Before a service call, read its fields with `list_services` (domain). Then call it: domain + service + entity_id, e.g. `light` / `turn_off`, extra data in `data`, e.g. `{"brightness_pct": 30}`.
- After a service call, report what actually changed rather than saying "done" — the response lists the affected entities; read the entity back.
- "What happened" questions: `get_history`, `get_logbook`. "Why did it not run": `get_traces`, `get_logs`, `list_issues`, `check_config`.
- Automations, scripts, scenes: `get_definition` first; show the person the full new definition before `save_automation` / `save_script` / `save_scene`; verify with `get_definition` afterwards.
- Home Assistant runs on the user's home network. If it cannot be reached, say that the server is unreachable from this machine instead of implying the credential is wrong.
