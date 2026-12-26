"""Isolated API-to-Unreal rehearsal using only generated test events.

Create a new profile under the system temporary directory with --init. Start
a local QA station on its own port with --data pointing to this profile.
Run with the same profile, --port and a new --out directory for a full pass.
Neither a real agent nor an external service is contacted. The release builder
does not include this file, the profile, or its documents.
"""

from __future__ import annotations

import argparse
import asyncio
from builtins import BaseExceptionGroup
import hashlib
import json
import logging
from math import cos, sin, tau
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
from uuid import uuid4

import aiohttp
import numpy as np

ROOT = Path(__file__).absolute().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Tools import capture  # noqa: E402
from Tools.movie_check import extract_stills  # noqa: E402
from station.observation import StudioFeed  # noqa: E402

APP_ID = 0x43545141
TURN = "controlled"
START = """#include <cmath>

double TurningRadius(double angle) {
    constexpr double axle = 3.2;
    const auto turn = std::tan(angle);
    return axle / turn;
}
"""
EDIT = """#include <cmath>
struct Point { double x, y, z; };

Point Trefoil(double t) {
    double x = sin(t) + 2 * sin(2 * t);
    double y = cos(t) - 2 * cos(2 * t);
    double z = -sin(3 * t);
    return {x, y, z};
}
"""
PAGE = """<!doctype html>
<html lang="en"><head><title>Fold Studio</title>
<style>body{background:#ffefd2;color:#1c342d}
a{background:#a53714;color:#fff4d8}</style></head>
<body><header>Fold Studio</header>
<main><h1>A line that returns</h1>
<p>Our first sculpture begins with a single line of code.</p>
<a href="#bench">Explore the collection</a>
<article id="bench"><h2>At the bench</h2><p>A curve becomes a three-dimensional knot.</p></article>
<article><h2>In the gallery</h2><p>Four print studies follow the same curve.</p></article>
</main></body></html>
"""


def trefoil():
    def center(t):
        return np.array([sin(t) + 2 * sin(2 * t), cos(t) - 2 * cos(2 * t), -sin(3 * t)])

    def normal(n):
        return n / np.linalg.norm(n)

    steps, sides = 118, 12
    pts, normals, faces = [], [], []

    def index(i, j):
        k = (i % steps) * sides + (j % sides) + 1
        return f"{k}//{k}"

    for i in range(steps):
        t = i * (tau / steps)
        p = center(t)
        tangent = normal(center(t + 0.001) - center(t - 0.001))
        right = normal(np.cross(tangent, [0.0, 0.0, 1.0]))
        up = np.cross(tangent, right)
        for j in range(sides):
            a = tau * j / sides
            n = right * cos(a) + up * sin(a)
            pts.append("v %.5f %.5f %.5f" % tuple(p + 0.435 * n))
            normals.append("vn %.4f %.4f %.4f" % tuple(n))
            q, r, s, u = (
                index(i, j),
                index(i, j + 1),
                index(i + 1, j + 1),
                index(i + 1, j),
            )
            faces.extend((f"f {q} {r} {s}", f"f {s} {u} {q}"))
    return "\n".join(["o Ribbon", *pts, *normals, *faces, ""])


def millis():
    return time.time_ns() // 1_000_000


def event(db, sid, seq, kind, clock=None, **data):
    now = clock or millis()
    args = json.dumps(dict(turn_id=TURN, **data), separators=(",", ":"))
    db.execute(
        "INSERT INTO agent_chat_events VALUES(?,?,?,?,?)", (sid, seq, now, kind, args)
    )
    db.execute(
        "UPDATE agent_chat_sessions SET updated_ms=? WHERE session_id=?", (now, sid)
    )


def create(folder, *, sealed=False):
    folder.mkdir(exist_ok=False)
    ident = uuid4().hex
    schema = """
      CREATE TABLE agent_chat_sessions(
        session_id TEXT PRIMARY KEY, surface TEXT, cwd TEXT,
        updated_ms INTEGER, cleared_seq INTEGER, title TEXT
      );
      CREATE TABLE agent_chat_events(
        session_id TEXT, seq INTEGER, ts_ms INTEGER, kind TEXT, payload TEXT,
        PRIMARY KEY(session_id,seq)
      );
    """
    db = sqlite3.connect(folder / "agent_chat.db")
    try:
        # Match the desktop event store. A rollback-journal writer can block
        # a read during commit and incorrectly simulate a disconnected desk.
        # A sealed team fixture is fingerprinted as a single file between
        # isolated transactions. It must not create persistent sidecars.
        if not sealed:
            if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                raise ValueError("Rehearsal needs a local WAL-capable directory")
            db.execute("PRAGMA synchronous=NORMAL")
        db.execute(f"PRAGMA application_id={APP_ID}")
        db.executescript(schema)
        now = millis() - 2000
        for i in range(24):
            sid = ident + str(i)
            at = now - 100 * i
            db.execute(
                "INSERT INTO agent_chat_sessions VALUES(?,'agent',?,?,0,'')",
                (sid, str(folder / "Atelier" / "Apex"), at),
            )
            runner = ("codex-cli", "agy-cli", "claude-cli", "api")[i % 4]
            event(db, sid, 1, "turn_started", at, runner=runner)
            path, data = {1: ("folio.html", PAGE), 2: ("ribbon.obj", trefoil())}.get(
                i, ("steering.cpp", START)
            )
            event(
                db,
                sid,
                2,
                "tool_call",
                at + 1,
                name="write_file",
                call_id="file",
                input={"path": path, "content": data},
            )
            event(
                db,
                sid,
                3,
                "tool_result",
                at + 2,
                call_id="file",
                is_error=False,
                output={"ok": True},
            )
            event(
                db,
                sid,
                4,
                "tool_call",
                at + 3,
                name="exec_command",
                call_id="check",
                input={"cmd": "python -m pytest"},
            )
            if i >= 9:
                event(
                    db,
                    sid,
                    5,
                    "tool_result",
                    at + 4,
                    call_id="check",
                    is_error=False,
                    output={"exit_code": 0},
                )
                event(db, sid, 6, "turn_finished", at + 5, status="done")
        db.commit()
        (folder / "studio-qa").write_text(ident, encoding="ascii")
    finally:
        db.close()
    feed = StudioFeed(folder)
    roster = feed.roster()["agents"]
    if len(roster) != 24:
        raise ValueError("Missing test team")
    for actor, kind in zip(roster[1:3], ("html", "obj")):
        edit = feed.excerpt(actor["id"])
        if (
            not edit
            or edit.get("artifact") != kind
            or not feed.artifact(actor["id"], actor["receipt"], edit["at_ms"])
        ):
            raise ValueError(f"Unverified {kind} rehearsal document")
    print("Created 24 isolated receipts and two handoff documents.")


def open_test_profile(folder, *, sealed=False):
    path = folder / "agent_chat.db"
    if not path.is_file() or path.is_symlink() or path.stat().st_nlink != 1:
        raise ValueError("Use a new rehearsal profile")
    ident = (folder / "studio-qa").read_text(encoding="ascii")
    if len(ident) != 32 or not all(v in "1234567890abcdef" for v in ident):
        raise ValueError("Unrecognised profile")
    db = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)
    if (
        db.execute("PRAGMA application_id").fetchone()[0] != APP_ID
        or db.execute(
            "SELECT count(*) FROM agent_chat_events WHERE session_id=?", (ident + "0",)
        ).fetchone()[0]
        != 4
    ):
        db.close()
        raise ValueError("Use an unused rehearsal profile")
    if db.execute("PRAGMA journal_mode").fetchone()[0] != (
        "delete" if sealed else "wal"
    ):
        db.close()
        raise ValueError("Create a fresh rehearsal profile with matching journal mode")
    if not sealed:
        db.execute("PRAGMA synchronous=NORMAL")
    return db, ident + "0"


SHOTS = [
    (0.0, "view", "home"),
    (4.8, "view", "atrium"),
    (8.2, "seat", 0),
    (12.0, "hands", 0),
    (14.5, "code", 0),
    (21.5, "seat", 1),
    (23.6, "code", 1),
    (28.2, "view", "review"),
    (34.0, "view", "model"),
    (39.0, "seat", 2),
    (43.0, "view", "model"),
    (47.5, "view", "nozzle"),
    (52.1, "view", "plotter"),
    (58.2, "view", "edition"),
    (62.3, "view", "proofing"),
    (65.4, "view", "print"),
    (69.0, "view", "history"),
    (73.0, "view", "walk"),
    (78.0, "original", True),
    (78.1, "view", "model"),
    (82.0, "view", "home"),
]
STILLS = [
    3.9,
    7.3,
    10.4,
    13.4,
    15.2,
    17.4,
    20.6,
    22.9,
    25.9,
    31.8,
    37.2,
    41.1,
    46.6,
    50.9,
    55.8,
    61.1,
    64.7,
    68.1,
    71.9,
    75.5,
    81.2,
    85.6,
]


def camera_route(film=False):
    shots = [
        (t, dict(type=k, value=v, cut=not (film and t in (4.8, 23.6, 82.0))))
        for t, k, v in SHOTS
    ]
    if film:
        shots.extend(
            [
                (0.25, dict(type="drift", value=True)),
                (4.6, dict(type="drift", value=False)),
                (10.6, dict(type="code", value=0, cut=False)),
            ]
        )
    return sorted(shots, key=lambda pair: pair[0])


async def play(profile, out, port, record):
    db, sid = open_test_profile(profile)
    try:
        async with aiohttp.ClientSession(
            trust_env=False, cookie_jar=aiohttp.DummyCookieJar()
        ) as client:
            origin = f"http://127.0.0.1:{port}"
            config = await (
                await client.get(origin + "/session", allow_redirects=False)
            ).json()
            if config.get("app") != "dodaios-canopy" or not config.get("installed"):
                raise ValueError("An installed isolated station is required")
            headers = {"X-Canopy-Session": config["token"], "Origin": origin}
            async with client.ws_connect(
                origin + "/control", origin=origin, params={"token": config["token"]}
            ) as ws:
                # Drain the control channel on each wait so its ping replies
                # continue even during the longer shots. One reader owns it.
                latest = {}

                async def receive():
                    packet = await ws.receive_json()
                    latest[packet["type"]] = packet

                async def wait_for(pred, timeout=16):
                    async with asyncio.timeout(timeout):
                        while True:
                            if movie.done() and movie.result().get("error"):
                                raise ValueError(movie.result()["error"])
                            for msg in latest.values():
                                if pred(msg):
                                    return msg
                            await receive()

                marker = hashlib.sha256(
                    ("canopy/thread/" + sid).encode("utf-8")
                ).hexdigest()
                async with asyncio.timeout(16):
                    first = await ws.receive_json()
                    while first["type"] != "frame":
                        first = await ws.receive_json()
                if (
                    not first.get("agents")
                    or (first["agents"][0] or {}).get("thread") != marker
                ):
                    raise ValueError("The station is not using the requested fixture")
                await ws.send_json({"type": "lang", "value": "de"})
                options = [
                    "--url",
                    origin,
                    "--out",
                    str(out),
                    "--duration",
                    "86.5",
                    "--timeout",
                    "158",
                    "--stall-timeout",
                    "40",
                ]
                if record:
                    options += ["--copy-stream", "--record", "rehearsal.mkv"]
                else:
                    options += ["--shot", *map(str, STILLS)]
                opts = capture.parse(options)
                opts.reel_seek_points = record
                opts.commands = camera_route(record)
                out.mkdir(exist_ok=False)
                async with asyncio.TaskGroup() as group:
                    movie = group.create_task(capture.run(opts))
                    await wait_for(
                        lambda m: m["type"] == "stats" and m.get("selected") == 0,
                        timeout=185,
                    )
                    start = time.perf_counter() - 8.2

                    async def until(t):
                        goal = start + t
                        async with asyncio.timeout(
                            max(1.0, goal - time.perf_counter() + 8.0)
                        ):
                            while time.perf_counter() < goal:
                                await receive()

                    async def handoff(seat, kind):
                        selected = await wait_for(
                            lambda m: (
                                m["type"] == "frame"
                                and (m["agents"][seat] or {})
                                .get("excerpt", {})
                                .get("artifact")
                                == kind
                            )
                        )
                        row = selected["agents"][seat]
                        payload = dict(
                            agent=row["id"],
                            receipt=row["receipt"],
                            at_ms=row["excerpt"]["at_ms"],
                            kind=kind,
                        )
                        async with client.post(
                            origin + "/from-desk",
                            headers=headers,
                            json=payload,
                            allow_redirects=False,
                        ) as response:
                            if (
                                response.status != 200
                                or (await response.json()).get("kind") != kind
                            ):
                                raise ValueError(f"Rejected {kind} transfer")
                        print(f"{kind} receipt accepted", flush=True)

                    await until(10.2)
                    event(
                        db,
                        sid,
                        5,
                        "tool_result",
                        call_id="check",
                        is_error=False,
                        output={"exit_code": 0},
                    )
                    event(
                        db,
                        sid,
                        6,
                        "tool_call",
                        name="write_file",
                        call_id="ribbon",
                        input={"path": "ribbon.cpp", "content": EDIT},
                    )
                    db.commit()
                    await until(14.55)
                    event(
                        db,
                        sid,
                        7,
                        "tool_result",
                        call_id="ribbon",
                        is_error=False,
                        output={"ok": True},
                    )
                    db.commit()
                    await wait_for(
                        lambda m: (
                            m["type"] == "frame"
                            and m["agents"][0].get("excerpt", {}).get("name")
                            == "ribbon.cpp"
                        )
                    )
                    await until(17.65)
                    event(
                        db,
                        sid,
                        8,
                        "tool_call",
                        name="exec_command",
                        call_id="tests",
                        input={"cmd": "python -m pytest"},
                    )
                    db.commit()
                    await until(25.3)
                    await handoff(1, "html")
                    await wait_for(lambda m: m["type"] == "status" and m["page"])
                    await until(41.0)
                    await handoff(2, "obj")
                    accepted = await wait_for(
                        lambda m: m["type"] == "status" and m.get("model")
                    )
                    model = accepted["model"]
                    if model["triangles"] != 118 * 12 * 2:
                        raise ValueError("Transferred model lost triangles")
                    await wait_for(
                        lambda m: (
                            m["type"] == "stats" and m.get("object") == model["id"]
                        )
                    )
                    await until(66.3)
                    event(
                        db,
                        sid,
                        9,
                        "tool_result",
                        call_id="tests",
                        is_error=False,
                        output={"exit_code": 0},
                    )
                    event(db, sid, 10, "turn_finished", status="done")
                    db.commit()
                    await wait_for(
                        lambda m: (
                            m["type"] == "frame" and m["history"]["completed"] == 16
                        )
                    )
                    await wait_for(
                        lambda m: m["type"] == "stats" and m.get("volumes") == 16
                    )
                    await wait_for(
                        lambda m: m["type"] == "stats" and m.get("object") == "",
                        timeout=24,
                    )
                    print(
                        "Verified the new volume and restored the original object",
                        flush=True,
                    )
                    await ws.close()
                    async with asyncio.timeout(34):
                        await asyncio.shield(movie)
                    print("Receiver closed after the final frame", flush=True)
                report = movie.result()
                report.update(
                    {
                        "synthetic": True,
                        "website_transfer": True,
                        "exhibited_mesh_triangles": model["triangles"],
                        "visible_archive": 16,
                    }
                )
                with (out / "report.json").open("x", encoding="utf-8") as file:
                    json.dump(report, file, indent=2)
                if "error" in report:
                    raise ValueError(report["error"])
                if record:
                    if (
                        report["inbound_rtp"]["lost"]
                        or report["recorded_frames"] != report["decoded_frames"]
                    ):
                        raise ValueError("Incomplete native recording")
                    extract_stills(
                        out / "rehearsal.mkv",
                        sorted(STILLS + [11.05, 11.71, 23.97, 24.62]),
                    )
                print(
                    "Verified",
                    report["decoded_frames"],
                    "native frames,",
                    report["decoded_fps"],
                    "fps",
                )
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--init", action="store_true")
    parser.add_argument("--workspace-in", type=Path)
    parser.add_argument("--port", type=int)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    folder = args.profile.resolve()
    temp = Path(tempfile.gettempdir()).resolve()
    if not folder.is_relative_to(temp) or folder == temp:
        parser.error("Use a new profile inside the system temporary directory")
    if args.init:
        if args.workspace_in:
            base = args.workspace_in.resolve()
            if not base.is_relative_to(temp) or base == temp or base.exists():
                parser.error(
                    "Use a fresh private studio inside the temporary directory"
                )
        create(folder)
        if args.workspace_in:
            project = folder / "Atelier" / "Apex"
            project.mkdir(parents=True, exist_ok=False)
            base.mkdir(parents=True, exist_ok=False)
            with (base / "workspaces.json").open("x", encoding="utf-8") as file:
                json.dump([str(project)], file)
    else:
        if (
            not args.port
            or not 1024 <= args.port <= 65535
            or args.port == 7820
            or not args.out
        ):
            parser.error("Use an isolated test port and --out")
        for name in ("aioice", "aiortc"):
            logging.getLogger(name).setLevel(logging.CRITICAL)
        try:
            asyncio.run(play(folder, args.out, args.port, args.record))
        except Exception as exc:
            while isinstance(exc, BaseExceptionGroup):
                exc = exc.exceptions[0]
            print(
                "Rehearsal failed",
                type(exc).__name__,
                str(exc) if isinstance(exc, ValueError) else "",
            )
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
