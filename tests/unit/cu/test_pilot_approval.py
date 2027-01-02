"""One-time desktop consent for an exact Pilot proposal."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import pytest

from dodaios.cu.direct import Step
from dodaios.cu.pilot import PilotApprovalRequest
from dodaios.cu.pilot_approval import ApprovalPreview, PilotApprovalCoordinator


@dataclass
class Clock:
    now: float = 100.0

    def __call__(self) -> float:
        return self.now


def _request() -> PilotApprovalRequest:
    return PilotApprovalRequest(
        owner="owner-1", session="session-1", generation=4,
        frame_id="f2-abc", digest=b"a" * 32, step=Step("key", keys=("enter",)),
    )


def _coordinator(clock: Clock):
    proposals = []

    async def resolve(_request: PilotApprovalRequest) -> ApprovalPreview:
        return ApprovalPreview(
            target="Send message", window="Mail", arguments={"key": "enter"},
        )

    async def publish(proposal) -> None:
        proposals.append(proposal)

    return PilotApprovalCoordinator(resolve, publish, clock=clock), proposals


@pytest.mark.asyncio
async def test_exact_desktop_click_authorizes_once() -> None:
    coordinator, proposals = _coordinator(Clock())
    request = _request()
    waiting = asyncio.create_task(coordinator.authorize(request))
    await asyncio.sleep(0)
    proposal = proposals[0]

    assert proposal.target == "Send message"
    assert proposal.arguments == {"key": "enter"}
    assert proposal.digest == request.digest
    assert coordinator.decide(
        proposal.id, actor="owner-1", session="session-1", generation=4,
        frame_id="f2-abc", digest=request.digest, source="desktop_click", allow=True,
    )
    assert await waiting is True
    assert not coordinator.decide(
        proposal.id, actor="owner-1", session="session-1", generation=4,
        frame_id="f2-abc", digest=request.digest, source="desktop_click", allow=True,
    )


@pytest.mark.asyncio
async def test_wrong_actor_channel_or_observation_cannot_approve() -> None:
    coordinator, proposals = _coordinator(Clock())
    request = _request()
    waiting = asyncio.create_task(coordinator.authorize(request))
    await asyncio.sleep(0)
    proposal = proposals[0]
    valid = dict(
        actor="owner-1", session="session-1", generation=4,
        frame_id="f2-abc", digest=request.digest, source="desktop_click", allow=True,
    )
    for invalid in (
        {"actor": "other"}, {"session": "other"}, {"generation": 5},
        {"frame_id": "f3-def"}, {"digest": b"b" * 32},
        {"source": "phone"}, {"source": "voice"}, {"source": "model"},
    ):
        assert not coordinator.decide(proposal.id, **(valid | invalid))
    assert coordinator.decide(proposal.id, **(valid | {"allow": False}))
    assert await waiting is False


@pytest.mark.asyncio
async def test_expired_click_does_not_authorize() -> None:
    clock = Clock()
    coordinator, proposals = _coordinator(clock)
    request = _request()
    waiting = asyncio.create_task(coordinator.authorize(request))
    await asyncio.sleep(0)
    clock.now += 61
    proposal = proposals[0]

    assert not coordinator.decide(
        proposal.id, actor="owner-1", session="session-1", generation=4,
        frame_id="f2-abc", digest=request.digest, source="desktop_click", allow=True,
    )
    assert await waiting is False


@pytest.mark.asyncio
async def test_cancelled_operation_cannot_use_a_late_click() -> None:
    coordinator, proposals = _coordinator(Clock())
    waiting = asyncio.create_task(coordinator.authorize(_request()))
    await asyncio.sleep(0)
    proposal = proposals[0]
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting

    assert not coordinator.decide(
        proposal.id, actor="owner-1", session="session-1", generation=4,
        frame_id="f2-abc", digest=proposal.digest, source="desktop_click", allow=True,
    )
