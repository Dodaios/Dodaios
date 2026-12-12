"""Advised reconnects, transport rebuild and terminal failure."""
from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any

from dodaios.realtime import session as _s

if TYPE_CHECKING:
    from dodaios.realtime.session_parts._host_state import RealtimeHostState as _HostBase
else:
    _HostBase = object


class _TransportRecoveryMixin(_HostBase):
    """Advised reconnects, transport rebuild and terminal failure."""

    async def _schedule_advised_reconnect(self, detail: str) -> None:
        """React to a provider's pre-disconnect notice (GoAway).

        The transport still works, but the server will force-close it when
        the announced window expires — and that forced close can race the
        recovery chain into a dead call (live 2026-07-21 11:14: the 1008
        close escalated to a cross-provider fallback whose only alternative
        was quota-dead, reason=error after 17 turns). Rebuild proactively:
        immediately when the call is idle, otherwise at the next turn
        boundary. If no boundary arrives inside the window, the forced
        close still lands on the existing reactive rebuild path.
        """
        if not self._transport_death_is_rebuildable():
            return
        if self._session is self._transport_rebuild_pending:
            return  # a rebuild is already queued or running
        if self._advised_rebuild_relapsed(detail):
            # A rebuild that has to be repeated for the SAME cause seconds
            # after the last one is not a recovery — it is a loop the fresh
            # transport walks straight back into (live 2026-08-06 17:41:
            # rebuild 1/3 at :53, the identical advice back at :56, rebuild
            # 2/3 at :59). Burning the remaining budget only delays the same
            # ending by a worse route, so stop here and say why. Deliberately
            # NOT a cross-provider failover: a subscription-backed provider
            # forbids falling through to metered voice, and the ChatGPT card
            # promises the call stops instead.
            await self._fail_terminally(
                "the realtime provider keeps producing the same fault "
                f"immediately after a transport rebuild; ending the call: {detail}"
            )
            return
        self._advised_reconnect_detail = detail
        if (
            self._output_active
            or self._response_requested_for_turn
            or self._user_speech_active
        ):
            _s.log.info(
                "realtime[%s] provider advised a reconnect — deferring the "
                "transport rebuild to the next turn boundary (%s)",
                self.session_id,
                detail,
            )
            return
        self._request_advised_rebuild()

    def _advised_rebuild_relapsed(self, detail: str) -> bool:
        """Did the LAST rebuild already fail to fix this exact fault?

        Rebuild timestamps alone cannot answer this: a long call may
        legitimately rebuild for unrelated reasons. The cause has to match
        too, and it has to come back fast — a fault that stays away for
        longer than the window was genuinely cleared by the rebuild.
        """
        if not self._transport_rebuild_times:
            return False
        if detail != self._last_advised_reconnect_detail:
            return False
        elapsed = time.monotonic() - self._transport_rebuild_times[-1]
        return elapsed < _s._ADVISED_REBUILD_RELAPSE_S

    def _request_advised_rebuild(self) -> None:
        """Queue the advised in-place rebuild through the pump arbitration."""
        detail = self._advised_reconnect_detail
        self._advised_reconnect_detail = None
        if detail is None or not self._transport_death_is_rebuildable():
            return
        # Remembered for the relapse check above: the next advice carrying
        # this same cause within the window proves the rebuild did not help.
        self._last_advised_reconnect_detail = detail
        target_session = self._session
        if target_session is None or (
            target_session is self._transport_rebuild_pending
        ):
            return
        self._transport_rebuild_pending = target_session
        self._transport_rebuild_requests.put_nowait(
            (target_session, f"provider requested reconnect ({detail})")
        )
        _s.log.info(
            "realtime[%s] rebuilding the transport proactively inside the "
            "provider's reconnect window (%s)",
            self.session_id,
            detail,
        )

    def _transport_death_is_rebuildable(self, *, session: Any | None = None) -> bool:
        """Whether the just-died transport may be rebuilt in place (BUG-071).

        Opt-in per provider session — a capability attribute, never a
        provider name (AP-21): adapters that self-heal internally (the
        openai_realtime BUG-064 stack declares terminal deliberately) keep
        today's terminal semantics. A deliberate end (session ended, voice
        hangup) or an already-failed session is never rebuilt; the
        acknowledged-end_call case is converted to a hangup by the pump loop.
        """
        candidate = self._session if session is None else session
        return (
            candidate is self._session
            and bool(getattr(candidate, "rebuild_on_transport_death", False))
            and not self._ended
            and not self._hangup_reason
            and not self._failed.is_set()
        )

    async def _rebuild_transport(self, *, detail: str) -> bool:
        """Reopen the duplex transport in place after it died mid-call.

        A provider's server can drop the WebSocket at any moment (live
        incident 2026-07-17 10:44: Gemini closed with ``1006 abnormal
        closure`` right as a 69 s surface-TTS fallback finished, and the call
        ended with reason=error although the user never hung up). The BUG-064
        class rule applies transport-neutrally: rebuild the transport in
        place; the surfaces see one fresh ``audio_ready`` instead of a
        session end. In-provider conversation history is lost — strictly
        better than a dead call; the orchestrator-side delegate history
        survives and keeps follow-up questions grounded.
        """
        now = time.monotonic()
        self._transport_rebuild_times = [
            stamp
            for stamp in self._transport_rebuild_times
            if now - stamp < _s._TRANSPORT_REBUILD_WINDOW_S
        ]
        if len(self._transport_rebuild_times) >= _s._TRANSPORT_REBUILD_MAX_PER_WINDOW:
            await self._fail_terminally(
                "realtime transport keeps dying "
                f"({_s._TRANSPORT_REBUILD_MAX_PER_WINDOW} rebuilds in "
                f"{_s._TRANSPORT_REBUILD_WINDOW_S:.0f} s); giving up: {detail}"
            )
            return False
        # Postmortem counter: monotone for the session, unlike the windowed
        # stamp list above, which forgets rebuilds after the rate window.
        self._rebuild_count += 1
        self._transport_rebuild_times.append(now)
        # Second-or-later rebuild inside the window: the previous rebuilt
        # transport died again almost immediately. The dominant cause is a
        # server-side rejection of the conversation seed (1007 right after
        # ready — invisible to the client-side seed guard, live incident
        # 2026-07-21 08:35, BUG-104). Retry without the seed: an amnesiac
        # session keeps the call alive instead of burning the whole rebuild
        # budget and hanging up mid-sentence.
        if len(self._transport_rebuild_times) >= 2 and not (
            self._suppress_history_seed
        ):
            self._suppress_history_seed = True
            _s.log.warning(
                "realtime[%s] rebuilt transport died again right away — "
                "retrying without the in-call conversation seed",
                self.session_id,
            )
        old_session, self._session = self._session, None
        if self._transport_rebuild_pending is old_session:
            self._transport_rebuild_pending = None
        if old_session is not None:
            self._harvest_adapter_diagnostics(old_session)
            try:
                # Bounded like end()'s close: a dead codex socket took the
                # full close window live (2026-08-06 17:42, "provider close
                # timed out") and an unbounded await here stalls the WHOLE
                # rebuild the call is waiting on.
                await asyncio.wait_for(
                    old_session.close(), timeout=_s._PROVIDER_CLOSE_BOUND_S
                )
            except TimeoutError:
                _s.log.warning(
                    "realtime[%s] provider close timed out during the "
                    "transport rebuild; abandoning the dead socket",
                    self.session_id,
                )
            except Exception:  # noqa: BLE001, S110 — the transport is already dead
                pass
        # Freeze whatever the dead transport left of the open turn into the
        # persisted record, then reset per-turn output state. Microphone
        # frames arriving during the fresh handshake are dropped by
        # handle_audio_frame's session-None guard, so nothing races it.
        self._cancel_tool_transcript_wait()
        if self._pending_tool_events:
            _s.log.warning(
                "realtime[%s] dropped %d pending tool call(s) whose transport "
                "died before their input transcripts arrived",
                self.session_id,
                len(self._pending_tool_events),
            )
            self._pending_tool_events = []
        # Mirror the frozen turn to the SURFACE exactly like a natural
        # boundary does (turn_complete JSON, then publish): the dead
        # transport can never deliver its own turn_complete, and without it
        # the desktop surface stays in its half-duplex "assistant is
        # speaking" echo-guard state forever — every later microphone frame
        # is fed only to the local barge-in detector, never uploaded, so the
        # freshly rebuilt transport hears NOTHING and the call sits deaf
        # until the user hotkey-kills it (BUG-085, live forensic 2026-07-18
        # 16:17: Gemini's Live-API session limit aborted the connection with
        # 1008 right as turn 21's reply drained; the rebuild succeeded in
        # ~2 s but the user spoke into a swallowed microphone for 20 s).
        try:
            self._clear_deferred_interruption()
            await self._send_json({"type": "turn_complete"})
        except Exception:  # noqa: BLE001, S110 — surface mirror is best-effort
            pass
        await self._publish_turn_completed()
        # The dying transport's pre-disconnect notice must not carry over:
        # the fresh session would otherwise be rebuilt again at its first
        # turn boundary for no reason.
        self._advised_reconnect_detail = None
        self._gate = _s.ScrubHoldGate(self._language)
        self._reset_output_state(reason="transport rebuild")
        self._drop_provider_output_until_new_response = False
        self._drop_provider_output_until_user_turn = False
        # The discarded generation died with its transport; the fresh session
        # owes the user nothing from before, and must not stay deaf to it.
        self._stale_generation_dropping = False
        self._stale_generation_dropping_since = 0.0
        self._stale_generation_transcript.clear()
        self._disarm_stale_generation_guard()
        # Input-item ids are scoped to the DEAD transport. A fresh provider
        # session may restart its numbering, and a collision here silently
        # swallows the next real utterance at the duplicate-item guard — the
        # user speaks and no turn ever opens. The set is per-transport, so it
        # is retired with the transport.
        self._response_requested_input_ids.clear()
        _s.log.warning(
            "realtime[%s] transport died mid-call (%s) — rebuilding the "
            "provider session in place (%d/%d in the current %.0f s window)",
            self.session_id,
            detail,
            len(self._transport_rebuild_times),
            _s._TRANSPORT_REBUILD_MAX_PER_WINDOW,
            _s._TRANSPORT_REBUILD_WINDOW_S,
        )
        try:
            await self._open()
        except Exception as exc:  # noqa: BLE001 — no provider family reachable
            await self._fail_terminally(
                "realtime transport rebuild failed: "
                f"{type(exc).__name__}: {_s.safe_preview(exc, max_chars=400)}"
            )
            return False
        # The fresh transport may resolve to a different provider, model, or
        # sample rates — re-announce so playback and surface labels follow.
        try:
            ready = {
                "type": "audio_ready",
                "provider": self.active_provider,
                "model": self._active_model,
                "language": self._language,
                "requires_webrtc_answer": bool(
                    getattr(self._provider, "requires_webrtc_offer", False)
                ),
                "input_sample_rate": self._input_sample_rate,
                "output_sample_rate": int(
                    getattr(self._provider, "output_sample_rate", 24_000)
                    or 24_000
                ),
            }
            self._attach_browser_timing_ready(ready, reset=True)
            answer_sdp = str(getattr(self._session, "answer_sdp", "") or "")
            if answer_sdp:
                ready["webrtc_answer_sdp"] = answer_sdp
            await self._send_json(ready)
            await self._publish_ready()
            await self._announce_language()
        except Exception:  # noqa: BLE001, S110 — surface refresh is best-effort
            pass
        return True

    async def _fail_terminally(self, message: str) -> None:
        """Mark the duplex stream dead and tell every surface honestly."""
        self._failure_detail = message
        self._failed.set()
        _s.log.warning("realtime[%s] %s", self.session_id, message)
        status = _s.classify_provider_error(message)
        await self._publish_error(
            "RealtimeTransportDead", message, recoverable=False
        )
        await self._announce_live_call_failure(status)
        try:
            await self._send_json({"type": "provider_error", "error": message})
        except Exception:  # noqa: BLE001, S110 — surface may already be gone
            pass
