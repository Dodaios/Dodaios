"""Old voice sessions go at start, also while recording is switched off."""

import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.core.bus import EventBus
from dodaios.sessions.store import SessionStore
from dodaios.ui.web.server_parts.boot_stacks import BootStacksMixin

TABLES = ("voice_sessions", "voice_turns", "voice_events")


@pytest.mark.parametrize("enabled", [True, False])
def test_start_removes_sessions_past_the_retention(tmp_path: Path, enabled: bool) -> None:
    path = tmp_path / "sessions.db"
    old = int(time.time() * 1000) - 400 * 86_400_000
    store = SessionStore(path)
    store.open()
    store.upsert_session(session_id="s", started_ms=old)
    store.upsert_turn(turn_id="t", session_id="s", idx=0, started_ms=old)
    store.append_event(
        session_id="s", turn_id="t", ts_ms=old, kind="TranscriptFinal", payload={"text": "old"}
    )
    store.close()

    server = SimpleNamespace(
        bus=EventBus(),
        app=SimpleNamespace(state=SimpleNamespace(session_store=None)),
        _read_sessions_toml_section=lambda: {"enabled": enabled, "retention_days": 30},
        _resolve_sessions_db_path=lambda: path,
        _attach_voice_chat_mirror=lambda _store: None,
    )
    BootStacksMixin._init_session_stack(server)  # type: ignore[arg-type]
    if server.app.state.session_store is not None:
        server.app.state.session_store.close()

    with sqlite3.connect(path) as db:
        left = {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}  # noqa: S608
    assert left == dict.fromkeys(TABLES, 0)
