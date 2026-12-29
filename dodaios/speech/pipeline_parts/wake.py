"""Wake pre-roll hand-off, the wake loop and parallel wake verification.

Moved out of ``pipeline.py`` without a behaviour change. Module-level names
of the pipeline are read through ``_pl`` at call time so the pipeline module
stays the one place that owns and patches them.
"""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import TYPE_CHECKING

from dodaios.speech import pipeline as _pl
from dodaios.speech.pipeline_parts.shortcut_capture import ShortcutCapture, observe_wake

if TYPE_CHECKING:
    import asyncio
    from collections import deque
    from collections.abc import AsyncIterator
    from typing import Any

    from dodaios.audio.capture import MicrophoneCapture
    from dodaios.core.protocols import AudioChunk
    from dodaios.speech.pipeline import _ChunkSource, _SessionInputBuffer


if TYPE_CHECKING:
    from dodaios.speech.pipeline_parts._host_state import SpeechPipelineHostState as _HostBase
else:
    _HostBase = object


class _DictationHandoff:
    """A borrowed wake stream, starting at the explicit dictation gesture."""

    def __init__(self, buffer: _SessionInputBuffer, pressed_ns: int) -> None:
        self.capture = buffer.capture
        self._buffer = buffer
        self._pressed_ns = pressed_ns

    async def stream(self) -> AsyncIterator[AudioChunk]:
        # A wake candidate can have offered the buffer before the click. Even
        # callbacks still queued at the click carry their capture timestamp.
        async for chunk in self._ordered_frames():
            # Capture stamps the end of each signed 16-bit PCM block. The
            # first callback after a press can still contain an older prefix.
            elapsed_ns = chunk.timestamp_ns - self._pressed_ns
            frames = elapsed_ns * chunk.sample_rate // 1_000_000_000
            if frames <= 0:
                continue
            keep = frames * chunk.channels * 2
            if keep < len(chunk.pcm):
                chunk = replace(chunk, pcm=chunk.pcm[-keep:])
            yield chunk

    @property
    def shortcut_stop_ns(self) -> int:
        tap = getattr(self.capture, "shortcut_frame", None)
        return tap.stopped_at(self._pressed_ns) if isinstance(tap, ShortcutCapture) else 0

    async def _ordered_frames(self) -> AsyncIterator[AudioChunk]:
        tap = getattr(self.capture, "shortcut_frame", None)
        through = 0
        if isinstance(tap, ShortcutCapture):
            for chunk in tap.claim(self._pressed_ns):
                error = getattr(self.capture, "_access_error", None)
                if error is not None:
                    raise error
                through = chunk.timestamp_ns
                yield chunk
        # The same callbacks may already be queued on the stalled loop.
        async for chunk in self._buffer.stream():
            if not through or chunk.timestamp_ns > through:
                yield chunk


class WakeMixin(_HostBase):
    """Wake pre-roll hand-off, the wake loop and parallel wake verification."""

    # ------------------------------------------------------------------
    # Wake loop and capture handoff
    # ------------------------------------------------------------------

    def _begin_wake_preroll(
        self, recent: tuple[AudioChunk, ...] = ()
    ) -> None:
        """Retain audio from the first truthful wake visual onward."""
        if self._wake_preroll_active:
            return
        self._pending_session_preroll.clear()
        self._pending_session_preroll.extend(recent)
        self._wake_preroll_active = True
        self._wake_preroll_confirmed = False

    def _discard_wake_preroll(self) -> None:
        self._wake_preroll_active = False
        self._wake_preroll_confirmed = False
        self._pending_session_preroll.clear()

    def _take_wake_preroll(self) -> tuple[AudioChunk, ...]:
        chunks = (
            tuple(self._pending_session_preroll)
            if self._wake_preroll_confirmed
            else ()
        )
        self._discard_wake_preroll()
        return chunks

    async def _claim_wake_capture_for_session(
        self,
    ) -> _SessionInputBuffer | None:
        """Transfer the live wake mic to the session without closing it."""
        if self._wake_handoff_ready.is_set():
            buffer = self._wake_handoff_buffer
            self._wake_handoff_buffer = None
            self._wake_handoff_ready.clear()
            if buffer is None:
                raise RuntimeError("Wake microphone offered an empty handoff.")
            return buffer
        if self._wake_capture_released.is_set():
            # The wake task may already have passed its IDLE check and be one
            # scheduling turn away from entering the capture context. Give it
            # that turn before deciding no wake microphone exists; otherwise a
            # hotkey can open a second native stream during the pre-open race.
            await asyncio.sleep(0)
            if self._wake_capture_released.is_set():
                return None
        self._wake_stop_event.set()
        handoff_wait = asyncio.create_task(
            self._wake_handoff_ready.wait(), name="wake-handoff-ready"
        )
        release_wait = asyncio.create_task(
            self._wake_capture_released.wait(), name="wake-capture-release"
        )
        try:
            await asyncio.wait(
                {handoff_wait, release_wait},
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            for task in (handoff_wait, release_wait):
                if not task.done():
                    task.cancel()
            for task in (handoff_wait, release_wait):
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            self._wake_stop_event.clear()
        # Prefer a concrete handoff if readiness and physical release raced in
        # the same loop tick. Otherwise the old wake stream is authoritatively
        # closed and the caller may safely open one fallback capture.
        if not self._wake_handoff_ready.is_set():
            if self._wake_capture_released.is_set():
                return None
            raise RuntimeError("Wake microphone ownership ended ambiguously.")
        buffer = self._wake_handoff_buffer
        self._wake_handoff_buffer = None
        self._wake_handoff_ready.clear()
        if buffer is None:
            raise RuntimeError("Wake microphone handoff produced no input buffer.")
        return buffer

    async def _abort_pending_wake_handoff(self) -> None:
        """Release an offered wake stream when the state loop rejects the call."""
        wake_capture_was_open = not self._wake_capture_released.is_set()
        preview_was_visible = bool(
            self._wake_preroll_active or self._wake_handoff_ready.is_set()
        )
        self._discard_wake_preroll()
        try:
            buffer = await self._claim_wake_capture_for_session()
        except Exception as exc:  # noqa: BLE001 - rejection must not kill state loop
            _pl.log.warning("Pending wake handoff could not be released: %s", exc)
            self._wake_cancel_event.set()
            self._wake_handoff_hangup_pending.clear()
            self._external_hangup_pending.clear()
            self._hangup_event.clear()
            self._explicit_hard_hangup = False
            return
        if buffer is not None:
            await buffer.close()
            await self._wake_capture_released.wait()
        try:
            if preview_was_visible or wake_capture_was_open or buffer is not None:
                # WakeWordDetected may already have put the bar into LISTENING
                # even though no VoiceSessionStarted will follow. Explicitly
                # retract that preview so UI state matches the mic lease.
                await self._publish_event(
                    _pl.WakeCandidateDetected(source_layer="speech", active=False)
                )
        finally:
            self._wake_handoff_hangup_pending.clear()
            self._external_hangup_pending.clear()
            self._hangup_event.clear()
            self._explicit_hard_hangup = False

    def _realtime_browser_audio(self, config: Any = None) -> bool:
        """Resolve browser audio with the live embedded renderer, when known."""
        from dodaios.realtime.factory import realtime_browser_audio

        renderer = None
        renderer_getter = getattr(self, "_realtime_audio_renderer", None)
        if callable(renderer_getter):
            try:
                renderer = renderer_getter()
            except Exception as exc:  # noqa: BLE001 - keep the provider default on probe failure
                _pl.log.warning(
                    "Embedded audio renderer probe failed (%s); using provider default.",
                    type(exc).__name__,
                )
        selected_config = getattr(self, "_config", None) if config is None else config
        return realtime_browser_audio(selected_config, desktop_renderer=renderer)

    @asynccontextmanager
    async def _capture_first_session_input(
        self,
    ) -> AsyncIterator[_SessionInputBuffer]:
        """Borrow the wake mic or open exactly one fallback session mic."""
        config = getattr(self, "_config", None)
        from dodaios.core.google_access import subscription_selected

        if subscription_selected(config):
            # The call records with a capture of its own, or the official
            # client does: release any offered wake stream for either of them.
            borrowed = await self._claim_wake_capture_for_session()
            if borrowed is not None:
                await borrowed.close()
                await self._wake_capture_released.wait()
            client_buffer = _pl._SessionInputBuffer()
            try:
                yield client_buffer
            finally:
                await client_buffer.close()
            return
        # An unpinned engine is resolved from the credentials, so the answer
        # is read off the voice loop, like the session build.
        from dodaios.core.voice_startup import run_startup_io
        from dodaios.live import prestage

        browser_media = bool(await run_startup_io(self._realtime_browser_audio, config))
        self._session_browser_audio = browser_media
        session_id = getattr(self, "_current_voice_session_id", None) if browser_media else None
        try:
            if session_id:
                # Overlap local reads with capture and event delivery. A provider
                # still requires an accepted call and the browser's audio_start.
                prestage.start(session_id, cfg=config, brain=getattr(self, "_brain", None))
            buffer = await self._claim_wake_capture_for_session()
            if browser_media and buffer is None:
                browser_buffer = _pl._SessionInputBuffer()
                try:
                    yield browser_buffer
                finally:
                    await browser_buffer.close()
                return
            if buffer is not None:
                try:
                    yield buffer
                finally:
                    await buffer.close()
                    # ``buffer.released`` lets the wake owner begin teardown. Wait
                    # for the stronger signal too so no disconnect sound or engine
                    # re-arm can race the still-open native microphone.
                    await self._wake_capture_released.wait()
                return

            async with _pl.MicrophoneCapture(
                device=self._input_device,
                resolve_on_open=True,
                max_queue_chunks=_pl.REALTIME_QUEUE_CHUNKS,
                device_priority=self._input_priority,
            ) as mic:
                buffer = _pl._SessionInputBuffer(capture=mic)

                async def _unmuted_capture() -> AsyncIterator[AudioChunk]:
                    async for chunk in mic.stream():
                        # Filter at capture time, not only at the eventual consumer:
                        # a realtime fallback may replay retained frames after the
                        # user unmutes and must never resurrect muted audio.
                        if not getattr(self, "_muted", False):
                            yield chunk

                buffer.start(_unmuted_capture())
                try:
                    yield buffer
                finally:
                    await buffer.close()
        finally:
            if session_id:
                prestage.discard(session_id)
            self._session_browser_audio = None

    async def _release_unclaimed_wake_handoff(self) -> None:
        """Give back a wake stream that was offered but never taken.

        The wake owner parks on ``buffer.released`` once it has offered its
        stream, so a claimer that unwinds between the offer and the claim would
        strand it there — it cannot even reach its own cleanup. Closing the
        buffer here is the release signal. Safe to call when nothing is pending,
        and it never suspends for an offered handoff (that buffer has no pump
        task), so it also works from inside a task being cancelled.
        """
        buffer = getattr(self, "_wake_handoff_buffer", None)
        ready = getattr(self, "_wake_handoff_ready", None)
        if buffer is None and (ready is None or not ready.is_set()):
            return
        self._wake_handoff_buffer = None
        if ready is not None:
            ready.clear()
        if buffer is not None:
            await buffer.close()

    async def _claim_wake_capture_for_dictation(self) -> _SessionInputBuffer | None:
        """Take the wake microphone over for a dictation, or return ``None``.

        A dictation is a session start like any other: whatever already owns the
        input device hands the live stream over, so the two never run side by
        side. Without this the common case — the wake loop sitting in
        ``_run_parallel_wake``, its steady state whenever Jarvis is idle — meant
        a dictation key press opened a SECOND native input stream on the same
        device for the whole dictation (AP-24 / the BUG-014 family).

        ``None`` means "no wake stream exists"; the caller then opens exactly one
        capture of its own. A pipeline built via ``__new__`` (the unit-test
        pattern) has no wake plumbing at all and takes the same path.
        """
        if getattr(self, "_wake_handoff_ready", None) is None:
            return None
        try:
            return await self._claim_wake_capture_for_session()
        except asyncio.CancelledError:
            # A dictation cancelled INSIDE the handoff window would otherwise
            # leave the wake loop waiting forever on a stream nobody will ever
            # release: permanently deaf with an app restart as the only cure
            # (BUG-037). Give the offered stream back before unwinding.
            await self._release_unclaimed_wake_handoff()
            raise
        except Exception as exc:  # noqa: BLE001 — never a crashed dictation
            _pl.log.warning("Dictation could not take over the wake microphone: %s", exc)
            await self._release_unclaimed_wake_handoff()
        # The lease ended ambiguously. Waiting for the wake side to finish
        # closing is the only safe way to reach a fallback capture; opening one
        # now could be the second stream this whole path exists to prevent.
        try:
            await asyncio.wait_for(
                self._wake_capture_released.wait(),
                timeout=_pl._DICTATION_WAKE_RELEASE_TIMEOUT_S,
            )
        except TimeoutError:
            raise RuntimeError(
                "The wake microphone did not release in time; refusing to open "
                "a second input stream for this dictation."
            ) from None
        return None

    @asynccontextmanager
    async def _capture_dictation_input(self) -> AsyncIterator[_ChunkSource | None]:
        """Own exactly ONE microphone for the duration of a dictation.

        Mirrors ``_capture_first_session_input``: borrow the live wake stream
        when there is one, otherwise open a single fallback capture. On the way
        out the borrowed stream is closed and the wake owner is awaited, so the
        wake loop re-arms its own microphone as soon as the dictation's block on
        activation lifts — including on the crash path, because the release runs
        in a ``finally``.

        Either way the stream ends up bound for a BULK consumer. That mattered
        more than it looked: the borrowed path is the one that actually runs on
        any install with a wake word, and it used to inherit the wake stream's
        shallow default. So the deep queue written for dictation below was dead
        code on exactly the machines that needed it, and a stalled loop cost
        seconds of speech — measured on the maintainer's box at 7.4 s gone from
        a 15.4 s recording, with nothing anywhere saying so.
        """
        buffer = await self._claim_wake_capture_for_dictation()
        if buffer is not None:
            restore_depth: int | None = None
            capture = getattr(buffer, "capture", None)
            if capture is not None:
                try:
                    restore_depth = capture.set_queue_depth(
                        _pl._DICTATION_CAPTURE_QUEUE_CHUNKS
                    )
                except Exception:  # noqa: BLE001 — a bound is a safeguard, never a gate
                    _pl.log.debug("dictation could not deepen the capture queue", exc_info=True)
            try:
                pressed_ns = getattr(self, "_dictation_pressed_ns", 0)
                yield _DictationHandoff(buffer, pressed_ns) if pressed_ns else buffer
            finally:
                if capture is not None and restore_depth is not None:
                    # Hand the wake detector its shallow bound back. Leaving the
                    # deep one on would trade this fix for the other failure:
                    # a wake word scored against seconds-stale audio.
                    try:
                        capture.set_queue_depth(restore_depth)
                    except Exception:  # noqa: BLE001 — teardown never fails a dictation
                        _pl.log.debug("capture queue depth not restored", exc_info=True)
                # ``close()`` sets ``released`` before it awaits anything, so
                # the wake owner is freed even if this task is being cancelled.
                await buffer.close()
                # BOUNDED. This used to wait forever, and a wake owner whose
                # teardown wedged would have held the dictation task — and
                # every "a dictation is already running" refusal — open until
                # a restart (BUG-191 family). The wake side is told, loudly,
                # and the dictation goes on to deliver what it recorded.
                try:
                    await asyncio.wait_for(
                        self._wake_capture_released.wait(),
                        timeout=_pl._DICTATION_WAKE_RELEASE_TIMEOUT_S,
                    )
                except TimeoutError:
                    _pl.log.warning(
                        "The wake microphone did not confirm its release within "
                        "%.1fs after the dictation gave the stream back — "
                        "finishing the dictation anyway.",
                        _pl._DICTATION_WAKE_RELEASE_TIMEOUT_S,
                    )
            return

        stop = getattr(self, "_dictation_stop_event", None)
        if stop is not None and stop.is_set():
            # A queued press and release can arrive together. A fresh device
            # cannot provide samples from the past. Never ask permission now.
            yield None
            return

        async with _pl.MicrophoneCapture(
            device=self._input_device,
            resolve_on_open=True,
            device_priority=self._input_priority,
            # A dictation is a BULK consumer: every frame is the user's words,
            # so the queue's drop-oldest policy deletes speech rather than
            # staleness. It cannot be turned off (the audio thread must never
            # block), so the defence is depth — enough slack that a slow
            # provider call cannot cost words.
            max_queue_chunks=_pl._DICTATION_CAPTURE_QUEUE_CHUNKS,
            # A key press / button started this capture, so a lost grant is
            # reported as a user-origin ``dictation`` episode.
            permission_feature="dictation",
            interactive=True,
        ) as mic:
            yield mic

    def _wake_listening_enabled(self) -> bool:
        return self._wake_enabled

    async def _wait_while_wake_disabled(self) -> None:
        """Wait for a live activation change without touching the microphone.

        Touches no permission and opens no episode: a switched-off wake word never
        owns the microphone permission (P7). Returns at once when a detector is on.
        """
        while not self._wake_listening_enabled():
            await self._wake_reload_event.wait()
            self._wake_reload_event.clear()

    async def _wake_loop(self) -> None:
        """Run the local detector while idle, respecting the microphone gate."""
        gate_blocked_logged_at = 0.0
        stuck_logged_at = 0.0
        while True:
            # Re-checked on EVERY pass, not only before the loop: a user who
            # switches the wake word OFF while the loop is parked on the
            # microphone permission must send it back to the "disabled" wait,
            # or it would re-open a wake_word permission episode every park
            # interval for a feature nobody switched on (P7).
            await self._wait_while_wake_disabled()
            if not self._activation_allowed():
                now = time.time()
                if now - gate_blocked_logged_at > 30.0:
                    # Name the REAL reason. This line used to guess between two
                    # causes and the wrong guess once misled a live freeze
                    # diagnosis, so the reason comes from ONE resolver that
                    # knows every branch of the gate — including a running
                    # dictation, which is the third way to close it.
                    _pl.log.info(
                        "Wake loop is waiting — activation gate closed (%s).",
                        self._activation_block_reason() or "reason unknown",
                    )
                    gate_blocked_logged_at = now
                if self._activation_state_allows():
                    # Only the microphone permission is missing. Mute, a running
                    # dictation and mic ownership change on their own clock and
                    # keep the short poll below; a permission changes rarely and
                    # announces itself, so the loop PARKS instead of re-probing.
                    await self._park_until_microphone_allowed()
                else:
                    await asyncio.sleep(0.25)
                continue
            if self._state != _pl.PipelineState.IDLE:
                await asyncio.sleep(0.1)
                continue
            try:
                _pl.log.info(
                    "🎧 Wake-Listener aktiv — sag '%s' …",
                    getattr(self, "_wake_phrase_label", "the wake word"),
                )
                await self._run_parallel_wake()
            except _pl.MicrophoneAccessError as exc:
                # The grant is missing or was just lost: not a crash, so no
                # traceback and no 0.5 s retry churn. Park until it is granted.
                _pl.log.info("Wake listening paused: %s", exc)
                await self._park_until_microphone_allowed()
            except _pl.MicrophoneStuckError as exc:
                # The audio system stopped answering for the microphone. Not a
                # crash either: the capture has told the person, and asking
                # again every half second would only fill the log. Listening
                # resumes by itself once the audio system answers.
                now = time.time()
                if now - stuck_logged_at > _pl._WAKE_STUCK_LOG_EVERY_S:
                    _pl.log.warning("Wake listening paused: %s", exc)
                    stuck_logged_at = now
                await asyncio.sleep(_pl._WAKE_STUCK_RETRY_S)
            except Exception as exc:  # noqa: BLE001
                _pl.log.exception("Wake loop failed: %s", exc)
                await asyncio.sleep(0.5)

    async def _park_until_microphone_allowed(self) -> None:
        """Park the wake loop until the microphone is granted (never asks).

        The wake word is a background feature: it must not make macOS ask, and it
        must not poll either. So the loop opens ONE background-origin episode
        (``ensure(interactive=False)``: no request, status snapshot only), which is
        what lets the permission service watcher notice a grant given later in
        System Settings and publish ``PermissionResolved``; ``_on_permission_resolved``
        then sets ``_wake_reload_event``. ``set_wake_activation`` and the 30 s fallback
        timeout wake the loop through the same event, so a missed edge costs at most
        half a minute, never a restart. The episode is re-opened on each wake-up
        that still finds the gate closed (idempotent in the service: same episode,
        no second event), which also revives one the service expired after ten
        minutes of nobody touching it.
        """
        if not self._wake_listening_enabled():
            return  # switched off since the caller read the gate: no episode (P7)
        self._wake_parked_on_permission = True
        try:
            try:
                opened = await self._permission_service().ensure_async(
                    "microphone", feature="wake_word", interactive=False
                )
            except Exception:  # noqa: BLE001 - the park must work without the episode
                _pl.log.debug("Opening the wake-word permission episode failed.", exc_info=True)
            else:
                if opened.granted:
                    # Granted between the gate read and now: no episode was opened,
                    # so no edge will come. Let the caller re-read the gate.
                    await asyncio.sleep(0.25)
                    return
            try:
                await asyncio.wait_for(
                    self._wake_reload_event.wait(), timeout=_pl._WAKE_PERMISSION_PARK_S
                )
            except TimeoutError:
                pass  # fallback poll: the caller re-reads the gate
        finally:
            self._wake_parked_on_permission = False
            self._wake_reload_event.clear()

    async def _run_parallel_wake(self) -> None:
        """Keep capture alive across local detection and session handoff."""
        coalesce, intake_chunks = _pl._wake_catchup_budget(self._wake)
        audio_queue: asyncio.Queue = asyncio.Queue(maxsize=intake_chunks)
        if not self._wake_listening_enabled():
            return
        recent_chunks: deque[AudioChunk] = _pl.deque(
            maxlen=_pl.capture_chunks_for_duration(0.5)
        )  # ~500 ms overlap
        # A press closes the wake gate before the recording task can claim
        # the stream. Keep that interval apart from the voice overlap.
        dictation_opening: deque[AudioChunk] = _pl.deque(
            maxlen=_pl._DICTATION_CAPTURE_QUEUE_CHUNKS
        )
        wake_confirmed = False
        handoff_buffer: _SessionInputBuffer | None = None
        # A short or cancelled dictation can start AND finish while the detector
        # worker is busy. Its result and rolling window then belong to an old
        # microphone owner, even though the live activation gate is open again.
        press_at_open = getattr(self, "_dictation_pressed_ns", 0)
        stop_at_open = getattr(self, "_dictation_stopped_ns", 0)

        async def _fanout(mic: MicrophoneCapture) -> None:
            source_error: BaseException | None = None
            echo_until = 0.0
            try:
                async for chunk in mic.stream():
                    # Input mute (Jarvis-scoped): if the user mutes while a wake
                    # session is already mid-wait, stop feeding the detectors so
                    # Jarvis goes deaf immediately — without touching the OS mic.
                    # (A fresh mute while IDLE is already handled by _wake_loop's
                    # _activation_allowed() gate, which never opens the mic.)
                    muted = getattr(self, "_muted", False)
                    # A dictation is the second way this stream stops belonging
                    # to the wake word. It is the same STATE gate the activation
                    # predicate uses (never transcript content — AP-27).
                    dictating = self._dictation_blocks_activation()
                    if handoff_buffer is not None:
                        # The stream has been handed to whoever claimed it. Mute
                        # still starves a VOICE session (input-only mute), but
                        # never the dictation lane: an explicit dictation press
                        # is the user deliberately speaking into their own text
                        # field, and the lane's own fallback capture has always
                        # ignored mute. Dropping frames here would make a
                        # dictation silently record nothing whenever the wake
                        # microphone happened to be the one it took over.
                        if muted and not dictating:
                            continue
                        handoff_buffer.put(chunk)
                        continue
                    if dictating:
                        if getattr(self, "_dictation_capture_phase", None) == "starting":
                            dictation_opening.append(chunk)
                        # Dictated words must never reach the wake detector.
                        continue
                    if getattr(self, "_dictation_pressed_ns", 0) != press_at_open:
                        return  # re-arm with an empty queue and detector window
                    if muted:
                        continue
                    # A queued callback can straddle the dictation release.
                    # Discard the whole mixed block for wake only. Capture
                    # stamps the END of each PCM16 block at the microphone.
                    if stop_at_open and press_at_open <= chunk.timestamp_ns:
                        elapsed = chunk.timestamp_ns - stop_at_open
                        frames = elapsed * chunk.sample_rate // 1_000_000_000
                        if frames * chunk.channels * 2 < len(chunk.pcm):
                            continue
                    recent_chunks.append(chunk)
                    if self._wake_preroll_active:
                        self._pending_session_preroll.append(chunk)
                    if self._wake_preroll_active or _pl.mic_level.watched():
                        _pl._feed_live_mic_level(chunk)
                    if audio_queue.full():
                        audio_queue.get_nowait()
                    # Mask only the detector input, before catch-up batching.
                    # Keep time advancing through playback and the output
                    # device's buffered tail so two word fragments cannot join.
                    now = _pl.time.monotonic()
                    if _pl.level_tap.playback_active():
                        echo_until = now + 0.5
                    if now < echo_until:
                        chunk = replace(chunk, pcm=bytes(len(chunk.pcm)))
                    audio_queue.put_nowait(chunk)
            except asyncio.CancelledError:
                raise
            except BaseException as exc:  # noqa: BLE001 - surface to consumers
                source_error = exc
                raise
            finally:
                if handoff_buffer is not None:
                    handoff_buffer.finish(error=source_error)

        def _activate_handoff(*, confirmed: bool) -> _SessionInputBuffer:
            nonlocal handoff_buffer
            if handoff_buffer is not None:
                return handoff_buffer
            if confirmed:
                initial = self._take_wake_preroll()
            elif self._dictation_blocks_activation():
                # A delayed key handler can run after some of the first words
                # have reached the already-open wake stream. Only reuse frames
                # stamped after the actual gesture. The handoff clips the first.
                pressed = getattr(self, "_dictation_pressed_ns", 0)
                overlap = tuple(c for c in recent_chunks if pressed and c.timestamp_ns > pressed)
                initial = overlap + tuple(dictation_opening)
                dictation_opening.clear()
                self._discard_wake_preroll()
            else:
                # An explicit click/hotkey may arrive while a wake candidate is
                # still being verified. Preserve that already-visible interval;
                # otherwise seed the full rolling overlap. The user starts
                # talking AT the press, and the press precedes this claim by
                # the key-poll + call-edge + state-loop latency — seeding only
                # the last block (the old behaviour) cut the first syllables
                # off every "press and talk" capture.
                initial = (
                    tuple(self._pending_session_preroll)
                    if self._wake_preroll_active
                    else tuple(recent_chunks)
                )
                self._discard_wake_preroll()
            handoff_buffer = _pl._SessionInputBuffer(initial=initial, capture=mic)
            self._wake_handoff_buffer = handoff_buffer
            self._wake_handoff_ready.set()
            return handoff_buffer

        async def _run_detector() -> str:
            async for keyword in self._wake.detect(
                _pl._queue_iter(audio_queue, coalesce_max_chunks=coalesce)
            ):
                return keyword
            return ""

        async with _pl._wake_capture_with_release(
            _pl.MicrophoneCapture(
                device=self._input_device,
                resolve_on_open=True,
                device_priority=self._input_priority,
                # Background capture: it never makes macOS ask (the gate above
                # already required a live grant) and reports a lost grant as
                # ``wake_word``.
                permission_feature="wake_word",
                interactive=False,
            ),
            self._wake_capture_released,
        ) as mic, observe_wake(self, mic, _pl._DICTATION_CAPTURE_QUEUE_CHUNKS):
            fanout_task = asyncio.create_task(_fanout(mic), name="fanout")
            detector_task = asyncio.create_task(_run_detector(), name="dodaios-wake")
            tasks = [fanout_task, detector_task]

            async def _detector_heartbeat() -> None:
                """Log every ten seconds while all detector tasks remain alive.

                Missing output while the watchdog is running exposes a silently
                failed task, such as a queue deadlock or swallowed exception.
                """
                def _detector_state(task: asyncio.Task[Any] | None) -> str:
                    """alive / parked / FAILED / off.

                    ``DEAD`` used to cover all of "stopped normally",
                    "cancelled" and "raised", so the log screamed DEAD for the
                    ENTIRELY NORMAL case of a detector parked while a voice
                    session owns the microphone — verified against the desktop
                    logs, where every DEAD window coincides with an active
                    session and recovers when it ends. That cost a forensic
                    detour: a healthy state that reads as a crash is worse than
                    no signal at all.
                    """
                    if task is None:
                        return "off"
                    if not task.done():
                        return "alive"
                    if task.cancelled():
                        return "parked"
                    return "FAILED" if task.exception() is not None else "parked"

                while True:
                    await asyncio.sleep(10.0)
                    # The detector's OWN counters name exactly the failure modes
                    # a recall complaint has to distinguish (candidates seen,
                    # gated on energy, suppressed by the confirm, suppressed by
                    # cooldown, fired). They were maintained and never read, so
                    # "how many of my wakes were suppressed?" needed a debugger.
                    # Read-only: nothing here may ever feed a decision.
                    try:
                        stats = getattr(self._wake, "stats", None)
                        detector_stats = stats() if callable(stats) else {}
                    except Exception:  # noqa: BLE001 — diagnostics never break the loop
                        detector_stats = {}
                    _pl.log.info(
                        "wake-detectors-heartbeat: fanout=%s detector=%s queue=%d%s",
                        "alive" if not fanout_task.done() else "FAILED",
                        _detector_state(detector_task),
                        audio_queue.qsize(),
                        (
                            " " + " ".join(f"{k}={v}" for k, v in detector_stats.items())
                            if detector_stats
                            else ""
                        ),
                    )
                    # Surface a detector task that exited with an exception.

            heartbeat_task = asyncio.create_task(_detector_heartbeat(), name="wake-heartbeat")

            # Live-apply: a set_wake_activation() flips _wake_reload_event so we abort
            # this mic/detector session and let _wake_loop re-arm with the new
            # model/matcher — the wake word changes without an app restart.
            reload_task = asyncio.create_task(
                self._wake_reload_event.wait(), name="wake-reload"
            )
            tasks.append(reload_task)
            handoff_task = asyncio.create_task(
                self._wake_stop_event.wait(), name="wake-session-handoff"
            )
            tasks.append(handoff_task)
            cancel_task = asyncio.create_task(
                self._wake_cancel_event.wait(), name="wake-candidate-cancel"
            )
            tasks.append(cancel_task)

            async def _cancel_candidate() -> None:
                self._wake_cancel_event.clear()
                if self._wake_preroll_active:
                    await self._publish_event(
                        _pl.WakeCandidateDetected(source_layer="speech", active=False)
                    )
                self._discard_wake_preroll()

            try:
                # Wait for one detector, a live reload, or a session handoff.
                done, _pending = await asyncio.wait(
                    tasks, return_when=asyncio.FIRST_COMPLETED
                )
                if cancel_task in done:
                    await _cancel_candidate()
                    return
                if fanout_task in done:
                    if not fanout_task.cancelled():
                        exc = fanout_task.exception()
                        if exc is not None:
                            _pl.log.warning("Wake microphone fanout ended: %s", exc)
                    return
                if handoff_task in done:
                    detector_task.cancel()
                    buffer = _activate_handoff(confirmed=False)
                    await buffer.released.wait()
                    return
                if reload_task in done:
                    self._wake_reload_event.clear()
                    _pl.log.info(
                        "🔁 Wake-Live-Reload — re-arming with the new wake word."
                    )
                    return  # finally cancels detectors + closes mic; loop re-enters
                for t in done:
                    if t in {reload_task, handoff_task, cancel_task}:
                        continue
                    result = t.result()
                    if result:
                        if getattr(self, "_dictation_pressed_ns", 0) != press_at_open:
                            _pl.log.info("Wake detection discarded: dictation took over.")
                            break
                        self._begin_wake_preroll()
                        _pl.log.info("🎙 Wake confirmed by %s", result)
                        if self._state == _pl.PipelineState.IDLE:
                            # The state-loop SILENTLY drops a wake that arrives
                            # inside the post-hangup echo lock (or when the app
                            # is not activatable) — it just ``continue``s. But
                            # _emit_wake below publishes WakeWordDetected, which
                            # flips the overlay bar to its "listen" look. Emitting
                            # for a wake the loop will then drop leaves the bar
                            # stuck "listening" with no session behind it, and the
                            # user is ignored ("wake triggers, nothing happens").
                            # Mirror the loop's gate HERE, before _emit_wake, and
                            # retract the optimistic candidate instead of lying.
                            now = time.time()
                            locked = now < self._wake_lock_until
                            if locked or not self._wake_enabled or not self._activation_allowed():
                                if locked:
                                    _pl.log.info(
                                        "🔒 Wake lock active; discarding detection "
                                        "for another %.1fs.",
                                        max(0.0, self._wake_lock_until - now),
                                    )
                                else:
                                    # Same resolver as every other gated site —
                                    # a hardcoded guess here named the wrong
                                    # cause during a live diagnosis.
                                    _pl.log.info(
                                        "Wake detection discarded: %s.",
                                        self._activation_block_reason()
                                        or "activation not allowed",
                                    )
                                break
                            # The UI consumes WakeWordDetected plus supervisor
                            # state to reveal its listening surface.
                            keyword = result
                            self._wake_preroll_confirmed = True
                            wake_confirmed = True
                            buffer = _activate_handoff(confirmed=True)
                            await self._emit_wake(keyword)
                            self._arm_call_event()
                            await buffer.released.wait()
                        break
            finally:
                heartbeat_task.cancel()
                try:
                    await heartbeat_task
                except (asyncio.CancelledError, Exception):  # noqa: S110 - teardown
                    pass
                for t in tasks:
                    if not t.done():
                        t.cancel()
                for t in tasks:
                    try:
                        await t
                    except (asyncio.CancelledError, Exception):  # noqa: S110 - teardown
                        pass
                # An exception/cancellation between offering the buffer and the
                # state loop claiming it must not leave a ready latch pointing
                # at stale audio for the next activation.
                if (
                    handoff_buffer is not None
                    and self._wake_handoff_buffer is handoff_buffer
                ):
                    self._wake_handoff_buffer = None
                    self._wake_handoff_ready.clear()
                    await handoff_buffer.close()
                self._wake_cancel_event.clear()
                self._wake_stop_event.clear()
                if not wake_confirmed:
                    self._discard_wake_preroll()
