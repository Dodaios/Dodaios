"""Capture actual decoded H.264 frames from the local Canopy station.

Example:
    python Tools/capture.py --out run1 --duration 10 --shot 0 2 6 --record clip.mkv

Times are seconds since the first decoded frame. Use repeated --send TIME:JSON
or --commands FILE with a JSON list of {"time": seconds, "command": object}.
Relative recording paths are resolved inside --out. Screenshots contain actual
scene pixels. The report excludes credentials, SDP, raw commands and text.
"""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import logging
import math
import os
import statistics
import sys
import time
from builtins import BaseExceptionGroup
from collections import deque
from contextlib import contextmanager
from concurrent.futures import Future, ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import aiohttp
import av
import ifaddr
from aioice import turn
from aiortc.jitterbuffer import JitterBuffer
from aiortc import rtcrtpreceiver
from aiortc import (
    RTCConfiguration,
    RTCIceCandidate,
    RTCPeerConnection,
    RTCRtpReceiver,
    RTCSessionDescription,
)
from aiortc.mediastreams import MediaStreamError
from aiortc.sdp import candidate_from_sdp


class CaptureError(Exception):
    """Only these fixed error codes may leave the capture process."""


@contextmanager
def decoder_for_capture(mode, report, tap=None, *, keep_device=False):
    """Choose one receiver for this isolated, single-peer QA process.

    aiortc currently has a module-level decoder factory. Scope the override
    strictly to this peer and restore the original after closing it. The
    shipped desktop player always uses its WebRTC implementation directly.
    """
    report["decoder"] = mode
    if mode == "default" and tap is None:
        yield
        return
    make = rtcrtpreceiver.get_decoder
    if mode == "cuda":
        from av.codec.hwaccel import HWAccel

        def hardware():
            if keep_device:
                try:
                    return HWAccel(
                        "cuda", allow_software_fallback=False, is_hw_owned=True
                    )
                except TypeError as exc:
                    raise CaptureError("device_frames_unsupported") from exc
            return HWAccel("cuda", allow_software_fallback=False)

        report["device_frames"] = keep_device
        try:
            probe = av.CodecContext.create("h264", "r", hwaccel=hardware())
            if not probe.is_hwaccel:
                raise CaptureError("cuda_decoder_unavailable")
            del probe
        except av.FFmpegError as exc:
            raise CaptureError("cuda_decoder_unavailable") from exc
    elif mode != "default":
        raise CaptureError("unknown_decoder")

    def create(params):
        instance = make(params)
        if params.name.casefold() == "h264":
            # Construct and release the codec on the receiver worker. Holding
            # a reference in the parent can block its teardown while the last
            # decoded frame is still being encoded on another thread.
            if mode == "cuda":
                instance.codec = av.CodecContext.create("h264", "r", hwaccel=hardware())
            report["decoder_engaged"] = True

            # The decoder can consume a damaged unit without emitting a
            # picture. Separate that from sender pacing and consumer delay.
            class Counted:
                def decode(self, incoming):
                    report["received_units"] = report.get("received_units", 0) + 1
                    frames = instance.decode(incoming)
                    report["output_pictures"] = report.get("output_pictures", 0) + len(
                        frames
                    )
                    if not frames:
                        report["empty_decodes"] = report.get("empty_decodes", 0) + 1
                    return frames

            measured = Counted()
            return tap.wrap(measured) if tap is not None else measured
        return instance

    rtcrtpreceiver.get_decoder = create
    try:
        yield
    finally:
        rtcrtpreceiver.get_decoder = make


def local_origin(value: str) -> str:
    url = urlsplit(value)
    if (
        url.scheme != "http"
        or url.hostname not in ("localhost", "127.0.0.1", "::1")
        or url.username is not None
        or url.password is not None
        or url.path not in ("", "/")
        or url.query
        or url.fragment
        or url.port == 0
    ):
        raise ValueError("A local HTTP origin is required")
    host = "[::1]" if url.hostname == "::1" else "127.0.0.1"
    return f"http://{host}:{url.port or 80}"


def local_addresses() -> set[str]:
    # The engine may advertise the workstation's own interface IP. Never use
    # another LAN host, a public peer, a DNS/mDNS name, a STUN server or TURN.
    addresses = {"127.0.0.1", "::1"}
    for adapter in ifaddr.get_adapters():
        for entry in adapter.ips:
            value = entry.ip if isinstance(entry.ip, str) else entry.ip[0]
            addresses.add(str(ipaddress.ip_address(value)))
    return addresses


def _candidate(value: str, addresses: set[str]) -> RTCIceCandidate | None:
    try:
        candidate = candidate_from_sdp(
            value.removeprefix("a=").removeprefix("candidate:")
        )
        if (
            candidate.protocol.lower() != "udp"
            or candidate.type != "host"
            or not 1 <= candidate.port <= 65535
            or str(ipaddress.ip_address(candidate.ip)) not in addresses
        ):
            return None
        return candidate
    except (ValueError, AssertionError, IndexError):
        return None  # Invalid ICE entries never reach the network stack.


def remote_candidate(message: dict, addresses: set[str]) -> RTCIceCandidate | None:
    payload = message.get("candidate", message.get("iceCandidate"))
    fields = payload if isinstance(payload, dict) else message
    raw = fields.get("candidate") if isinstance(payload, dict) else payload
    if not isinstance(raw, str) or not raw:
        return None
    candidate = _candidate(raw, addresses)
    if candidate is None:
        return None
    mid = fields.get("sdpMid", message.get("sdpMid"))
    index = fields.get(
        "sdpMLineIndex", fields.get("sdpMlineIndex", message.get("sdpMLineIndex"))
    )
    if mid is not None:
        candidate.sdpMid = str(mid)
    if index is not None:
        candidate.sdpMLineIndex = int(index)
    elif mid is None:
        candidate.sdpMLineIndex = 0
    return candidate


def local_offer(raw: str, addresses: set[str]) -> str:
    return (
        "\r\n".join(
            line
            for line in raw.splitlines()
            if not line.startswith("a=candidate:")
            or _candidate(line, addresses) is not None
        )
        + "\r\n"
    )


def split_answer(sdp: str) -> tuple[str, list[dict]]:
    """Use the browser's answer followed by individual ICE candidate messages."""
    rest, candidates = [], []
    mid = None
    index = -1
    for line in sdp.splitlines():
        if line.startswith("m="):
            mid = None
            index += 1
        if line.startswith("a=mid:"):
            mid = line[6:]
        if line.startswith("a=candidate:"):
            candidates.append(
                {"candidate": line[2:], "sdpMid": mid, "sdpMLineIndex": index}
            )
        elif line != "a=end-of-candidates":
            rest.append(line)
    return "\r\n".join(rest) + "\r\n", candidates


async def messages(socket: aiohttp.ClientWebSocketResponse):
    async for packet in socket:
        if packet.type not in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY):
            continue
        if packet.data in ("ping", b"ping"):
            await socket.send_str("pong")
            continue
        try:
            message = json.loads(packet.data)
        except (ValueError, TypeError):
            continue  # Non-JSON notifications do not carry video or telemetry.
        if not isinstance(message, dict):
            continue
        if message.get("type") == "ping":
            echo = {
                key: message[key]
                for key in ("time", "timestamp", "id")
                if key in message
            }
            await socket.send_json({"type": "pong", **echo})
        else:
            yield message
    raise CaptureError("socket_closed")


async def signal(socket, peer: RTCPeerConnection, diagnostics: dict) -> None:
    addresses = local_addresses()
    pending = []
    async for message in messages(socket):
        kind = message.get("type")
        if kind == "offer":
            diagnostics["offers"] += 1
            offer = message.get("sdp") or message.get("offer")
            if isinstance(offer, dict):
                offer = offer.get("sdp")
            if not isinstance(offer, str) or "h264/90000" not in offer.lower():
                raise CaptureError("missing_h264")
            accepted = local_offer(offer, addresses)
            diagnostics["remote_candidates"] += accepted.count("a=candidate:")
            await peer.setRemoteDescription(RTCSessionDescription(accepted, "offer"))
            for transceiver in peer.getTransceivers():
                transceiver.direction = (
                    "recvonly" if transceiver.kind == "video" else "inactive"
                )
            for candidate in pending:
                await peer.addIceCandidate(candidate)
            pending.clear()
            await peer.setLocalDescription(await peer.createAnswer())
            sdp, candidates = split_answer(peer.localDescription.sdp)
            if "h264/90000" not in sdp.lower():
                raise CaptureError("h264_not_negotiated")
            await socket.send_json({"type": "answer", "sdp": sdp})
            diagnostics["answers"] += 1
            for candidate in candidates:
                await socket.send_json({"type": "iceCandidate", "candidate": candidate})
        elif kind in ("iceCandidate", "candidate", "icecandidate"):
            candidate = remote_candidate(message, addresses)
            if candidate is None:
                continue
            diagnostics["remote_candidates"] += 1
            if peer.remoteDescription is None:
                pending.append(candidate)
            else:
                await peer.addIceCandidate(candidate)
        elif kind in ("disconnect", "error"):
            raise CaptureError("stream_unavailable")


# Only numeric counters, readiness and known camera modes leave the socket.
_METRICS = {
    "fps",
    "target",
    "framems",
    "frametimems",
    "gpums",
    "cpums",
    "gamems",
    "renderms",
    "drawcalls",
    "triangles",
    "volumes",
    "progress",
    "load",
    "vertices",
    "instances",
    "actors",
    "meshes",
    "width",
    "height",
    "rttms",
    "latencyms",
    "bitrate",
    "bitratekbps",
    "vrammb",
    "rammb",
    "memorymb",
    "threads",
    "agents",
    "workstations",
    "map",
    "speed",
    "time",
    "ms",
    "frame",
    "scene",
    "selected",
}


def metrics(message: dict) -> dict[str, Any]:
    source = message.get("stats") or message.get("data") or message
    if not isinstance(source, dict):
        return {}
    clean = {
        key: value
        for key, value in source.items()
        if key.replace("_", "").lower() in _METRICS
        and type(value) in (int, float)
        and abs(value) < 1e15
    }
    for flag in ("ready", "paused", "drift", "cycle"):
        if isinstance(source.get(flag), bool):
            clean[flag] = source[flag]
    if source.get("view") in (
        "home",
        "model",
        "campus",
        "overview",
        "seat",
        "orbit",
        "print",
        "map",
        "ride",
        "walk",
        "code",
        "face",
        "hands",
        "trio",
        "tools",
        "files",
        "tram",
        "ferry",
        "neighbors",
        "grove",
        "bay0",
        "bay1",
        "bay2",
        "output",
        "plotter",
        "proofing",
        "team",
        "edition",
        "nozzle",
        "free",
        "history",
        "atrium",
        "line",
        "library",
        "garden",
        "studio",
        "review",
    ):
        clean["view"] = source["view"]
    return clean


async def telemetry(socket, report: dict, first: asyncio.Future) -> None:
    async for message in messages(socket):
        if message.get("type") == "stats":
            values = metrics(message)
            if values:
                elapsed = (
                    round(time.perf_counter() - first.result(), 4)
                    if first.done()
                    else None
                )
                report["stats"].append({"time_s": elapsed, **values})


async def send_commands(
    socket, commands: list, report: dict, first: asyncio.Future
) -> None:
    start = await asyncio.shield(first)
    for when, command in commands:
        await asyncio.sleep(max(0.0, start + when - time.perf_counter()))
        await socket.send_json(command)
        report["commands_sent_s"].append(round(time.perf_counter() - start, 4))


class FrameWriter:
    """Preserve frame order without encoding pictures on the signaling loop."""

    def __init__(self, path: Path | None, *, passthrough=False):
        self.path = path
        self.tap = self.remux = None
        self.transfer = None
        self.encoded: deque[Future] = deque()
        if passthrough and path is not None:
            if __package__:
                from .h264_copy import AccessUnits, StreamCopy
            else:
                from h264_copy import AccessUnits, StreamCopy
            self.tap = AccessUnits()
            self.remux = StreamCopy(path)
            self.transfer = ThreadPoolExecutor(max_workers=1)
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.pending: deque[Future] = deque()
        self.container = None
        self.stream = None
        self.file = None
        self.last_pts = -1
        self.recorded = 0

    def submit(
        self, frame: av.VideoFrame, timestamp: float, images: list[Path]
    ) -> None:
        if not self.path and not images:
            return
        while self.pending and self.pending[0].done():
            self.pending.popleft().result()
        # Abort on encoder overload rather than silently dropping decoded
        # frames, consuming unbounded RAM or inventing a smooth recording.
        if len(self.pending) >= 40:
            raise CaptureError("encoder_overloaded")
        if self.remux:
            # A large still must not block the order-preserving packet path.
            while self.encoded and self.encoded[0].done():
                self.encoded.popleft().result()
            if len(self.encoded) >= 180:
                raise CaptureError("copy_overloaded")
            try:
                unit = self.tap.take(frame)
            except ValueError:
                raise CaptureError("copy_unmatched_timestamp") from None
            self.encoded.append(self.transfer.submit(self.remux.write, unit))
            if not images:
                return
        self.pending.append(self.pool.submit(self._write, frame, timestamp, images))

    def _write(
        self, frame: av.VideoFrame, timestamp: float, images: list[Path]
    ) -> None:
        if images:
            image = frame.to_image()
            if self.path is None or self.remux:
                # PNG compression can take longer than the remaining stream.
                # Release any frame-backed decoder buffers before it starts.
                del frame
            for path in images:
                with path.open("xb") as dest:
                    image.save(dest, format="PNG", compress_level=2)
        if self.path is None or self.remux:
            return
        if self.container is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.file = self.path.open("xb")
            fmt = "matroska" if self.path.suffix.lower() == ".mkv" else "mp4"
            self.container = av.open(self.file, mode="w", format=fmt)
            self.stream = self.container.add_stream("libx264", rate=60)
            self.stream.width, self.stream.height = frame.width, frame.height
            self.stream.pix_fmt = "yuv420p"
            self.stream.codec_context.time_base = Fraction(1, 90000)
            self.stream.options = {
                "crf": "0",
                "preset": "ultrafast",
                "tune": "zerolatency",
            }
        if (self.stream.width, self.stream.height) != (frame.width, frame.height):
            raise CaptureError("recording_size_changed")
        frame.pts = self.last_pts = max(self.last_pts + 90, round(timestamp * 90000))
        frame.time_base = Fraction(1, 90000)
        for packet in self.stream.encode(frame):
            self.container.mux(packet)
        self.recorded += 1

    def close(self) -> None:
        self.pool.shutdown(wait=True)
        if self.remux:
            self.transfer.shutdown(wait=True)
            try:
                try:
                    for future in self.encoded:
                        future.result()
                finally:
                    self.remux.close()
            finally:
                self.recorded = self.remux.frames
        try:
            for future in self.pending:
                future.result()
            if self.stream is not None:
                for packet in self.stream.encode(None):
                    self.container.mux(packet)
        finally:
            try:
                if self.container is not None:
                    self.container.close()
            finally:
                if self.file is not None:
                    self.file.close()


async def _frames(args, track, first, writer, report, connected):
    try:
        async with asyncio.timeout(args.timeout):
            video = await track
            frame = await video.recv()
    except TimeoutError as exc:
        raise CaptureError("first_frame_timeout") from exc
    start = time.perf_counter()
    first.set_result(start)
    report["first_frame_s"] = round(start - connected, 4)
    report["frame_size"] = [frame.width, frame.height]
    initial_pts = frame.time
    elapsed = previous = 0.0
    lag_max = 0.0
    intervals = []
    timeline = getattr(args, "timeline", None)
    shots = deque(enumerate(args.shot, 1))
    while True:
        index = report["decoded_frames"]
        if index:
            intervals.append((elapsed - previous) * 1000)
        report["decoded_frames"] += 1
        report["elapsed_s"] = round(elapsed, 6)
        media = (
            frame.time - initial_pts
            if frame.time is not None and initial_pts is not None
            else elapsed
        )
        images = []
        lag = elapsed - media
        lag_max = max(lag_max, lag)
        position = timeline(elapsed) if timeline is not None else elapsed
        while shots and position >= shots[0][1]:
            number, target = shots.popleft()
            name = f"shot-{number:03d}.png"
            images.append(args.out / name)
            report["shots"].append(
                {
                    "file": name,
                    "frame": index,
                    "target_s": target,
                    "time_s": round(elapsed, 5),
                    "media_s": round(media, 5),
                    "width": frame.width,
                    "height": frame.height,
                }
            )
        writer.submit(frame, media, images)
        if writer.remux:
            # Use the presentation clock for offline frame selection. The
            # receiver clock includes scheduling delays and may drift.
            report["media_elapsed_s"] = round(media, 6)
        if position >= args.duration:
            break
        previous = elapsed
        try:
            frame = await asyncio.wait_for(video.recv(), timeout=args.stall_timeout)
        except TimeoutError as exc:
            raise CaptureError("video_stalled") from exc
        elapsed = time.perf_counter() - start
    if intervals:
        report["decoded_fps"] = round(len(intervals) / elapsed, 3)
        report["media_fps"] = round(len(intervals) / media, 3) if media > 0 else None
        # Relative clock drift, not end-to-end video latency. Large positive
        # growth reveals a receiver falling behind an otherwise healthy game.
        report["receiver_clock_ms"] = {
            "end": round(1000 * lag, 2),
            "max": round(1000 * lag_max, 2),
        }
        report["interval_ms"] = {
            "median": round(statistics.median(intervals), 3),
            "p95": round(sorted(intervals)[math.ceil(0.95 * len(intervals)) - 1], 3),
            "max": round(max(intervals), 3),
        }


async def _seek_points(receiver, first, period, report):
    """Request periodic random access pictures for the isolated camera reel."""
    send_pli = getattr(receiver, "_send_rtcp_pli", None)
    if send_pli is None:
        return
    await asyncio.shield(first)
    while True:
        await asyncio.sleep(period)
        sources = receiver.getSynchronizationSources()
        if len(sources) == 1:
            await send_pli(sources[0].source)
            report["keyframe_requests"] = report.get("keyframe_requests", 0) + 1


async def _run_peer(args, screen, control, writer, report, connected):
    # Keyframes from the local hardware encoder routinely exceed 128 RTP packets.
    peer = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    diagnostics = report["webrtc"] = {
        "state": "new",
        "offers": 0,
        "answers": 0,
        "remote_candidates": 0,
    }

    @peer.on("connectionstatechange")
    def on_connection_state():
        if peer.connectionState != "closed":
            diagnostics["state"] = peer.connectionState

    track = asyncio.get_running_loop().create_future()
    first = asyncio.get_running_loop().create_future()
    receiver = peer.addTransceiver("video", direction="recvonly")
    if hasattr(receiver.receiver, "_RTCRtpReceiver__jitter_buffer"):
        receiver.receiver._RTCRtpReceiver__jitter_buffer = JitterBuffer(
            capacity=4096, is_video=True
        )
    receiver.setCodecPreferences(
        [
            codec
            for codec in RTCRtpReceiver.getCapabilities("video").codecs
            if codec.mimeType.lower() == "video/h264"
        ]
    )

    @peer.on("track")
    def on_track(remote):
        if remote.kind == "video" and not track.done():
            track.set_result(remote)

    try:
        async with asyncio.TaskGroup() as group:
            signaling = group.create_task(signal(screen, peer, diagnostics))
            stats = group.create_task(telemetry(control, report, first))
            director = getattr(args, "director", send_commands)
            commands = group.create_task(
                director(control, args.commands, report, first)
            )
            points = None
            if getattr(args, "reel_seek_points", False):
                points = group.create_task(
                    _seek_points(receiver.receiver, first, 5.0, report)
                )
            await _frames(args, track, first, writer, report, connected)
            if points is not None:
                points.cancel()
            await commands
            signaling.cancel()
            stats.cancel()
        for row in (await peer.getStats()).values():
            if row.type == "transport" and row.bytesReceived > 0:
                # This player negotiates one video-only transport, including RTCP.
                report["transport"] = {
                    "bytes_received": row.bytesReceived,
                    "mbit_s": round(
                        row.bytesReceived * 8 / max(1, report["elapsed_s"]) / 1e6, 3
                    ),
                }
            if row.type == "inbound-rtp" and row.kind == "video":
                report["inbound_rtp"] = {
                    "packets": row.packetsReceived,
                    "lost": row.packetsLost,
                    "jitter_ms": round(row.jitter / 90, 3),
                }
    finally:
        # Unregister the receiver with the native sender before draining
        # the decoder. A 4K feed can otherwise continue to enqueue frames
        # while the ICE and RTCP tasks wait for each other to shut down.
        try:
            async with asyncio.timeout(14):
                await screen.close()
                await peer.close()
        except TimeoutError:
            raise CaptureError("peer_shutdown_timeout") from None


async def _reject_redirect(*_):
    raise CaptureError("redirect_blocked")


async def capture(args, report):
    connected = time.perf_counter()
    trace = aiohttp.TraceConfig()
    trace.on_request_redirect.append(_reject_redirect)
    writer = FrameWriter(args.record, passthrough=args.copy_stream)
    if writer.remux:
        report["recording"] = "received_h264"
    try:
        async with aiohttp.ClientSession(
            trace_configs=[trace],
            trust_env=False,
            cookie_jar=aiohttp.DummyCookieJar(),
            timeout=aiohttp.ClientTimeout(total=args.timeout),
        ) as client:
            async with client.get(
                args.url + "/session",
                allow_redirects=False,
                headers={"Origin": args.url},
            ) as response:
                if response.status != 200:
                    raise CaptureError("session_unavailable")
                session = await response.json()
                token = session.get("token")
                if not isinstance(token, str) or not token:
                    raise CaptureError("missing_token")
            options = {"params": {"token": token}, "origin": args.url}
            ws = args.url.replace("http://", "ws://", 1)
            async with (
                client.ws_connect(ws + "/control", **options) as control,
                client.ws_connect(ws + "/screen", **options) as screen,
            ):
                keep_device = (
                    getattr(args, "device_frames", False)
                    and not args.shot
                    and (not args.record or bool(writer.remux))
                )
                with decoder_for_capture(
                    args.decoder, report, writer.tap, keep_device=keep_device
                ):
                    # Preserve local bursts if the receiving process is
                    # descheduled during a long 4K stream copy.
                    previous_size = turn.UDP_SOCKET_BUFFER_SIZE
                    turn.UDP_SOCKET_BUFFER_SIZE = (
                        (32 if writer.remux else 8) * 1024 * 1024
                    )
                    try:
                        await _run_peer(
                            args, screen, control, writer, report, connected
                        )
                    finally:
                        turn.UDP_SOCKET_BUFFER_SIZE = previous_size
    finally:
        await asyncio.to_thread(writer.close)
        report["recorded_frames"] = writer.recorded
        report["wall_s"] = round(time.perf_counter() - connected, 4)


def _schedule(payload: Any) -> tuple[float, dict]:
    if isinstance(payload, str):
        time_text, _, command = payload.partition(":")
        when, body = float(time_text), json.loads(command)
    elif isinstance(payload, dict):
        when, body = payload["time"], payload["command"]
    else:
        when, body = payload
    if type(when) not in (int, float) or not math.isfinite(when) or when < 0:
        raise ValueError("Invalid command time")
    if not isinstance(body, dict) or not isinstance(body.get("type"), str):
        raise ValueError("Command must be a typed object")
    json.dumps(body, allow_nan=False)
    return float(when), body


def parse(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--url", default="http://127.0.0.1:7820")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--duration", type=float)
    parser.add_argument(
        "--timeout", type=float, default=60, help="Seconds to wait for first video"
    )
    parser.add_argument("--stall-timeout", type=float, default=10)
    parser.add_argument(
        "--decoder",
        choices=("default", "cuda"),
        default=os.environ.get("CANOPY_QA_DECODER", "default"),
        help="Decoder used by the local QA receiver (CANOPY_QA_DECODER)",
    )
    parser.add_argument(
        "--device-frames",
        action="store_true",
        default=os.environ.get("CANOPY_QA_DEVICE_FRAMES") == "1",
        help="Retain decoded CUDA frames on device during measurement and stream copy",
    )
    parser.add_argument("--shot", type=float, nargs="+", action="extend", default=[])
    parser.add_argument("--record", type=Path, help="Lossless .mkv or .mp4 recording")
    parser.add_argument(
        "--copy-stream",
        action="store_true",
        default=os.environ.get("CANOPY_QA_COPY") == "1",
        help="Copy original H.264 access units for the native low-delay stream",
    )
    parser.add_argument("--send", action="append", default=[], metavar="TIME:JSON")
    parser.add_argument("--commands", type=Path)
    args = parser.parse_args(argv)
    try:
        args.url = local_origin(args.url)
        inputs = [p for p in (args.commands, args.record, args.out) if p]
        if any(str(path).startswith(("\\\\", "//")) for path in inputs):
            raise ValueError("Local files only")
        events = (
            json.loads(args.commands.read_text(encoding="utf-8-sig"))
            if args.commands
            else []
        )
        if not isinstance(events, list):
            raise ValueError("Expected a schedule list")
        args.commands = sorted(
            (_schedule(e) for e in events + args.send), key=lambda row: row[0]
        )
    except (ValueError, KeyError, TypeError, OSError, OverflowError):
        parser.error(
            "Use a local origin, local files and a valid time-coded command list"
        )
    args.shot.sort()
    last = max([0, *args.shot, *(t for t, _ in args.commands)])
    if args.duration is None:
        args.duration = max(10, last + 1)
    if (
        any(
            not math.isfinite(v) or v <= 0
            for v in (args.timeout, args.stall_timeout, args.duration)
        )
        or any(not math.isfinite(t) or t < 0 for t in args.shot)
        or last > args.duration
    ):
        parser.error(
            "All events must be within the capture duration and all timeouts positive"
        )
    if args.record:
        if args.record.suffix.lower() not in (".mkv", ".mp4"):
            parser.error("Use an .mkv or .mp4 recording")
        if not args.record.is_absolute():
            args.record = args.out / args.record
    return args


def _failure(exc: BaseException) -> str:
    if isinstance(exc, BaseExceptionGroup):
        return _failure(exc.exceptions[0])
    if isinstance(exc, CaptureError):
        return str(exc)
    if isinstance(exc, MediaStreamError):
        return "video_ended"
    if isinstance(exc, aiohttp.ClientError):
        return "connection_failed"
    if isinstance(exc, av.error.FFmpegError):
        return "encoding_failed"
    if isinstance(exc, OSError):
        return "io_error"
    return "capture_failed"


async def run(args) -> dict:
    report = {
        "schema": 1,
        "codec": "H264",
        "decoded_frames": 0,
        "elapsed_s": 0,
        "duration_s": args.duration,
        "shots": [],
        "stats": [],
        "commands_sent_s": [],
    }
    try:
        await capture(args, report)
    except Exception as exc:
        # Network exceptions can contain session tokens. Never serialize them.
        report["error"] = _failure(exc)
    return report


def main(argv=None):
    args = parse(argv)
    for name in ("aioice", "aiortc"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    try:
        args.out.mkdir(parents=True, exist_ok=True)
        with (args.out / "report.json").open("x", encoding="utf-8") as file:
            report = asyncio.run(run(args))
            json.dump(report, file, indent=2, allow_nan=False)
            file.write("\n")
    except OSError:
        print(
            "Use a writable output directory with no existing report.", file=sys.stderr
        )
        return 2
    print(json.dumps({key: value for key, value in report.items() if key != "stats"}))
    return 1 if "error" in report else 0


if __name__ == "__main__":
    raise SystemExit(main())
