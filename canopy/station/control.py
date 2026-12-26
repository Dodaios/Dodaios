"""Commands, stable seating and the local datagram link to Unreal."""

from __future__ import annotations

import asyncio
import json
import math
import secrets
import socket
import time
from typing import Any

VIEWS = frozenset(
    "home map player atrium studio model nozzle print proofing plotter edition library "
    "garden line ride walk history review "
    "seat code face hands trio tools files bay0 bay1 bay2 output kestrel "
    "tram ferry neighbors grove".split()
)
SEATS = 38
DISPLAY = 0


def in_range(number: Any, lo: float, hi: float) -> bool:
    return type(number) in (float, int) and lo <= number <= hi and math.isfinite(number)


def valid_helm(event: dict) -> bool:
    view = event.get("ferryView")
    state = event.get("helm")
    if event.get("view") != "ferry" or type(view) is not int or view not in range(5):
        return False
    if not isinstance(state, dict):
        return False
    fields = {"power", "auto", "detail", "speed", "wheel", "handle", "lights"}
    pins = {"start", "pilot", "lamp", "rim", "grip", "chart"} if view == 2 else set()
    if not fields <= state.keys() <= fields | pins:
        return False
    if any(type(state[k]) is not bool for k in ("power", "auto", "detail")):
        return False
    if not in_range(state["speed"], -1.21, 4.01) or not in_range(state["lights"], -1, 1):
        return False
    if any(not in_range(state[k], -1, 1) for k in ("wheel", "handle")):
        return False
    return all(
        isinstance(state[k], dict)
        and state[k].keys() == {"x", "y"}
        and all(in_range(v, 0, 1) for v in state[k].values())
        for k in pins & state.keys()
    )


def parse_command(data: Any) -> dict | None:
    if not isinstance(data, dict):
        return None
    kind = data.get("type")
    value = data.get("value")
    if not isinstance(kind, str):
        return None
    out = {"type": kind}
    if kind == "flight":
        if value == "keys":
            mask = data.get("mask")
            if type(mask) is not int or not 0 <= mask <= 2047:
                return None
            return {"type": kind, "value": value, "mask": mask}
        if value == "look":
            x, y = data.get("x"), data.get("y")
            if not in_range(x, -1, 1) or not in_range(y, -1, 1):
                return None
            return {"type": kind, "value": value, "x": x, "y": y}
        if value not in (
            "board",
            "seat",
            "cabin",
            "chase",
            "start",
            "stop",
            "leave",
            "reset",
            "cancel",
        ):
            return None
        return {"type": kind, "value": value}
    if kind in ("pause", "cycle", "drift", "detail", "eco", "automatic"):
        if type(value) is not bool:
            return None
    elif kind in (
        "seat",
        "code",
        "face",
        "hands",
        "trio",
        "tools",
        "files",
        "team",
        "map",
    ):
        if type(value) is not int or not 0 <= value < (4 if kind == "map" else SEATS):
            return None
    elif kind == "view":
        if not isinstance(value, str) or value not in VIEWS:
            return None
        seat = data.get("seat", -1)
        if type(seat) is not int or not -1 <= seat < SEATS:
            return None
        if (value in ("seat", "face", "code", "hands", "trio", "tools", "files")) != (seat >= 0):
            return None
        if seat >= 0:
            out["seat"] = seat
    elif kind == "jump":
        return out
    elif kind == "stride":
        if type(value) is not bool:
            return None
        for axis in ("x", "y"):
            if not in_range(data.get(axis), -1, 1):
                return None
            out[axis] = data[axis]
    elif kind in ("pan", "orbit", "zoom", "pick", "helm"):
        if kind == "helm":
            if type(value) is not int or not 1 <= value <= 4:
                return None
            out["value"] = value
            if "action" in data:
                if data["action"] not in ("lights", "chart", "power", "auto", "view"):
                    return None
                out["action"] = data["action"]
            if "lever" in data:
                if type(data["lever"]) is not bool:
                    return None
                out["lever"] = data["lever"]
        for key in ("x", "y"):
            p = data.get(key, 0)
            if not in_range(p, 0 if kind == "pick" else -1, 1):
                return None
            out[key] = p
        if kind != "zoom":
            return out
        if not in_range(value, -1, 1):
            return None
    elif kind in ("time", "rise", "rate"):
        limits = {"time": (0, 24), "rise": (-1, 1), "rate": (0.12, 3)}
        if not in_range(value, *limits[kind]):
            return None
    elif kind in ("original", "reprint"):
        return out
    elif kind == "display":
        if value not in ("visible", "hidden", "gate"):
            return None
    elif kind == "lang":
        if value not in ("en", "de", "es", "pt", "zh"):
            return None
    else:
        return None
    out["value"] = value
    if data.get("cut") is True:
        out["cut"] = True
    return out


class Seats:
    """Keep desks stable when updates reorder the list or subagents arrive."""

    def __init__(self):
        self.by_id: dict[str, int] = {}
        self.positions: list[dict | None] = [None] * SEATS

    def assign(self, snapshot: dict) -> list:
        current = snapshot["agents"][:SEATS]
        ids = {x["id"] for x in current}
        self.by_id = {key: n for key, n in self.by_id.items() if key in ids}
        free = set(range(SEATS)) - set(self.by_id.values())
        positions = [None] * SEATS
        for actor in current:
            uid = actor["id"]
            if uid not in self.by_id:
                parent = self.by_id.get(actor.get("parent_id", ""))
                if parent is not None:
                    pair = sorted(free, key=lambda n: (n // 4 != parent // 4, abs(n - parent), n))
                    pick = pair[0]
                else:
                    pick = min(free)
                free.remove(pick)
                self.by_id[uid] = pick
            positions[self.by_id[uid]] = actor
        self.positions = positions
        return positions

    def identity(self, seat: int) -> str:
        row = self.positions[seat] if 0 <= seat < len(self.positions) else None
        return row["id"] if row else ""


class Tunnel(asyncio.DatagramProtocol):
    """UE initiates a loopback-only exchange. Losing the station expires the game."""

    def __init__(self, sink):
        self.transport = None
        self.sink = sink
        self.reset()

    def connection_made(self, transport):
        self.transport = transport
        self.port = transport.get_extra_info("sockname")[1]

    async def reopen(self):
        # A Windows datagram transport can stop receiving after an ICMP port
        # unreachable from a renderer that has just quit. Allocate a distinct
        # endpoint for each process, then retire the previous receiver.
        old = self.transport
        self.reset()
        await asyncio.get_running_loop().create_datagram_endpoint(
            lambda: self, local_addr=("127.0.0.1", 0), family=socket.AF_INET
        )
        if old is not None:
            old.close()

    def reset(self):
        self.nonce = secrets.token_hex(24)
        self.peer = None
        self.last = 0.0
        self._priority_seat = -1

    def datagram_received(self, data: bytes, addr):
        if addr[0] != "127.0.0.1" or (self.peer and self.peer != addr):
            return
        try:
            event = json.loads(data)
        except (ValueError, RecursionError):
            return
        if not isinstance(event, dict) or event.get("type") != "stats":
            return
        if event.pop("nonce", None) != self.nonce:
            return
        self.peer = addr
        self.last = time.monotonic()
        # A hint solely for the byte budget. It never grants a projection.
        seat = event.get("selected")
        self._priority_seat = seat if type(seat) is int and 0 <= seat < SEATS else -1
        self.sink(event)

    def _pack(self, payload):
        return json.dumps(
            {**payload, "nonce": self.nonce},
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()

    def send(self, payload):
        if self.transport and self.peer:
            actors = payload.get("agents")
            roster = payload.get("type") == "frame" and isinstance(actors, list)
            if roster:
                # The desktop's thread digest is solely for the host. Do not
                # copy it onto the native link or modify the browser's rows.
                rows = [
                    {k: v for k, v in actor.items() if k != "thread"}
                    if isinstance(actor, dict)
                    else None
                    for actor in actors
                ]
                payload = {**payload, "agents": rows}
            block = self._pack(payload)
            if roster and len(block) > 61500:
                # Every close desk keeps its newest page before any desk loses all.
                for actor in rows:
                    if actor and actor.get("work"):
                        pages = [i for i, row in enumerate(actor["work"]) if row[-1]]
                        actor["work"] = [
                            [*row[:-1], None] if i in pages[:-1] and row[1] != "code" else row
                            for i, row in enumerate(actor["work"])
                            if row[1] != "code" or i in pages[-1:]
                        ]
                block = self._pack(payload)
            if roster and len(block) > 61500:
                # Desks beside the selected one lose their close-up first. With
                # nothing selected the first desk that has one keeps it.
                kept = self._priority_seat
                if kept < 0:
                    kept = next((i for i, a in enumerate(rows) if a and a.get("excerpt")), -1)
                for index, actor in enumerate(rows):
                    if actor and index != kept:
                        actor.pop("excerpt", None)
                        actor.pop("work", None)
                block = self._pack(payload)
            if roster and len(block) > 61500:
                # Preserve the selected terminal even when its seat has no
                # code excerpt. The current program remains on every desk.
                for index, actor in enumerate(rows):
                    if actor and index != self._priority_seat and not actor.get("excerpt"):
                        actor.pop("terminal", None)
                block = self._pack(payload)
            if roster and len(block) > 61500:
                # The server can host long four-byte names on all 38 desks.
                # Shorten secondary labels before any selected code, history,
                # evidence, activity or live state would be lost.
                for actor in rows:
                    if not actor:
                        continue
                    for field, cap in (("label", 20), ("project", 32)):
                        name = actor.get(field)
                        if isinstance(name, str) and len(name) > cap:
                            actor[field] = name[: cap - 1] + "…"
                            actor["limited"] = True
                block = self._pack(payload)
            if roster and len(block) > 61500:
                # The file rail is optional. Preserve the active edit even
                # with long CJK names in a fully occupied studio.
                for actor in rows:
                    if actor and isinstance(actor.get("excerpt"), dict):
                        detail = dict(actor["excerpt"])
                        detail.pop("paths", None)
                        actor["excerpt"] = detail
                block = self._pack(payload)
            if roster and len(block) > 61500:
                for actor in rows:
                    if actor:
                        actor.pop("terminal", None)
                block = self._pack(payload)
            if len(block) > 61500:
                raise ValueError("Frame budget exceeded")
            self.transport.sendto(block, self.peer)
