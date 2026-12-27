"""Exercise the actual player and station in a disposable, GPU-free browser test.

Run from the Canopy directory with python -m Tools.ci_browser. Only the title
screen and the missing-package path are exercised here. Rendering the campus
requires a separate test of a cooked game on a suitable GPU.
"""

from __future__ import annotations

import asyncio
import socket
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import web
from playwright.async_api import Page, async_playwright, expect
from station.server import Station, options, receiver_disconnects


async def check_controls(page: Page, station: Station) -> None:
    start = page.locator("#start")
    maps = page.locator("#sites button")
    language = page.locator("#language")
    quality = page.locator("#options")
    profile = page.locator("#gateProfile")
    await expect(start).to_be_enabled()
    await expect(quality).to_be_visible()
    await expect(profile).to_have_value("ultra")
    await expect(page.locator("#remove")).to_be_hidden()
    await expect(page.locator("#setupLink")).to_be_hidden()
    await expect(maps).to_have_count(4)
    for index in (1, 2, 3, 0):
        target = maps.nth(index)
        await target.click()
        await expect(target).to_have_attribute("aria-pressed", "true")
        await expect(page.locator('#sites [aria-pressed="true"]')).to_have_count(1)

    labels = {}
    for _ in range(5):
        name = (await language.inner_text()).lower()
        await expect(page.locator("html")).to_have_attribute("lang", name)
        labels[name] = await start.inner_text()
        await expect(profile).to_have_attribute("lang", name)
        assert len(set(await profile.locator("option").all_text_contents())) == 4
        await language.click()
    assert set(labels) == {"de", "en", "es", "pt", "zh"}
    assert len(set(labels.values())) == 5 and all(labels.values())
    await expect(language).to_have_text("DE")

    for key, mode, eco in (
        ("eco", "1080", True),
        ("balanced", "1440", False),
        ("cinematic", "4k", True),
        ("ultra", "4k", False),
    ):
        async with page.expect_response(
            lambda r: urlsplit(r.url).path == "/manage/quality"
        ) as change:
            await profile.select_option(key)
        assert (await change.value).status == 200
        await expect(profile).to_be_visible()
        await expect(profile).to_have_value(key)
        state = station.status()
        assert (state["graphics"], state["quality"], state["eco"]) == (key, mode, eco)
        assert not station.game.alive

    for mode, text in (("1440", "1440p"), ("1080", "1080p"), ("4k", "4K UHD")):
        await quality.click()
        await expect(quality).to_be_visible()
        await expect(quality).to_have_text(text)
        assert station.game.resolution == mode

    for width, height in ((840, 720), (1280, 800), (840, 720)):
        await page.set_viewport_size({"width": width, "height": height})
        await quality.focus()
        await page.locator("#entrance").evaluate("el => el.scrollTo(200, 200)")
        for element in (start, language, quality, profile, maps.first, maps.last):
            await expect(element).to_be_in_viewport(ratio=0.95)
    await page.locator("#quit").click()
    await expect(page.locator("#quitPanel")).to_be_visible()
    await page.locator("#cancelQuit").click()
    await expect(start).to_be_enabled()
    assert not station.closed.is_set()

    # There is no game, installer, or download in this directory. The click
    # must return an actionable error without spawning a native program.
    async with page.expect_response(
        lambda r: urlsplit(r.url).path == "/manage/install" and r.request.method == "POST"
    ) as install:
        await start.click()
    assert (await install.value).status == 202
    await expect(page.locator("#explain.notice")).to_be_visible()
    assert (await page.locator("#explain").inner_text()).strip()
    assert station.status()["error"] == "missing_package"
    assert not station.game.alive and not station.game.installer.root.exists()


async def check_browser(root: Path) -> None:
    data = root / "Data"
    data.mkdir()
    base = root / "Station profile"
    base.mkdir()
    with (
        receiver_disconnects(asyncio.get_running_loop()),
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener,
    ):
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        args = options(["--base", str(base), "--data", str(data), "--port", str(port), "--no-open"])
        station = Station(args)
        runner = web.AppRunner(station.app(), access_log=None, shutdown_timeout=2)
        await runner.setup()
        try:
            await web.SockSite(runner, listener).start()
            origin = f"http://127.0.0.1:{port}"
            async with async_playwright() as driver:
                browser = await driver.chromium.launch(headless=True)
                try:
                    context = await browser.new_context(
                        locale="de-DE",
                        viewport={"width": 1440, "height": 900},
                        accept_downloads=False,
                    )
                    page = await context.new_page()
                    errors: list[str] = []
                    page.on("pageerror", lambda exc: errors.append(str(exc)[:160]))
                    response = await page.goto(origin + "/?lang=de")
                    assert response and response.status == 200
                    assert response.headers["referrer-policy"] == "no-referrer"
                    assert not errors, errors
                    await check_controls(page, station)
                    assert not errors, errors
                    assert len(context.pages) == 1
                    await context.close()
                finally:
                    await browser.close()
        finally:
            await runner.cleanup()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        asyncio.run(check_browser(Path(work).resolve()))
    print("Verified four districts, five locales, four profiles, three resolutions and recovery.")
