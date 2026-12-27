"""Synthetic control protocol, seat assignment and authenticated datagrams."""

from __future__ import annotations

import json
import math
import unittest

from station.control import SEATS, Seats, Tunnel, parse_command, valid_helm


class CommandTests(unittest.TestCase):
    def test_helm(self):
        for view in range(1, 5):
            command = dict(type="helm", value=view, x=-1, y=1)
            self.assertEqual(parse_command(command), command)
        for value in (0, 5, True, 1.5, "1"):
            self.assertIsNone(parse_command(dict(type="helm", value=value)))
        self.assertIsNone(parse_command(dict(type="helm", value=1, x=math.nan)))

    def test_instrument_projection(self):
        state = dict(power=True, auto=False, detail=True, speed=-1, wheel=0.2, handle=1, lights=-1)
        event = dict(view="ferry", ferryView=2, helm=state)
        state["rim"] = dict(x=0.55, y=0.62)
        self.assertTrue(valid_helm(event))
        self.assertFalse(valid_helm(dict(event, ferryView=3)))
        self.assertFalse(valid_helm(dict(event, view="home")))
        self.assertFalse(valid_helm(dict(event, helm=dict(state, note="unexpected"))))
        state["rim"]["x"] = math.inf
        self.assertFalse(valid_helm(event))

    def test_cockpit_commands(self):
        for action in ("view", "power", "auto", "chart", "lights"):
            command = dict(type="helm", value=2, x=0, y=0, action=action)
            self.assertEqual(parse_command(command), command)
        command = dict(type="helm", value=2, x=-0.3, y=0.6, lever=True)
        self.assertEqual(parse_command(command), command)
        self.assertIsNone(parse_command(dict(command, action="unknown")))
        self.assertIsNone(parse_command(dict(command, lever=1)))

    def test_pilot_only_accepts_bounded_control_states(self):
        for command in (
            "board",
            "seat",
            "cabin",
            "chase",
            "start",
            "stop",
            "leave",
            "cancel",
            "reset",
        ):
            packet = {"type": "flight", "value": command}
            self.assertEqual(parse_command({**packet, "cut": True, "mask": 5000}), packet)
        for mask in (-1, True, "12", 2048, 1.1, None):
            self.assertIsNone(parse_command({"type": "flight", "value": "keys", "mask": mask}))
        for mask in (0, 1, 2047):
            packet = {"type": "flight", "value": "keys", "mask": mask}
            self.assertEqual(parse_command(packet), packet)
        self.assertIsNone(parse_command({"type": "flight", "value": "look", "x": 1.1, "y": 0}))
        self.assertIsNone(
            parse_command({"type": "flight", "value": "look", "x": 0.2, "y": math.nan})
        )
        self.assertIsNone(parse_command({"type": "flight", "value": "teleport"}))

    def test_player_input(self):
        movement = {"type": "stride", "value": True, "x": -1, "y": 1}
        self.assertEqual(parse_command(movement), movement)
        for invalid in ({"x": math.nan}, {"y": 1.01}, {"x": True}, {"value": 1}):
            self.assertIsNone(parse_command(movement | invalid))
        self.assertEqual(parse_command({"type": "jump"}), {"type": "jump"})
        view = {"type": "view", "value": "player"}
        self.assertEqual(parse_command(view), view)

    def test_numeric_bounds_and_strict_types(self):
        for kind, low, high in (("time", 0, 24), ("rise", -1, 1), ("rate", 0.12, 3)):
            for value in (low, (low + high) / 2, high):
                with self.subTest(kind=kind, value=value):
                    message = {"type": kind, "value": value}
                    self.assertEqual(parse_command(message), message)
            for value in (
                low - 0.01,
                high + 0.01,
                math.nan,
                math.inf,
                -math.inf,
                True,
                "1",
                None,
                {},
                10**400,
            ):
                with self.subTest(kind=kind, value=value):
                    self.assertIsNone(parse_command({"type": kind, "value": value}))

    def test_discrete_seats_maps_and_camera_views(self):
        for kind in ("seat", "face", "hands", "code", "team", "map"):
            limit = 4 if kind == "map" else SEATS
            for value in (0, limit - 1):
                command = {"type": kind, "value": value, "cut": True}
                self.assertEqual(parse_command(command), command)
            for value in (-1, limit, 0.0, False, None, "1", [2]):
                self.assertIsNone(parse_command({"type": kind, "value": value}))
        for view in (
            "home",
            "model",
            "nozzle",
            "edition",
            "proofing",
            "plotter",
            "print",
            "map",
            "garden",
            "line",
            "walk",
            "ride",
        ):
            self.assertEqual(
                parse_command({"type": "view", "value": view}),
                {"type": "view", "value": view},
            )
        for view in ("hands", "code", "seat", "face"):
            command = {"type": "view", "value": view}
            self.assertIsNone(parse_command(command))
            self.assertEqual(parse_command({**command, "seat": 37}), {**command, "seat": 37})
            for bad in (False, None, 38, "0", -1):
                self.assertIsNone(parse_command({**command, "seat": bad}))
        for bad in ("arbitrary", {}, None, False, "../../file"):
            self.assertIsNone(parse_command({"type": "view", "value": bad}))
        self.assertIsNone(parse_command({"type": "view", "value": "home", "seat": 7}))
        self.assertEqual(
            parse_command({"type": "code", "value": 7, "cameraSerial": 50}),
            {"type": "code", "value": 7},
        )

    def test_normalized_gestures_drop_unrelated_fields(self):
        for kind in ("pan", "orbit", "pick", "zoom"):
            low = 0 if kind == "pick" else -1
            base = {"type": kind, "x": low, "y": 1}
            if kind == "zoom":
                base["value"] = -0.5
            self.assertEqual(parse_command({**base, "nonce": "client", "path": "PRIVATE"}), base)
            for axis in ("x", "y"):
                for bad in (low - 0.001, 1.01, "0.5", True, math.nan):
                    self.assertIsNone(parse_command({**base, axis: bad}))
        self.assertIsNone(parse_command({"type": "zoom", "value": 1.1}))
        self.assertEqual(
            parse_command({"type": "zoom", "value": 0.5}),
            {
                "type": "zoom",
                "x": 0,
                "y": 0,
                "value": 0.5,
            },
        )

    def test_only_known_switches_commands_and_languages(self):
        for kind in ("cycle", "pause", "detail", "drift", "eco"):
            for value in (True, False):
                command = {"type": kind, "value": value}
                self.assertEqual(parse_command({**command, "cut": 1, "id": "PRIVATE"}), command)
            for bad in ("true", 1, None):
                self.assertIsNone(parse_command({"type": kind, "value": bad}))
        for where in ("visible", "hidden", "gate"):
            event = {"type": "display", "value": where}
            self.assertEqual(parse_command(event), event)
        for bad in (None, True, 0, "minimized", []):
            self.assertIsNone(parse_command({"type": "display", "value": bad}))
        for lang in ("de", "en", "es", "pt", "zh"):
            command = {"type": "lang", "value": lang}
            self.assertEqual(parse_command(command), command)
        for kind in ("original", "reprint"):
            self.assertEqual(
                parse_command({"type": kind, "value": "PRIVATE", "path": "PRIVATE"}),
                {"type": kind},
            )
        for bad in (
            None,
            [],
            "pause",
            {},
            {"type": []},
            {"type": "lang", "value": "unknown"},
            {"type": "lang", "value": []},
            {"type": "quit"},
            {"type": "heartbeat"},
            {"type": "frame", "agents": []},
            {"type": "object", "value": "PRIVATE"},
        ):
            self.assertIsNone(parse_command(bad))


class SeatTests(unittest.TestCase):
    def test_reorder_restart_and_removal_do_not_move_unrelated_seats(self):
        seats = Seats()
        a, b = {"id": "a"}, {"id": "b"}
        seats.assign({"agents": [a, b]})
        replacement = {"id": "a", "state": "done"}
        rows = seats.assign({"agents": [b, replacement]})
        self.assertEqual(len(rows), 38)
        self.assertEqual(rows[:2], [replacement, b])
        self.assertEqual(seats.identity(0), "a")
        self.assertEqual(seats.identity(-1), "")
        self.assertEqual(seats.identity(38), "")
        seats.assign({"agents": [b]})
        self.assertEqual(seats.identity(0), "")
        self.assertEqual(seats.identity(1), "b")
        seats.assign({"agents": []})
        self.assertFalse(any(seats.positions))
        self.assertFalse(seats.by_id)

    def test_delegates_prefer_the_same_island_and_overflow_is_bounded(self):
        seats = Seats()
        rows = [{"id": str(i)} for i in range(41)]
        seats.assign({"agents": rows})
        self.assertEqual(len(seats.by_id), SEATS)
        self.assertNotIn("38", seats.by_id)
        # 4 and 7 are open. Prefer 7 on the parent's island to the first free slot.
        child = {"id": "new", "parent_id": "6"}
        seats.assign({"agents": [child, *[r for r in rows[:38] if r["id"] not in ("4", "7")]]})
        self.assertEqual(seats.identity(7), "new")
        self.assertEqual(seats.identity(6), "6")
        self.assertEqual(seats.identity(4), "")


class DatagramTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.sent = []
        self.tunnel = Tunnel(self.events.append)
        self.peer = ("127.0.0.1", 52901)
        self.tunnel.connection_made(self)

    def get_extra_info(self, name):
        self.assertEqual(name, "sockname")
        return "127.0.0.1", 52900

    def sendto(self, block, target):
        self.sent.append((json.loads(block), target))

    def packet(self, **fields):
        return json.dumps(
            {"type": "stats", "nonce": self.tunnel.nonce, "selected": -1, **fields}
        ).encode()

    def test_only_the_first_authenticated_loopback_peer_can_publish(self):
        self.assertEqual(self.tunnel.port, 52900)
        self.tunnel.send({"type": "time", "value": 16.5})
        self.assertFalse(self.sent)
        for data in (
            b"{",
            b"[]",
            b"\xff",
            b"{}",
            self.packet(nonce="wrong"),
            self.packet(type="quit"),
        ):
            self.tunnel.datagram_received(data, self.peer)
        self.tunnel.datagram_received(self.packet(), ("192.0.2.1", self.peer[1]))
        self.assertIsNone(self.tunnel.peer)
        self.assertFalse(self.events)
        self.tunnel.datagram_received(self.packet(fps=44.5), self.peer)
        self.assertEqual(self.tunnel.peer, self.peer)
        self.assertGreater(self.tunnel.last, 0)
        self.assertEqual(self.events, [{"type": "stats", "fps": 44.5, "selected": -1}])
        self.tunnel.datagram_received(self.packet(fps=60), ("127.0.0.1", self.peer[1] + 1))
        self.assertEqual(len(self.events), 1)
        self.tunnel.send({"type": "map", "value": 2, "nonce": "client"})
        self.assertEqual(
            self.sent,
            [({"type": "map", "value": 2, "nonce": self.tunnel.nonce}, self.peer)],
        )

    def test_new_launch_invalidates_the_previous_handshake(self):
        old = self.packet()
        self.tunnel.datagram_received(old, self.peer)
        self.tunnel.reset()
        self.tunnel.datagram_received(old, self.peer)
        self.assertIsNone(self.tunnel.peer)
        self.assertEqual(self.tunnel.last, 0.0)
        self.tunnel.datagram_received(self.packet(), self.peer)
        self.assertEqual(len(self.events), 2)

    def test_full_floor_keeps_receipts_and_selected_code_with_multibyte_names(self):
        self.tunnel.datagram_received(self.packet(), self.peer)
        row = {
            "id": "a" * 20,
            "parent_id": "b" * 20,
            "receipt": "c" * 20,
            "thread": "d" * 64,
            "badge": "ABCDEF",
            "label": "𠮷" * 48,
            "runner": "𠮷" * 48,
            "project": "𠮷" * 80,
            "state": "running",
            "activity": "delegating",
            "active": True,
            "updated_ms": 1700000000000,
            "shell": "python -m ruff check",
            "shell_state": "running",
            "checks_passed": 384,
            "checks_failed": 384,
            "files": 768,
            "limited": False,
            "recent": [["delegating", "cancelled", 1700000000000 + i] for i in range(4)],
        }
        actors = [row.copy() for i in range(38)]
        excerpt = {
            "agent_id": row["id"],
            "name": "𠮷" * 119 + ".html",
            "lines": ["𠮷" * 120] * 12,
            "kind": "code",
            "at_ms": 1700000000000,
        }
        actors[3]["excerpt"] = excerpt
        outgoing = {
            "type": "frame",
            "agents": actors,
            "site": {"heading": "a" * 6400},
            "words": {"probe": "b" * 2800},
            "history": {"series": [4] * 7},
        }
        self.tunnel.send(outgoing)
        delivered = self.sent[0][0]
        self.assertLessEqual(
            len(json.dumps(delivered, ensure_ascii=False, separators=(",", ":")).encode()),
            61500,
        )
        self.assertEqual(delivered["agents"][3]["excerpt"], excerpt)
        self.assertEqual(delivered["site"], outgoing["site"])
        self.assertTrue(
            all(
                person["recent"] == row["recent"] and "thread" not in person
                for person in delivered["agents"]
            )
        )
        self.assertEqual(actors[0]["project"], "𠮷" * 80)
        self.assertEqual(actors[0]["thread"], "d" * 64)

    def test_datagram_budget_is_counted_in_bytes_and_disallows_nonfinite_values(self):
        self.tunnel.datagram_received(self.packet(), self.peer)
        for value in ("\u2600" * 21000, math.nan, math.inf):
            with self.assertRaises(ValueError):
                self.tunnel.send({"type": "frame", "test": value})
        self.assertFalse(self.sent)


if __name__ == "__main__":
    unittest.main()
