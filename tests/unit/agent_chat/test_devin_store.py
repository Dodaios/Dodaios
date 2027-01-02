"""Durability for the Devin-specific thread and folder decisions."""

from __future__ import annotations

from pathlib import Path

from dodaios.agent_chat.store import AgentChatStore


def _session(store: AgentChatStore, tmp_path: Path) -> str:
    return store.create_session(
        provider="devin-cli", model="", effort="", cwd=str(tmp_path), surface="agent"
    ).session_id


def test_devin_thread_state_defaults_and_survives_a_reopen(tmp_path: Path) -> None:
    path = tmp_path / "agent-chat.sqlite"
    store = AgentChatStore(path)
    session_id = _session(store, tmp_path)

    assert store.devin_thread_state(session_id).mode == "ask"
    store.save_devin_thread_state(
        session_id,
        mode="plan",
        cloud_session_id="cloud-123",
        cloud_url="https://app.devin.ai/sessions/cloud-123",
        history_choice="omit",
        history_decided_through_seq=7,
        cloud_git_consent_digest="digest",
    )
    store.close()

    reopened = AgentChatStore(path)
    state = reopened.devin_thread_state(session_id)
    assert state.mode == "plan"
    assert state.cloud_session_id == "cloud-123"
    assert state.cloud_url.endswith("cloud-123")
    assert state.history_choice == "omit"
    assert state.history_decided_through_seq == 7
    assert state.cloud_git_consent_digest == "digest"
    reopened.close()


def test_devin_cloud_end_is_recorded_only_when_confirmed(tmp_path: Path) -> None:
    store = AgentChatStore(":memory:")
    session_id = _session(store, tmp_path)

    store.save_devin_thread_state(session_id, cloud_session_id="cloud-123")
    assert store.devin_thread_state(session_id).cloud_end_confirmed_ms == 0
    store.confirm_devin_cloud_end(session_id, confirmed_ms=1234)

    assert store.devin_thread_state(session_id).cloud_end_confirmed_ms == 1234


def test_folder_trust_requires_the_current_settings_digest(tmp_path: Path) -> None:
    store = AgentChatStore(":memory:")

    assert store.devin_folder_trust("folder-key") is None
    store.save_devin_folder_trust("folder-key", "settings-a", trusted_ms=100)
    trust = store.devin_folder_trust("folder-key")

    assert trust is not None
    assert trust.settings_digest == "settings-a"
    assert trust.trusted_ms == 100
    assert trust.settings_digest != "settings-b"


def test_deleting_a_session_deletes_its_devin_state(tmp_path: Path) -> None:
    store = AgentChatStore(":memory:")
    session_id = _session(store, tmp_path)
    store.save_devin_thread_state(session_id, mode="code")

    assert store.delete_session(session_id)
    assert store.devin_thread_state(session_id).mode == "ask"


def test_an_existing_database_without_devin_tables_opens_safely(tmp_path: Path) -> None:
    path = tmp_path / "agent-chat.sqlite"
    initial = AgentChatStore(path)
    initial._conn.execute("DROP TABLE devin_thread_state")  # noqa: SLF001 - migration fixture
    initial._conn.execute("DROP TABLE devin_folder_trust")  # noqa: SLF001 - migration fixture
    initial._conn.commit()  # noqa: SLF001 - migration fixture
    initial.close()

    reopened = AgentChatStore(path)
    assert reopened.devin_thread_state("old-session").mode == "ask"
    assert reopened.devin_folder_trust("old-folder") is None
    reopened.close()


def test_the_session_mode_is_the_creation_mode_not_the_latest(tmp_path: Path) -> None:
    store = AgentChatStore(":memory:")
    session_id = _session(store, tmp_path)

    store.save_devin_thread_state(session_id, session_mode="ask")
    store.save_devin_thread_state(session_id, mode="bypass")
    state = store.devin_thread_state(session_id)

    assert state.mode == "bypass"
    assert state.session_mode == "ask"
