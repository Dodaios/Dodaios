"""Timed "allow always" grants: they answer the same tool until they expire.

The phone's approve-always with a TTL records ``{tool, expires_at}`` in the
chat's persisted approval memory. While the grant lives the same tool runs
without a card; once it expires the card asks again. A grant never becomes a
standing rule and never outlives its own clock.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore


async def _next(q: asyncio.Queue, kind: str, budget_s: float = 5.0) -> dict[str, Any]:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + budget_s
    while True:
        ev = await asyncio.wait_for(q.get(), timeout=max(0.01, deadline - loop.time()))
        if ev["kind"] == kind:
            return ev


def _service(tmp_path: Path):
    svc = AgentChatService(AgentChatStore(":memory:"))
    session = svc.store.create_session(
        provider="claude-api",
        model="m",
        effort="medium",
        cwd=str(tmp_path),
        permission_mode="ask",
        surface="jarvis",
    )
    return svc, session


def test_a_timed_grant_answers_the_same_tool_until_it_expires(tmp_path: Path) -> None:
    async def scenario() -> None:
        svc, session = _service(tmp_path)
        sid = session.session_id
        q = svc.subscribe(sid)

        asking = asyncio.create_task(svc._ask(sid, "t1", "c1", "Bash", {"command": "ls"}, "Run"))  # noqa: SLF001
        card = (await _next(q, "approval_required"))["payload"]
        assert svc.resolve_approval(sid, card["approval_id"], "allow_always", ttl_s=1800)
        assert await asyncio.wait_for(asking, 2) == "allow"
        resolved = (await _next(q, "approval_resolved"))["payload"]
        # The card itself ran once; the event says how long the grant lives.
        assert resolved["decision"] == "allow" and resolved["timed_s"] == 1800

        # The same tool inside the window needs no card.
        assert await svc._ask(sid, "t2", "c2", "Bash", {"command": "pwd"}, "Run") == "allow"  # noqa: SLF001

        # Once the clock runs out the card asks again.
        svc._timed_always[sid][0]["expires_at"] = 0.0  # noqa: SLF001
        asking2 = asyncio.create_task(svc._ask(sid, "t3", "c3", "Bash", {"command": "ls"}, "Run"))  # noqa: SLF001
        card2 = (await _next(q, "approval_required"))["payload"]
        assert card2["approval_id"] != card["approval_id"]
        assert svc.resolve_approval(sid, card2["approval_id"], "deny")
        assert await asyncio.wait_for(asking2, 2) == "deny"

        # And nothing standing was saved: the next call still asks.
        asking3 = asyncio.create_task(svc._ask(sid, "t4", "c4", "Bash", {"command": "ls"}, "Run"))  # noqa: SLF001
        card3 = (await _next(q, "approval_required"))["payload"]
        assert svc.resolve_approval(sid, card3["approval_id"], "deny")
        assert await asyncio.wait_for(asking3, 2) == "deny"

    asyncio.run(scenario())


def test_timed_grants_validate_their_arguments(tmp_path: Path) -> None:
    svc, session = _service(tmp_path)
    sid = session.session_id
    with pytest.raises(ValueError, match="allow_always"):
        svc.resolve_approval(sid, "nope", "allow", ttl_s=60)
    with pytest.raises(ValueError, match="ttl_s"):
        svc.resolve_approval(sid, "nope", "allow_always", ttl_s=100 * 3600)
    with pytest.raises(ValueError, match="ttl_s"):
        svc.resolve_approval(sid, "nope", "allow_always", ttl_s=-5)
