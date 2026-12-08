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

log = logging.getLogger(__name__)

_SECTION = "brain.realtime"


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
