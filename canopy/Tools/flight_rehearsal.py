"""Exercise the actual pilot controls in a disposable browser and station.

Example from the campus directory:
python -m Tools.flight_rehearsal --game <cooked executable> --out <new folder>
"""

from __future__ import annotations

import argparse
import asyncio
import json
import socket
import tempfile
import time
from pathlib import Path

from aiohttp import web
from playwright.async_api import async_playwright
from station.process import DIMENSIONS
from station.server import Station, options, receiver_disconnects
from Tools import rehearsal


async def check(folder, out, config):
    base = folder / "Station"
    base.mkdir()
    data = folder / "Data"
    rehearsal.create(data)
    db, sid = rehearsal.open_test_profile(data)
    try:
        for i in range(9):
            rehearsal.event(db, sid[:-1] + str(i), 5, "turn_finished", status="done")
        db.commit()
    finally:
        db.close()
    out.mkdir(exist_ok=False)
    with receiver_disconnects(asyncio.get_running_loop()), socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        args = options(
            [
                "--base",
                str(base),
                "--data",
                str(data),
                "--port",
                str(port),
                "--quality",
                config.quality,
                "--no-open",
                "--scene",
                str(config.scene.resolve()),
                "--game",
                str(config.game.resolve()),
            ]
        )
        station = Station(args)
        runner = web.AppRunner(station.app(), access_log=None, shutdown_timeout=3)
        await runner.setup()
        await web.SockSite(runner, sock).start()
        transcript = {}
        try:
            async with async_playwright() as driver:
                params = {"channel": config.channel} if config.channel else {}
                browser = await driver.chromium.launch(headless=True, **params)
                try:
                    page = await browser.new_page(
                        viewport={"width": 1920, "height": 1080}, locale="de-DE"
                    )
                    errors = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    await page.goto(f"http://127.0.0.1:{port}/?lang=de&join=1")
                    await page.locator("#shot").click(timeout=150000)
                    await page.locator('#contents [data-view="kestrel"]').click()
                    await fly(page, station, transcript, errors, out, config)
                finally:
                    await browser.close()
        finally:
            await runner.cleanup()
            (out / "observations.json").write_text(
                json.dumps(transcript, indent=2), encoding="utf-8"
            )


async def fly(page, station, transcript, errors, out, config):
    def f():
        return station.stats.get("flight", {})

    async def wait(label, condition, budget=24):
        start = time.monotonic()
        while not condition():
            if errors:
                raise RuntimeError(errors)
            if time.monotonic() - start > budget:
                print("timeout", label, station.stats.get("view"), f(), flush=True)
                raise TimeoutError(label)
            await asyncio.sleep(0.045)

    async def snap(name, delay=0.36):
        await asyncio.sleep(delay)
        await page.screenshot(path=out / (name + ".png"))
        transcript[name] = dict(f())
        print(name, json.dumps(f()), flush=True)

    async def act(name):
        await page.locator('[data-flight="' + name + '"]').click(timeout=15000)

    await wait("first telemetry", lambda: bool(f()))
    await page.locator('[data-flight="board"]').wait_for(timeout=30000)
    dimensions = await page.locator("video").first.evaluate("(v)=>[v.videoWidth,v.videoHeight]")
    assert tuple(dimensions) == tuple(DIMENSIONS[config.quality]), dimensions
    await snap("01-pad", 2.8)
    await act("board")
    await wait("pilot seat reservation", lambda: station.pilot is not None, 6)
    await wait("entry", lambda: f().get("stage") == 2)
    await snap("02-open", 1.8)
    await snap("03-step", 2.45)
    await wait("seated", lambda: f().get("stage") == 3)
    await snap("04-seat", 1.05)
    await act("cabin")
    await snap("05-cabin", 1.8)
    assert f()["lens"] == 1
    await act("seat")
    await act("start")
    await wait("spin", lambda: f().get("stage") == 4)
    await snap("06-start", 1.4)
    await wait("ready", lambda: f().get("stage") == 5)
    await act("help")
    await snap("07-help")
    await act("help")
    await page.keyboard.down("r")
    await wait("takeoff", lambda: f().get("power", 0) > 0.79)
    await page.keyboard.up("r")
    await wait("climb", lambda: f().get("height", 0) > 10)
    await snap("08-flight")
    assert f()["air"] and f()["height"] > 0
    await act("chase")
    await snap("09-chase", 1.2)
    assert f()["lens"] == 2
    await page.keyboard.down("t")
    await page.keyboard.down("Shift")
    await wait("transition", lambda: f().get("tilt", 0) > 0.96)
    await page.keyboard.up("t")
    await snap("10-jet")
    assert f()["speed"] > 80 and f()["boost"] and f()["heat"] > 0
    await page.keyboard.up("Shift")
    await page.keyboard.down("d")
    await asyncio.sleep(0.38)
    await page.keyboard.up("d")
    await snap("11-bank")
    assert abs(f()["roll"]) > 1
    await page.keyboard.press("Space")
    await wait("pause", lambda: station.stats.get("paused"))
    t = station.stats["scene"]
    await asyncio.sleep(0.6)
    assert abs(station.stats["scene"] - t) < 0.001
    await page.keyboard.press("Space")
    await wait("limit", lambda: f().get("stage") == 8, 50)
    await snap("12-loss")
    assert f()["impact"] in (1, 2, 3)
    await act("reset")
    await wait("reset", lambda: f().get("stage") == 3)
    await act("start")
    await wait("restart", lambda: f().get("stage") == 5)
    # The station can be a snapshot ahead of the browser after the spool-up.
    await page.locator('#flight [data-axis="1"]').wait_for(state="attached")
    # Hover with ground effect, pull power back, then settle on the pad.
    await page.keyboard.down("r")
    await wait("collective", lambda: f().get("power", 0) >= 0.595)
    await page.keyboard.up("r")
    await wait("hover", lambda: f().get("height", 0) > 0.16)
    await page.keyboard.down("f")
    await wait("descent", lambda: f().get("power", 1) < 0.54)
    await page.keyboard.up("f")
    await wait("touchdown", lambda: not f().get("air", True))
    assert f()["impact"] == 0 and f()["height"] == 0
    await snap("12b-landed")
    await act("stop")
    await wait("shutdown", lambda: f().get("stage") == 3)
    await act("leave")
    await snap("13-exit", 3.0)
    await wait("handoff", lambda: f().get("stage") == 0)
    await snap("14-return")
    assert not errors, errors
    print("All checks complete", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game", type=Path, required=True)
    parser.add_argument("--scene", type=Path, default=Path("Saved/Scene"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--channel", default="")
    parser.add_argument("--quality", choices=list(DIMENSIONS), default="4k")
    parser.add_argument("--runs", type=int, choices=range(1, 6), default=2)
    config = parser.parse_args()
    if not config.game.is_file() or not config.scene.is_dir():
        parser.error("Missing game or scene")
    config.out.mkdir(parents=True, exist_ok=False)
    for i in range(config.runs):
        with tempfile.TemporaryDirectory(prefix="flight-", dir=config.out.resolve()) as tmp:
            asyncio.run(check(Path(tmp), config.out / f"run-{i + 1}", config))
