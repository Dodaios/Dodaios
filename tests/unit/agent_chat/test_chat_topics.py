"""Persistent chat topic branches and turn reclassification without re-running."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.ui.web.agent_chat_routes import router


def _app(tmp_path: Path) -> tuple[FastAPI, AgentChatService]:
    svc = AgentChatService(
        AgentChatStore(tmp_path / "topics.sqlite"), default_cwd=lambda: str(tmp_path)
    )
    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = svc
    return app, svc


def test_store_topic_crud_and_turn_reclassification(tmp_path: Path) -> None:
    store = AgentChatStore(tmp_path / "topics.sqlite")
    session = store.create_session(
        provider="claude-api", model="claude-sonnet-5", effort="high", cwd=str(tmp_path)
    )
    sid = session.session_id

    t_arch = store.create_topic(
        sid, "Architecture", provider="claude-api", model="claude-opus-5"
    )
    t_bug = store.create_topic(sid, "Bugfixes", provider="openai-codex", model="gpt-5.4")

    assert t_arch["name"] == "Architecture"
    assert t_arch["provider"] == "claude-api"
    assert t_arch["model"] == "claude-opus-5"
    assert t_arch["turn_count"] == 0

    # Assign a turn to Architecture, then reclassify it to Bugfixes without touching runs.
    assigned = store.assign_turn_topic(sid, "turn-001", t_arch["topic_id"])
    assert assigned == {"session_id": sid, "turn_id": "turn-001", "topic_id": t_arch["topic_id"]}
    assert store.list_turn_topics(sid) == {"turn-001": t_arch["topic_id"]}

    reclassified = store.assign_turn_topic(sid, "turn-001", t_bug["topic_id"])
    assert reclassified["topic_id"] == t_bug["topic_id"]
    assert store.list_turn_topics(sid) == {"turn-001": t_bug["topic_id"]}

    listed = store.list_topics(sid)
    counts = {item["topic_id"]: item["turn_count"] for item in listed}
    assert counts == {t_arch["topic_id"]: 0, t_bug["topic_id"]: 1}

    # Rename and update remembered model.
    renamed = store.update_topic(sid, t_bug["topic_id"], name="Hotfixes", model="gpt-5.4-mini")
    assert renamed is not None
    assert renamed["name"] == "Hotfixes"
    assert renamed["model"] == "gpt-5.4-mini"
    assert renamed["turn_count"] == 1

    # Clear turn assignment.
    cleared = store.assign_turn_topic(sid, "turn-001", None)
    assert cleared["topic_id"] is None
    assert store.list_turn_topics(sid) == {}

    # Reject empty names and unknown topic references.
    with pytest.raises(ValueError, match="empty"):
        store.create_topic(sid, "   ")
    with pytest.raises(KeyError, match="topic not found"):
        store.assign_turn_topic(sid, "turn-001", "topic-missing")

    # Deleting a session cleans up its topics and turn classifications.
    store.assign_turn_topic(sid, "turn-002", t_arch["topic_id"])
    assert store.delete_session(sid) is True
    assert store.list_topics(sid) == []
    assert store.list_turn_topics(sid) == {}


def test_topic_routes_roundtrip_and_reclassify_without_llm(tmp_path: Path) -> None:
    app, svc = _app(tmp_path)
    session = svc.store.create_session(
        provider="claude-api", model="claude-sonnet-5", effort="", cwd=str(tmp_path)
    )
    sid = session.session_id

    with TestClient(app) as client:
        # Unknown session returns 404.
        assert client.get("/api/agent-chat/sessions/missing/topics").status_code == 404

        # Create two topics with per-topic models.
        r1 = client.post(
            f"/api/agent-chat/sessions/{sid}/topics",
            json={"name": "Design", "provider": "claude-api", "model": "claude-opus-5"},
        )
        assert r1.status_code == 200, r1.text
        design = r1.json()["topic"]

        r2 = client.post(
            f"/api/agent-chat/sessions/{sid}/topics",
            json={"name": "Release", "provider": "openai-codex", "model": "gpt-5.4"},
        )
        assert r2.status_code == 200, r2.text
        release = r2.json()["topic"]

        # Blank name is rejected with 422.
        bad = client.post(f"/api/agent-chat/sessions/{sid}/topics", json={"name": "   "})
        assert bad.status_code == 422

        # Classify and reclassify an existing turn without starting any runner turn.
        put1 = client.put(
            f"/api/agent-chat/sessions/{sid}/turns/turn-alpha/topic",
            json={"topic_id": design["topic_id"]},
        )
        assert put1.status_code == 200, put1.text
        assert put1.json()["reclassified"] is True
        assert put1.json()["topic_id"] == design["topic_id"]

        put2 = client.put(
            f"/api/agent-chat/sessions/{sid}/turns/turn-alpha/topic",
            json={"topic_id": release["topic_id"]},
        )
        assert put2.status_code == 200, put2.text
        assert put2.json()["topic_id"] == release["topic_id"]
        assert svc.running_session_ids() == []

        # Unknown topic returns 404.
        missing = client.put(
            f"/api/agent-chat/sessions/{sid}/turns/turn-alpha/topic",
            json={"topic_id": "topic-nope"},
        )
        assert missing.status_code == 404

        # Patch topic name and remembered model.
        patched = client.patch(
            f"/api/agent-chat/sessions/{sid}/topics/{release['topic_id']}",
            json={"name": "Release v2", "model": "gpt-5.4-fast"},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["topic"]["name"] == "Release v2"
        assert patched.json()["topic"]["model"] == "gpt-5.4-fast"

        # GET returns both topics and current turn_topics mapping.
        listed = client.get(f"/api/agent-chat/sessions/{sid}/topics")
        assert listed.status_code == 200
        body = listed.json()
        assert len(body["topics"]) == 2
        assert body["turn_topics"] == {"turn-alpha": release["topic_id"]}

        # Delete topic unassigns its turns cleanly.
        deleted = client.delete(
            f"/api/agent-chat/sessions/{sid}/topics/{release['topic_id']}"
        )
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True

        after = client.get(f"/api/agent-chat/sessions/{sid}/topics").json()
        assert len(after["topics"]) == 1
        assert after["turn_topics"] == {}
