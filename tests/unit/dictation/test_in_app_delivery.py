"""A dictation routed into the app's own window is answered, not assumed.

``auto`` sends a dictation into the app when the app is in front. The window
that has the keyboard writes it into the focused field. Until 2026-12-07 nobody
checked that a window did: when the keyboard was somewhere no page of the app
could reach (an embedded page, a native control), the text ended up in the
history only and the person saw nothing happen.
"""
from __future__ import annotations

import asyncio
import threading

import pytest

from dodaios.core.config import DictationConfig
from dodaios.core.events import DictationCompleted, DictationTranscript
from dodaios.dictation.delivery import DeliveryWait
from dodaios.dictation.insert import InsertResult
from dodaios.speech.pipeline import SpeechPipeline


async def _verdict(*answers: str) -> str:
    wait = DeliveryWait(asyncio.get_running_loop())
    for answer in answers:
        wait.report(answer)
    return await wait.verdict(timeout_s=0.2, grace_s=0.02)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answers", "expected"),
    [
        (("field",), "delivered"),
        (("terminal",), "delivered"),
        (("composer",), "delivered"),
        (("inactive", "field"), "delivered"),
        (("inactive", "inactive"), "undelivered"),
        (("inactive", "none"), "nowhere"),
        # No answer is an interface from before the hand-shake. It may have
        # inserted the text, so it is never a reason to paste on top of it.
        ((), "silent"),
        (("something else",), "silent"),
    ],
)
async def test_the_answers_reduce_to_one_verdict(
    answers: tuple[str, ...], expected: str
) -> None:
    assert await _verdict(*answers) == expected


@pytest.mark.asyncio
async def test_a_window_that_takes_the_text_ends_the_wait_at_once() -> None:
    loop = asyncio.get_running_loop()
    wait = DeliveryWait(loop)
    # The WebSocket layer may answer from another thread.
    threading.Timer(0.02, wait.report, args=("field",)).start()
    started = loop.time()
    assert await wait.verdict(timeout_s=5.0) == "delivered"
    assert loop.time() - started < 2.0


@pytest.mark.asyncio
async def test_a_late_taker_wins_over_an_earlier_not_here() -> None:
    wait = DeliveryWait(asyncio.get_running_loop())
    wait.report("inactive")
    threading.Timer(0.02, wait.report, args=("field",)).start()
    assert await wait.verdict(timeout_s=5.0, grace_s=1.0) == "delivered"


def _pipeline(answers: tuple[str, ...]):
    """A pipeline whose "windows" answer a routed transcript with ``answers``."""
    pipe = SpeechPipeline.__new__(SpeechPipeline)
    pipe._dictation_cfg = DictationConfig(history_enabled=False)
    events: list[object] = []
    inserted: list[str] = []

    async def _publish(event: object) -> None:
        events.append(event)
        if isinstance(event, DictationTranscript) and event.is_final and event.delivery_id:
            for answer in answers:
                pipe.report_dictation_delivery(event.delivery_id, answer)

    pipe._publish_event = _publish  # type: ignore[assignment]
    pipe._insert_dictation = lambda text: (  # type: ignore[assignment]
        inserted.append(text)
        or InsertResult(
            status="paste_sent", detail="", clipboard_holds_text=True,
            method="clipboard+ctrl_v",
        )
    )
    return pipe, events, inserted


async def _finish(pipe: SpeechPipeline, target: str = "auto") -> None:
    await pipe._finish_dictation(
        raw_text="into our own window",
        language="en",
        duration_s=1.0,
        target=target,
        hung_up=False,
    )


def _completed(events: list[object]) -> DictationCompleted:
    return next(e for e in events if isinstance(e, DictationCompleted))


@pytest.fixture
def app_in_front(monkeypatch: pytest.MonkeyPatch) -> None:
    import dodaios.dictation.insert as insert_mod

    monkeypatch.setattr(insert_mod, "foreground_is_this_app", lambda: True)


@pytest.mark.asyncio
async def test_a_window_that_took_the_text_is_not_pasted_over(app_in_front: None) -> None:
    pipe, events, inserted = _pipeline(("inactive", "field"))
    await _finish(pipe)
    assert inserted == []
    assert _completed(events).outcome == "chat"
    assert pipe._dictation_delivery is None


@pytest.mark.asyncio
async def test_no_window_with_the_keyboard_falls_back_to_the_paste_route(
    app_in_front: None,
) -> None:
    pipe, events, inserted = _pipeline(("inactive", "inactive"))
    await _finish(pipe)
    assert inserted == ["into our own window"]
    completed = _completed(events)
    assert completed.outcome == "paste_sent"
    assert completed.method == "clipboard+ctrl_v"


@pytest.mark.asyncio
async def test_a_window_with_the_keyboard_and_no_field_is_not_pasted_into(
    app_in_front: None,
) -> None:
    """That window tells the person itself; a paste would go to nothing."""
    pipe, events, inserted = _pipeline(("none",))
    await _finish(pipe)
    assert inserted == []
    assert _completed(events).outcome == "chat"


@pytest.mark.asyncio
async def test_silence_is_never_treated_as_a_failure(
    app_in_front: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    import dodaios.dictation.delivery as delivery

    monkeypatch.setattr(delivery, "DELIVERY_WAIT_S", 0.05)
    pipe, events, inserted = _pipeline(())
    await _finish(pipe)
    assert inserted == []
    assert _completed(events).outcome == "chat"


@pytest.mark.asyncio
async def test_a_composer_microphone_asks_for_no_answer() -> None:
    """An explicit ``chat`` is taken by its composer whatever has the keyboard."""
    pipe, events, inserted = _pipeline(("inactive",))
    await _finish(pipe, target="chat")
    final = next(e for e in events if isinstance(e, DictationTranscript) and e.is_final)
    assert final.delivery_id == ""
    assert inserted == []


def test_an_answer_to_another_dictation_is_dropped() -> None:
    pipe = SpeechPipeline.__new__(SpeechPipeline)
    pipe.report_dictation_delivery("abc", "field")  # nothing waits: no error

    class _Wait:
        id = "current"
        got: list[str] = []

        def report(self, result: str) -> None:
            self.got.append(result)

    pipe._dictation_delivery = _Wait()
    pipe.report_dictation_delivery("earlier", "field")
    pipe.report_dictation_delivery("", "field")
    assert _Wait.got == []
    pipe.report_dictation_delivery("current", "field")
    assert _Wait.got == ["field"]
