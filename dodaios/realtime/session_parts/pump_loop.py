"""The provider event pump: transport loop, stream end and input transcripts."""
from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from dodaios.realtime import session as _s
from dodaios.speech.hangup import should_preserve_language_for_hangup

_PRODUCTION_EVENT_TYPES = frozenset({"audio_delta", "output_transcript_delta"})
_STALE_CHECK_EVENT_TYPES = frozenset(
    {"audio_delta", "output_transcript_delta", "tool_call", "handoff_requested"}
)


def _usage_items(usage_obj: Any) -> Any:
    return usage_obj.items() if isinstance(usage_obj, Mapping) else dict(usage_obj).items()

if TYPE_CHECKING:
    from dodaios.realtime.session import _PumpInputState, _PumpSignal
    from dodaios.realtime.session_parts._host_state import RealtimeHostState as _HostBase
else:
    _HostBase = object


class _PumpLoopMixin(_HostBase):
    """The provider event pump: transport loop, stream end and input transcripts."""

    async def _pump(self) -> None:
        """Consume provider events; rebuild a dead transport in place.

        One inner pass runs one provider transport to its end. A deliberate
        end (voice hangup, terminal provider error event) finishes the pump.
        A transport DEATH — the receive iterator raising, or ending without a
        boundary — is recoverable when the dead session opted in via
        ``rebuild_on_transport_death`` (BUG-071): the provider chain is
        reopened in place and the call continues, instead of the surface
        ending the whole session with reason=error.
        """
        while True:
            rebuild_detail = await self._pump_transport_or_rebuild_request()
            if rebuild_detail is None or self._ended or self._hangup_reason:
                return
            if self._end_after_turn:
                # The user already asked to end the call (end_call was
                # acknowledged); a dead transport cannot speak the goodbye.
                # End as the requested hangup, not as an error.
                await self._finish_with_hangup()
                return
            if not await self._rebuild_transport(detail=rebuild_detail):
                return

    @staticmethod
    async def _cancel_and_reap(task: asyncio.Task[Any]) -> None:
        """Cancel ``task`` and await it with the 1 s heartbeat bound.

        A bare ``await``/``gather`` after ``cancel()`` can hang forever on
        the Python 3.11 Windows proactor loop: when the cancel lands while
        the loop has NO timer armed, it can be LOST in the infinite IOCP
        poll (BUG-081's general form — the same reason the arbitration wait
        below is bounded). The 1 s timeout guarantees a timer exists, and
        the re-cancel each round re-delivers the cancellation until it
        sticks. Live incident: the advised-rebuild request path cancelled
        the transport task and gathered unbounded — on windows-latest the
        rebuild never proceeded and session teardown wedged the whole
        pytest process (CI 2026-07-21).
        """
        while True:
            task.cancel()
            done, _pending = await asyncio.wait({task}, timeout=1.0)
            if done:
                # Consume the outcome so cancelled/failed tasks never warn.
                await asyncio.gather(task, return_exceptions=True)
                return

    async def _pump_transport_or_rebuild_request(self) -> str | None:
        """Run one receive pass until it ends or an audio write stalls.

        A provider socket can remain blocked in ``receive()`` after its write
        side stops accepting microphone frames. Keeping this arbitration
        inside the existing pump task preserves ``wait_finished()`` semantics:
        a successful reconnect never looks like the whole voice call ended.
        """
        transport_task = asyncio.create_task(
            self._pump_transport_once(),
            name=f"rt-transport-{self.session_id}",
        )
        try:
            while True:
                request_task = asyncio.create_task(
                    self._transport_rebuild_requests.get(),
                    name=f"rt-rebuild-request-{self.session_id}",
                )
                try:
                    while True:
                        # Bounded wait, deliberately: a bare FIRST_COMPLETED
                        # wait here can leave the loop with NO timer armed,
                        # and on the Python 3.11 Windows proactor loop a
                        # Task.cancel() landing in that state can be LOST
                        # (BUG-081's general form) — the pump then survives
                        # even the loop's shutdown cancel-all and the process
                        # hangs in an infinite IOCP poll. The 1 s heartbeat
                        # guarantees the task resumes, at which point any
                        # pending cancellation is finally delivered.
                        done, _pending = await asyncio.wait(
                            {transport_task, request_task},
                            return_when=asyncio.FIRST_COMPLETED,
                            timeout=1.0,
                        )
                        if done:
                            break
                    if request_task in done:
                        target_session, detail = request_task.result()
                        self._transport_rebuild_requests.task_done()
                        if (
                            target_session is self._session
                            and self._transport_death_is_rebuildable(
                                session=target_session
                            )
                        ):
                            await self._cancel_and_reap(transport_task)
                            return detail
                        # A normal receive-side rebuild may have won the race.
                        # Discard that old session's queued write-stall signal
                        # and keep the current transport pass alive.
                        #
                        # Releasing the marker here is load-bearing: it is the
                        # ONLY other thing that gates handle_audio_frame, and
                        # _rebuild_transport — the only other place that clears
                        # it — is precisely the path this branch skips. Left
                        # standing it silently discarded every later microphone
                        # frame for the rest of the call.
                        if self._transport_rebuild_pending is target_session:
                            self._transport_rebuild_pending = None
                            _s.log.info(
                                "realtime[%s] discarded a stale transport "
                                "rebuild request (%s); the microphone stays "
                                "open",
                                self.session_id,
                                detail,
                            )
                        if transport_task in done:
                            return await transport_task
                        continue
                    return await transport_task
                finally:
                    await self._cancel_and_reap(request_task)
        finally:
            await self._cancel_and_reap(transport_task)

    async def _pump_transport_once(self) -> str | None:
        """Run one provider transport to its end.

        Returns ``None`` for a deliberate or terminal end, or a short detail
        string when the transport died and an in-place rebuild may proceed.
        """
        # Snapshot the session: a transport rebuild nulls self._session and
        # then AWAITS the corpse's bounded close, which yields to the loop -
        # this pump can wake exactly in that window (the old receive()
        # returning on close is what wakes it) and must never dereference the
        # None. The rebuild machinery restarts pumping on the fresh session.
        session = self._session
        if session is None:
            return None
        # Built once per transport, never per event: one dict lookup picks the
        # branch. ``audio_delta`` and ``usage`` stay inline below; the audio
        # path is the latency-critical one and pays no extra call.
        handlers = {
            "input_transcript": self._pump_on_input_transcript,
            "handoff_requested": self._pump_on_handoff_requested,
            "output_transcript_delta": self._pump_on_output_transcript_delta,
            "interrupted": self._pump_on_interrupted,
            "speech_started": self._pump_on_speech_started,
            "tool_call": self._pump_on_tool_call,
            "turn_complete": self._pump_on_turn_complete,
            "error": self._pump_on_error,
        }
        try:
            async for event in session.receive():
                # Any event at all proves the transport is still producing, so
                # the per-turn stall watchdog measures exactly one thing: total
                # provider silence inside an open turn.
                self._note_turn_activity()
                if not await self._accept_provider_response_event(event):
                    continue
                if (
                    self._interruption_deferred_at
                    and event.type in _PRODUCTION_EVENT_TYPES
                ):
                    # The generation kept producing after the edge, so the
                    # edge cut nothing. Drop the silence backstop; do not
                    # refresh it. Refreshing kept the deferral alive until
                    # ``turn_complete``, after which the expected provider
                    # silence committed the stale edge and cancelled the
                    # speaker drain mid-sentence (BUG-152). The deferred
                    # flag stays so the user's own words can still confirm.
                    self._cancel_interruption_settle()
                if event.type in _STALE_CHECK_EVENT_TYPES:
                    # BUG-143: a generation that begins right after a delivered
                    # readback, with no new user input, is discarded whole —
                    # decided once, here, before any branch can open a turn
                    # for it, hand a frame of it to the gate, or run an action
                    # it asks for.
                    self._judge_stale_generation_event(event)
                if event.type == "audio_delta" and event.audio is not None:
                    delegate_state = self._delegate_turns.get(self._turn_id)
                    if (
                        delegate_state is not None
                        and delegate_state.bridge_delivery_started
                        and not delegate_state.delivery_started
                    ):
                        if delegate_state.bridge_direct_speech:
                            # The adapter guarantees that this is the exact
                            # orchestrator-selected phrase, so it can stream
                            # immediately instead of waiting for a completed
                            # model transcript. Non-authoritative providers stay
                            # on the buffered validation path below.
                            if delegate_state.result_ready.is_set():
                                delegate_state.bridge_preempted = True
                                continue
                            await self._emit_audio(event.audio)
                            delegate_state.bridge_direct_audio_emitted = True
                        else:
                            # Pair model-generated audio with its withheld
                            # transcript. It is released only after exact
                            # deterministic validation.
                            delegate_state.bridge_audio_chunks.append(event.audio)
                        continue
                    if self._must_withhold_provider_output():
                        self._note_output_withheld("audio")
                        self._gate.drain()
                        continue
                    released = await self._gate.push_audio(
                        event.audio,
                        response_id=str(
                            getattr(event, "provider_turn_id", "") or ""
                        ),
                    )
                    for chunk in released:
                        await self._emit_audio(chunk)
                    if self._gate.fail_if_pending_exceeds(
                        _s._MAX_UNSCRUBBED_AUDIO_MS
                    ):
                        # A tripped hold during a trusted delegate readback is
                        # a rendering failure, not a leak: the provider only
                        # re-speaks OUR already-delivered brain reply, and its
                        # output transcription simply fell >5 s behind the
                        # audio (live incident 2026-07-16 11:24: the user
                        # waited 16 s of web searches and then heard a generic
                        # error). Speak the trusted reply through the surface
                        # TTS instead of discarding it; the flag withholds any
                        # late provider rendering so nothing plays twice.
                        trusted_reply = ""
                        if (
                            delegate_state is not None
                            and delegate_state.delivery_started
                            # A cancel this turn already spoke; marking the
                            # reply as delivered before a no-op cancel would
                            # silently lose it (BUG-069 review).
                            and not self._scrub_cancelled_for_turn
                        ):
                            trusted_reply = self._scrubbed_trusted_reply(
                                delegate_state
                            )
                        await self._cancel_unsafe_output(
                            reason="output transcript exceeded safe audio buffer",
                            fallback_text=trusted_reply or None,
                            delegate_state=(
                                delegate_state if trusted_reply else None
                            ),
                        )
                    continue
                if event.type == "usage" and getattr(event, "usage", None):
                    for key, value in _usage_items(event.usage):
                        if isinstance(value, int) and value > 0:
                            self._turn_usage[key] = (
                                self._turn_usage.get(key, 0) + value
                            )
                    continue
                handler = handlers.get(event.type)
                if handler is None:
                    continue
                outcome = await handler(event)
                if outcome is None:
                    continue
                if outcome is _s._PumpSignal.STOP:
                    break
                return outcome
            else:
                return await self._pump_on_stream_end()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — AP-20: never re-read a dead transport
            return await self._pump_on_transport_error(exc)
        return None

    async def _pump_on_stream_end(self) -> str | None:
        """The provider iterator ended without a break: idle end, or silent death mid-turn."""
        # The provider iterator ended without an exception and without
        # a terminal break (hangup/error). At an idle turn boundary
        # that is a benign transport end. MID-TURN it is a silent
        # transport death (the Gemini SDK's receive() can simply
        # vanish): without this branch the session never reaches the
        # error path — no failed flag, no provider_error for the
        # browser surface, and the transcript-cleared audio tail held
        # by the scrub gate is dropped.
        delegate_state = self._delegate_turns.get(self._turn_id)
        supervised_handoff_boundary_seen = bool(
            delegate_state is not None
            and delegate_state.wait_for_provider_boundary
            and delegate_state.provider_boundary_seen
            and not self._output_active
        )
        if supervised_handoff_boundary_seen and delegate_state is not None:
            delegate_state.provider_stream_ended = True
            bridge = self._delegate_bridge_task
            if bridge is not None and not bridge.done():
                bridge.cancel()
                try:
                    await bridge
                except asyncio.CancelledError:  # Expected after explicit cancellation.
                    pass
                except Exception:  # noqa: BLE001
                    _s.log.warning(
                        "realtime[%s] delegate bridge failed while "
                        "provider stream ended",
                        self.session_id,
                        exc_info=True,
                    )
            if self._delegate_bridge_task is bridge:
                self._delegate_bridge_task = None
            delegate_tasks = tuple(
                self._delegate_tasks_by_turn.get(self._turn_id, ())
            )
            for task in delegate_tasks:
                try:
                    await task
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001
                    _s.log.warning(
                        "realtime[%s] supervised delegate failed after "
                        "provider stream ended",
                        self.session_id,
                        exc_info=True,
                    )
                    await self._publish_error(
                        "RealtimeDelegateError",
                        "Supervised delegate failed after provider stream end",
                        recoverable=True,
                    )
            if self._turn_id and delegate_state.last_reply:
                trusted_reply = self._scrubbed_trusted_reply(delegate_state)
                if trusted_reply and not self._output_transcript:
                    self._output_transcript.append(trusted_reply)
            await self._complete_surface_turn()
        elif (
            self._output_active
            or self._response_requested_for_turn
            or self._gate.pending_audio_ms > 0
        ):
            final_chunks = self._gate.finalize(
                response_id=self._active_provider_response_id
            )
            if self._gate.hard_leak_pending():
                await self._cancel_unsafe_output(
                    reason="output transcript missing at provider stream end",
                    interrupt_provider=False,
                )
            for chunk in final_chunks:
                await self._emit_audio(chunk)
            self._gate.drain()
            message = "provider stream ended mid-turn without a boundary"
            _s.log.warning("realtime[%s] %s", self.session_id, message)
            await self._publish_error(
                "RealtimeProviderStreamEnd", message, recoverable=True
            )
            if self._transport_death_is_rebuildable():
                return message
            self._failure_detail = message
            self._failed.set()
            await self._send_json(
                {"type": "provider_error", "error": message}
            )
        elif self._transport_death_is_rebuildable():
            # A benign idle-boundary end still ends the CALL on the
            # desktop surface (a committed turn forbids the classic
            # replay fallback, so the pipeline hangs up with
            # reason=error). A rebuild-capable provider — e.g. Gemini
            # closing at its Live-API session limit — is reopened
            # instead (BUG-071).
            return "provider stream ended at an idle turn boundary"

    async def _pump_on_transport_error(self, exc: Exception) -> str | None:
        """The receive loop raised: local sink death, failover, rebuild or terminal failure."""
        from dodaios.audio.player import is_local_output_error

        if is_local_output_error(exc):
            # Speaker death must not consume the rebuild budget or drop
            # the in-call seed (BUG-108). The provider is still alive;
            # finish this pump pass as a local failure, not a transport
            # death. Returning None would hang up; returning a rebuild
            # detail would reopen the websocket into the same dead sink.
            await self._handle_local_output_failure(exc)
            return None
        message = _s.safe_preview(exc, max_chars=800) or "Realtime receive loop ended"
        _s.log.warning("realtime[%s] pump ended", self.session_id, exc_info=True)
        same_provider_rebuild = self._transport_death_is_rebuildable()
        status, failover_ready = self._prepare_cross_provider_fallback(
            self._provider,
            message,
            terminal=not same_provider_rebuild,
        )
        retry_is_futile = _s._retrying_this_provider_cannot_recover(status)
        can_recover = failover_ready or (
            same_provider_rebuild and not retry_is_futile
        )
        await self._publish_error(
            type(exc).__name__,
            message,
            recoverable=can_recover,
        )
        if failover_ready:
            provider_id = str(
                getattr(self._provider, "name", "unknown") or "unknown"
            )
            self._provider_errors.append(f"{provider_id}: {message}")
            try:
                await self._send_json(
                    {
                        "type": "provider_fallback",
                        "provider": provider_id,
                        "error": message,
                        "status": status,
                    }
                )
            except Exception:  # noqa: BLE001, S110 — status is best-effort
                pass
            return (
                f"{provider_id} transport failed ({status}); "
                "switching realtime provider"
            )
        if same_provider_rebuild and not retry_is_futile:
            return message
        self._failure_detail = message
        self._failed.set()
        await self._announce_live_call_failure(status)
        try:
            await self._send_json(
                {"type": "provider_error", "error": message}
            )
        except Exception:  # noqa: BLE001, S110
            pass
        return None

    async def _pump_on_input_transcript(self, event: Any) -> str | _PumpSignal | None:
        """A user transcript chunk: echo/duplicate judgement, language, routing, answer."""
        st = _s._PumpInputState()
        outcome = await self._pump_input_open(event, st)
        if outcome is not None:
            return None if outcome is _s._PumpSignal.SKIP else outcome
        outcome = await self._pump_input_dedupe(event, st)
        if outcome is not None:
            return None if outcome is _s._PumpSignal.SKIP else outcome
        outcome = await self._pump_input_language(event, st)
        if outcome is not None:
            return None if outcome is _s._PumpSignal.SKIP else outcome
        if event.is_final and st.input_observed:
            await self._pump_input_plan(event, st)
            await self._pump_input_update_session(event, st)
        await self._pump_input_finish(event, st)
        return None

    async def _pump_input_open(self, event: Any, st: _PumpInputState) -> str | _PumpSignal | None:
        """Read the chunk, drop a provider-transcribed self-echo, confirm a deferred edge."""
        transcript = _s._dictionary_corrected(str(event.text or "").strip())
        transcription_failed = bool(event.error)
        input_observed = bool(transcript or transcription_failed)
        st.transcript = transcript
        st.transcription_failed = transcription_failed
        st.input_observed = input_observed
        if event.is_final and transcript:
            # BUG-089: judge the accumulated candidate BEFORE any
            # turn side effect (deferred barge confirm, turn
            # start, tool bridge, delegate, request_response). A
            # final transcript that is fuzzily nothing but our
            # own recent speech is the speaker echo that slipped
            # the acoustic gates — dropping it here means no
            # response is ever generated for it.
            echo_probe = " ".join(
                (
                    *(t for _, t in self._user_transcript_parts),
                    transcript,
                )
            ).strip()
            judge_short = (
                time.monotonic() < self._local_barge_short_echo_until
            )
            # One strict judgment per barge capture: consume the
            # window so later ordinary short answers are exempt.
            self._local_barge_short_echo_until = 0.0
            if not self._grounded_confirmation(transcript) and self._echo_guard.is_echo(
                echo_probe, judge_short=judge_short
            ):
                _s.log.info(
                    "realtime[%s] dropped provider-transcribed "
                    "self-echo before it became a turn: %r",
                    self.session_id,
                    echo_probe[:80],
                )
                if bool(
                    getattr(
                        self._session,
                        "creates_responses_automatically",
                        False,
                    )
                ):
                    # The provider may already be answering its
                    # own echo — silence that generation until a
                    # genuine user turn opens.
                    self._drop_provider_output_until_user_turn = (
                        True
                    )
                    try:
                        await self._session.interrupt()
                    except Exception:  # noqa: BLE001, S110 — best effort
                        pass
                return _s._PumpSignal.SKIP
        if (
            event.is_final
            and input_observed
            and self._deferred_provider_speech_start
        ):
            # A later final transcript confirms that the deferred
            # server-VAD edge was a real new utterance. Split the
            # turns here; a start edge alone is too noisy to abandon
            # an orchestrator action that is still producing its
            # answer.
            self._deferred_provider_speech_start = False
            if self._user_is_speaking():
                # ...unless the microphone says the user never
                # stopped. A server-VAD edge inside ONE continuous
                # utterance is a hesitation, not a new request:
                # splitting here is what turned a single spoken
                # order into three turns and three executors
                # (live 2026-08-13 11:19/11:20, _USER_VOICE_PEAK).
                # Keep the turn; the text below appends to it.
                _s.log.info(
                    "realtime[%s] provider committed a boundary "
                    "while the user is still audibly speaking — "
                    "continuing the same turn instead of "
                    "splitting it",
                    self.session_id,
                )
            else:
                await self._begin_user_speech_turn()
                await self._barge_in(interrupt_provider=False)
        return None

    async def _pump_input_dedupe(self, event: Any, st: _PumpInputState) -> str | _PumpSignal | None:
        """Drop corrections and duplicates of answered items; open the user's turn."""
        transcript = st.transcript
        input_observed = st.input_observed
        input_item_id = str(getattr(event, "item_id", "") or "")
        st.input_item_id = input_item_id
        input_already_answered = bool(
            input_item_id
            and input_item_id in self._response_requested_input_ids
        )
        if event.is_final and input_already_answered:
            if transcript:
                # A re-final of an answered item is a CORRECTION:
                # record the better text (item-keyed REPLACE, so
                # the utterance never concatenates into itself)
                # without re-running any turn machinery for it.
                self._note_user_final(input_item_id, transcript)
                _s.log.info(
                    "realtime[%s] recorded a corrected transcript "
                    "for an already-answered item (item=%s)",
                    self.session_id,
                    input_item_id,
                )
                return _s._PumpSignal.SKIP
            # A swallowed user utterance is never a debug-level
            # event: if the id space ever collides, this is the
            # only trace that turn 2 vanished (AP-30).
            _s.log.info(
                "realtime[%s] ignored a final input item this turn "
                "already answered (item=%s); if the user is "
                "waiting, the provider reused an item id",
                self.session_id,
                input_item_id,
            )
            return _s._PumpSignal.SKIP
        late_duplicate_without_id = bool(
            event.is_final
            and transcript
            and not input_item_id
            and self._response_requested_for_turn
            and (self._output_active or self._output_transcript)
            and _s._normalize_for_repeat_match(transcript)
            == _s._normalize_for_repeat_match(self._last_user_text)
        )
        if late_duplicate_without_id:
            # ChatGPT-Live can surface the same locally grounded
            # utterance again after its answer already started, but
            # without an input item id. Treat only an exact,
            # normalized repeat as the already-owned input; a
            # different final remains a genuine correction or a
            # later multipart fragment.
            _s.log.info(
                "realtime[%s] ignored a late duplicate final "
                "without an item id while its response was in flight",
                self.session_id,
            )
            return _s._PumpSignal.SKIP
        if input_observed:
            self._input_turn_observed = True
            self._user_speech_active = False
            # The user audibly opened this turn — a fallback-era
            # suppression of stale provider output ends here, and
            # so does the post-readback stale-generation guard:
            # whatever the provider says next was asked for.
            self._drop_provider_output_until_user_turn = False
            self._disarm_stale_generation_guard()
            if (
                self._external_update is not None
                and self._output_samples_sent == 0
            ):
                # Real user input landed while a trusted out-of-band
                # readback (late action result / announcement) was
                # still silent: the injection raced the user's next
                # utterance, so the turn belongs to the user now
                # (BUG-103: keeping the readback state made the turn
                # complete on the readback track — the user's answer
                # was re-published as a second spoken event and the
                # turn's VoiceTurnCompleted record was skipped). The
                # readback's action already ran; only its spoken
                # confirmation is lost, and the provider's now-stale
                # rendering stays inaudible until a response for
                # THIS turn exists.
                _s.log.info(
                    "realtime[%s] user speech pre-empted a silent "
                    "out-of-band readback (%s) — the turn belongs "
                    "to the user",
                    self.session_id,
                    self._external_update.spoken_kind,
                )
                self._external_update = None
                self._response_requested_for_turn = False
                if bool(
                    getattr(
                        self._session,
                        "isolates_response_generations",
                        False,
                    )
                ):
                    # Only an adapter that can tell the stale
                    # readback generation from the next response
                    # gets the suppression; on any other adapter
                    # the flag would never clear and deafen the
                    # user's own answer.
                    self._drop_provider_output_until_new_response = (
                        True
                    )
                if self._turn_id:
                    # The turn opened silently for the readback;
                    # announce it now that it is a real user turn.
                    await self._publish_turn_started()
            await self._ensure_turn_started()
        return None

    async def _update_final_turn_language(self, event: Any, transcript: str) -> str:
        """Resolve and announce call language on a finalized user transcript."""
        voiced_ms = int(getattr(event, "voiced_ms", 0) or 0)
        if should_preserve_language_for_hangup(
            transcript,
            has_established_language=self._conversation_established,
            hangup_pending=self._hangup_confirmation.is_pending,
        ):
            new_language = self._language
        else:
            new_language = self._resolve_lang(text=transcript, voiced_ms=voiced_ms)
        if not self._conversation_established and (
            _s.detect_language_request(transcript)
            or (
                _s.is_substantive_turn(transcript)
                and (
                    voiced_ms == 0
                    or voiced_ms >= _s._CONVERSATION_LANGUAGE_MIN_VOICED_MS
                )
            )
        ):
            # From here on the call language sticks; a later thin interjection
            # cannot flip it (the resolver's own stickiness takes over).
            self._conversation_established = True
        if new_language != self._language:
            self._language_flips += 1
            self._language = new_language
            self._gate = _s.ScrubHoldGate(new_language)
            if self._tool_bridge is not None:
                self._tool_bridge.set_language(new_language)
            # The surfaces label the call with this; a flip that only the
            # session knows about leaves every indicator stuck on the opening language.
            await self._announce_language()
        return new_language

    async def _pump_input_language(
        self, event: Any, st: _PumpInputState
    ) -> str | _PumpSignal | None:
        """Resolve the call language on finals, record the text, handle a spoken hang-up."""
        transcript = st.transcript
        input_observed = st.input_observed
        transcription_failed = st.transcription_failed
        input_item_id = st.input_item_id
        new_language = self._language
        if transcript and event.is_final:
            # FINALS ONLY (H3): partials must not flip the call language mid-utterance.
            new_language = await self._update_final_turn_language(event, transcript)
        if input_observed:
            self._mark_latency_named(
                "REALTIME_INPUT_COMMITTED",
                detail=(
                    "transcription=failed"
                    if transcription_failed
                    else "transcription=available"
                ),
            )
        if transcript:
            if event.is_final:
                self._note_user_final(input_item_id, transcript)
            else:
                # Live caption only — never the persisted text.
                self._last_user_text_preview = " ".join(
                    (
                        *(
                            t
                            for _, t in self._user_transcript_parts
                        ),
                        transcript,
                    )
                ).strip()
        if transcript and event.is_final:
            if await self._handle_voice_hangup_input():
                if self._hangup_reason:
                    return _s._PumpSignal.STOP
                return _s._PumpSignal.SKIP
        st.new_language = new_language
        return None
