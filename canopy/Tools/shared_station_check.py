"""Two local controllers and an isolated, installed Windows QA package.

A real open Windows read handle temporarily prevents the model index from
being replaced. No desktop interaction or personal profile is involved.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys

import aiohttp

ROOT = Path(__file__).absolute().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Tools import soak  # noqa: E402

PART = b"v 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 1\nf 1 2 3\nf 1 4 2\nf 2 4 3\nf 1 3 4\n"


async def wait(ws, message, accept=lambda event: True):
    async with asyncio.timeout(12):
        while True:
            data = await ws.receive_json()
            if data["type"] == message and accept(data):
                return data


async def run(args):
    origin = f"http://127.0.0.1:{args.port}"
    await soak.validate(args, origin)
    tests = []
    index = args.base / "Models/catalog.json"
    if index.exists() or index.is_symlink() or index.parent.is_symlink():
        raise ValueError("Use a fresh isolated gallery")
    async with aiohttp.ClientSession(
        trust_env=False,
        cookie_jar=aiohttp.DummyCookieJar(),
        timeout=aiohttp.ClientTimeout(total=24),
    ) as client:
        async with client.get(origin + "/session", allow_redirects=False) as response:
            state = await response.json()
        opts = dict(origin=origin, params={"token": state["token"]})
        headers = {"Origin": origin, "X-Canopy-Session": state["token"]}
        async with (
            client.ws_connect(origin + "/control", **opts) as a,
            client.ws_connect(origin + "/control", **opts) as b,
        ):
            for ws in (a, b):
                assert (await wait(ws, "status")).get("model") is None
            for sender, district in [(a, 1), (b, 3)]:
                await sender.send_json(dict(type="map", value=district))
                for viewer in (a, b):
                    assert await wait(viewer, "travel") == dict(
                        type="travel", map=district
                    )
            tests.append("both_controllers_observed_the_same_order")
            async with client.post(
                origin + "/model/obj", headers=headers, data=PART, allow_redirects=False
            ) as response:
                assert response.status == 200
                item = await response.json()
            assert item["triangles"] == 4
            for viewer in (a, b):
                await wait(viewer, "status", lambda e: e.get("model") == item)
            tests.append("both_received_the_same_mesh")
            previous = index.read_bytes()
            assert json.loads(previous)["last"] == item["id"]
            with index.open("rb"):
                await a.send_json(dict(type="original"))
                assert await wait(a, "model_error") == dict(
                    type="model_error", action="original"
                )
                async with client.get(
                    origin + "/session", allow_redirects=False
                ) as response:
                    snapshot = await response.json()
                assert snapshot["model"] == item and index.read_bytes() == previous
            tests.append("locked_index_preserved_mesh_and_bytes")
            await b.send_json(dict(type="original"))
            for viewer in (a, b):
                async with asyncio.timeout(12):
                    while True:
                        event = await viewer.receive_json()
                        assert event["type"] != "model_error"
                        if event["type"] == "status" and event["model"] is None:
                            break
            assert json.loads(index.read_bytes())["last"] == ""
            tests.append("only_requester_received_the_error")
            tests.append("successful_retry_reset_both_views_and_persisted")
    result = dict(version=state["version"], synthetic=True, controllers=2, tests=tests)
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(result, file, indent=2)
    print("Station tests passed", len(tests), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    for argument in ("base", "profile", "out"):
        parser.add_argument("--" + argument, type=Path, required=True)
    options = parser.parse_args()
    if os.name != "nt" or not 1024 <= options.port <= 65535 or options.port == 7820:
        parser.error("Use an isolated Windows test station")
    asyncio.run(run(options))
