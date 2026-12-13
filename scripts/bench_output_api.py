"""Loopback HTTP benchmark. Run with python -m scripts.bench_output_api."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import platform
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
from contextlib import asynccontextmanager, closing
from pathlib import Path
from types import SimpleNamespace

import aiosqlite
import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from dodaios.core.bus import EventBus
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.sessions.store import SessionStore
from dodaios.state.chat_store import ChatStore
from dodaios.ui.web import chats_routes, outputs_routes, sessions_routes

RUNS = 160
ACTIVE = "/api/outputs/mission_019f0000-0000"
PATHS = {
    "list": "/api/outputs",
    "plan": ACTIVE + "/plan",
    "artifacts": ACTIVE + "/artifacts",
    "chats": "/api/chats",
    "sessions": "/api/sessions?limit=100",
    "raw": ACTIVE + "/files/tasks/task/artifacts/files/0.txt/raw",
    "hidden": ACTIVE + "/files/tasks/task/logs/stream.jsonl/raw",
}
INTERVALS = dict(zip(PATHS, (3, 3, 5, 5, 30, 15, 15), strict=True))
STAMP = 1_790_000_000


def seed(root: Path) -> None:
    schema = Path(outputs_routes.__file__).parents[2] / "missions/missions_schema.sql"
    db = sqlite3.connect(root / "missions.db")
    db.executescript(schema.read_text(encoding="utf-8"))
    for i in range(RUNS):
        mid = f"019f0000-{i:04x}-7000-8000-000000000001"
        folder = root / "runs" / f"mission_{mid[:13]}"
        task = folder / "tasks/task"
        files = task / "artifacts/files"
        files.mkdir(parents=True)
        for j in range(4):
            path = files / f"{j}.txt"
            path.write_bytes((f"Result {i}/{j}\n" * 50).encode())
            os.utime(path, (STAMP + j, STAMP + j))
        if not i:
            logs = task / "logs"
            logs.mkdir()
            with (logs / "stream.jsonl").open("wb") as stream:
                for step in range(160):
                    progress = {"type": "stream_event", "delta": "progress " * 80}
                    stream.write((json.dumps(progress) + "\n").encode() * 50)
                    call = {
                        "type": "tool_use",
                        "name": "Read",
                        "id": str(step),
                        "input": {"path": f"report{step}.md"},
                    }
                    result = {"type": "tool_result", "tool_use_id": str(step), "content": "ok"}
                    for role, block in (("assistant", call), ("user", result)):
                        frame = {"type": role, "message": {"content": [block]}}
                        stream.write((json.dumps(frame) + "\n").encode())
            for j in range(40):
                cache = task / "workspace" / "node_modules" / str(j)
                cache.mkdir(parents=True)
                for k in range(30):
                    (cache / f"{k}.js").touch()
        os.utime(folder, (STAMP - i, STAMP - i))
        ts = (STAMP - i) * 1000
        db.execute(
            "INSERT INTO missions(id,prompt,state,created_ms,updated_ms) VALUES(?,?,?,?,?)",
            (mid, f"Report {i}", "APPROVED" if i else "RUNNING", ts, ts + 500),
        )
        events = ["MissionDispatched", "MissionStateChanged"] + (["MissionApproved"] if i else [])
        for event in events:
            db.execute(
                "INSERT INTO mission_events(event_id,mission_id,event_type,source_actor,"
                "ts_ms,payload_json) VALUES(?,?,?,?,?,?)",
                (mid + event, mid, event, "worker", ts, '{"summary_en":"Ready"}'),
            )
    db.commit()
    db.close()


def application(root: Path) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        async with aiosqlite.connect(root / "missions.db") as db:
            app.state.mission_manager = SimpleNamespace(store=SimpleNamespace(conn=db))
            app.state.outputs_root = root / "runs"
            voice = app.state.session_store = SessionStore(root / "sessions.db")
            chats = app.state.chat_store = ChatStore(bus=EventBus(), db_path=root / "chats.db")
            voice.open()
            chats.open()
            try:
                with closing(sqlite3.connect(root / "chats.db")) as conn, conn:
                    for i in range(100):
                        ts = (STAMP - i) * 1000
                        voice.upsert_session(session_id=str(i), started_ms=ts)
                        voice.upsert_turn(turn_id=str(i), session_id=str(i), idx=0, started_ms=ts)
                        voice.record_turn_progress(
                            turn_id=str(i), user_text="Hello", jarvis_text="Hi"
                        )
                        conn.execute(
                            "INSERT INTO chat_threads(thread_id,created_at_ns,updated_at_ns) "
                            "VALUES(?,?,?)",
                            (str(i), ts * 10**6, ts * 10**6),
                        )
                        conn.execute(
                            "INSERT INTO chat_messages(message_id,thread_id,role,text,"
                            "timestamp_ns) VALUES(?,?,'user','Hello',?)",
                            (str(i), str(i), ts * 10**6),
                        )
                yield
            finally:
                voice.close()
                chats.close()

    app = FastAPI(lifespan=lifespan)
    for routes in (outputs_routes, sessions_routes, chats_routes):
        app.include_router(routes.router)
    return app


def replay_responses(app):
    """Diagnostic only. Replay identical response bytes with no route work."""
    recorded = {}

    async def replay(scope, receive, send):
        if scope["type"] != "http":
            return await app(scope, receive, send)
        key = (scope["path"], scope["query_string"])
        if key in recorded:
            for message in recorded[key]:
                await send(dict(message))
            return
        captured = []

        async def capture(message):
            captured.append(dict(message))
            await send(message)

        await app(scope, receive, capture)
        recorded[key] = captured

    return replay


def timed(app, statuses=None):
    async def measure(scope, receive, send):
        start = time.perf_counter_ns()

        async def stamp(message):
            if message["type"] == "http.response.start":
                if statuses is not None:
                    statuses.append(message["status"])
                elapsed = time.perf_counter_ns() - start
                message["headers"] = [*message["headers"], (b"x-server-ns", str(elapsed).encode())]
            await send(message)

        await app(scope, receive, stamp)

    return measure


async def sample(client, key, cached=None):
    start = time.perf_counter_ns()
    if cached is None:
        response = await client.get(PATHS[key])
    else:
        response = await client.get(PATHS[key], headers={"If-None-Match": cached.headers["etag"]})
    ms = (time.perf_counter_ns() - start) / 1e6
    server_ms = int(response.headers["x-server-ns"]) / 1e6
    transferred = len(response.content)
    if response.status_code == 304:
        assert cached is not None and response.headers["etag"] == cached.headers["etag"]
        assert not response.content
        response = cached
    assert response.status_code == (404 if key == "hidden" else 200), response.text[:200]
    return key, ms, server_ms, response, transferred


def fingerprint(key, response):
    data = response.json()
    if key == "list":
        assert len(data["sessions"]) == RUNS
        for row in data["sessions"]:
            assert row["artifact_count"] == 4
            if row["status"] == "running":
                assert row["duration_s"] >= 0
                row["duration_s"] = None
    if key == "plan":
        assert len(data["steps"]) == 160
    if key in ("sessions", "chats"):
        assert len(data) == (100 if key == "sessions" else 200)
    if key == "artifacts":
        assert len(data["files"]) == 4
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def summarize(samples):
    result = {}
    for key in [*PATHS, "primary", "all"]:
        rows = [
            s
            for s in samples
            if s[0] == key
            or key == "all"
            or (key == "primary" and s[0] in ("list", "plan", "artifacts"))
        ]
        if rows:
            rank = math.ceil(0.95 * len(rows)) - 1
            result[key] = {
                "n": len(rows),
                "p95_ms": sorted(s[1] for s in rows)[rank],
                "server_p95_ms": sorted(s[2] for s in rows)[rank],
            }
    return result


async def bench(url, args, root):
    async with httpx.AsyncClient(base_url=url, trust_env=False, timeout=60) as client:
        for _ in range(3):
            warm = await asyncio.gather(*(sample(client, key) for key in PATHS))
        expected = {key: fingerprint(key, response) for key, _, _, response, _ in warm}
        cached = {
            key: body
            for key, _, _, body, _ in warm
            if args.revalidate and key in ("plan", "artifacts")
        }
        samples = []
        start = time.perf_counter()
        for tick in range(args.seconds or args.rounds):
            if args.seconds:
                await asyncio.sleep(max(0, start + tick - time.perf_counter()))
            keys = [k for k in PATHS if not args.seconds or tick % INTERVALS[k] == 0]
            if args.append and "plan" in keys:
                # A live worker emits progress with no new visible step.
                stream = root / "runs" / ACTIVE.split("/")[-1] / "tasks/task/logs/stream.jsonl"
                with stream.open("ab") as log:
                    log.write(b'{"type":"stream_event","delta":"progress"}\n')
            samples.extend(
                await asyncio.gather(*(sample(client, key, cached.get(key)) for key in keys))
            )
        elapsed = time.perf_counter() - start
        for key, _, _, response, _ in samples:
            assert fingerprint(key, response) == expected[key], key
        return {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "sqlite": sqlite3.sqlite_version,
            "httpx": httpx.__version__,
            "uvicorn": uvicorn.__version__,
            "args": vars(args),
            "hashes": expected,
            "rps": len(samples) / elapsed,
            "stats": summarize(samples),
            "detail_bytes": sum(s[4] for s in samples if s[0] in ("plan", "artifacts")),
            "revalidated": sum(s[4] == 0 for s in samples),
            "samples_ms": [s[:3] for s in samples],
        }


def browser_bench(url, rounds, statuses):
    script = Path(__file__).parent / "bench/output_browser.cjs"
    proc = subprocess.run(
        ["node", str(script), url, json.dumps(PATHS), str(rounds)],
        check=True,
        stdout=subprocess.PIPE,
        encoding="utf-8",
        creationflags=NO_WINDOW_CREATIONFLAGS,
        timeout=180,
    )
    result = json.loads(proc.stdout)
    result["revalidated"] = statuses.count(304)
    result["p95_ms"] = {
        key: sorted(values)[math.ceil(0.95 * len(values)) - 1]
        for key, values in result["samples"].items()
    }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", default=100, type=int, help="concurrent page loads")
    parser.add_argument("--seconds", default=0, type=int, help="use frontend polling intervals")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--replay", action="store_true", help="transport control only")
    mode.add_argument("--append", action="store_true", help="grow the log every plan poll")
    mode.add_argument("--revalidate", action="store_true", help="send cached detail validators")
    mode.add_argument("--browser", action="store_true", help="compare browser fetch modes")
    args = parser.parse_args()
    if args.browser and args.seconds:
        parser.error("--browser uses paired rounds, omit --seconds")
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as sock:
        root = Path(tmp)
        seed(root)
        sock.bind(("127.0.0.1", 0))
        app = application(root)
        statuses = [] if args.browser else None
        if args.browser:
            app.get("/bench")(lambda: HTMLResponse("<title>Output benchmark</title>"))
        server = uvicorn.Server(
            uvicorn.Config(
                timed(replay_responses(app) if args.replay else app, statuses),
                log_level="error",
                loop="asyncio",
                http="h11",
                lifespan="on",
            )
        )
        worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        try:
            while not server.started:
                if not worker.is_alive():
                    raise RuntimeError("Server startup failed")
                time.sleep(0.01)
            url = f"http://127.0.0.1:{sock.getsockname()[1]}"
            if args.browser:
                print(json.dumps(browser_bench(url, args.rounds, statuses)))
            else:
                print(json.dumps(asyncio.run(bench(url, args, root))))
        finally:
            server.should_exit = True
            worker.join(timeout=10)


if __name__ == "__main__":
    main()
