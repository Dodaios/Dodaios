"""The camera can change lenses without carrying an old display into a new turn.

Only in-memory fakes and a temporary directory. No listener, game or real account.
"""

from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aiohttp import WSMsgType, web

from station import server


class Wire:
    closed = False

    def __init__(self):
        self.events = asyncio.Queue()
        self.sent = []

    async def prepare(self, _request):
        pass

    async def send_json(self, msg, **options):
        self.sent.append(copy.deepcopy(msg))

    async def __aiter__(self):
        while True:
            command = await self.events.get()
            if command is None:
                return
            yield SimpleNamespace(type=WSMsgType.TEXT, data=json.dumps(command))


def person(number):
    return dict(
        id=str(number) * 20,
        receipt="c" * 20,
        active=True,
        state="running",
        updated_ms=int(time.time() * 1000),
        runner="local",
    )


class Feed:
    def __init__(self):
        self.actors = [person(1), person(2)]
        self.online = True
        self.reads = 0

    def frame(self, ids):
        self.reads += 1
        return dict(
            online=self.online,
            agents=copy.deepcopy(self.actors),
            excerpts={
                actor["id"]: dict(
                    agent_id=actor["id"],
                    artifact="obj",
                    at_ms=123,
                    name="part.obj",
                    lines=["bench-" + actor["receipt"][:4]],
                )
                for actor in self.actors
                if actor["id"] in ids
            },
            work={i: [[7, "command", "running", 123, None, "step-" + i[:4]]] for i in ids},
        )


def stats(serial=0, **updates):
    return {
        **dict(
            type="stats",
            map=0,
            ready=True,
            view="seat",
            selected=0,
            cameraSerial=serial,
        ),
        **updates,
    }


async def until(condition):
    async with asyncio.timeout(4):
        while not condition():
            await asyncio.sleep(0.005)


class CameraPrivacy(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        s = self.station = server.Station(
            SimpleNamespace(
                base=home,
                data=home,
                quality="4k",
                port=7855,
                editor=None,
                game=None,
                idle=15,
            )
        )
        s.game = SimpleNamespace(
            alive=True,
            stopping=False,
            unverified=False,
            state="playing",
            status=lambda: {"installed": True},
            staging=True,
            resolution="4k",
            graphics="ultra",
            tick=lambda: None,
        )
        self.native = []
        s.bus = SimpleNamespace(send=lambda msg: self.native.append(copy.deepcopy(msg)))
        s.gate.viewers["first"] = object()
        self.wire = Wire()
        s.controllers.add(self.wire)
        self.feed = s.feed = Feed()
        s.history = SimpleNamespace(sample=lambda snapshot: {})
        s.refresh_roots = time.monotonic() + 120
        s.seats.assign(self.feed.frame([]))
        s.on_stats(stats(selected=-1, view="home"))
        s.on_stats(stats())
        await self.project()
        self.assertIn("bench-cccc", str(s.frame))
        self.native.clear()

    def frames(self):
        return [r for r in self.native if r["type"] == "frame"]

    async def project(self):
        n = len(self.frames())
        task = asyncio.create_task(self.station.observe())
        try:
            await until(lambda: len(self.frames()) > n or task.done())
            if task.done():
                await task
            self.assertTrue(self.frames()[-1].get("projecting"))
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_a_walk_shows_neighbours_only_in_the_picture_and_only_with_permission(self):
        s = self.station
        s.on_stats(stats(selected=-1, view="player", near=[1]))
        n = len(self.frames())
        task = asyncio.create_task(s.observe())
        try:
            await until(lambda: any("step-2222" in str(f) for f in self.frames()[n:]))
            scene = self.frames()[-1]
            self.assertFalse(scene["projecting"])
            self.assertNotIn("excerpt", scene["agents"][0])
            self.assertEqual(scene["agents"][1]["excerpt"]["agent_id"], "2" * 20)
            self.assertNotIn("excerpt", str(s.frame))
            self.assertNotIn("step-", str(s.frame))
            s.expose = False
            s.redact()
            s.recheck.set()
            n = len(self.frames())
            await until(lambda: len(self.frames()) > n)
            self.assertNotIn("excerpt", str(self.frames()[n - 1 :]))
            self.assertNotIn("step-", str(self.frames()[n - 1 :]))
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        for near in ([0] * 2, [38], [True], list(range(7)), "0", None):
            before = s.stats
            s.on_stats(stats(selected=-1, view="player", near=near))
            self.assertIs(s.stats, before)

    def redacted(self):
        self.assertTrue(self.frames())
        self.assertFalse(self.frames()[-1].get("projecting"))
        self.assertNotIn("excerpt", str(self.frames()[-1]))
        self.assertNotIn("excerpt", str(self.station.frame))

    async def controller(self):
        w = Wire()
        with patch.object(server.web, "WebSocketResponse", return_value=w):
            task = asyncio.create_task(self.station.control(object()))
            await until(lambda: w.sent or task.done())
            if task.done():
                await task

        async def close():
            await w.events.put(None)
            await asyncio.wait_for(task, timeout=4)

        self.addAsyncCleanup(close)
        return w

    async def test_each_same_lens_preserves_native_pixels_only(self):
        s = self.station
        w = await self.controller()
        for serial, view in enumerate(
            ("trio", "tools", "files", "code", "face", "hands", "seat", "trio"), 1
        ):
            with self.subTest(view=view, serial=serial):
                self.native.clear()
                before = s.generation
                command = (
                    dict(type="view", value=view, seat=0)
                    if serial % 2
                    else dict(type=view, value=0)
                )
                await w.events.put(command)
                await until(lambda: s.camera_pending is not None)
                self.assertEqual(s.camera_pending["cameraSerial"], serial)
                self.assertEqual(s.generation, before + 1)
                self.assertNotIn("excerpt", str(s.frame))
                self.assertFalse(self.frames())
                s.on_stats(stats(serial - 1, view="code"))
                self.assertIsNotNone(s.camera_pending)
                s.on_stats(stats(serial, view=view))
                self.assertIsNone(s.camera_pending)
                self.assertFalse(self.frames())
                self.assertNotIn("excerpt", str(s.frame))
                await self.project()
                self.assertIn("bench-cccc", str(s.frame))
                self.assertTrue(all(f.get("projecting") for f in self.frames()))

    async def test_cad_without_an_open_file_keeps_its_loan(self):
        s = self.station
        s.frame["agents"][0].pop("excerpt")
        s.request_camera(dict(type="tools", value=0))
        s.on_stats(stats(1, view="tools"))
        self.assertFalse(self.frames())
        await self.project()
        self.assertEqual(len(self.frames()), 1)

    async def test_no_hold_without_stable_actor_renderer_and_online_roster(self):
        s = self.station
        for changes in (
            {"camera_supported": False},
            {"expose": False},
            {"stats_at": 0},
            {"selected_uid": "b" * 20},
            {"_displayed_at": 0},
            {"frame": {**s.frame, "online": False}},
            {"stats": {**s.stats, "view": "free"}},
            {"stats": {**s.stats, "map": 3}},
            {"stats": {**s.stats, "ready": False}},
            {"controllers": set()},
        ):
            with self.subTest(changes=list(changes)):
                with patch.dict(vars(s), changes):
                    s.request_camera(dict(type="tools", value=0))
                    self.redacted()
                self.native.clear()
        for field, value in (
            ("id", "a" * 20),
            ("receipt", "d" * 20),
            ("state", "stale"),
            ("state", "cancelled"),
            ("state", "error"),
            ("active", False),
        ):
            with self.subTest(key=field, value=value), patch.dict(vars(s)):
                with patch.dict(s.seats.positions[0], {field: value}):
                    s.request_camera(dict(type="trio", value=0))
                    self.redacted()
                self.native.clear()
        for selected in (1, -1):
            with self.subTest(selected=selected), patch.dict(vars(s)):
                s.stats = {**s.stats, "selected": selected}
                s.request_camera(dict(type="code", value=0))
                self.redacted()
                self.native.clear()

    async def test_different_desk_map_team_unscoped_pick_and_repeated_pending(self):
        s = self.station
        for command in (
            dict(type="seat", value=1),
            dict(type="view", value="files", seat=1),
            dict(type="map", value=0),
            dict(type="team", value=0),
            dict(type="pick", x=0.3, y=0.4),
            dict(type="view", value="home"),
        ):
            with self.subTest(command=command), patch.dict(vars(s)):
                s.request_camera(command)
                self.redacted()
                self.native.clear()
        s.request_camera(dict(type="code", value=0))
        self.assertFalse(self.frames())
        s.request_camera(dict(type="seat", value=0))
        self.redacted()
        s.on_stats(stats(1, view="code"))
        self.assertEqual(s.camera_pending["cameraSerial"], 2)
        self.redacted()

    async def test_wrong_ack_fails_closed_even_after_valid_request(self):
        s = self.station
        for change in (
            dict(selected=1),
            dict(view="hands"),
            dict(ready=False),
            dict(map=1),
            dict(selected=-1, view="home"),
        ):
            with self.subTest(change=change), patch.dict(vars(s)):
                s.request_camera(dict(type="tools", value=0))
                self.assertFalse(self.frames())
                s.on_stats(stats(1, **{"view": "tools", **change}))
                self.redacted()
                self.assertEqual(s.camera_pending["value"], "home")
                self.assertFalse(s.selected_uid)
                self.native.clear()

    async def test_new_controller_and_detail_change_never_inherit_a_private_frame(self):
        s = self.station
        s.request_camera(dict(type="trio", value=0))
        self.assertFalse(self.frames())
        w = await self.controller()
        self.redacted()
        self.assertNotIn("bench-", str(w.sent))
        s.on_stats(stats(1, view="trio"))
        await self.project()
        self.native.clear()
        await w.events.put(dict(type="code", value=0))
        await until(lambda: s.camera_pending is not None)
        self.assertFalse(self.frames())
        await w.events.put(dict(type="detail", value=False))
        await until(lambda: not s.expose)
        self.redacted()
        s.on_stats(stats(2, view="code"))
        self.redacted()

    async def test_ack_timeout_forces_native_redaction_before_retry(self):
        s = self.station
        s.request_camera(dict(type="files", value=0))
        s.camera_sent_at = time.monotonic() - 1
        task = asyncio.create_task(s.watch())
        try:
            await until(lambda: bool(self.frames()) or task.done())
            if task.done():
                await task
            self.redacted()
            self.assertEqual(self.native[-1]["type"], "files")
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_a_racing_read_can_revoke_but_never_publish_while_pending(self):
        s = self.station
        entered = threading.Event()
        release = threading.Event()
        original = self.feed.frame

        def delayed(ids):
            entered.set()
            if not release.wait(5):
                raise AssertionError("Reader timed out")
            return original(ids)

        with patch.object(self.feed, "frame", side_effect=delayed):
            task = asyncio.create_task(s.observe())
            try:
                await until(entered.is_set)
                s.request_camera(dict(type="code", value=0))
                self.assertFalse(self.frames())
                self.feed.actors[0]["receipt"] = "f" * 20
                release.set()
                await until(lambda: s.camera_serial == 2 or task.done())
                if task.done():
                    await task
                self.redacted()
                self.assertNotIn("bench-ffff", str(self.native))
                self.assertEqual(s.camera_pending["value"], "home")
                s.on_stats(stats(1, view="code"))
                self.assertEqual(s.camera_serial, 2)
            finally:
                release.set()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_matching_pending_read_waits_and_only_publishes_after_ack(self):
        s = self.station
        s.request_camera(dict(type="files", value=0))
        before = self.feed.reads
        task = asyncio.create_task(s.observe())
        try:
            await until(lambda: self.feed.reads > before or task.done())
            if task.done():
                await task
            self.assertFalse(self.frames())
            self.assertNotIn("excerpt", str(s.frame))
            s.on_stats(stats(1, view="files"))
            await until(lambda: self.frames() or task.done())
            if task.done():
                await task
            self.assertTrue(all(f.get("projecting") for f in self.frames()))
            self.assertIn("bench-cccc", str(s.frame))
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_unstable_roster_after_ack_revokes_the_retained_display(self):
        s = self.station
        for condition in (
            "replaced",
            "receipt",
            "duplicate",
            "offline",
            "cancelled",
            "stale",
            "absent",
        ):
            with (
                self.subTest(condition=condition),
                patch.dict(vars(s)),
                patch.dict(vars(self.feed)),
            ):
                self.native.clear()
                s.request_camera(dict(type="code", value=0))
                s.on_stats(stats(1, view="code"))
                self.assertFalse(self.frames())
                self.feed.actors = copy.deepcopy(self.feed.actors)
                actor = self.feed.actors[0]
                if condition == "replaced":
                    actor["id"] = "8" * 20
                elif condition == "receipt":
                    actor["receipt"] = "9" * 20
                elif condition == "duplicate":
                    self.feed.actors.append(actor.copy())
                elif condition == "offline":
                    self.feed.online = False
                elif condition == "absent":
                    self.feed.actors.pop(0)
                else:
                    actor.update(state=condition, active=False)
                task = asyncio.create_task(s.observe())
                try:
                    await until(lambda: self.frames() or task.done())
                    if task.done():
                        await task
                    self.redacted()
                    self.assertFalse(s.selected_uid)
                    self.assertEqual(s.camera_pending["value"], "home")
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

    async def test_detach_while_sampling_cannot_republish_stale_source(self):
        s = self.station
        s.request_camera(dict(type="code", value=0))
        s.on_stats(stats(1, view="code"))
        entered = threading.Event()
        release = threading.Event()

        def held(_snapshot):
            entered.set()
            if not release.wait(5):
                raise AssertionError("Reader timed out")
            return {}

        s.history.sample = held
        task = asyncio.create_task(s.observe())
        try:
            await until(entered.is_set)
            s.gate.viewers.clear()
            release.set()
            await until(lambda: self.frames() or task.done())
            if task.done():
                await task
            self.assertFalse(any(f.get("projecting") for f in self.frames()))
            self.redacted()
        finally:
            release.set()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_replica_loses_lease_on_detach_or_late_reconnect(self):
        s = self.station
        s.request_camera(dict(type="tools", value=0))
        s.revoke_selection()
        self.redacted()
        s.on_stats(stats(1, view="tools"))
        self.redacted()
        self.assertEqual(s.camera_pending["value"], "home")
        self.assertFalse(s.selected_uid)
        self.assertFalse(s.stats)

    async def test_in_flight_offer_is_never_valid_across_a_same_lens_move(self):
        s = self.station
        entered = threading.Event()
        release = threading.Event()

        def artifact(*_):
            entered.set()
            if not release.wait(5):
                raise AssertionError("Transfer timed out")
            return "obj", b"never imported"

        self.feed.artifact = artifact

        async def read():
            return json.dumps(
                dict(agent="1" * 20, receipt="c" * 20, at_ms=123, kind="obj")
            ).encode()

        request = SimpleNamespace(content_length=90, read=read)
        task = asyncio.create_task(s.from_desk(request))
        try:
            await until(entered.is_set)
            s.request_camera(dict(type="code", value=0))
            self.assertFalse(self.frames())
            release.set()
            with self.assertRaises(web.HTTPConflict):
                await task
            with self.assertRaises(web.HTTPConflict):
                await s.from_desk(request)
            s.on_stats(stats(1, view="code"))
            with self.assertRaises(web.HTTPConflict):
                await s.from_desk(request)
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
