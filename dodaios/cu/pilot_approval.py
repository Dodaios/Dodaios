"""Pending Pilot consent, keyed to one operation and one observed frame.

The caller must authenticate the local desktop click and resolve the target
from trusted screen state. This coordinator does not accept model decisions.
"""

from __future__ import annotations

import asyncio
import secrets
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass

from dodaios.cu.pilot import PilotApprovalRequest

APPROVAL_LIFETIME_S = 60.0


@dataclass(frozen=True, slots=True)
class ApprovalPreview:
    target: str
    window: str
    arguments: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class ApprovalProposal:
    id: str
    owner: str
    session: str
    generation: int
    frame_id: str
    digest: bytes
    target: str
    window: str
    arguments: Mapping[str, str]
    expires_at: float


class PilotApprovalCoordinator:
    """Holds one-use requests until the authenticated desktop responds."""

    def __init__(
        self,
        resolve: Callable[[PilotApprovalRequest], Awaitable[ApprovalPreview]],
        publish: Callable[[ApprovalProposal], Awaitable[None]],
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._resolve = resolve
        self._publish = publish
        self._clock = clock
        self._pending: dict[str, tuple[ApprovalProposal, asyncio.Future[bool]]] = {}

    async def authorize(self, request: PilotApprovalRequest) -> bool:
        preview = await self._resolve(request)
        if not preview.target or not preview.window:
            return False
        proposal = ApprovalProposal(
            id=secrets.token_urlsafe(24),
            owner=request.owner,
            session=request.session,
            generation=request.generation,
            frame_id=request.frame_id,
            digest=request.digest,
            target=preview.target,
            window=preview.window,
            arguments=dict(preview.arguments),
            expires_at=self._clock() + APPROVAL_LIFETIME_S,
        )
        future: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._pending[proposal.id] = proposal, future
        try:
            await self._publish(proposal)
            return await future
        finally:
            self._pending.pop(proposal.id, None)

    def decide(
        self,
        proposal_id: str,
        *,
        actor: str,
        session: str,
        generation: int,
        frame_id: str,
        digest: bytes,
        source: str,
        allow: bool,
    ) -> bool:
        entry = self._pending.get(proposal_id)
        if entry is None:
            return False
        proposal, future = entry
        if self._clock() >= proposal.expires_at:
            self._pending.pop(proposal_id, None)
            future.set_result(False)
            return False
        if (
            source != "desktop_click"
            or actor != proposal.owner
            or session != proposal.session
            or generation != proposal.generation
            or frame_id != proposal.frame_id
            or digest != proposal.digest
        ):
            return False
        self._pending.pop(proposal_id, None)
        future.set_result(allow)
        return True
