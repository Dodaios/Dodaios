"""Loopback HTTP, WebSocket and UDP contracts using a disposable Canopy station.

No installed launcher, renderer, desktop or personal database is used. Even the
verified test executable is inert bytes, and process creation is intercepted.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from aiohttp import WSMsgType, WSServerHandshakeError
from aiohttp.test_utils import TestClient as LocalClient, TestServer as LocalServer

from station import process, server
from station.installer import EXECUTABLES, host_target, machine_type
from Tests.test_native_runtime import make_cook
from Tools.bundle import build_package


class ReceiverDisconnectTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_final_windows_socket_reset_is_classified_as_a_close(self):
        loop = asyncio.get_running_loop()
        original = loop.get_exception_handler()
        self.addCleanup(loop.set_exception_handler, original)
        forwarded = []

        def upstream(current, context):
            forwarded.append((current, context))

        loop.set_exception_handler(upstream)
        closing = "Exception in callback _ProactorBasePipeTransport._call_connection_lost(None)"
        reset = ConnectionResetError("peer closed")
        reset.winerror = 10054
        unrelated = ConnectionResetError("unrelated")
        unrelated.winerror = 10053
        different = OSError("different")
        different.winerror = 10054
        cases = [
            {"message": "Exception in callback _read_ready()", "exception": reset},
            {"message": closing, "exception": unrelated},
            {"message": closing, "exception": different},
            {"message": closing},
            {"exception": reset},
        ]
        with server.receiver_disconnects(loop):
            with self.assertLogs("canopy", level="INFO") as messages:
                loop.call_exception_handler({"message": closing, "exception": reset})
            self.assertIn("socket closed by peer", messages.output[0])
            self.assertEqual(forwarded, [])
            for case in cases:
                loop.call_exception_handler(case)
        self.assertEqual(forwarded, [(loop, case) for case in cases])
        self.assertIs(loop.get_exception_handler(), upstream)

    async def test_default_handler_survives_failed_station_startup(self):
        loop = asyncio.get_running_loop()
        self.addCleanup(loop.set_exception_handler, loop.get_exception_handler())
        loop.set_exception_handler(None)
        item = {"message": "Startup failed", "exception": OSError("unavailable")}
        with patch.object(loop, "default_exception_handler") as fallback:
            with self.assertRaises(RuntimeError):
                with server.receiver_disconnects(loop):
                    loop.call_exception_handler(item)
                    raise RuntimeError("Closing")
            fallback.assert_called_once_with(item)
        self.assertIsNone(loop.get_exception_handler())


class OptionsTests(unittest.TestCase):
    def test_validate_port_idle_quality_and_exclusive_staging_paths(self):
        for port in (1024, 7820, 65535):
            self.assertEqual(server.options(["--port", str(port)]).port, port)
        for arguments in (
            ["--port", "0"],
            ["--port", "1023"],
            ["--port", "65536"],
            ["--port", "three"],
            ["--idle", "0"],
            ["--idle", "901"],
            ["--quality", "unsupported"],
            ["--editor", "editor.exe", "--game", "game.exe"],
        ):
            with (
                self.subTest(arguments=arguments),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                with self.assertRaises(SystemExit) as failure:
                    server.options(arguments)
                self.assertEqual(failure.exception.code, 2)

    def test_workspace_selection_is_explicit_absolute_bounded_and_local(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            marker = root / "workspaces.json"
            project = root / "Source"
            self.assertEqual(server.allowed_roots(root), [])
            items = [
                None,
                "relative",
                str(project / ".." / "outside"),
                "//host/share",
                r"\\host\share",
                str(project),
            ]
            marker.write_text(json.dumps(items), encoding="utf-8-sig")
            self.assertEqual(server.allowed_roots(root), [project])
            marker.write_text(
                json.dumps([str(root / str(i)) for i in range(12)]), encoding="utf-8"
            )
            self.assertEqual(len(server.allowed_roots(root)), 8)
            marker.write_text(json.dumps({"path": str(project)}), encoding="utf-8")
            self.assertEqual(server.allowed_roots(root), [])
            marker.write_text("x" * 8193, encoding="utf-8")
            self.assertEqual(server.allowed_roots(root), [])
            marker.write_text("invalid json", encoding="utf-8")
            with self.assertLogs("canopy", level="WARNING"):
                self.assertEqual(server.allowed_roots(root), [])


class Renderer:
    """A process-shaped receipt, with no executable or operating system handle."""

    def __init__(self, number, command):
        self.pid = number
        self.command = command
        self.returncode = None

    async def wait(self):
        if self.returncode is None:
            self.returncode = 0
        return self.returncode

    def terminate(self):
        self.returncode = -1


async def eventually(predicate):
    async with asyncio.timeout(4):
        while not predicate():
            await asyncio.sleep(0.01)


async def receive(ws, kind, predicate=None):
    """The control connection can publish status and animation samples at any time."""
    async with asyncio.timeout(4):
        while True:
            packet = await ws.receive()
            if packet.type != WSMsgType.TEXT:
                raise AssertionError(f"Local socket closed while waiting for {kind}")
            value = packet.json()
            if value["type"] == kind and (predicate is None or predicate(value)):
                return value


class StationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.base = self.root / "Canopy"
        self.data = self.root / "Client" / "data"
        self.data.mkdir(parents=True)
        portal = self.root / "Portal"
        portal.mkdir()
        (portal / "index.html").write_bytes(b"<title>Local fixture</title>")
        (portal / "audio.js").write_bytes(b"export const fixture = true")
        (portal / "hidden.txt").write_bytes(b"PRIVATE")
        (portal / "words.json").write_text(
            json.dumps({"en": {"desk": "desk"}, "de": {"desk": "table"}}),
            encoding="utf-8",
        )
        self.target = host_target()
        self.assertIn(self.target, EXECUTABLES)
        source, scene, _ = make_cook(
            self.root / "Package", self.target, machine=machine_type()
        )
        build_package(
            source, scene, self.base / "Station", "1.0.0-test", target=self.target
        )
        self.renderers = []

        async def fake_start(*command, **kwargs):
            self.assertEqual(
                Path(command[0]), self.base / "Runtime" / EXECUTABLES[self.target][0]
            )
            self.assertTrue(Path(kwargs["cwd"]).is_relative_to(self.base))
            item = Renderer(700 + len(self.renderers), command)
            self.renderers.append(item)
            return item

        for hook in (
            patch.object(server, "ROOT", self.root),
            patch.object(
                server.webbrowser,
                "open",
                side_effect=AssertionError("unexpected desktop launch"),
            ),
            patch.object(asyncio, "create_subprocess_exec", new=fake_start),
            patch.object(process, "prefer_graphics", return_value=True),
        ):
            hook.start()
            self.addCleanup(hook.stop)
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(listener.close)
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        args = server.options(
            [
                "--base",
                str(self.base),
                "--data",
                str(self.data),
                "--port",
                str(port),
                "--no-open",
            ]
        )
        self.station = server.Station(args)
        self.origin = f"http://127.0.0.1:{port}"
        self.host = f"http://localhost:{port}"
        local = LocalServer(
            self.station.app(),
            host="127.0.0.1",
            port=port,
            socket_factory=lambda *_: listener,
        )
        self.client = LocalClient(local, trust_env=False)
        # A cancelled observation can still be closing SQLite in a worker.
        # Drain this test's private executor after the client but before
        # releasing the temporary directory on Windows.
        self.addAsyncCleanup(asyncio.get_running_loop().shutdown_default_executor)
        self.addAsyncCleanup(self.client.close)
        await self.client.start_server()
        session = await self.client.get("/session", headers={"Origin": self.origin})
        self.assertEqual(session.status, 200)
        self.initial = await session.json()
        self.token = self.initial.pop("token")
        self.headers = {"Origin": self.origin, "X-Canopy-Session": self.token}

    async def post(self, path, **kwargs):
        return await self.client.post(path, headers=self.headers, **kwargs)

    async def manage(self, action):
        response = await self.post("/manage/" + action)
        self.assertEqual(response.status, 202)
        self.assertTrue((await response.json())["ok"])
        await asyncio.wait_for(self.station.action, timeout=5)

    async def install(self):
        await self.manage("install")
        self.assertTrue(self.station.game.installer.installed)

    async def viewer(self, zone=0, profile=""):
        ws = await self.client.ws_connect(
            "/screen",
            origin=self.origin,
            params={"token": self.token, "map": str(zone), "profile": profile},
        )
        packet = await ws.receive_json(timeout=4)
        self.assertEqual(packet["type"], "config")
        self.assertEqual(packet["peerConnectionOptions"]["iceServers"], [])
        if self.station.load is not None:
            await asyncio.wait_for(self.station.load, timeout=5)
        return ws

    async def controller(self):
        ws = await self.client.ws_connect(
            "/control", origin=self.origin, params={"token": self.token}
        )
        self.assertEqual((await ws.receive_json(timeout=4))["type"], "status")
        return ws

    async def engine(self, kind="endpointId"):
        ws = await self.client.ws_connect("/engine/" + self.station.bus.nonce)
        self.assertEqual((await ws.receive_json(timeout=4))["type"], "identify")
        cfg = await ws.receive_json(timeout=4)
        self.assertEqual(cfg["type"], "config")
        self.assertEqual(cfg["peerConnectionOptions"]["iceServers"], [])
        await ws.send_json({"type": kind, "id": "Canopy"})
        self.assertEqual(
            await ws.receive_json(timeout=4),
            {"type": "endpointIdConfirm", "committedId": "Canopy"},
        )
        return ws

    async def reject_ws(self, path, status, **kwargs):
        with self.assertRaises(WSServerHandshakeError) as error:
            await self.client.ws_connect(path, **kwargs)
        self.assertEqual(error.exception.status, status)

    async def test_ephemeral_preview_can_identify_but_not_control_the_station(self):
        for port in (1024, 51443, 65535):
            origin = f"http://127.0.0.1:{port}"
            headers = {"Origin": origin}
            probe = await self.client.get("/join-ready", headers=headers)
            self.assertEqual(probe.status, 200)
            self.assertEqual(probe.headers["Access-Control-Allow-Origin"], origin)
            self.assertNotIn("Access-Control-Allow-Credentials", probe.headers)
            self.assertEqual(
                await probe.json(),
                {"app": "dodaios-canopy", "version": "1.0.0-test", "installed": False},
            )
            for path in ("/ready", "/session", "/control", "/", "/screen"):
                self.assertEqual((await self.client.get(path, headers=headers)).status, 403)
        for origin in (
            "", "null", "http://127.0.0.1:1023", "http://127.0.0.1:65536",
            "http://127.0.0.1:5173",
            "http://127.0.0.1:01234", "http://127.0.0.1:5173.evil.invalid",
            "http://localhost:62011", "https://127.0.0.1:62011", "http://192.168.1.1:58001",
        ):
            probe = await self.client.get("/join-ready", headers={"Origin": origin})
            self.assertEqual(probe.status, 403)
            self.assertNotIn("Access-Control-Allow-Origin", probe.headers)
        self.assertFalse(self.renderers)

    async def test_ready_is_the_only_cross_origin_data_projection(self):
        for origin in ("http://127.0.0.1:47821", "http://localhost:5173", self.origin):
            response = await self.client.get("/ready", headers={"Origin": origin})
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["Access-Control-Allow-Origin"], origin)
            self.assertIn("Origin", response.headers["Vary"])
            self.assertNotIn("Access-Control-Allow-Credentials", response.headers)
            self.assertEqual(
                await response.json(),
                {"app": "dodaios-canopy", "version": "1.0.0-test", "installed": False},
            )
        for path in ("/ready", "/", "/session"):
            response = await self.client.get(
                path, headers={"Origin": "http://untrusted.invalid"}
            )
            self.assertEqual(response.status, 403)
        for headers in (
            {"Origin": "http://127.0.0.1:47821"},
            {"Origin": self.host},
            {"Sec-Fetch-Site": "cross-site"},
            {"Sec-Fetch-Site": "same-site"},
            {"Host": "example.invalid"},
            {"Host": "127.0.0.1:1"},
        ):
            response = await self.client.get("/session", headers=headers)
            self.assertEqual(response.status, 403)
        self.assertNotIn("PRIVATE", json.dumps(self.initial))
        self.assertFalse(self.initial["installed"])
        self.assertFalse(self.renderers)

    async def test_portal_assets_and_frame_policy_only_allow_listed_files(self):
        response = await self.client.get(
            "/?lang=en", headers={"Origin": "http://127.0.0.1:47821"}
        )
        self.assertEqual(response.status, 200)
        self.assertEqual(await response.text(), "<title>Local fixture</title>")
        self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        csp = response.headers["Content-Security-Policy"]
        self.assertIn("frame-ancestors 'self'", csp)
        self.assertIn("http://127.0.0.1:47821", csp)
        self.assertNotIn("*", csp)
        self.assertIn("camera=()", response.headers["Permissions-Policy"])
        self.assertNotIn("Access-Control-Allow-Origin", response.headers)
        script = await self.client.get("/audio.js")
        self.assertEqual(script.content_type, "text/javascript")
        self.assertEqual(response.content_type, "text/html")
        self.assertEqual(
            (await self.client.get("/words.json")).content_type, "application/json"
        )
        sheet = self.root / "Portal" / "canopy.css"
        sheet.write_text("body { color: white; }", encoding="utf-8")
        self.assertEqual(
            (await self.client.get("/canopy.css")).content_type, "text/css"
        )
        for path in (
            "/hidden.txt",
            "/unlisted.html",
            "/canopy.js",
            "/Station/package.json",
        ):
            response = await self.client.get(path, headers=self.headers)
            self.assertEqual(response.status, 404)
            self.assertNotIn("PRIVATE", await response.text())

    async def test_loading_artwork_is_a_single_pinned_local_jpeg(self):
        portal = self.root / "Portal"
        art = (Path(__file__).parents[1] / "Portal/redwood.jpg").read_bytes()
        self.assertTrue(art.startswith(b"\xff\xd8\xff"))
        self.assertLessEqual(len(art), 1024 * 1024)
        (portal / "redwood.jpg").write_bytes(art)
        (portal / "private.jpg").write_bytes(b"private")
        response = await self.client.get("/redwood.jpg")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.content_type, "image/jpeg")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")
        self.assertIn("img-src 'self'", response.headers["Content-Security-Policy"])
        self.assertNotIn("Access-Control-Allow-Origin", response.headers)
        self.assertEqual(await response.read(), art)
        self.assertEqual((await self.client.get("/private.jpg", headers=self.headers)).status, 404)
        denied = await self.client.get("/redwood.jpg", headers={"Origin": "https://invalid.example"})
        self.assertEqual(denied.status, 403)

    async def test_session_token_is_required_for_operations_and_sockets(self):
        for headers in (
            {},
            {"X-Canopy-Session": "other"},
            {**self.headers, "Origin": "http://127.0.0.1:47821"},
            {**self.headers, "Sec-Fetch-Site": "cross-site"},
        ):
            self.assertEqual(
                (await self.client.post("/manage/install", headers=headers)).status, 403
            )
            self.assertEqual(
                (
                    await self.client.post("/model/obj", headers=headers, data=b"test")
                ).status,
                403,
            )
        for path in ("/control", "/screen"):
            await self.reject_ws(path, 403)
            await self.reject_ws(path, 403, params={"token": "bad"})
            await self.reject_ws(
                path, 403, origin=self.host, params={"token": self.token}
            )
        await self.reject_ws("/engine/" + self.station.bus.nonce, 403)
        await self.reject_ws(
            "/screen", 409, origin=self.origin, params={"token": self.token}
        )
        self.assertIsNone(self.station.action)
        self.assertFalse(self.renderers)
        self.assertFalse((self.base / "Models").exists())

    async def test_only_one_valid_download_and_no_package_path_exposure(self):
        self.station.bundle.write_bytes(b"synthetic offline release")
        response = await self.post("/manage/download")
        url = (await response.json())["url"]
        self.assertTrue(url.startswith("/download?ref="))
        self.assertNotIn(self.token, url)
        download = await self.client.get(url, headers={"Origin": self.origin})
        self.assertEqual(download.status, 200)
        self.assertEqual(download.content_type, "application/octet-stream")
        self.assertIn("Canopy-Setup.exe", download.headers["Content-Disposition"])
        self.assertEqual(await download.read(), b"synthetic offline release")
        self.assertEqual((await self.client.get(url)).status, 403)
        other = (await (await self.post("/manage/download")).json())["url"]
        self.assertEqual(
            (await self.client.get(other, headers={"Origin": self.host})).status, 403
        )
        expired = (await (await self.post("/manage/download")).json())["url"]
        self.station.downloads[expired.split("ref=")[1]] = time.monotonic() - 1
        self.assertEqual((await self.client.get(expired)).status, 403)
        self.assertFalse(self.renderers)

    async def test_quick_quality_switch_waits_for_previous_shutdown(self):
        await self.install()
        first = await self.viewer()
        await first.close()
        entered = asyncio.Event()
        release = asyncio.Event()
        stop = self.station.game.stop

        async def hold():
            entered.set()
            await release.wait()
            await stop()

        with patch.object(self.station.game, "stop", side_effect=hold):
            self.assertEqual((await self.post("/manage/stop")).status, 202)
            await asyncio.wait_for(entered.wait(), 3)
            command = asyncio.create_task(self.post("/manage/quality?mode=1440"))
            await asyncio.sleep(0.035)
            self.assertFalse(command.done())
            release.set()
            result = await asyncio.wait_for(command, 4)
            self.assertEqual(result.status, 200)
        second = await self.viewer()
        self.assertIn("-ResX=2560", self.renderers[-1].command)
        self.assertIn("-ResY=1440", self.renderers[-1].command)
        await second.close()

    async def test_only_all_hidden_players_reduce_the_shared_frame_budget(self):
        await self.install()
        first = await self.controller()
        gate = await self.controller()
        self.assertEqual(self.station.frame_budget(), 12)
        video1 = await self.viewer()
        await gate.send_json({"type": "display", "value": "gate"})
        await first.send_json({"type": "display", "value": "visible"})
        await eventually(lambda: len(self.station.surfaces) == 2)
        self.assertEqual(self.station.frame_budget(), 60)
        await first.send_json({"type": "display", "value": "hidden"})
        await eventually(lambda: self.station.frame_budget() == 12)
        second = await self.controller()
        video2 = await self.viewer()
        self.assertEqual(self.station.frame_budget(), 60)
        await second.send_json({"type": "display", "value": "visible"})
        await second.send_json({"type": "eco", "value": True})
        await eventually(lambda: self.station.frame_budget() == 30)
        await second.send_json({"type": "display", "value": "hidden"})
        await eventually(lambda: self.station.frame_budget() == 12)
        await first.send_json({"type": "display", "value": "visible"})
        await eventually(lambda: self.station.frame_budget() == 30)
        await second.close()
        await video2.close()
        await first.close()
        await video1.close()
        await gate.close()
        await eventually(
            lambda: not self.station.surfaces and not self.station.controllers
        )

    async def test_unavailable_surfaces_are_not_reported_as_a_playable_world(self):
        await self.install()
        viewer = await self.viewer()
        try:
            failure = {"type": "stats", "ready": False, "materialError": True}
            self.station.on_stats({**failure, "materialError": "not a boolean"})
            self.assertNotEqual(self.station.game.state, "materials")
            with self.assertLogs(server.LOG, "ERROR") as errors:
                self.station.on_stats(failure)
                self.station.on_stats(failure)
            self.assertEqual(len(errors.records), 1)
            self.assertEqual(self.station.status()["phase_game"], "materials")
            self.assertFalse(self.station.render_attached())
            await self.manage("restart")
            self.station.on_stats({"type": "stats", "ready": True, "map": 0, "view": "home"})
            self.assertEqual(self.station.game.state, "playing")
        finally:
            await viewer.close()

    async def test_native_player_keeps_all_render_sizes_and_districts(self):
        await self.install()
        self.assertEqual(self.station.game.resolution, "4k")
        for quality, width, height in (
            ("4k", 3840, 2160), ("1440", 2560, 1440), ("1080", 1920, 1080)
        ):
            response = await self.post("/manage/quality?mode=" + quality)
            self.assertEqual(response.status, 200)
            for district in range(4):
                viewer = await self.viewer(district)
                command = self.renderers[-1].command
                self.assertIn(f"-ResX={width}", command)
                self.assertIn(f"-ResY={height}", command)
                self.assertIn("-ForceRes", command)
                self.assertIn("-RenderOffscreen", command)
                self.assertIn(f"-CanopyMap={district}", command)
                self.assertIn("-PixelStreamingWebRTCFps=60", command)
                await viewer.close()
                await self.manage("stop")

    async def test_limited_receiver_gets_a_conservative_stream_only_on_cold_start(self):
        await self.install()
        viewer = await self.viewer(profile="compat")
        command = self.renderers[0].command
        self.assertIn("-ResX=3840", command)
        self.assertIn("-ResY=2160", command)
        self.assertIn("-PixelStreamingWebRTCFps=30", command)
        self.assertIn("-PixelStreamingWebRTCStartBitrate=16000000", command)
        second = await self.viewer()
        self.assertEqual(len(self.renderers), 1)
        self.assertTrue(self.station.game.software_profile)
        await second.close()
        await viewer.close()
        await self.manage("stop")
        primary = await self.viewer(profile="ignored")
        self.assertIn("-PixelStreamingWebRTCFps=60", self.renderers[-1].command)
        self.assertIn(
            "-PixelStreamingWebRTCMinBitrate=26000000", self.renderers[-1].command
        )
        self.assertFalse(self.station.game.software_profile)
        await primary.close()

    async def test_new_renderer_can_receive_the_first_desk_frame_after_camera_use(self):
        await self.install()
        viewer = await self.viewer()
        try:
            initial = {
                "type": "stats", "ready": True, "map": 0, "selected": -1,
                "view": "home", "cameraSerial": 0,
            }
            for action in ("quality?mode=1440", "restart"):
                self.station.on_stats(initial)
                self.station.request_camera({"type": "view", "value": "atrium"})
                self.station.on_stats({**initial, "view": "atrium", "cameraSerial": 1})
                self.assertEqual(self.station.stats["view"], "atrium")
                await self.manage(action)
                self.station.on_stats({**initial, "ready": False})
                self.assertIsNone(self.station.camera_pending)
                self.assertIs(self.station.stats.get("ready"), False)
                self.assertFalse(self.station.selected_uid)
        finally:
            await viewer.close()

    async def test_graphics_profiles_bind_resolution_rate_and_renderer_across_a_restart(self):
        await self.install()
        state = self.station.status()
        self.assertEqual(
            (state["graphics"], state["quality"], state["eco"]), ("ultra", "4k", False)
        )
        for bad in (
            "4k&preset=unknown",
            "1440&preset=eco",
            "1080&preset=",
            "4k&preset=-unattended",
        ):
            self.assertEqual((await self.post("/manage/quality?mode=" + bad)).status, 400)
        self.assertEqual(self.station.status()["graphics"], "ultra")
        for key, mode, width, fps in (
            ("eco", "1080", 1920, 30),
            ("balanced", "1440", 2560, 60),
            ("ultra", "4k", 3840, 60),
            ("cinematic", "4k", 3840, 30),
        ):
            self.assertEqual(state["profiles"][key], (mode, fps))
            choice = f"quality?mode={mode}&preset={key}"
            if not self.renderers:
                status = await (await self.post("/manage/" + choice)).json()
                self.assertEqual(status["graphics"], key)
                self.assertFalse(self.renderers)
            else:
                await self.manage(choice)
            viewer = await self.viewer()
            self.assertEqual(self.station.frame_budget(), fps)
            self.assertIn(f"-ResX={width}", self.renderers[-1].command)
            self.assertIn(f"-CanopyGraphics={key}", self.renderers[-1].command)
            self.assertEqual(
                "-ForceDPCVars=r.TSR.AsyncCompute=1,r.RDG.TransientAllocator=0"
                in self.renderers[-1].command,
                self.target == "Windows",
            )
            encoder = "HighQuality" if key == "cinematic" else "Default"
            self.assertIn(
                f"-PixelStreamingEncoderQualityPreset={encoder}", self.renderers[-1].command
            )
            await viewer.close()
        await self.manage("quality?mode=1440")
        self.assertEqual(self.station.game.graphics, "cinematic")
        self.assertTrue(self.station.eco)
        self.assertIn("-ResX=2560", self.renderers[-1].command)

    async def test_cinematic_never_overrides_the_software_receiver_ceiling(self):
        await self.install()
        choice = await self.post("/manage/quality?mode=4k&preset=cinematic")
        self.assertEqual(choice.status, 200)
        viewer = await self.viewer(profile="compat")
        command = self.renderers[-1].command
        self.assertIn("-CanopyGraphics=cinematic", command)
        self.assertIn("-PixelStreamingEncoderQualityPreset=Default", command)
        self.assertIn("-PixelStreamingWebRTCFps=30", command)
        self.assertIn("-PixelStreamingWebRTCMaxBitrate=34000000", command)
        await viewer.close()

    async def test_cold_install_quality_restart_stop_and_uninstall(self):
        self.assertFalse(self.station.game.alive)
        self.assertFalse((self.base / "Runtime").exists())
        await self.install()
        self.assertTrue((await (await self.client.get("/ready")).json())["installed"])
        self.assertTrue(self.station.game.installer.verify())
        self.assertFalse(self.renderers)
        self.assertEqual((await self.post("/manage/quality?mode=bad")).status, 400)
        quality = await self.post("/manage/quality?mode=1080")
        self.assertEqual(quality.status, 200)
        self.assertEqual((await quality.json())["quality"], "1080")
        self.assertFalse(self.renderers)
        viewer = await self.viewer(2)
        self.assertEqual(len(self.renderers), 1)
        first = self.renderers[0]
        self.assertIn("-ResX=1920", first.command)
        self.assertIn("-ResY=1080", first.command)
        self.assertIn("-CanopyMap=2", first.command)
        self.assertIn("-PixelStreamingEncoderCodec=H264", first.command)
        self.assertIn("-PixelStreamingEncoderQualityPreset=Default", first.command)
        self.assertNotIn("-PixelStreamingWebRTCDisableFrameDropper=true", first.command)
        self.assertEqual(
            "-AVCodecs.NvEnc.D3D12UsesCUDA=true" in first.command,
            self.target == "Windows",
        )
        self.assertIn("-RenderOffscreen", first.command)
        old_nonce = self.station.bus.nonce
        old_port = self.station.bus.port
        old_reader = self.station.bus.transport
        await self.manage("quality?mode=1440")
        self.assertEqual(first.returncode, 0)
        self.assertEqual(len(self.renderers), 2)
        self.assertIn("-ResX=2560", self.renderers[-1].command)
        self.assertNotEqual(self.station.bus.nonce, old_nonce)
        self.assertNotEqual(self.station.bus.port, old_port)
        self.assertTrue(old_reader.is_closing())
        await self.reject_ws("/engine/" + old_nonce, 403)
        await self.manage("restart")
        self.assertEqual(len(self.renderers), 3)
        await viewer.close()
        await self.manage("stop")
        self.assertFalse(self.station.game.alive)
        self.assertEqual(self.station.game.state, "idle")
        await self.manage("uninstall")
        self.assertFalse(self.station.game.installer.installed)
        self.assertTrue(self.station.game.installer.package.is_file())
        self.assertFalse((self.base / "Runtime").exists())
        self.assertEqual((await self.post("/manage/unknown")).status, 404)
        self.assertEqual((await self.post("/manage/exit")).status, 200)
        self.assertTrue(self.station.closed.is_set())

    async def test_install_operations_are_exclusive_and_staging_cannot_be_removed(self):
        entered, release = threading.Event(), threading.Event()
        real_install = self.station.game.installer.install

        def delayed():
            entered.set()
            if not release.wait(5):
                raise AssertionError("installation test stalled")
            return real_install()

        with patch.object(self.station.game.installer, "install", side_effect=delayed):
            try:
                self.assertEqual((await self.post("/manage/install")).status, 202)
                await eventually(entered.is_set)
                self.assertEqual((await self.post("/manage/uninstall")).status, 409)
            finally:
                release.set()
                if self.station.action:
                    await asyncio.wait_for(self.station.action, 5)
        with patch.object(self.station.game, "staging", True):
            for op in ("install", "uninstall"):
                self.assertEqual((await self.post("/manage/" + op)).status, 400)
        self.assertTrue(self.station.game.installer.installed)
        self.assertFalse(self.renderers)

    async def test_damaged_runtime_is_not_executed_when_a_viewer_arrives(self):
        await self.install()
        path = self.station.game.installer.exe
        old = path.read_bytes()
        path.write_bytes(bytes([old[0] ^ 1]) + old[1:])
        viewer = await self.viewer()
        self.assertFalse(self.renderers)
        self.assertFalse(self.station.game.alive)
        self.assertEqual(self.station.game.state, "damaged")
        self.assertFalse(self.station.game.installer.verify())
        self.assertFalse((await (await self.client.get("/ready")).json())["installed"])
        await viewer.close()

    async def test_website_is_local_and_never_part_of_public_readiness(self):
        html = (Path(__file__).parent / "fixtures" / "yard.html").read_bytes()
        denied = await self.client.post("/site/upload", data=html)
        self.assertEqual(denied.status, 403)
        self.assertEqual((await self.post("/site/run", data=html)).status, 404)
        self.assertEqual((await self.post("/site/upload", data=b"")).status, 422)
        receipt = await self.post("/site/upload", data=html)
        self.assertEqual(receipt.status, 200)
        self.assertEqual(await receipt.json(), {"ok": True, "active": True})
        self.assertEqual(self.station.site["heading"], "One lap in the rain")
        self.assertEqual(len(self.station.site["sections"]), 3)
        self.assertNotIn(
            "One lap", json.dumps(await (await self.client.get("/ready")).json())
        )
        self.assertNotIn("One lap", json.dumps(self.station.status()))
        updated = await self.post("/site/clear")
        self.assertFalse((await updated.json())["active"])
        self.assertIsNone(self.station.site)
        self.assertEqual(self.station.page_rev, 2)

    async def test_flight_telemetry_and_exclusive_pilot_release(self):
        await self.install()
        video = await self.viewer()
        pilot = await self.controller()
        other = await self.controller()
        data = dict.fromkeys(
            "stage lens rpm power tilt fuel heat height speed climb roll pitch "
            "heading home limit bearing impact".split(), 0
        )
        data.update(air=False, stall=False, hot=False, boost=False)
        stats = {"type": "stats", "map": 0, "view": "kestrel", "selected": -1, "ready": True}
        self.station.on_stats({**stats, "flight": data})
        self.assertEqual(self.station.stats["flight"], data)
        self.station.on_stats({**stats, "flight": {**data, "stall": "bad"}})
        self.assertEqual(self.station.stats["flight"], data)
        with patch.object(self.station.bus, "send") as send:
            await pilot.send_json({"type": "flight", "value": "board"})
            await eventually(lambda: self.station.pilot is not None)
            await other.send_json({"type": "flight", "value": "keys", "mask": 512})
            await pilot.send_json({"type": "flight", "value": "keys", "mask": 1})
            await eventually(lambda: any(c.args[0].get("mask") == 1 for c in send.call_args_list))
            await pilot.close()
            await eventually(lambda: self.station.pilot is None)
            commands = [c.args[0] for c in send.call_args_list if c.args[0].get("type") == "flight"]
            self.assertEqual([cmd["value"] for cmd in commands], ["board", "keys", "cancel"])
        await other.close()
        await video.close()

    async def test_photo_requires_a_live_view_and_cannot_take_a_path(self):
        self.assertTrue(self.initial["nativePhoto"])
        self.assertEqual((await self.client.post("/photo")).status, 403)
        self.assertEqual((await self.post("/photo")).status, 409)
        self.assertEqual((await self.post("/photo", data=b"other.png")).status, 400)
        self.assertEqual((await self.post("/photo?path=extra")).status, 400)
        await self.install()
        video = await self.viewer()
        ctrl = await self.controller()
        w, h = server.DIMENSIONS[self.station.game.resolution]
        self.assertIn(
            f"-CanopyCaptures={self.station.photos.folder}", self.renderers[0].command
        )
        base = {
            "type": "stats",
            "width": w,
            "height": h,
            "map": 1,
            "selected": -1,
            "ready": True,
        }
        self.station.on_stats({**base, "width": 0})
        self.assertEqual((await self.post("/photo")).status, 409)
        self.station.on_stats(base)
        receipt = {"name": "Canopy-test.png", "width": w, "height": h}
        with patch.object(
            self.station.photos, "capture", return_value=receipt
        ) as capture:
            response = await self.post("/photo")
            self.assertEqual(await response.json(), receipt)
            capture.assert_awaited_once_with(self.station.bus.send, w, h)
        for error, status in [("busy", 429), ("invalid", 503), ("timeout", 503)]:
            with patch.object(
                self.station.photos, "capture", side_effect=server.PhotoError(error)
            ):
                response = await self.post("/photo")
                self.assertEqual(response.status, status)
                self.assertEqual(await response.json(), {"error": error})
        await video.close()
        await eventually(lambda: not self.station.gate.viewers)
        self.assertEqual((await self.post("/photo")).status, 409)
        await ctrl.close()

    async def test_unrecognized_exhibit_cannot_be_loaded_by_id(self):
        for uid in ("bad", "0" * 24):
            self.assertEqual((await self.post("/exhibit/" + uid)).status, 404)
        data = b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"
        first = await (await self.post("/model/obj", data=data)).json()
        other = await (
            await self.post("/model/obj", data=data.replace(b"1 0 0", b"1 2 3"))
        ).json()
        self.assertNotEqual(first["id"], other["id"])
        self.assertEqual((await self.post("/exhibit/" + first["id"])).status, 200)
        self.assertEqual(self.station.model, first)

    async def test_failed_original_selection_keeps_the_exhibit_and_notifies_only_its_requester(
        self,
    ):
        data = b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"
        active = await (await self.post("/model/obj", data=data)).json()
        shelf = self.station.shelf
        previous = shelf.index.read_bytes()
        ctrl = await self.controller()
        other = await self.controller()
        with (
            patch.object(shelf, "choose", side_effect=PermissionError("busy")),
            patch.object(self.station.bus, "send", wraps=self.station.bus.send) as send,
        ):
            await ctrl.send_json({"type": "original"})
            self.assertEqual(
                await receive(ctrl, "model_error"),
                {"type": "model_error", "action": "original"},
            )
            self.assertFalse(
                any(c.args[0].get("type") == "original" for c in send.call_args_list)
            )
        self.assertEqual(self.station.model, active)
        self.assertEqual(shelf.latest, active["id"])
        self.assertEqual(shelf.index.read_bytes(), previous)
        await self.station.publish({"type": "sentinel"})
        async with asyncio.timeout(3):
            while True:
                packet = await other.receive_json()
                self.assertNotEqual(packet["type"], "model_error")
                if packet["type"] == "sentinel":
                    break
        await ctrl.send_json({"type": "original"})
        await receive(ctrl, "status", lambda m: not m.get("model"))
        self.assertIsNone(self.station.model)
        self.assertEqual(shelf.latest, "")
        await ctrl.close()
        await other.close()

    async def test_shared_travel_orders_superseding_requests_for_every_controller(self):
        first = await self.controller()
        second = await self.controller()
        for owner, district in [(first, 1), (second, 3)]:
            await owner.send_json({"type": "map", "value": district})
            for viewer in (first, second):
                self.assertEqual(
                    await receive(viewer, "travel"), {"type": "travel", "map": district}
                )
        await first.close()
        await second.close()

    async def test_model_upload_validates_geometry_without_trusting_names(self):
        data = b"o PRIVATE_LABEL\nv 0 0 0\nv 2 0 0\nv 0 1 1\nf 1 2 3\n"
        self.assertEqual((await self.post("/model/zip", data=data)).status, 400)
        async with self.station.asset_lock:
            self.assertEqual((await self.post("/model/obj", data=data)).status, 409)
        with patch.object(server, "MAX_MODEL", len(data) - 1):
            self.assertEqual((await self.post("/model/obj", data=data)).status, 400)
        result = await self.post("/model/obj", data=data)
        self.assertEqual(result.status, 200)
        info = await result.json()
        self.assertEqual(info["triangles"], 1)
        self.assertRegex(info["id"], "^[0-9a-f]{24}$")
        self.assertNotIn("PRIVATE", json.dumps(info))
        self.assertNotIn(self.root.name, json.dumps(info))
        path = self.base / "Models" / (info["id"] + ".cny")
        self.assertEqual(path.read_bytes()[:4], b"CNY7")
        for suffix, payload in (
            ("obj", b"mtllib private.mtl\n" + data),
            ("glb", b"not geometry"),
        ):
            invalid = await self.post("/model/" + suffix, data=payload)
            self.assertEqual(invalid.status, 422)
            self.assertEqual(await invalid.json(), {"error": "invalid_model"})
        self.assertEqual(self.station.status()["model"], info)
        self.assertEqual(list(path.parent.glob("*.cny")), [path])
        ctrl = await self.controller()
        await ctrl.send_json({"type": "original"})
        await eventually(lambda: self.station.model is None)
        self.assertFalse(self.renderers)

    async def test_directed_offers_answers_ice_limits_and_disconnect(self):
        await self.install()
        one = await self.viewer()
        await self.reject_ws("/engine/" + self.token, 403)
        engine = await self.engine()
        await self.reject_ws("/engine/" + self.station.bus.nonce, 409)
        joined = await engine.receive_json(timeout=4)
        self.assertEqual(joined["type"], "playerConnected")
        self.assertTrue(joined["sendOffer"] and joined["dataChannel"])
        self.assertFalse(joined["sfu"])
        first = joined["playerId"]
        two = await self.viewer()
        second = (await receive(engine, "playerConnected"))["playerId"]
        self.assertNotEqual(first, second)
        three = await self.viewer()
        third = (await receive(engine, "playerConnected"))["playerId"]
        self.assertEqual(len({first, second, third}), 3)
        self.assertEqual(len(self.renderers), 1)
        await self.reject_ws(
            "/screen", 429, params={"token": self.token}, origin=self.origin
        )

        await engine.send_json(
            {"type": "offer", "playerId": "missing", "sdp": "unroutable"}
        )
        await engine.send_json({"type": "offer", "playerId": second, "sdp": "two"})
        await engine.send_json({"type": "offer", "playerId": first, "sdp": "one"})
        self.assertEqual(
            await one.receive_json(timeout=4), {"type": "offer", "sdp": "one"}
        )
        self.assertEqual(
            await two.receive_json(timeout=4), {"type": "offer", "sdp": "two"}
        )
        # The relay chooses the viewer identity. A viewer cannot initiate an offer.
        await one.send_json(
            {"type": "offer", "playerId": second, "sdp": "not an answer"}
        )
        await one.send_json({"type": "answer", "playerId": second, "sdp": "answer-one"})
        self.assertEqual(
            await engine.receive_json(timeout=4),
            {"type": "answer", "playerId": first, "sdp": "answer-one"},
        )
        for kind in ("iceCandidate", "icecandidate", "candidate"):
            candidate = {
                "type": kind,
                "candidate": {
                    "candidate": "synthetic local candidate",
                    "sdpMid": "0",
                    "sdpMLineIndex": 0,
                },
            }
            await two.send_json(candidate)
            self.assertEqual(
                await engine.receive_json(timeout=4), {**candidate, "playerId": second}
            )
            await engine.send_json({**candidate, "playerId": int(first)})
            self.assertEqual(await one.receive_json(timeout=4), candidate)
        await three.close()
        self.assertEqual(
            await receive(engine, "playerDisconnected"),
            {"type": "playerDisconnected", "playerId": third},
        )
        await engine.send_json({"type": "disconnectPlayer", "playerId": second})
        self.assertEqual((await two.receive(timeout=4)).type, WSMsgType.CLOSE)
        self.assertEqual(
            (await receive(engine, "playerDisconnected"))["playerId"], second
        )
        self.assertFalse(one.closed)

    async def test_streamer_reconnect_keeps_viewers_and_rejoins_only_once(self):
        await self.install()
        viewer = await self.viewer()
        engine = await self.engine("streamerId")
        joined = await receive(engine, "playerConnected")
        await engine.send_json({"type": "endpointId", "id": "Canopy"})
        self.assertEqual(
            (await engine.receive_json(timeout=4))["type"], "endpointIdConfirm"
        )
        await engine.send_json({"type": "ping", "time": 7})
        self.assertEqual(
            await engine.receive_json(timeout=4), {"type": "pong", "time": 7}
        )
        await engine.close()
        await eventually(lambda: self.station.gate.engine is None)
        self.assertFalse(self.station.gate.registered)
        self.assertFalse(viewer.closed)
        replacement = await self.engine()
        self.assertEqual(await receive(replacement, "playerConnected"), joined)
        await replacement.send_json(
            {"type": "offer", "playerId": joined["playerId"], "sdp": "new"}
        )
        self.assertEqual(
            await viewer.receive_json(timeout=4), {"type": "offer", "sdp": "new"}
        )
        self.assertEqual(len(self.renderers), 1)

    def write_feed_fixture(self):
        with contextlib.closing(
            sqlite3.connect(self.data / "agent_chat.db", isolation_level=None)
        ) as db:
            db.executescript("""
                CREATE TABLE agent_chat_sessions(
                    session_id TEXT PRIMARY KEY, surface TEXT, cwd TEXT,
                    updated_ms INTEGER, cleared_seq INTEGER, title TEXT
                );
                CREATE TABLE agent_chat_events(
                    session_id TEXT, seq INTEGER, ts_ms INTEGER, kind TEXT, payload TEXT,
                    PRIMARY KEY(session_id,seq)
                );
            """)
            timestamp = int(time.time() * 1000)
            for index in range(2):
                sid = f"PRIVATE_SESSION_{index}"
                db.execute(
                    "INSERT INTO agent_chat_sessions VALUES(?,?,?,?,0,'PRIVATE_TITLE')",
                    (
                        sid,
                        "agent",
                        str(self.data.parent / "Workshop"),
                        timestamp - index,
                    ),
                )
                for seq, (kind, extra) in enumerate(
                    (
                        ("turn_started", {"runner": "api"}),
                        ("user_message", {"text": "PRIVATE_PROMPT"}),
                        ("reasoning", {"text": "PRIVATE_REASONING"}),
                        (
                            "tool_call",
                            {
                                "name": "Bash",
                                "call_id": "shell",
                                "input": {"command": "npm test -- PRIVATE_ARGS"},
                            },
                        ),
                        (
                            "tool_result",
                            {
                                "call_id": "shell",
                                "is_error": False,
                                "output": "PRIVATE_SHELL",
                            },
                        ),
                        (
                            "tool_call",
                            {
                                "name": "Write",
                                "call_id": "edit",
                                "input": {
                                    "path": f"src/file{index}.py",
                                    "content": f"approved{index}()\nAPI_KEY = 'PRIVATE_KEY'\n",
                                },
                            },
                        ),
                        (
                            "tool_result",
                            {
                                "call_id": "edit",
                                "is_error": False,
                                "output": "PRIVATE_OUTPUT",
                            },
                        ),
                        ("assistant_text", {"text": "PRIVATE_ANSWER"}),
                        ("turn_finished", {"status": "done"}),
                    ),
                    1,
                ):
                    payload = json.dumps({"turn_id": "PRIVATE_TURN", **extra})
                    db.execute(
                        "INSERT INTO agent_chat_events VALUES(?,?,?,?,?)",
                        (sid, seq, timestamp + seq - index, kind, payload),
                    )

    def assert_public(self, packet):
        text = json.dumps(packet)
        for marker in (
            "PRIVATE",
            self.token,
            self.station.bus.nonce,
            self.root.name,  # Also catches JSON-escaped Windows paths.
            "src/file",
        ):
            self.assertNotIn(marker, text)
        self.assertNotIn("words", packet)

    async def offer_edit(self, kind, text):
        await self.install()
        await self.viewer()
        self.write_feed_fixture()
        with contextlib.closing(
            sqlite3.connect(self.data / "agent_chat.db", isolation_level=None)
        ) as db:
            db.execute("UPDATE agent_chat_events SET ts_ms=ts_ms-1200")
            for seq, args in (
                (
                    6,
                    {
                        "name": "write",
                        "input": {"path": "src/blueprint." + kind, "content": text},
                    },
                ),
                (7, {"is_error": False, "output": {"ok": True}}),
            ):
                body = {"turn_id": "PRIVATE_TURN", "call_id": "edit", **args}
                db.execute(
                    "UPDATE agent_chat_events SET payload=? WHERE session_id='PRIVATE_SESSION_0' AND seq=?",
                    (json.dumps(body), seq),
                )
        ctrl = await self.controller()
        roster = await receive(ctrl, "frame")
        self.assertNotIn("artifact", str(roster))
        self.station.on_stats({"type": "stats", "map": 0, "selected": 0, "ready": True})
        frame = await receive(ctrl, "frame", lambda p: "excerpt" in p["agents"][0])
        row = frame["agents"][0]
        self.assertEqual(row["excerpt"]["artifact"], kind)
        # A concurrent inbox scan legitimately returns 409 before a desk
        # import can start. Align the handoff with the end of a real scan.
        shelf = self.station.shelf
        with patch.object(shelf, "collect", wraps=shelf.collect) as scan:
            await eventually(lambda: scan.called and not self.station.asset_lock.locked())
        return ctrl, {
            "agent": row["id"],
            "receipt": row["receipt"],
            "at_ms": row["excerpt"]["at_ms"],
            "kind": kind,
        }

    async def test_publish_selected_document_revalidates_current_snapshot(self):
        ctrl, button = await self.offer_edit(
            "html",
            "<html><body><h1>Autumn workshop</h1><p>Open daily</p></body></html>",
        )
        for path, data, status in (
            ("/from-desk", {**button, "agent": "b" * 20}, 409),
            ("/from-desk", {**button, "receipt": "c" * 20}, 409),
            ("/from-desk", {**button, "at_ms": button["at_ms"] + 1}, 409),
            ("/from-desk", {**button, "kind": "obj"}, 409),
            ("/from-desk", {**button, "kind": "jpeg"}, 400),
            ("/from-desk", {**button, "at_ms": True}, 400),
            ("/from-desk", {**button, "path": "src/other.html"}, 400),
            ("/from-desk", {**button, "receipt": "x" * 400}, 400),
            ("/from-desk", [], 400),
        ):
            self.assertEqual((await self.post(path, json=data)).status, status)
        self.assertEqual(
            (await self.client.post("/from-desk", json=button)).status, 403
        )
        self.assertIsNone(self.station.site)
        accepted = await self.post("/from-desk", json=button)
        self.assertEqual(accepted.status, 200)
        self.assertEqual(await accepted.json(), {"ok": True, "kind": "html"})
        self.assertEqual(self.station.site["heading"], "Autumn workshop")
        self.assertNotIn("Autumn", json.dumps(self.station.status()))
        await ctrl.send_json({"type": "detail", "value": False})
        await eventually(lambda: not self.station.expose)
        self.assertEqual((await self.post("/from-desk", json=button)).status, 409)

    async def test_publish_a_model_uses_the_same_mesh_decoder_as_a_manual_import(self):
        ctrl, button = await self.offer_edit(
            "obj", "v 0 0 0\nv 1 0 0\nv 0 0 1\nf 1 2 3\n"
        )
        accepted = await self.post("/from-desk", json=button)
        self.assertEqual(accepted.status, 200)
        self.assertEqual(await accepted.json(), {"ok": True, "kind": "obj"})
        self.assertEqual(self.station.model["triangles"], 1)
        self.assertEqual(self.station.shelf.records[0]["id"], self.station.model["id"])
        self.assertNotIn("blueprint", json.dumps(self.station.status()))
        self.station.on_stats({"type": "stats", "map": 0, "selected": 1, "ready": True})
        self.assertEqual((await self.post("/from-desk", json=button)).status, 409)
        await ctrl.close()

    async def test_transient_catalogue_denial_rechecks_a_desk_before_publishing(self):
        ctrl, button = await self.offer_edit(
            "obj", "v 0 0 0\nv 1 0 0\nv 0 0 1\nf 1 2 3\n"
        )
        shelf = self.station.shelf
        original = shelf.commit
        error = PermissionError("sharing violation")
        error.winerror = 32
        attempts = 0

        def commit(pending, **options):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                with patch.object(Path, "replace", side_effect=error):
                    return original(pending, **options)
            return original(pending, **options)

        with patch.object(shelf, "commit", commit):
            accepted = await self.post("/from-desk", json=button)
        self.assertEqual(accepted.status, 200)
        self.assertEqual(attempts, 2)
        self.assertEqual(len(shelf.records), 1)
        self.assertEqual(len(list(shelf.home.glob("*.cny"))), 1)
        await ctrl.close()

    async def test_desk_cannot_publish_across_a_seat_change_during_retry(self):
        ctrl, button = await self.offer_edit(
            "obj", "v 0 0 0\nv 1 0 0\nv 0 0 1\nf 1 2 3\n"
        )

        def locked(pending, **options):
            self.station.on_stats(
                {"type": "stats", "map": 0, "selected": 1, "ready": True}
            )
            error = PermissionError("sharing violation")
            error.winerror = 32
            raise error

        with patch.object(self.station.shelf, "commit", locked):
            rejected = await self.post("/from-desk", json=button)
        self.assertEqual(rejected.status, 409)
        self.assertFalse(self.station.shelf.records)
        self.assertIsNone(self.station.model)
        await ctrl.close()

    async def test_new_catalogue_between_live_retries_cannot_be_overwritten(self):
        ctrl, button = await self.offer_edit(
            "obj", "v 0 0 0\nv 1 0 0\nv 0 0 1\nf 1 2 3\n"
        )
        shelf = self.station.shelf
        commit = shelf.commit
        other = b'{"items":[],"last":"","seen":{}}'
        attempts = []

        def changed(pending, **options):
            attempts.append(options["expected_catalogue"])
            if len(attempts) == 1:
                shelf.home.mkdir(exist_ok=True)
                shelf.index.write_bytes(other)
                error = PermissionError("sharing violation")
                error.winerror = 32
                raise error
            return commit(pending, **options)

        with patch.object(shelf, "commit", changed):
            rejected = await self.post("/from-desk", json=button)
        self.assertEqual(rejected.status, 503)
        self.assertEqual(attempts, [None, None])
        self.assertEqual(shelf.index.read_bytes(), other)
        self.assertFalse(shelf.records)
        self.assertIsNone(self.station.model)
        self.assertEqual(list(shelf.home.glob("*.cny")), [])
        await ctrl.close()

    async def _change_during_model_import(self, change, *, cached=False):
        source = "v 0 0 0\nv 1 0 0\nv 0 0 1\nf 1 2 3\n"
        ctrl, button = await self.offer_edit("obj", source)
        shelf = self.station.shelf
        if cached:
            response = await self.post("/model/obj", data=source.encode())
            self.assertEqual(response.status, 200)
        other = await self.post(
            "/model/obj", data=source.replace("1 0 0", "2 0 0").encode()
        )
        self.assertEqual(other.status, 200)
        previous = await other.json()
        catalogue = shelf.index.read_bytes()
        records = list(shelf.records)
        files = {path.name for path in shelf.home.iterdir()}
        entered, release = threading.Event(), threading.Event()
        prepare = shelf._prepare

        def delayed(*args):
            staged = prepare(*args)
            entered.set()
            if not release.wait(5):
                raise AssertionError("Model import stalled")
            return staged

        with (
            patch.object(shelf, "_prepare", side_effect=delayed),
            patch.object(self.station.bus, "send", wraps=self.station.bus.send) as sent,
        ):
            request = asyncio.create_task(self.post("/from-desk", json=button))
            try:
                await eventually(entered.is_set)
                self.assertEqual(shelf.latest, previous["id"])
                self.assertEqual(shelf.records, records)
                self.assertEqual(shelf.index.read_bytes(), catalogue)
                if change == "privacy":
                    await ctrl.send_json({"type": "detail", "value": False})
                    await eventually(lambda: not self.station.expose)
                elif change == "selection":
                    self.station.on_stats(
                        {"type": "stats", "map": 0, "selected": 1, "ready": True}
                    )
                else:
                    # The same session starts a new turn with the same edit,
                    # timestamp and runner ID. Only the receipt changes.
                    with contextlib.closing(
                        sqlite3.connect(
                            self.data / "agent_chat.db", isolation_level=None
                        )
                    ) as db:
                        db.execute(
                            "INSERT INTO agent_chat_events "
                            "SELECT session_id, seq+9, ts_ms, kind, payload "
                            "FROM agent_chat_events WHERE session_id='PRIVATE_SESSION_0' AND seq<=9"
                        )
                    if change == "turn":
                        self.station.recheck.set()
                        updated = await receive(
                            ctrl,
                            "frame",
                            lambda m: m["agents"][0]["receipt"] != button["receipt"],
                        )
                        self.assertEqual(updated["agents"][0]["id"], button["agent"])
                    else:
                        self.assertEqual(
                            self.station.frame["agents"][0]["receipt"],
                            button["receipt"],
                        )
            finally:
                release.set()
                response = await asyncio.wait_for(request, timeout=5)
            self.assertEqual(response.status, 409)
            for call in sent.call_args_list:
                command = call.args[0]
                if command.get("type") == "object":
                    self.assertEqual(command["value"], previous["id"])
        self.assertEqual(self.station.model, previous)
        self.assertEqual(shelf.latest, previous["id"])
        self.assertEqual(shelf.records, records)
        self.assertEqual(shelf.index.read_bytes(), catalogue)
        self.assertEqual({path.name for path in shelf.home.iterdir()}, files)
        # Collection also uses this lock. The 409 must leave it available
        # after a concurrent collection, including on slow filesystems.
        await eventually(lambda: not self.station.asset_lock.locked())
        self.assertFalse(self.station.asset_lock.locked())
        await ctrl.close()

    async def test_pending_desk_model_is_revoked_by_selection_change(self):
        await self._change_during_model_import("selection")

    async def test_pending_desk_model_is_revoked_by_same_agent_new_receipt(self):
        await self._change_during_model_import("turn")

    async def test_pending_desk_model_rechecks_the_turn_before_next_roster_poll(self):
        await self._change_during_model_import("before_poll")

    async def test_cached_desk_model_does_not_replace_active_model_after_privacy_switch(
        self,
    ):
        await self._change_during_model_import("privacy", cached=True)

    async def test_publication_is_revoked_on_clear_before_next_poll(self):
        ctrl, button = await self.offer_edit("html", "<main><h1>Turn one</h1></main>")
        with contextlib.closing(
            sqlite3.connect(self.data / "agent_chat.db", isolation_level=None)
        ) as db:
            db.execute("UPDATE agent_chat_sessions SET cleared_seq=9")
        self.assertEqual((await self.post("/from-desk", json=button)).status, 409)
        self.assertIsNone(self.station.site)
        await ctrl.close()

    async def test_control_frames_only_include_the_selected_verified_excerpt(self):
        self.write_feed_fixture()
        ctrl = await self.controller()
        roster = await receive(ctrl, "frame")
        self.assert_public(roster)
        self.assertTrue(roster["online"])
        self.assertEqual(len(roster["agents"]), 38)
        self.assertEqual(sum(bool(x) for x in roster["agents"]), 2)
        self.assertNotIn("approved", str(roster))
        self.assertEqual(roster["history"]["completed"], 2)
        self.assertEqual(roster["history"]["checks"], 2)
        self.assertEqual(roster["history"]["files"], 2)
        self.assertFalse(self.renderers)
        await self.install()
        await self.viewer()
        for seat in (0, 1):
            self.station.on_stats(
                {"type": "stats", "map": 0, "selected": seat, "ready": True}
            )
            with_code = await receive(
                ctrl, "frame", lambda p: "excerpt" in p["agents"][seat]
            )
            self.assert_public(with_code)
            self.assertEqual(
                with_code["agents"][seat]["excerpt"]["lines"], [f"approved{seat}()"]
            )
            self.assertNotIn("excerpt", with_code["agents"][1 - seat])
            self.assertEqual(with_code["history"]["completed"], 2)
        await ctrl.send_json({"type": "detail", "value": False})
        hidden = await receive(ctrl, "frame", lambda p: "approved" not in str(p))
        self.assert_public(hidden)
        self.assertNotIn("excerpt", str(hidden))
        await ctrl.close()
        await eventually(lambda: not self.station.controllers)
        self.assertFalse(self.station.frame)
        self.assertEqual(len(self.renderers), 1)

    async def test_replacement_desk_requires_an_acknowledged_new_selection(self):
        self.write_feed_fixture()
        await self.install()
        await self.viewer()
        ctrl = await self.controller()
        roster = await receive(ctrl, "frame")
        previous = roster["agents"][0]["id"]
        event = {
            "type": "stats",
            "ready": True,
            "map": 0,
            "selected": 0,
            "view": "code",
            "cameraSerial": 0,
        }
        self.station.on_stats({**event, "selected": -1, "view": "home"})
        self.station.on_stats(event)
        await receive(ctrl, "frame", lambda p: "approved0()" in str(p))
        with contextlib.closing(sqlite3.connect(self.data / "agent_chat.db")) as db, db:
            for table in ("agent_chat_sessions", "agent_chat_events"):
                db.execute(
                    f"UPDATE {table} SET session_id='REPLACEMENT' WHERE session_id='PRIVATE_SESSION_0'"
                )
            db.execute(
                "UPDATE agent_chat_events SET payload=replace(payload,'approved0','newOccupant') WHERE session_id='REPLACEMENT'"
            )
        self.station.recheck.set()
        await eventually(lambda: self.station.camera_pending is not None)
        pending = self.station.camera_pending
        self.assertEqual(pending["value"], "home")
        self.assertEqual(pending["cameraSerial"], 1)
        self.assertIsNone(self.station.frame["agents"][0])
        self.assertNotEqual(self.station.seats.identity(0), previous)
        second = await self.controller()
        self.assertIsNone((await receive(second, "frame"))["agents"][0])
        self.station.on_stats(event)  # Delayed old acknowledgement.
        self.assertIsNotNone(self.station.camera_pending)
        self.assertNotIn("excerpt", str(self.station.frame))
        self.station.on_stats(
            {**event, "selected": -1, "view": "home", "cameraSerial": 1}
        )
        restored = await receive(second, "frame", lambda p: bool(p["agents"][0]))
        self.assertNotIn("excerpt", str(restored))
        self.assertNotEqual(previous, restored["agents"][0]["id"])
        await ctrl.send_json({"type": "code", "value": 0, "cameraSerial": 89})
        await eventually(lambda: self.station.camera_pending is not None)
        self.assertEqual(self.station.camera_serial, 2)
        self.station.on_stats({**event, "cameraSerial": 2})
        await receive(second, "frame", lambda p: "newOccupant()" in str(p))
        await second.close()
        await ctrl.close()

    async def test_camera_delay_does_not_restore_the_previous_excerpt(self):
        self.write_feed_fixture()
        await self.install()
        await self.viewer()
        ctrl = await self.controller()
        await receive(ctrl, "frame")
        previous = {
            "type": "stats",
            "ready": True,
            "map": 0,
            "selected": 0,
            "view": "code",
            "cameraSerial": 0,
        }
        self.station.on_stats({**previous, "selected": -1, "view": "home"})
        self.station.on_stats(previous)
        await receive(ctrl, "frame", lambda p: "approved0()" in str(p))
        with patch.object(
            self.station.bus, "send", wraps=self.station.bus.send
        ) as send:
            await ctrl.send_json({"type": "seat", "value": 1})
            await eventually(lambda: self.station.camera_pending is not None)
            self.station.on_stats(previous)
            self.station.recheck.set()
            await eventually(
                lambda: (
                    len([c for c in send.call_args_list if c.args[0]["type"] == "seat"])
                    >= 2
                )
            )
            self.assertNotIn("excerpt", str(self.station.frame))
            second = await self.controller()
            self.assertNotIn("excerpt", str(await receive(second, "frame")))
            self.station.on_stats(
                {**previous, "selected": 1, "view": "seat", "cameraSerial": 1}
            )
            current = await receive(second, "frame", lambda p: "approved1()" in str(p))
            self.assertNotIn("approved0()", str(current))
            self.station.on_stats(previous)
            self.assertEqual(self.station.stats["selected"], 1)
            self.assertNotIn("cameraSerial", self.station.stats)
            await second.close()
        await ctrl.close()

    async def test_warm_reconnect_must_start_without_a_prior_desk(self):
        self.write_feed_fixture()
        await self.install()
        await self.viewer()
        ctrl = await self.controller()
        await receive(ctrl, "frame")
        previous = {
            "type": "stats",
            "ready": True,
            "map": 0,
            "selected": 0,
            "view": "code",
            "cameraSerial": 0,
        }
        self.station.on_stats(previous)
        self.assertEqual(self.station.camera_pending["value"], "home")
        self.assertNotIn("excerpt", str(self.station.frame))
        self.station.on_stats({**previous, "cameraSerial": 1})
        self.assertEqual(self.station.stats, {})
        self.station.on_stats(
            {**previous, "cameraSerial": 1, "selected": -1, "view": "home"}
        )
        self.assertIsNone(self.station.camera_pending)
        await receive(
            ctrl, "frame", lambda p: bool(p["agents"][0]) and "excerpt" not in str(p)
        )
        await ctrl.close()

    async def test_offline_roster_cannot_reclaim_an_open_desk(self):
        self.write_feed_fixture()
        await self.install()
        await self.viewer()
        ctrl = await self.controller()
        await receive(ctrl, "frame")
        selected = {
            "type": "stats",
            "ready": True,
            "map": 0,
            "selected": 0,
            "view": "code",
        }
        self.station.on_stats(selected)
        await receive(ctrl, "frame", lambda p: "approved0()" in str(p))
        original = self.station.feed.frame

        def disconnected(ids):
            return {**original([]), "online": False, "agents": [], "excerpts": {}}

        with patch.object(self.station.feed, "frame", side_effect=disconnected):
            self.station.recheck.set()
            await eventually(lambda: self.station.camera_pending is not None)
        self.station.on_stats(selected)
        self.assertIsNone(self.station.frame["agents"][0])
        self.assertNotIn("excerpt", str(self.station.frame))
        self.station.on_stats({**selected, "selected": -1, "view": "home"})
        await receive(
            ctrl, "frame", lambda p: bool(p["agents"][0]) and "excerpt" not in str(p)
        )
        await ctrl.close()

    async def test_stale_excerpt_is_revoked_before_another_controller_can_join(self):
        await self.install()
        await self.viewer()
        self.write_feed_fixture()
        original = await self.controller()
        await receive(original, "frame")
        self.station.on_stats({"type": "stats", "ready": True, "map": 0, "selected": 0})
        await receive(original, "frame", lambda p: "approved0()" in str(p))
        entered, release = threading.Event(), threading.Event()
        feed = self.station.feed
        snapshot = feed.frame

        def delayed(selected):
            entered.set()
            if not release.wait(5):
                raise AssertionError("observation test stalled")
            return snapshot(selected)

        with patch.object(feed, "frame", side_effect=delayed):
            try:
                await original.send_json({"type": "detail", "value": False})
                await eventually(entered.is_set)
                await eventually(lambda: not self.station.expose)
                second = await self.controller()
                await second.send_json({"type": "ping", "time": 7})
                async with asyncio.timeout(3):
                    while True:
                        packet = await second.receive_json()
                        self.assertNotIn("approved0()", str(packet))
                        if packet.get("type") == "pong":
                            break
            finally:
                release.set()

    async def test_team_framing_keeps_only_distinct_occupied_slot_indices(self):
        await self.install()
        viewer = await self.viewer()
        base = {
            "type": "stats",
            "map": 1,
            "view": "team",
            "ready": True,
            "selected": -1,
            "members": [3, 4, 0],
            "gpu_ms": 13.6,
            "game_ms": 4.3,
            "render_ms": 3.1,
        }
        self.station.on_stats(base)
        self.assertEqual(self.station.stats, base)
        malformed = [
            {"members": v}
            for v in (
                None,
                [],
                [5],
                [2, 3, 2],
                ["2", 1],
                [False, 2],
                [4, 38],
                [3, []],
                list(range(39)),
            )
        ]
        for change in (
            *malformed,
            {"view": "home"},
            {"selected": 3},
            {"game_ms": -2},
            {"gpu_ms": "private"},
            {"render_ms": float("inf")},
        ):
            self.station.on_stats({**base, **change})
            self.assertEqual(self.station.stats, base)
        await viewer.close()

    async def test_invalid_engine_stats_cannot_break_the_observer(self):
        await self.install()
        await self.viewer()
        controller = await self.controller()
        await receive(controller, "frame")
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            sender.bind(("127.0.0.1", 0))
            link = self.station.bus
            for values in (
                {"selected": None},
                {"selected": []},
                {"selected": "0"},
                {"selected": False},
                {"map": "bad"},
                {"fps": float("nan")},
            ):
                message = {
                    "type": "stats",
                    "nonce": link.nonce,
                    "ready": False,
                    "map": 0,
                    "selected": -1,
                    **values,
                }
                link.datagram_received(
                    json.dumps(message).encode(), sender.getsockname()
                )
                state = self.station.stats
                self.assertIs(type(state.get("selected", -1)), int)
                self.assertIs(type(state.get("map", 0)), int)
                json.dumps(state, allow_nan=False)
            link.datagram_received(
                json.dumps(
                    {
                        "type": "stats",
                        "nonce": link.nonce,
                        "selected": -1,
                        "map": 2,
                        "ready": True,
                        "fps": 42,
                    }
                ).encode(),
                sender.getsockname(),
            )
            self.assertEqual((await receive(controller, "stats"))["fps"], 42)
            self.assertFalse(any(task.done() for task in self.station.background))

    async def test_plain_http_cannot_start_the_renderer(self):
        await self.install()
        response = await self.client.get("/screen", headers=self.headers)
        self.assertIn(response.status, (400, 426))
        if self.station.load is not None:
            await asyncio.wait_for(self.station.load, 5)
        self.assertFalse(self.renderers)

    async def test_engine_datagrams_and_websocket_controls_keep_separate_credentials(
        self,
    ):
        await self.install()
        await self.viewer()
        ctrl = await self.controller()
        await receive(ctrl, "frame")
        loop = asyncio.get_running_loop()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as channel:
            channel.bind(("127.0.0.1", 0))
            channel.setblocking(False)
            link = self.station.bus
            message = {
                "type": "stats",
                "selected": -1,
                "nonce": link.nonce,
                "ready": True,
                "fps": 43.25,
                "map": 2,
            }
            await loop.sock_sendto(
                channel, json.dumps(message).encode(), ("127.0.0.1", link.port)
            )
            stats = await receive(ctrl, "stats")
            self.assertEqual(stats["fps"], 43.25)
            self.assert_public(stats)
            self.assertEqual(self.station.game.state, "playing")
            self.assertEqual(self.station.game.zone, 2)
            await ctrl.send_bytes(b"binary noise")
            await ctrl.send_str("not JSON")
            await ctrl.send_json([])
            await ctrl.send_json({"type": "quit"})
            await ctrl.send_json({"type": "seat", "value": 38})
            await ctrl.send_json({"type": "lang", "value": "en"})
            await ctrl.send_json(
                {
                    "type": "view",
                    "value": "model",
                    "path": "PRIVATE",
                    "nonce": self.token,
                }
            )
            await ctrl.send_json({"type": "ping", "time": 1234})
            self.assertEqual((await receive(ctrl, "pong"))["time"], 1234)
            self.assertEqual(self.station.language, "en")
            seen = set()
            async with asyncio.timeout(4):
                while seen != {"view", "words"}:
                    block, source = await loop.sock_recvfrom(channel, 65535)
                    self.assertEqual(source, ("127.0.0.1", link.port))
                    event = json.loads(block)
                    self.assertEqual(event.pop("nonce"), link.nonce)
                    self.assertNotIn(event["type"], ("quit", "lang", "seat"))
                    if event["type"] == "view":
                        self.assertEqual(event, {"type": "view", "value": "model"})
                        seen.add("view")
                    # The in-world desktop needs the resolved locale as well
                    # as its labels. No controller credentials belong here.
                    if event["type"] == "frame" and event.get("words") == {
                        "desk": "desk",
                        "language": "en",
                    }:
                        seen.add("words")
            await ctrl.close()
            async with asyncio.timeout(4):
                while True:
                    block, _ = await loop.sock_recvfrom(channel, 65535)
                    if json.loads(block).get("agents") == []:
                        break
            self.assertFalse(self.station.frame)

    async def test_controller_capacity_is_released_on_disconnect(self):
        clients = [await self.controller() for _ in range(7)]
        await self.reject_ws(
            "/control", 429, origin=self.origin, params={"token": self.token}
        )
        await clients[0].close()
        await eventually(lambda: len(self.station.controllers) == 6)
        replacement = await self.controller()
        await replacement.send_json({"type": "ping", "id": 9})
        self.assertEqual((await receive(replacement, "pong"))["id"], 9)
        self.assertFalse(self.renderers)

    async def test_parallel_viewers_share_one_verified_launch(self):
        await self.install()
        started, allow = threading.Event(), threading.Event()
        verify = self.station.game.installer.verify

        def delayed():
            started.set()
            if not allow.wait(5):
                raise AssertionError("verification test stalled")
            return verify()

        with patch.object(
            self.station.game.installer, "verify", side_effect=delayed
        ) as checks:
            try:
                first = await self.client.ws_connect(
                    "/screen",
                    origin=self.origin,
                    params={"token": self.token, "map": "3"},
                )
                await receive(first, "config")
                await eventually(started.is_set)
                launch = self.station.load
                second = await self.client.ws_connect(
                    "/screen",
                    origin=self.origin,
                    params={"token": self.token, "map": "1"},
                )
                await receive(second, "config")
                self.assertIs(launch, self.station.load)
                self.assertFalse(self.renderers)
            finally:
                allow.set()
            await asyncio.wait_for(launch, 5)
            self.assertEqual(checks.call_count, 1)
        self.assertEqual(len(self.renderers), 1)
        self.assertIn("-CanopyMap=3", self.renderers[0].command)
        self.assertEqual(len(self.station.gate.viewers), 2)

    async def test_queued_cad_focus_is_reissued_after_exposure_changes(self):
        studio = self.station.production
        for index in range(4):
            self.assertTrue(studio.model({"id": f"{index + 1:024x}", "format": "glb"}))
        focus = studio.focus
        self.assertIs(focus, studio.models[0])
        revision = studio.revision
        ctrl = await self.controller()
        with patch.object(self.station.bus, "send") as send:
            for enabled in (False, True):
                await ctrl.send_json({"type": "detail", "value": enabled})
                await eventually(lambda: self.station.expose == enabled)
                frames = [
                    c.args[0]
                    for c in send.call_args_list
                    if c.args[0].get("type") == "workshop"
                ]
                self.assertGreater(frames[-1]["revision"], revision)
                self.assertEqual(frames[-1]["focus"], focus.wire() if enabled else None)
                revision = frames[-1]["revision"]
        await ctrl.close()

    async def test_detached_progress_has_no_desktop_privileges(self):
        await self.install()
        video = await self.viewer()
        line = self.station.production
        for i in range(4):
            self.assertTrue(line.model({"id": f"{i + 1:024x}", "format": "glb"}))
        active = line.bays[0]
        waiting = line.models[0]
        await video.close()
        await eventually(lambda: not self.station.gate.viewers)
        await eventually(lambda: not self.station.stats)

        def update(ticket, fraction, **flags):
            self.station.on_stats(
                dict(
                    type="stats",
                    map=3,
                    view="code",
                    selected=0,
                    ready=True,
                    workshop=dict(
                        bays=[
                            dict(ticket=ticket, fraction=fraction, **flags),
                            None,
                            None,
                        ]
                    ),
                )
            )

        update("bad", 1.0, complete=True)
        self.assertIs(line.bays[0], active)
        update(active.ticket, 0.72)
        update(active.ticket, 0.12)
        self.assertEqual(active.fraction, 0.72)
        update(active.ticket, 1.0, complete=True)
        self.assertEqual(line.completed, 1)
        self.assertIs(line.bays[0], waiting)
        update(active.ticket, 1.0, complete=True)
        self.assertEqual(line.completed, 1)
        self.assertEqual(self.station.stats, {})
        self.assertFalse(self.station.selected_uid)
        self.assertFalse(self.station.camera_supported)

    async def test_renderer_only_idles_after_the_last_viewer_leaves(self):
        await self.install()
        first, second = await self.viewer(), await self.viewer()
        await first.close()
        await eventually(lambda: len(self.station.gate.viewers) == 1)
        self.station.unused_since = time.monotonic() - self.station.args.idle - 2
        await eventually(lambda: self.station.unused_since is None)
        self.assertTrue(self.station.game.alive)
        await second.close()
        await eventually(lambda: not self.station.gate.viewers)
        self.assertEqual(self.station.frame_budget(), 12)
        self.station.unused_since = time.monotonic() - self.station.args.idle - 2
        with patch.object(server, "ample_memory", return_value=True):
            self.assertEqual(self.station.frame_budget(), 0, "Nothing is drawn for nobody")
            await asyncio.sleep(1.3)
            self.assertTrue(self.station.game.alive)
        with patch.object(server, "ample_memory", return_value=False):
            await eventually(lambda: not self.station.game.alive)
        self.assertFalse(self.station.stats)
        self.assertEqual(self.renderers[0].returncode, 0)

    async def test_a_desktop_click_starts_the_game_before_its_window_connects(self):
        await self.install()
        self.station.expected = True
        self.station.arrive()
        await eventually(lambda: self.station.game.alive)
        self.assertFalse(self.station.gate.viewers)
        video = await self.viewer()
        self.assertEqual(len(self.renderers), 1, "The window joins the running game")
        await video.close()

    async def test_a_changed_game_is_stopped_after_its_quick_start(self):
        await self.install()
        self.assertTrue(await asyncio.to_thread(self.station.game.installer.verify))
        video = await self.viewer()
        self.assertTrue(self.station.game.unverified)
        mesh = next(self.station.game.installer.scene.glob("*.cny"))
        mesh.write_bytes(mesh.read_bytes()[::-1])
        self.station.game.launched -= server.VERIFY_AFTER
        with self.assertLogs("station.process", level="ERROR"):
            await eventually(lambda: self.station.game.state == "damaged")
        self.assertFalse(self.station.game.alive)
        await video.close()

    async def test_an_early_start_is_repeated_for_a_browser_without_h264(self):
        await self.install()
        self.station.expected = True
        self.station.arrive()
        await eventually(lambda: self.station.game.alive)
        video = await self.viewer(profile="compat")
        await eventually(lambda: len(self.renderers) == 2 and self.station.game.alive)
        self.assertIn("-PixelStreamingWebRTCFps=30", self.renderers[-1].command)
        await video.close()

    async def test_shutdown_releases_background_work_and_sockets(self):
        await self.install()
        viewer = await self.viewer()
        engine = await self.engine()
        controller = await self.controller()
        await receive(controller, "frame")
        await asyncio.wait_for(self.client.close(), 5)
        self.assertTrue(viewer.closed and engine.closed and controller.closed)
        self.assertFalse(self.station.game.alive)
        self.assertFalse(self.station.controllers)
        self.assertTrue(all(task.done() for task in self.station.background))
        self.assertTrue(self.station.bus.transport.is_closing())
        self.assertFalse(self.station.gate.viewers)
        self.assertFalse(self.station.gate.registered)

    async def test_last_screen_revokes_excerpts_while_a_gate_remains(self):
        await self.install()
        self.write_feed_fixture()
        video = await self.viewer()
        gate = await self.controller()
        await gate.send_json({"type": "display", "value": "gate"})
        await receive(gate, "frame")
        packet = {"type": "stats", "map": 0, "selected": 0, "ready": True}
        self.station.on_stats(packet)
        await receive(gate, "frame", lambda data: "approved0()" in str(data))
        await video.close()
        await eventually(lambda: not self.station.gate.viewers)
        await eventually(lambda: not self.station.stats)
        self.assertNotIn("excerpt", str(self.station.frame))
        self.station.on_stats(packet)
        self.assertEqual(self.station.stats, {})
        second = await self.controller()
        self.assertNotIn("excerpt", str(await receive(second, "frame")))
        await gate.close()
        await second.close()

    async def test_missing_stats_are_not_repeated_and_late_receipt_is_ineligible(self):
        ctrl, button = await self.offer_edit(
            "html", "<main><h1>On the desk</h1></main>"
        )
        self.station.stats_at -= 8
        self.assertFalse(self.station.render_attached())
        self.assertEqual((await self.post("/from-desk", json=button)).status, 409)
        await eventually(
            lambda: not self.station.stats and "excerpt" not in str(self.station.frame)
        )
        self.assertIsNone(self.station.site)
        await ctrl.close()

    async def test_invalid_load_counters_and_unexpected_renderer_exit(self):
        await self.install()
        self.write_feed_fixture()
        await self.viewer()
        ctrl = await self.controller()
        await receive(ctrl, "frame")
        event = {
            "type": "stats",
            "ready": False,
            "map": 2,
            "selected": -1,
            "load": 2,
        }
        for invalid in ({"load": -1}, {"load": True}, {"load": "1"}, {"map": 4}, {"ready": 1}):
            self.station.on_stats({**event, **invalid})
            self.assertEqual(self.station.stats, {})
        self.station.on_stats(event)
        self.assertEqual((await receive(ctrl, "stats"))["load"], 2)
        self.station.on_stats({"type": "stats", "ready": True, "map": 2, "selected": 0})
        await receive(ctrl, "frame", lambda data: "approved0()" in str(data))
        self.assertTrue(self.station.render_attached())
        with self.assertLogs("station.process", level="ERROR"):
            self.station.game.process.returncode = 45
            await eventually(lambda: self.station.game.state == "error")
        self.assertEqual(self.station.stats, {})
        self.assertNotIn("excerpt", str(self.station.frame))
        await ctrl.close()

    async def test_selection_change_revokes_cache_and_filters_invalid_pins(self):
        await self.install()
        await self.viewer()
        self.write_feed_fixture()
        ctrl = await self.controller()
        await receive(ctrl, "frame")
        base = {
            "type": "stats",
            "ready": True,
            "map": 1,
            "selected": 0,
            "fps": 38.1,
            "pins": [[0, 512, 719]],
        }
        self.station.on_stats({**base, "unlisted": "PRIVATE_VALUE"})
        await receive(ctrl, "frame", lambda p: "approved0()" in str(p))
        self.assertNotIn("PRIVATE", str(self.station.stats))
        for bad in (
            None,
            [[]],
            [[38, 0, 0]],
            [[0, -1, 0]],
            [[0, 0, 1.1]],
            [[0, 0, 10001]],
            [[0, 0, 0]] * 39,
        ):
            self.station.on_stats({**base, "selected": 1, "pins": bad})
            self.assertEqual(self.station.stats["selected"], 0)
        self.station.on_stats({**base, "selected": 1})
        self.assertNotIn("approved0()", str(self.station.frame))
        current = await receive(ctrl, "frame", lambda p: "approved1()" in str(p))
        self.assertNotIn("approved0()", str(current))

    async def test_linked_edit_requires_explicit_root_and_matching_project(self):
        self.write_feed_fixture()
        app = self.data.parent
        registration = app / ".git" / "worktrees" / "branch"
        registration.mkdir(parents=True)
        other = self.root / "Branch"
        (registration / "gitdir").write_text(str(other / ".git"), encoding="utf-8")
        path = str(other / "src" / "paper.py")
        with contextlib.closing(
            sqlite3.connect(self.data / "agent_chat.db", isolation_level=None)
        ) as db:
            db.execute(
                "UPDATE agent_chat_sessions SET cwd=? WHERE session_id='PRIVATE_SESSION_0'",
                (str(app),),
            )
            for seq, extra in (
                (6, {"name": "Edit", "input": {"Path": path}}),
                (
                    7,
                    {
                        "is_error": False,
                        "output": {
                            "diffs": [
                                {
                                    "path": path,
                                    "oldText": "old()",
                                    "newText": "branch()",
                                }
                            ]
                        },
                    },
                ),
            ):
                body = json.dumps(
                    {"turn_id": "PRIVATE_TURN", "call_id": "edit", **extra}
                )
                db.execute(
                    "UPDATE agent_chat_events SET payload=? WHERE seq=?", (body, seq)
                )
        blocked = self.station.refresh_feed()
        seats = [a["id"] for a in blocked.roster()["agents"]]
        self.assertEqual(len(seats), 2)
        self.assertFalse(blocked.frame(seats)["excerpts"])
        (self.base / "workspaces.json").write_text(
            json.dumps([str(app)]), encoding="utf-8"
        )
        self.station.roots = server.allowed_roots(self.base)
        projection = self.station.refresh_feed().frame(seats)
        self.assertEqual(list(projection["excerpts"]), seats[:1])
        self.assertEqual(
            projection["excerpts"][seats[0]]["lines"], ["-old()", "+branch()"]
        )
        self.assertFalse(other.exists())
        self.assertEqual(list(projection.pop("work")), seats)
        self.assert_public(projection)


if __name__ == "__main__":
    unittest.main()
