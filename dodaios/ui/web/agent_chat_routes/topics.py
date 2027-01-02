"""Persistent per-session chat topic branches and turn reclassification routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from dodaios.ui.web import agent_chat_routes as _r
from dodaios.ui.web.agent_chat_routes.models import (
    TopicCreateBody,
    TopicUpdateBody,
    TurnTopicBody,
)

router = APIRouter()


def _require_session(request: Request, session_id: str) -> Any:
    svc = _r._service(request)
    if svc.store.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="session not found")
    return svc


@router.get(
    "/sessions/{session_id}/topics",
    summary="List chat topics and turn topic assignments for a session",
    openapi_extra={"x-jarvis-readonly": True},
)
def list_session_topics(session_id: str, request: Request) -> dict[str, Any]:
    svc = _require_session(request, session_id)
    return {
        "session_id": session_id,
        "topics": svc.store.list_topics(session_id),
        "turn_topics": svc.store.list_turn_topics(session_id),
    }


@router.post(
    "/sessions/{session_id}/topics",
    summary="Create a chat topic branch with optional remembered provider and model",
)
def create_session_topic(
    session_id: str, body: TopicCreateBody, request: Request
) -> dict[str, Any]:
    svc = _require_session(request, session_id)
    try:
        topic = svc.store.create_topic(
            session_id,
            body.name,
            provider=body.provider,
            model=body.model,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"topic": topic}


@router.patch(
    "/sessions/{session_id}/topics/{topic_id}",
    summary="Rename a chat topic or update its remembered provider and model",
)
def update_session_topic(
    session_id: str, topic_id: str, body: TopicUpdateBody, request: Request
) -> dict[str, Any]:
    svc = _require_session(request, session_id)
    try:
        topic = svc.store.update_topic(
            session_id,
            topic_id,
            name=body.name,
            provider=body.provider,
            model=body.model,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if topic is None:
        raise HTTPException(status_code=404, detail="topic not found")
    return {"topic": topic}


@router.delete(
    "/sessions/{session_id}/topics/{topic_id}",
    summary="Delete a chat topic and clear its turn assignments",
)
def delete_session_topic(
    session_id: str, topic_id: str, request: Request
) -> dict[str, Any]:
    svc = _require_session(request, session_id)
    if not svc.store.delete_topic(session_id, topic_id):
        raise HTTPException(status_code=404, detail="topic not found")
    return {"deleted": True, "topic_id": topic_id}


@router.put(
    "/sessions/{session_id}/turns/{turn_id}/topic",
    summary="Assign or reclassify a turn to a topic without re-running the model",
)
def assign_turn_topic(
    session_id: str, turn_id: str, body: TurnTopicBody, request: Request
) -> dict[str, Any]:
    svc = _require_session(request, session_id)
    try:
        result = svc.store.assign_turn_topic(session_id, turn_id, body.topic_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {**result, "reclassified": True}
