"""Keep the drift-guard pin on ``brain.realtime`` in step with the user's choice.

Saving a GPT-Live profile pins ``brain.realtime`` in the drift-guard reference
(``scripts/config-soll.json``). The guard repairs every pinned key that differs  # i18n-allow
in ``jarvis.toml``, so a realtime switch that wrote only the TOML was put back on
the guard's next run, and a Gemini choice came back as ChatGPT Live after a
restart. Every realtime selection writer calls :func:`follow_realtime_choice`
after its TOML write.
"""

from __future__ import annotations

import json
import logging
import os

import tomlkit

log = logging.getLogger(__name__)

_SECTION = "brain.realtime"
# Free-text prompt fields on ``[live]`` can be kilobytes long; only mirror them
# when non-empty or clearing an existing override in ``os.environ``.
_LIVE_OPTIONAL_ENV_FIELDS: frozenset[str] = frozenset({"instructions", "backend_instructions"})


def follow_realtime_choice(values: dict[str, str]) -> None:
    """Move existing ``brain.realtime`` pins to ``values``; never pin a new key.

    Best-effort: the TOML write before it is authoritative, so a missing or
    unreadable reference is logged, never raised. Must not run while
    ``config_writer._WRITE_LOCK`` is held, because it takes that lock itself.
    """
    from dodaios.core import config_writer as cw

    path = cw._config_soll_path()  # i18n-allow
    if not path.exists():
        return
    try:
        with cw._WRITE_LOCK:
            data = json.loads(path.read_text(encoding="utf-8"))
            section = data.get(_SECTION) if isinstance(data, dict) else None
            if not isinstance(section, dict):
                return
            changed = {k: v for k, v in values.items() if k in section and section[k] != v}
            if not changed:
                return
            section.update(changed)
            cw._atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    except (OSError, ValueError) as exc:
        log.warning("Could not move the realtime voice pin in the drift reference: %s", exc)


def set_realtime_table_fields(doc: tomlkit.TOMLDocument, provider_id: str, model: str) -> None:
    """Update ``[brain.realtime]`` provider/model in place, preserving fallback keys."""
    brain = doc.get("brain")
    if brain is None:
        brain = tomlkit.table()
        doc["brain"] = brain
    realtime = brain.get("realtime")
    if realtime is None:
        realtime = tomlkit.table()
        brain["realtime"] = realtime
    realtime["provider"] = provider_id
    realtime["model"] = model


def patch_realtime_table_key(
    doc: tomlkit.TOMLDocument, name: str, *, key: str = "provider"
) -> bool:
    """Set ``[brain.realtime] <key> = name``, clearing stale ``model`` on provider switch."""
    brain = doc.get("brain")
    if brain is None:
        brain = tomlkit.table()
        doc["brain"] = brain
    realtime = brain.get("realtime")
    if realtime is None:
        realtime = tomlkit.table()
        brain["realtime"] = realtime
    changed = key == "provider" and str(realtime.get(key) or "").strip() != name
    realtime[key] = name
    if changed and "model" in realtime and realtime["model"]:
        realtime["model"] = ""
    return changed


def sync_live_profile_layers(
    dumped: dict[str, object], provider_id: str, model: str
) -> None:
    """Sync GPT-Live drift-guard reference and ``JARVIS__LIVE__*`` ENV overrides."""
    from dodaios.core import config_writer as cw

    try:
        cw._update_config_soll_section("live", dumped)  # i18n-allow
        cw._update_config_soll_section(  # i18n-allow
            _SECTION, {"provider": provider_id, "model": model}
        )
    except (OSError, ValueError) as exc:
        log.warning("Could not sync GPT-Live profile to drift reference: %s", exc)
    for field_name, raw_value in dumped.items():
        if not isinstance(raw_value, (str, bool, int, float)):
            continue
        env_name = f"JARVIS__LIVE__{field_name.upper()}"
        literal = (
            ("true" if raw_value else "false")
            if isinstance(raw_value, bool)
            else str(raw_value)
        )
        if field_name in _LIVE_OPTIONAL_ENV_FIELDS and not literal and env_name not in os.environ:
            continue
        try:
            cw._set_user_env_var(env_name, literal)
        except (OSError, ValueError) as exc:
            log.warning("Could not sync %s to the User environment: %s", env_name, exc)
