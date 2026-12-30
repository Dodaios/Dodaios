"""The ``/ws`` hub: client bookkeeping, level frames, and inbound frame routing."""

from __future__ import annotations

import asyncio
import math
import time
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from loguru import logger
from pydantic import ValidationError

from dodaios import __version__
from dodaios.channels.ws_schema import (
    WSCommand,
    WSMessageIn,
    WSWelcome,
    dumps_ws_json,
    event_to_ws_envelope,
)
from dodaios.core import view_invalidation
from dodaios.core.events import (
    ErrorOccurred,
    Event,
    MessageSent,
    SystemStarted,
    TerminalClosed,
    TerminalCommandExecuted,
    TerminalOutput,
    TerminalSpawned,
)
from dodaios.terminal import get_shell

if TYPE_CHECKING:
    pass

from ._srv import server_module

if TYPE_CHECKING:
    from dodaios.ui.web.server_parts._host_state import WebServerHostState as _HostBase
else:
    _HostBase = object


#: Below this normalized RMS level a sample counts as silence and is clamped to 0.
_AUDIO_LEVEL_NOISE_FLOOR = 0.002
#: Match the 30 Hz native mic_level cadence so composer waveforms stay in lockstep with the bar.
_AUDIO_LEVEL_MIN_INTERVAL_S = 1.0 / 30.0
#: Minimum audible delta required to resend while already streaming levels.
_AUDIO_LEVEL_MIN_DELTA = 0.001
#: Refresh steady non-zero levels at least this often so client TTL never decays to flat.
_AUDIO_LEVEL_KEEPALIVE_S = 0.20


_get_speech_pipeline_cached: Any = None


def _voice_input_streaming_active() -> bool:
    """True when the local speech pipeline is actively listening/dictating.

    When no speech pipeline is registered (headless or unit tests), return True
    so direct ``mic_level`` publishers still flow. While the pipeline is idle
    waiting for a wake word, suppress ambient room noise from waking the event
    loop and flooding connected browsers 31.25 times/sec. A voice call with a
    coding agent shows the level too (``mic_level.watch``).
    """
    from dodaios.audio import mic_level  # noqa: PLC0415

    if mic_level.watched():
        return True
    global _get_speech_pipeline_cached
    getter = _get_speech_pipeline_cached
    if getter is None:
        try:
            from dodaios.core.runtime_refs import get_speech_pipeline  # noqa: PLC0415

            getter = get_speech_pipeline
            _get_speech_pipeline_cached = getter
        except (ImportError, RuntimeError) as exc:
            logger.debug("Speech pipeline lookup unavailable for audio level gate: {}", exc)
            return True
    try:
        pipeline = getter()
    except RuntimeError as exc:
        logger.debug("Speech pipeline lookup unavailable for audio level gate: {}", exc)
        return True
    if pipeline is None:
        return True
    in_session = getattr(pipeline, "is_session_active", None)
    if callable(in_session) and in_session():
        return True
    dictating = getattr(pipeline, "dictation_active", None)
    return bool(callable(dictating) and dictating())


class WebSocketMixin(_HostBase):
    """The ``/ws`` hub: client bookkeeping, level frames, and inbound frame routing."""

    _dictation_owner: tuple[str, Any, object] | None = None
    _mic_level_peak: float = 0.0

    def _register_ws_route(self, app: FastAPI) -> None:
        @app.websocket("/ws")
        async def ws_endpoint(ws: WebSocket) -> None:
            await self._handle_ws(ws)

    def _ensure_ws_bus_forwarder(self) -> None:
        """Attach one shared wildcard EventBus forwarder while any WS client is connected.

        A single hub forwarder builds the envelope and serializes JSON once per
        event instead of repeating both O(clients) times, then fans the encoded
        text frame out in parallel under each client's own lock and timeout.
        """
        if getattr(self, "_ws_bus_forwarder_attached", False):
            return
        self._ws_bus_forwarder_attached = True
        self.bus.subscribe_all(self._broadcast_bus_event)
        # A window is listening now: views it polls slowly can be told when
        # their data changed (ADR-0049, item 7). Called from the WS handler,
        # so the running loop is the app's.
        view_invalidation.attach(self.bus.publish, asyncio.get_running_loop())

    def _maybe_detach_ws_bus_forwarder(self) -> None:
        if self._clients or not getattr(self, "_ws_bus_forwarder_attached", False):
            return
        self._ws_bus_forwarder_attached = False
        view_invalidation.detach()
        try:
            self.bus._wildcard_subscribers.remove(self._broadcast_bus_event)
        except ValueError:
            pass

    async def _send_ws_serialized(
        self,
        ws: WebSocket,
        encoded: str,
        payload: dict[str, Any],
    ) -> None:
        send_text = getattr(ws, "send_text", None)
        if callable(send_text):
            await send_text(encoded)
        else:
            await ws.send_json(payload)

    async def _broadcast_bus_event(self, event: Event) -> None:
        clients = tuple(self._clients.items())
        if not clients:
            self._maybe_detach_ws_bus_forwarder()
            return
        envelope = event_to_ws_envelope(event)
        encoded = dumps_ws_json(envelope)
        timeout_s = server_module()._WS_SEND_TIMEOUT_S
        event_name = type(event).__name__

        async def _send_one(session_id: str, ws: WebSocket) -> None:
            send_lock = self._client_send_locks.get(session_id)
            if send_lock is None or self._clients.get(session_id) is not ws:
                return
            try:
                async with send_lock:
                    if self._clients.get(session_id) is not ws:
                        return
                    # Bounded send: a stalled/half-open client must NEVER block
                    # the bus (BUG-CU-STALL). On timeout we drop the client.
                    await asyncio.wait_for(
                        self._send_ws_serialized(ws, encoded, envelope),
                        timeout=timeout_s,
                    )
            except WebSocketDisconnect:
                self._remove_ws_client(session_id)
            except TimeoutError:
                logger.warning(
                    "WS client dropped — send stalled >{}s (a wedged tab must "
                    "never freeze the event bus) session_id={} event={}",
                    timeout_s,
                    session_id,
                    event_name,
                )
                self._remove_ws_client(session_id)
            except Exception as exc:  # noqa: BLE001
                logger.opt(exception=exc).warning(
                    "WS forward failed",
                    session_id=session_id,
                    event=event_name,
                )

        if len(clients) == 1:
            sid, ws = clients[0]
            await _send_one(sid, ws)
        else:
            await asyncio.gather(*(_send_one(sid, ws) for sid, ws in clients))

    async def _handle_ws(self, ws: WebSocket) -> None:
        await ws.accept()
        session_id = str(uuid4())
        send_lock = asyncio.Lock()
        self._clients[session_id] = ws
        self._client_send_locks[session_id] = send_lock

        welcome = WSWelcome(session_id=session_id, version=__version__)
        self._ensure_ws_bus_forwarder()

        try:
            async with send_lock:
                await ws.send_json(welcome.model_dump())
            # Welcome must remain the first frame. Register this session only
            # after it has arrived, then lazily tap the already-open native mic.
            self._mic_level_sessions.add(session_id)
            self._ensure_mic_level_bridge()

            while True:
                try:
                    raw = await ws.receive_json()
                except WebSocketDisconnect:
                    break
                except RuntimeError as exc:
                    # The socket is gone — e.g. starlette raises
                    # RuntimeError('WebSocket is not connected ...') after an
                    # unclean client disconnect instead of WebSocketDisconnect.
                    # `continue` here re-calls receive_json on the dead socket
                    # forever: a ~9 MB/s traceback log-storm that wedges the
                    # event loop and triggers a self-restart cancelling every
                    # in-flight mission (live incident 2026-06-14). Treat it as
                    # a disconnect and leave the loop.
                    logger.opt(exception=exc).warning(
                        "WS receive aborted; closing connection",
                        session_id=session_id,
                    )
                    break
                except Exception as exc:  # noqa: BLE001
                    # A failed receive leaves the socket state uncertain. Treat
                    # every read error as terminal so a dead socket can never
                    # spin in this loop (AP-20).
                    logger.opt(exception=exc).warning(
                        "WS receive failed; closing connection",
                        session_id=session_id,
                    )
                    try:
                        await self.bus.publish(
                            ErrorOccurred(
                                layer="ui.web.ws",
                                error_type=type(exc).__name__,
                                message=str(exc),
                                recoverable=False,
                                source_layer="ui.web.ws",
                            )
                        )
                    except Exception as publish_exc:  # noqa: BLE001
                        logger.opt(exception=publish_exc).warning(
                            "WS receive failure could not be published",
                            session_id=session_id,
                        )
                    break

                await self._route_incoming(session_id, raw, send_lock)

        except WebSocketDisconnect:
            pass
        except Exception as exc:  # noqa: BLE001
            logger.opt(exception=exc).error(
                "WS handler aborted",
                session_id=session_id,
            )
            await self.bus.publish(
                ErrorOccurred(
                    layer="ui.web.ws",
                    error_type=type(exc).__name__,
                    message=str(exc),
                    recoverable=False,
                    source_layer="ui.web.ws",
                )
            )
        finally:
            self._remove_ws_client(session_id)
            try:
                await ws.close()
            except Exception as exc:  # noqa: BLE001
                logger.opt(exception=exc).debug(
                    "WebSocket was already closed", session_id=session_id
                )

    def _ensure_mic_level_bridge(self) -> None:
        """Tap both voice levels while a web UI is connected.

        The microphone and the assistant's own output. ``level_tap`` only
        computes its RMS while something is subscribed, so a web client
        connecting is what turns that measurement on — and disconnecting turns
        it back off.
        """
        if self._mic_level_unsub is not None or not self._mic_level_sessions:
            return

        # Lazy import keeps audio modules off the web server's startup path.
        from dodaios.audio import level_tap, mic_level

        loop = asyncio.get_running_loop()

        def _receive(level: float) -> None:
            norm = min(1.0, max(0.0, float(level))) if math.isfinite(level) else 0.0
            if norm <= _AUDIO_LEVEL_NOISE_FLOOR or not _voice_input_streaming_active():
                norm = 0.0
            # Fast-path drop on the audio thread when already settled at silence:
            # avoids 31.25 loop.call_soon_threadsafe() wakeups/sec at idle.
            if (
                norm == 0.0
                and getattr(self, "_mic_level_latest", 0.0) == 0.0
                and getattr(self, "_mic_level_last_sent", (0.0, 0.0))[0] == 0.0
            ):
                return
            try:
                loop.call_soon_threadsafe(self._queue_mic_level, norm)
            except RuntimeError as exc:
                # Shutdown can close the event loop between the audio callback
                # and this handoff. The subscriber is removed during teardown.
                logger.opt(exception=exc).debug("Microphone level loop is closed")

        def _receive_tts(level: float) -> None:
            norm = min(1.0, max(0.0, float(level))) if math.isfinite(level) else 0.0
            if norm <= _AUDIO_LEVEL_NOISE_FLOOR:
                norm = 0.0
            if (
                norm == 0.0
                and getattr(self, "_tts_level_latest", 0.0) == 0.0
                and getattr(self, "_mic_level_last_sent", (0.0, 0.0))[1] == 0.0
            ):
                return
            try:
                loop.call_soon_threadsafe(self._queue_tts_level, norm)
            except RuntimeError as exc:
                logger.opt(exception=exc).debug("Output level loop is closed")

        self._mic_level_unsub = mic_level.subscribe(_receive)
        self._tts_level_unsub = level_tap.subscribe(_receive_tts)

    def _stop_mic_level_bridge(self) -> None:
        unsubscribe = self._mic_level_unsub
        self._mic_level_unsub = None
        unsubscribe_tts = self._tts_level_unsub
        self._tts_level_unsub = None
        self._mic_level_latest = 0.0
        self._mic_level_peak = 0.0
        self._tts_level_latest = 0.0
        self._mic_level_last_sent = (0.0, 0.0)
        self._mic_level_last_sent_at = 0.0
        self._mic_level_revision += 1
        if unsubscribe is not None:
            unsubscribe()
        if unsubscribe_tts is not None:
            unsubscribe_tts()

        task = self._mic_level_task
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()
        self._mic_level_task = None

    def _remove_ws_client(self, session_id: str) -> WebSocket | None:
        owner = self._dictation_owner
        if owner is not None and owner[0] == session_id:
            self._dictation_owner = None
            _, pipeline, token = owner
            # Only the button that started this take owns it. A later shortcut
            # or recording in another window must survive this disconnect.
            if pipeline.dictation_request is token and pipeline.dictation_capture_phase() in (
                "starting", "recording"
            ):
                pipeline.request_dictation_stop(discard=True)
        ws = self._clients.pop(session_id, None)
        self._client_send_locks.pop(session_id, None)
        self._mic_level_sessions.discard(session_id)
        if not self._mic_level_sessions:
            self._stop_mic_level_bridge()
        self._maybe_detach_ws_bus_forwarder()
        return ws

    def _schedule_mic_level_drain(self) -> None:
        from dodaios.audio import mic_level

        inp = getattr(self, "_mic_level_latest", 0.0)
        out = getattr(self, "_tts_level_latest", 0.0)
        last_inp, last_out = getattr(self, "_mic_level_last_sent", (0.0, 0.0))
        if inp == 0.0 and out == 0.0 and last_inp == 0.0 and last_out == 0.0:
            return
        last_sent_at = getattr(self, "_mic_level_last_sent_at", 0.0)
        keepalive_due = (time.monotonic() - last_sent_at) >= _AUDIO_LEVEL_KEEPALIVE_S
        if (
            inp > 0.0
            and last_inp > 0.0
            and not keepalive_due
            and abs(inp - last_inp) < _AUDIO_LEVEL_MIN_DELTA
            and abs(out - last_out) < _AUDIO_LEVEL_MIN_DELTA
            and not mic_level.dictation_active()
        ):
            return
        self._mic_level_revision += 1
        if self._mic_level_task is None or self._mic_level_task.done():
            self._mic_level_task = asyncio.create_task(self._drain_mic_levels())

    def _queue_mic_level(self, level: float) -> None:
        """Coalesce audio-thread samples into at most one pending send task."""
        if not self._mic_level_sessions:
            return
        norm = min(1.0, max(0.0, level)) if math.isfinite(level) else 0.0
        if norm <= _AUDIO_LEVEL_NOISE_FLOOR or not _voice_input_streaming_active():
            norm = 0.0
        self._mic_level_latest = norm
        self._mic_level_peak = max(self._mic_level_peak, norm)
        self._schedule_mic_level_drain()

    def _queue_tts_level(self, level: float) -> None:
        """Same coalescing as the microphone, for the assistant's own voice."""
        if not self._mic_level_sessions:
            return
        norm = min(1.0, max(0.0, level)) if math.isfinite(level) else 0.0
        if norm <= _AUDIO_LEVEL_NOISE_FLOOR:
            norm = 0.0
        self._tts_level_latest = norm
        self._schedule_mic_level_drain()

    async def _drain_mic_levels(self) -> None:
        """Preserve short peaks between sends (up to 30 Hz, 0 Hz at idle)."""
        from dodaios.audio import mic_level

        sent_revision = -1
        try:
            while self._mic_level_sessions and sent_revision != self._mic_level_revision:
                last_sent_at = getattr(self, "_mic_level_last_sent_at", 0.0)
                now = time.monotonic()
                wait_s = _AUDIO_LEVEL_MIN_INTERVAL_S - (now - last_sent_at)
                if wait_s > 0.0 and last_sent_at > 0.0:
                    await asyncio.sleep(wait_s)
                    if not self._mic_level_sessions:
                        break
                sent_revision = self._mic_level_revision
                latest = getattr(self, "_mic_level_latest", 0.0)
                inp = max(latest, self._mic_level_peak)
                self._mic_level_peak = 0.0
                if inp > latest:
                    # Send the release even if no more frames follow this one.
                    self._mic_level_revision += 1
                out = getattr(self, "_tts_level_latest", 0.0)
                last_inp, last_out = getattr(self, "_mic_level_last_sent", (0.0, 0.0))
                if inp == 0.0 and out == 0.0 and last_inp == 0.0 and last_out == 0.0:
                    break
                # Direct wire dict matches WSAudioLevel without 30 Hz Pydantic allocs.
                frame: dict[str, Any] = {
                    "type": "audio.level",
                    "input": round(inp, 4),
                    "output": round(out, 4),
                }
                history = mic_level.dictation_levels()
                if history:
                    frame["dictation_levels"] = history
                encoded = dumps_ws_json(frame)
                self._mic_level_last_sent = (inp, out)
                self._mic_level_last_sent_at = time.monotonic()
                await asyncio.gather(
                    *(
                        self._send_mic_level(session_id, frame, encoded=encoded)
                        for session_id in tuple(self._mic_level_sessions)
                    )
                )
        finally:
            if self._mic_level_task is asyncio.current_task():
                self._mic_level_task = None

    async def broadcast_bundle_changed(self, fingerprint: str) -> None:
        """Push a frontend bundle fingerprint update to all connected WS clients."""
        if not self._clients or not fingerprint:
            return
        frame = {"type": "bundle.changed", "fingerprint": str(fingerprint)}
        encoded = dumps_ws_json(frame)
        await asyncio.gather(
            *(
                self._send_mic_level(session_id, frame, encoded=encoded)
                for session_id in tuple(self._clients)
            )
        )

    async def _send_mic_level(
        self,
        session_id: str,
        frame: dict[str, Any],
        *,
        encoded: str | None = None,
    ) -> None:
        ws = self._clients.get(session_id)
        send_lock = self._client_send_locks.get(session_id)
        if ws is None or send_lock is None:
            return
        text = encoded if encoded is not None else dumps_ws_json(frame)

        async def _send() -> None:
            async with send_lock:
                if self._clients.get(session_id) is ws:
                    await self._send_ws_serialized(ws, text, frame)

        try:
            await asyncio.wait_for(_send(), timeout=server_module()._WS_LEVEL_SEND_TIMEOUT_S)
        except TimeoutError:
            # This sample is already stale; the next one will replace it.
            return
        except WebSocketDisconnect:
            self._remove_ws_client(session_id)
        except Exception as exc:  # noqa: BLE001
            logger.opt(exception=exc).debug("Microphone level send failed", session_id=session_id)
            stale_ws = self._remove_ws_client(session_id)
            if stale_ws is not None:
                try:
                    await stale_ws.close()
                except Exception as close_exc:  # noqa: BLE001
                    logger.opt(exception=close_exc).debug(
                        "Microphone level socket close failed",
                        session_id=session_id,
                    )

    async def _route_incoming(
        self,
        session_id: str,
        raw: Any,
        send_lock: asyncio.Lock,
    ) -> None:
        """Validates and dispatches an incoming WS frame."""
        if not isinstance(raw, dict):
            await self.bus.publish(
                ErrorOccurred(
                    layer="ui.web.ws",
                    error_type="InvalidFrame",
                    message=f"Expected dict, got {type(raw).__name__}",
                    recoverable=True,
                    source_layer="ui.web.ws",
                )
            )
            return

        frame_type = raw.get("type")
        try:
            if frame_type == "message":
                msg = WSMessageIn.model_validate(raw)
                thread_id = (msg.metadata or {}).get("thread_id", session_id)
                await self.bus.publish(
                    MessageSent(
                        thread_id=thread_id,
                        role="user",
                        text=msg.content,
                        source_layer="ui.web.ws",
                    )
                )
            elif frame_type == "command":
                cmd = WSCommand.model_validate(raw)
                await self._handle_command(session_id, cmd, send_lock)
            else:
                await self.bus.publish(
                    ErrorOccurred(
                        layer="ui.web.ws",
                        error_type="UnknownFrameType",
                        message=f"type={frame_type!r}",
                        recoverable=True,
                        source_layer="ui.web.ws",
                    )
                )
        except ValidationError as exc:
            logger.warning("WS frame validation error", errors=exc.errors())
            await self.bus.publish(
                ErrorOccurred(
                    layer="ui.web.ws",
                    error_type="ValidationError",
                    message=str(exc),
                    recoverable=True,
                    source_layer="ui.web.ws",
                )
            )
        except WebSocketDisconnect:
            # A reply frame (pong, terminal.spawned) hit a closed socket — that
            # is the receive loop's business, not a failed command.
            raise
        except Exception as exc:  # noqa: BLE001 — one bad frame must not end the session
            # A handler failing on one frame (a malformed terminal.resize, a
            # PTY write error) used to escape into _handle_ws, which closed the
            # whole UI event socket. Report it and keep the connection.
            action = raw.get("action") if frame_type == "command" else None
            logger.opt(exception=exc).warning(
                "WS frame handler failed", frame_type=frame_type, action=action
            )
            await self.bus.publish(
                ErrorOccurred(
                    layer="ui.web.ws",
                    error_type="CommandFailed" if frame_type == "command" else "FrameFailed",
                    message=f"{action or frame_type} failed: {type(exc).__name__}",
                    recoverable=True,
                    source_layer="ui.web.ws",
                )
            )

    async def _handle_command(
        self,
        session_id: str,
        cmd: WSCommand,
        send_lock: asyncio.Lock,
    ) -> None:
        if cmd.action == "ping":
            ws = self._clients.get(session_id)
            if ws is not None:
                async with send_lock:
                    await ws.send_json({"type": "pong", "payload": cmd.payload})
        elif cmd.action == "test_event":
            await self.bus.publish(SystemStarted(version=__version__, source_layer="ui.web.ws.cmd"))
        elif cmd.action == "terminal.spawn":
            await self._handle_terminal_spawn(session_id, cmd.payload, send_lock)
        elif cmd.action == "terminal.input":
            await self._handle_terminal_input(cmd.payload)
        elif cmd.action == "terminal.resize":
            self._handle_terminal_resize(cmd.payload)
        elif cmd.action == "terminal.close":
            self._handle_terminal_close(cmd.payload)
        elif cmd.action == "stt_dictate":
            await self._handle_dictation(cmd.payload, session_id)
        elif cmd.action == "dictation_delivery":
            self._handle_dictation_delivery(cmd.payload)
        elif cmd.action == "mission.inject":
            await self._handle_mission_inject(session_id, cmd.payload)

    async def _handle_mission_inject(self, session_id: str, payload: dict[str, Any]) -> None:
        """Drag-drop a mission card → inject it into the live conversation.

        Composes a bounded, human-readable user turn from the card's own data
        and publishes it as a normal ``MessageSent``. The existing brain
        dispatcher then answers it (spoken on voice, shown in chat) and the
        text lands in ``BrainManager._history`` so follow-ups stay in context.
        A distinct ``source_layer`` marks the turn for traceability AND is the
        signal the router uses to exempt a recap from force-spawn — a dropped
        card is DISCUSSED inline, never re-dispatched as a new mission. The
        brain dispatcher still runs the turn (only ``"chat"``/``"brain:mock"``
        are skipped), so it answers exactly like a typed message.
        """
        from dodaios.ui.web.mission_inject import (
            MISSION_INJECT_SOURCE_LAYER,
            compose_mission_inject_text,
        )

        text = compose_mission_inject_text(payload)
        if not text:
            logger.debug("mission.inject: empty/unparseable payload — ignored")
            return
        thread_id = str(payload.get("thread_id") or session_id)
        await self.bus.publish(
            MessageSent(
                thread_id=thread_id,
                role="user",
                text=text,
                source_layer=MISSION_INJECT_SOURCE_LAYER,
            )
        )

    def _handle_dictation_delivery(self, payload: dict[str, Any]) -> None:
        """Pass on what a window did with a dictation routed into the app.

        The pipeline waits for these answers (``dodaios.dictation.delivery``).
        Without a pipeline nothing was dictated, so there is nobody to tell.
        """
        from dodaios.core.runtime_refs import get_speech_pipeline

        pipeline = get_speech_pipeline()
        report = getattr(pipeline, "report_dictation_delivery", None)
        if report is not None:
            report(str(payload.get("id") or ""), str(payload.get("result") or ""))

    async def _handle_dictation(self, payload: dict[str, Any], session_id: str = "") -> None:
        """Start/stop chat mic-dictation on the live SpeechPipeline.

        Transcribe-only: the pipeline streams ``DictationTranscript`` events
        (forwarded to the browser by the wildcard subscriber) straight into the
        chat input — it never reaches the brain. Resolves the pipeline via
        ``runtime_refs``; if there is none (headless / voice disabled) it emits a
        recoverable error + a toast instead of crashing (cloud-first no-op).
        """
        from dodaios.core.runtime_refs import get_speech_pipeline

        mode = str(payload.get("mode", "start"))
        # "chat" (default) fills the composer; "insert" is dictation mode —
        # the transcript is pasted into the focused field of whatever app is in
        # front. The chat mic button never sends "insert".
        target = "insert" if str(payload.get("target", "chat")) == "insert" else "chat"
        pipeline = get_speech_pipeline()
        if pipeline is None:
            # Headless / voice disabled — no server mic. Recoverable, not fatal:
            # surface it as an ErrorOccurred (the frontend already handles that
            # event) and return. Cloud-first no-op.
            await self.bus.publish(
                ErrorOccurred(
                    layer="ui.web.dictation",
                    error_type="DictationUnavailable",
                    message="Dictation needs a server microphone (not available in this mode).",
                    recoverable=True,
                    source_layer="ui.web.ws",
                )
            )
            return
        try:
            if mode in ("cancel", "discard"):
                pipeline.request_dictation_stop(discard=True)
            elif mode == "stop":
                pipeline.stop_dictation()
            else:
                started = pipeline.start_dictation(target=target, source="ws")
                token = getattr(pipeline, "dictation_request", None)
                if started and session_id and token is not None:
                    self._dictation_owner = (session_id, pipeline, token)
                if not started:
                    await self.bus.publish(
                        ErrorOccurred(
                            layer="ui.web.dictation",
                            error_type="DictationBusy",
                            message="Mic is busy — can't start dictation right now.",
                            recoverable=True,
                            source_layer="ui.web.ws",
                        )
                    )
        except Exception as exc:  # noqa: BLE001 — never crash the WS loop
            logger.warning("dictation command failed", error_type=type(exc).__name__)
            await self.bus.publish(
                ErrorOccurred(
                    layer="ui.web.dictation",
                    error_type="DictationUnavailable",
                    message="The microphone command failed.",
                    recoverable=True,
                    source_layer="ui.web.ws",
                )
            )

    async def _handle_terminal_spawn(
        self,
        session_id: str,
        payload: dict[str, Any],
        send_lock: asyncio.Lock,
    ) -> None:
        shell_id = str(payload.get("shell", "pwsh"))
        cols = int(payload.get("cols", 120) or 120)
        rows = int(payload.get("rows", 30) or 30)
        cwd = payload.get("cwd")
        cwd_str = str(cwd) if cwd else None

        shell = get_shell(shell_id)
        if shell is None:
            await self.bus.publish(
                ErrorOccurred(
                    layer="ui.web.terminal",
                    error_type="ShellNotFound",
                    message=f"Shell {shell_id!r} not installed",
                    recoverable=True,
                    source_layer="ui.web.terminal",
                )
            )
            return

        bus = self.bus

        async def _on_output(terminal_id: str, data: str) -> None:
            await bus.publish(
                TerminalOutput(
                    terminal_id=terminal_id,
                    data=data,
                    source_layer="ui.web.terminal",
                )
            )

        async def _on_closed(terminal_id: str, exit_code: int) -> None:
            self._pty_input_buffers.pop(terminal_id, None)
            self._pty_shell_ids.pop(terminal_id, None)
            await bus.publish(
                TerminalClosed(
                    terminal_id=terminal_id,
                    exit_code=exit_code,
                    source_layer="ui.web.terminal",
                )
            )

        try:
            session = await self._pty.spawn(
                shell_argv=shell.argv,
                shell_id=shell.id,
                cwd=cwd_str,
                cols=cols,
                rows=rows,
                on_output=_on_output,
                on_closed=_on_closed,
            )
        except RuntimeError as exc:
            await self.bus.publish(
                ErrorOccurred(
                    layer="ui.web.terminal",
                    error_type="PtySpawnFailed",
                    message=str(exc),
                    recoverable=True,
                    source_layer="ui.web.terminal",
                )
            )
            return

        self._pty_input_buffers[session.terminal_id] = ""
        self._pty_shell_ids[session.terminal_id] = shell.id

        await self.bus.publish(
            TerminalSpawned(
                terminal_id=session.terminal_id,
                shell_id=shell.id,
                pid=session.pid,
                source_layer="ui.web.terminal",
            )
        )
        # Direct response frame with terminal_id, so the frontend can
        # unambiguously match up multiple parallel spawn requests.
        ws = self._clients.get(session_id)
        if ws is not None:
            async with send_lock:
                await ws.send_json(
                    {
                        "type": "terminal.spawned",
                        "payload": {
                            "terminal_id": session.terminal_id,
                            "shell_id": shell.id,
                            "pid": session.pid,
                        },
                    }
                )

    async def _handle_terminal_input(self, payload: dict[str, Any]) -> None:
        terminal_id = str(payload.get("terminal_id", ""))
        data = str(payload.get("data", ""))
        if not terminal_id or not data:
            return
        if not self._pty.write(terminal_id, data):
            return
        # Audit log: maintain the line buffer, emit a command on \r/\n.
        buf = self._pty_input_buffers.get(terminal_id, "")
        for ch in data:
            if ch in ("\r", "\n"):
                line = buf.strip()
                if line:
                    await self.bus.publish(
                        TerminalCommandExecuted(
                            terminal_id=terminal_id,
                            shell_id=self._pty_shell_ids.get(terminal_id, ""),
                            command=line,
                            source_layer="ui.web.terminal.audit",
                        )
                    )
                buf = ""
            elif ch in ("\x7f", "\b"):
                # Backspace — remove the last character from the buffer
                buf = buf[:-1]
            elif ch >= " ":
                buf += ch
            # We ignore other control chars (Ctrl-C etc.) in the buffer.
        # Memory cap for extremely long pasted lines.
        if len(buf) > 4096:
            buf = buf[-4096:]
        self._pty_input_buffers[terminal_id] = buf

    def _handle_terminal_resize(self, payload: dict[str, Any]) -> None:
        terminal_id = str(payload.get("terminal_id", ""))
        cols = int(payload.get("cols", 0) or 0)
        rows = int(payload.get("rows", 0) or 0)
        if terminal_id and cols > 0 and rows > 0:
            self._pty.resize(terminal_id, cols, rows)

    def _handle_terminal_close(self, payload: dict[str, Any]) -> None:
        terminal_id = str(payload.get("terminal_id", ""))
        if terminal_id:
            self._pty.close(terminal_id)
