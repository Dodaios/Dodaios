"""``ask_seat`` and ``family``: one completion on exactly one seat, and its company."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.brain.background_policy import BackgroundDeferred
from dodaios.core.protocols import BrainDelta, BrainRequest
from dodaios.self_build import brain


class _Brain:
    """A stand-in model: answers with ``text``, or raises ``error``, or hangs."""

    def __init__(
        self, text: str = "", error: BaseException | None = None, hang: bool = False
    ) -> None:
        self.text = text
        self.error = error
        self.hang = hang
        self.requests: list[BrainRequest] = []

    async def complete(self, request: BrainRequest) -> AsyncIterator[BrainDelta]:
        self.requests.append(request)
        if self.hang:
            await asyncio.sleep(60)
        if self.error is not None:
            raise self.error
        yield BrainDelta(content=self.text)
        yield BrainDelta(finish_reason="stop")


SEAT = brain.Seat("codex", None, "subscription")
OTHER = brain.Seat("antigravity", None, "subscription")


async def test_ask_seat_answers_on_exactly_that_seat(monkeypatch) -> None:
    fake = _Brain("FIRST")
    built: list[str] = []

    def instantiate(seat: brain.Seat) -> Any:
        built.append(seat.provider)
        return fake

    monkeypatch.setattr(brain, "_instantiate", instantiate)
    got = await brain.ask_seat(SEAT, "sys", "prompt", max_tokens=7, temperature=0.0)
    assert got == "FIRST"
    assert built == ["codex"]
    request = fake.requests[0]
    assert (request.system, request.max_tokens, request.temperature) == ("sys", 7, 0.0)
    assert request.messages[0].content == "prompt"
    assert request.stream is True


async def test_ask_seat_defaults_match_ask(monkeypatch) -> None:
    fake = _Brain("ok")
    monkeypatch.setattr(brain, "_instantiate", lambda _seat: fake)
    await brain.ask_seat(SEAT, "s", "p")
    assert (fake.requests[0].max_tokens, fake.requests[0].temperature) == (1_500, 0.1)


async def test_ask_seat_is_none_when_the_seat_cannot_be_built(monkeypatch) -> None:
    monkeypatch.setattr(brain, "_instantiate", lambda _seat: None)
    assert await brain.ask_seat(SEAT, "s", "p") is None


async def test_ask_seat_is_none_on_an_empty_answer(monkeypatch) -> None:
    monkeypatch.setattr(brain, "_instantiate", lambda _seat: _Brain("  \n"))
    assert await brain.ask_seat(SEAT, "s", "p") is None


async def test_ask_seat_logs_the_exception_type_only(monkeypatch, caplog) -> None:
    text = "the prompt text SECRET-123"
    monkeypatch.setattr(brain, "_instantiate", lambda _s: _Brain(error=RuntimeError(text)))
    with caplog.at_level("INFO", logger=brain.log.name):
        assert await brain.ask_seat(SEAT, "s", text) is None
    assert "RuntimeError" in caplog.text
    assert "SECRET-123" not in caplog.text


async def test_ask_seat_is_none_when_the_seat_times_out(monkeypatch) -> None:
    monkeypatch.setattr(brain, "TIMEOUT_S", 0.05)
    monkeypatch.setattr(brain, "_instantiate", lambda _seat: _Brain(hang=True))
    assert await brain.ask_seat(SEAT, "s", "p") is None


async def test_ask_and_ask_seat_give_a_seat_the_loops_two_minutes_unless_told_otherwise(
    monkeypatch,
) -> None:
    """The self-build loop's own calls keep :data:`brain.TIMEOUT_S`, 120 s; only a caller
    that names its own time (research's ``capacity.seconds_for``) gives a seat longer."""
    assert brain.TIMEOUT_S == 120.0
    waited: list[float | None] = []
    wait_for = asyncio.wait_for

    async def timed(awaitable: Any, **given: Any) -> Any:
        if getattr(getattr(awaitable, "cr_code", None), "co_name", "") == "aggregate":
            waited.append(given["timeout"])  # the wait for a seat's answer
        return await wait_for(awaitable, **given)

    monkeypatch.setattr(brain.asyncio, "wait_for", timed)
    monkeypatch.setattr(brain, "_instantiate", lambda _seat: _Brain("ok"))
    monkeypatch.setattr(brain, "seats", lambda _c: [SEAT])
    assert await brain.ask(None, "s", "p") == "ok"
    assert await brain.ask_seat(SEAT, "s", "p") == "ok"
    assert await brain.ask_seat(SEAT, "s", "p", timeout_s=2_400.0) == "ok"
    assert waited == [120.0, 120.0, 2_400.0]


async def test_ask_seat_lets_a_cancel_through(monkeypatch) -> None:
    monkeypatch.setattr(brain, "_instantiate", lambda _s: _Brain(error=asyncio.CancelledError()))
    with pytest.raises(asyncio.CancelledError):
        await brain.ask_seat(SEAT, "s", "p")


async def test_ask_tries_the_next_seat_through_ask_seat(monkeypatch) -> None:
    monkeypatch.setattr(brain, "seats", lambda _c: [SEAT, OTHER])
    brains = {"codex": _Brain(error=RuntimeError("down")), "antigravity": _Brain("fine")}
    monkeypatch.setattr(brain, "_instantiate", lambda seat: brains[seat.provider])
    assert await brain.ask(None, "s", "p", max_tokens=9) == "fine"
    assert brains["antigravity"].requests[0].max_tokens == 9
    assert brains["antigravity"].requests[0].temperature == 0.1


async def test_ask_defers_when_no_seat_answers(monkeypatch) -> None:
    monkeypatch.setattr(brain, "seats", lambda _c: [SEAT])
    monkeypatch.setattr(brain, "_instantiate", lambda _seat: _Brain(""))
    with pytest.raises(BackgroundDeferred):
        await brain.ask(None, "s", "p")
    monkeypatch.setattr(brain, "seats", lambda _c: [])
    with pytest.raises(BackgroundDeferred):
        await brain.ask(None, "s", "p")


async def test_the_override_wins_in_ask_only(monkeypatch) -> None:
    async def fake(system: str, prompt: str, max_tokens: int) -> str:
        return f"override:{prompt}"

    fake_brain = _Brain("real")
    monkeypatch.setattr(brain, "_instantiate", lambda _seat: fake_brain)
    brain.set_override(fake)
    try:
        assert await brain.ask(SimpleNamespace(), "s", "p") == "override:p"
        assert await brain.ask_seat(SEAT, "s", "p") == "real"
    finally:
        brain.set_override(None)


def test_family_names_the_company_behind_a_seat() -> None:
    assert brain.family(brain.Seat("codex", None, "subscription")) == "openai"
    assert brain.family(brain.Seat("claude-cli", None, "subscription")) == "claude-api"
    assert brain.family(brain.Seat("antigravity", None, "subscription")) == "gemini"
    assert brain.family(brain.Seat("grok-build", None, "subscription")) == "grok"


def test_family_is_empty_for_an_unknown_provider() -> None:
    assert brain.family(brain.Seat("no-such-provider", None, "subscription")) == ""


async def test_ask_seat_is_none_when_building_the_seat_raises(monkeypatch) -> None:
    def boom(_seat: Any) -> Any:
        raise RuntimeError("no registry")

    monkeypatch.setattr(brain, "_instantiate", boom)
    assert await brain.ask_seat(SEAT, "s", "p") is None


@pytest.mark.parametrize(
    ("signed_in", "expected"),
    [
        (["claude-cli"], "claude-api"),
        (["codex"], "openai-codex"),
        (["antigravity"], ""),
        (["grok-build"], ""),
        (["opencode"], ""),
        (["ollama"], "ollama"),
        (["antigravity", "opencode", "codex", "ollama"], "openai-codex"),
    ],
)
def test_a_self_built_routine_gets_a_seat_that_can_ask(
    monkeypatch: pytest.MonkeyPatch, signed_in: list[str], expected: str
) -> None:
    """Its run may only look, so a seat that cannot ask would refuse every run."""
    from dodaios.agent_chat.permissions import society_mode_supported
    from dodaios.agent_chat.service import resolve_runner

    seats = [brain.Seat(name, None, "subscription") for name in signed_in]
    monkeypatch.setattr(brain, "seats", lambda _config: seats)
    provider = brain.provider_for_runs(object())
    assert provider == expected
    if provider:
        assert society_mode_supported(resolve_runner(provider, surface="society"), "ask")
