"""Loopback-only video QA with a generated track and an ephemeral HTTP station."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import av
from aiohttp import web
from aiortc import (
    RTCConfiguration,
    RTCPeerConnection,
    RTCRtpSender,
    RTCSessionDescription,
    VideoStreamTrack,
)
from PIL import Image

from Tools import capture, stability


class SyntheticVideo(VideoStreamTrack):
    async def recv(self):
        pts, time_base = await self.next_timestamp()
        frame = av.VideoFrame(128, 72, "yuv420p")
        for plane, level in zip(frame.planes, [30 + (pts // 3000 * 8) % 200, 128, 128]):
            plane.update(bytes([level]) * plane.buffer_size)
        frame.pts = pts
        frame.time_base = time_base
        return frame


class CaptureTests(unittest.IsolatedAsyncioTestCase):
    def test_only_local_http_and_assigned_ice_addresses(self):
        for address in (
            "http://example.test",
            "http://192.168.10.3:7820",
            "http://user@localhost",
            "http://localhost:9000/private",
            "ftp://localhost",
            "http://localhost?abc",
        ):
            with self.assertRaises(ValueError):
                capture.local_origin(address)
        self.assertEqual(
            capture.local_origin("http://localhost:7820"), "http://127.0.0.1:7820"
        )
        addresses = {"127.0.0.1"}
        remote = "candidate:x 1 udp 100 192.168.10.3 9999 typ host"
        local = "candidate:y 1 udp 100 127.0.0.1 9997 typ host"
        self.assertNotIn(
            remote, capture.local_offer(f"a={remote}\r\na={local}\r\n", addresses)
        )
        self.assertIsNone(capture.remote_candidate({"candidate": remote}, addresses))
        self.assertIsNone(
            capture.remote_candidate(
                {"candidate": local.replace("127.0.0.1", "peer.local")}, addresses
            )
        )
        self.assertIsNone(
            capture.remote_candidate(
                {"candidate": local.replace("host", "relay")}, addresses
            )
        )
        for message in (
            {"iceCandidate": {"candidate": local, "sdpMid": "2"}},
            {"candidate": {"candidate": local, "sdpMid": "2"}},
            {"candidate": local, "sdpMid": "2"},
        ):
            parsed = capture.remote_candidate(message, addresses)
            self.assertEqual((parsed.port, parsed.sdpMid), (9997, "2"))

    def test_stats_are_allowlisted_and_exclude_nested_data(self):
        result = capture.metrics(
            {
                "type": "stats",
                "fps": 45,
                "pins": [{"label": "PRIVATE"}],
                "secret": 2,
                "frame": 32,
                "name": "PRIVATE",
                "time": 16.3,
                "view": "PRIVATE",
                "ready": True,
                "map": 1,
                "ms": 24,
                "scene": 2.45,
                "speed": 0.5,
            }
        )
        self.assertEqual(
            result,
            {
                "fps": 45,
                "frame": 32,
                "time": 16.3,
                "ready": True,
                "map": 1,
                "ms": 24,
                "scene": 2.45,
                "speed": 0.5,
            },
        )

    async def test_websocket_redirect_never_receives_the_token(self):
        reached = []

        async def route(request):
            reached.append(request.path)
            if request.path == "/session":
                return web.json_response({"token": "PRIVATE_TOKEN"})
            if request.path == "/control":
                raise web.HTTPFound("/other")
            return web.Response(status=400)

        app = web.Application()
        app.router.add_get("/{path}", route)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        try:
            url = f"http://127.0.0.1:{runner.addresses[0][1]}"
            with tempfile.TemporaryDirectory() as temp:
                report = await capture.run(capture.parse(["--url", url, "--out", temp]))
                self.assertEqual(reached, ["/session", "/control"])
                self.assertEqual(report["error"], "redirect_blocked")
                self.assertNotIn("PRIVATE", json.dumps(report))
                self.assertEqual(report["decoded_frames"], 0)
        finally:
            await runner.cleanup()

    async def test_real_h264_negotiation_recording_timing_and_privacy(self):
        commands = []
        loopback = {"127.0.0.1"}
        received_pong = asyncio.Event()
        sender = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        sender.addTrack(SyntheticVideo())
        sender.getTransceivers()[0].setCodecPreferences(
            [
                codec
                for codec in RTCRtpSender.getCapabilities("video").codecs
                if codec.mimeType.lower() == "video/h264"
            ]
        )

        async def session(request):
            return web.json_response({"token": "PRIVATE_TOKEN"})

        async def control(request):
            self.assertEqual(request.query["token"], "PRIVATE_TOKEN")
            socket = web.WebSocketResponse()
            await socket.prepare(request)
            await socket.send_json(
                {"type": "stats", "fps": 30, "pins": ["PRIVATE_LABEL"], "view": "home"}
            )
            async for packet in socket:
                commands.append(packet.json())
                await socket.send_json({"type": "stats", "fps": 28, "ready": True})
            return socket

        async def screen(request):
            self.assertEqual(request.query["token"], "PRIVATE_TOKEN")
            socket = web.WebSocketResponse()
            await socket.prepare(request)
            await socket.send_json({"type": "config"})
            await socket.send_json({"type": "ping", "time": 123})
            await sender.setLocalDescription(await sender.createOffer())
            sdp, candidates = capture.split_answer(sender.localDescription.sdp)
            for candidate in candidates:
                await socket.send_json(
                    {"type": "iceCandidate", "iceCandidate": candidate}
                )
            await socket.send_json({"type": "offer", "sdp": sdp})
            async for packet in socket:
                msg = packet.json()
                if msg.get("type") == "answer":
                    self.assertIn("a=recvonly", msg["sdp"])
                    self.assertNotIn("VP8", msg["sdp"])
                    await sender.setRemoteDescription(
                        RTCSessionDescription(msg["sdp"], "answer")
                    )
                elif msg.get("type") == "iceCandidate":
                    await sender.addIceCandidate(
                        capture.remote_candidate(msg, loopback)
                    )
                elif msg == {"type": "pong", "time": 123}:
                    received_pong.set()
            return socket

        app = web.Application()
        app.add_routes(
            [
                web.get("/session", session),
                web.get("/screen", screen),
                web.get("/control", control),
            ]
        )
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        url = f"http://127.0.0.1:{runner.addresses[0][1]}"
        try:
            with tempfile.TemporaryDirectory() as temp:
                out = Path(temp)
                script = out / "commands.json"
                script.write_text(
                    json.dumps(
                        [
                            {
                                "time": 0.3,
                                "command": {"type": "view", "value": "PRIVATE_COMMAND"},
                            }
                        ]
                    )
                )
                args = [
                    "--url",
                    url,
                    "--duration",
                    "0.6",
                    "--out",
                    temp,
                    "--shot",
                    "0",
                    "0.25",
                    "--record",
                    "capture.mkv",
                    "--timeout",
                    "6",
                    "--commands",
                    str(script),
                    "--send",
                    '0.1:{"type":"pause","value":true}',
                ]
                with (
                    patch("aioice.ice.get_host_addresses", return_value=["127.0.0.1"]),
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    code = await asyncio.to_thread(capture.main, args)
                report = json.loads((out / "report.json").read_text(encoding="utf-8"))
                self.assertEqual(code, 0, report)
                self.assertEqual(report["webrtc"]["state"], "connected")
                self.assertGreater(report["webrtc"]["remote_candidates"], 0)
                self.assertNotIn("error", report, report)
                self.assertNotIn("PRIVATE", json.dumps(report))
                self.assertTrue(received_pong.is_set())
                self.assertGreaterEqual(report["decoded_frames"], 3)
                self.assertEqual(report["recorded_frames"], report["decoded_frames"])
                self.assertEqual(report["frame_size"], [128, 72])
                self.assertGreaterEqual(report["elapsed_s"], 0.6)
                self.assertGreater(report["inbound_rtp"]["packets"], 0)
                self.assertEqual(
                    commands,
                    [
                        {"type": "pause", "value": True},
                        {"type": "view", "value": "PRIVATE_COMMAND"},
                    ],
                )
                self.assertEqual(report["stats"][0]["view"], "home")
                self.assertEqual(len(report["shots"]), 2)
                for shot in report["shots"]:
                    self.assertGreaterEqual(shot["time_s"], shot["target_s"])
                    with Image.open(out / shot["file"]) as image:
                        self.assertEqual(image.size, (128, 72))
                with av.open(str(out / "capture.mkv")) as container:
                    frames = list(container.decode(video=0))
                    times = [frame.time for frame in frames]
                    for shot in report["shots"]:
                        with Image.open(out / shot["file"]) as image:
                            self.assertEqual(
                                image.tobytes(),
                                frames[shot["frame"]].to_image().tobytes(),
                            )
                self.assertEqual(len(times), report["decoded_frames"])
                self.assertEqual(times, sorted(set(times)))
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(stability.main([str(out / "capture.mkv")]), 0)
        finally:
            await sender.close()
            await runner.cleanup()
