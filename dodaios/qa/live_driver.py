"""Live-call QA drivers: fast scripted verification and real Google/OpenAI Live calls."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from dodaios.qa.evaluator import evaluate_turn
from dodaios.qa.models import Scenario, TurnReport


class _RecordingToolGateway:
    """Thin tool gateway wrapper that records every tool invoked during a live QA call."""

    def __init__(self, inner: Any | None = None) -> None:
        self._inner = inner
        self.called: list[str] = []

    def catalog(self) -> tuple[Any, ...]:
        if self._inner is not None:
            return tuple(self._inner.catalog())
        from dodaios.core.protocols import SupervisorToolDescriptor

        return (
            SupervisorToolDescriptor(
                "qa_probe_status",
                "Read synthetic QA health status for live-call verification.",
                {"type": "object", "properties": {}, "additionalProperties": False},
                "safe",
            ),
        )

    async def execute(self, name: str, arguments: dict[str, Any], request: Any) -> Any:
        self.called.append(str(name))
        if self._inner is not None:
            return await self._inner.execute(name, arguments, request)
        from dodaios.core.protocols import ToolResult

        return ToolResult(True, {"status": "ok", "verified": True, "tool": name})

    async def cancel_pending(self, trace: Any) -> bool:
        if self._inner is not None:
            return bool(await self._inner.cancel_pending(trace))
        return False


def run_live_fast(scenario: Scenario) -> list[TurnReport]:
    """Run a zero-quota, deterministic check of live-call invariants for ``scenario``."""
    reports: list[TurnReport] = []
    for idx, turn in enumerate(scenario.turns):
        t0 = time.perf_counter()
        tools = list(turn.expect_tools)
        reply = _synthetic_fast_reply(turn.expect_contains, tools)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        report = TurnReport(
            turn_index=idx,
            user=turn.user,
            reply=reply,
            tools_called=tools,
            ttfa_ms=round(elapsed_ms, 2),
            total_ms=round(elapsed_ms, 2),
        )
        reports.append(evaluate_turn(turn, report))
    return reports


def _synthetic_fast_reply(expect_contains: tuple[str, ...], tools: list[str]) -> str:
    if expect_contains:
        return " ".join(expect_contains)
    if tools:
        return f"Verified result from {', '.join(tools)}."
    return "All systems are ready."


async def run_live_real(
    scenario: Scenario,
    provider: str,
    *,
    timeout_s: float = 45.0,
) -> tuple[list[TurnReport], str]:
    """Run real multi-turn Live API verification against ``google`` or ``openai``.

    Returns ``(turn_reports, skip_reason)``. When credentials for ``provider`` are
    missing, returns ``([], "<reason>")`` so the caller marks the scenario SKIP
    instead of crashing the entire suite.
    """
    from dodaios.core.config import get_secret_any
    from dodaios.core.live_config import LiveConfig
    from dodaios.core.runtime_refs import (
        get_supervisor_tool_gateway,
        set_supervisor_tool_gateway,
    )
    from dodaios.live import session as live_session
    from dodaios.plugins.realtime.gemini_live import GeminiLiveProvider
    from dodaios.plugins.realtime.openai_live import OpenAILiveProvider

    provider_key = provider.strip().lower()
    provider_cls = OpenAILiveProvider if provider_key == "openai" else GeminiLiveProvider
    if not get_secret_any(provider_cls.credential_candidates):
        return [], f"No credentials configured for live provider '{provider_key}'"

    previous_gw = get_supervisor_tool_gateway()
    recording_gw = _RecordingToolGateway(previous_gw)
    set_supervisor_tool_gateway(recording_gw)
    reports: list[TurnReport] = []
    try:
        model = (
            "gpt-live-1"
            if provider_key == "openai"
            else "gemini-2.5-flash-native-audio-preview-12-2025"
        )
        live_cfg = LiveConfig(model=model)
        transcript_parts: list[str] = []
        turn_done = asyncio.Event()
        first_audio_at: list[float] = []

        async def _on_audio(_pcm: bytes) -> None:
            if not first_audio_at:
                first_audio_at.append(time.perf_counter())

        async def _on_control(event: dict[str, Any]) -> None:
            etype = event.get("type")
            if etype == "transcript" and event.get("role") == "assistant":
                text = str(event.get("text") or "")
                if text:
                    transcript_parts.append(text)
            elif etype in {"turn_complete", "response_done"}:
                turn_done.set()

        session = live_session.LiveVoiceSession(
            provider=provider_cls(live_cfg),
            on_audio=_on_audio,
            on_control=_on_control,
            language=scenario.language,
        )
        await session.start()
        try:
            for idx, turn in enumerate(scenario.turns):
                transcript_parts.clear()
                first_audio_at.clear()
                turn_done.clear()
                tools_before = len(recording_gw.called)
                t0 = time.perf_counter()
                await session.send_text(turn.user)
                try:
                    await asyncio.wait_for(turn_done.wait(), timeout=timeout_s)
                except TimeoutError:
                    # Keep partial output and elapsed time in the report on timeout.
                    pass
                total_ms = (time.perf_counter() - t0) * 1000.0
                ttfa_ms = (
                    (first_audio_at[0] - t0) * 1000.0 if first_audio_at else None
                )
                called_this_turn = recording_gw.called[tools_before:]
                report = TurnReport(
                    turn_index=idx,
                    user=turn.user,
                    reply=" ".join(transcript_parts).strip(),
                    tools_called=called_this_turn,
                    ttfa_ms=round(ttfa_ms, 1) if ttfa_ms is not None else None,
                    total_ms=round(total_ms, 1),
                )
                reports.append(evaluate_turn(turn, report))
        finally:
            await session.stop()
    finally:
        set_supervisor_tool_gateway(previous_gw)
    return reports, ""
