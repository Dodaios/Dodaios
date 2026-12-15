"""Local PNG evidence for the exact revision under review. No attachment uploads."""

from __future__ import annotations

import hashlib
import io
import locale
import re
from pathlib import Path

from scripts.previews import runtime

MAX_SIZE = 10 * 1024 * 1024
MAX_SHOTS = 5
UI_ROOTS = ("dodaios/ui/", "scripts/previews/review", "scripts/previews/locales/")


def needs_images(files: list[str]) -> bool:
    return any(name.startswith(UI_ROOTS) for name in files)


def folder(root: Path, key: str) -> Path:
    if not re.fullmatch(r"[1-9][0-9]{0,9}-[0-9a-f]{40}", key):
        raise ValueError("invalid")
    return root / "screens" / key


def check_png(data: bytes) -> str:
    from PIL import Image

    if not data or len(data) > MAX_SIZE:
        raise ValueError("invalid")
    try:
        with Image.open(io.BytesIO(data), formats=["PNG"]) as image:
            if image.width * image.height > 16000000 or image.is_animated:
                raise ValueError("invalid")
            image.verify()
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("invalid") from exc
    return hashlib.sha256(data).hexdigest()


def read(root: Path, key: str, digest: str) -> bytes:
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("invalid")
    directory = folder(root, key)
    path = directory / (digest + ".png")
    if (
        path.resolve().parent != directory.resolve()
        or path.is_symlink()
        or path.stat().st_size > MAX_SIZE
    ):
        raise ValueError("invalid")
    data = path.read_bytes()
    if check_png(data) != digest:
        raise ValueError("invalid")
    return data


def attach(repo: Path, key: str, files: list[list[str]]) -> list[dict]:
    directory = folder(runtime.cache_root(repo), key)
    directory.mkdir(parents=True, exist_ok=True)
    photos = []
    for source, caption in files:
        path = Path(source)
        if path.stat().st_size > MAX_SIZE:
            raise ValueError("Use PNG files under 10 MiB.")
        data = path.read_bytes()
        digest = check_png(data)
        target = directory / (digest + ".png")
        if not target.exists():
            with target.open("xb") as f:
                f.write(data)
        photos.append(dict(digest=digest, caption=caption.strip()[:160]))
    return photos


def validate(root: Path, key: str, photos: list[dict], required: bool) -> None:
    if len(photos) > MAX_SHOTS or (required and len(photos) < 2):
        raise ValueError("Attach two to five distinct, reviewed PNGs for a UI change.")
    if len(set(p["digest"] for p in photos)) != len(photos):
        raise ValueError("Duplicate screenshots")
    for p in photos:
        if not p["caption"].strip() or len(p["caption"]) > 160:
            raise ValueError("Caption required")
        read(root, key, p["digest"])


def capture(repo: Path, key: str, job: dict, section: str) -> None:
    """Optional clean-profile captures. The agent reviews them before attaching."""
    from playwright.sync_api import sync_playwright

    if section != "review-center" and (
        job["state"] != "running"
        or not re.fullmatch(r"http://127\.0\.0\.1:[0-9]+/\?view=[a-z0-9-]+", job["url"])
    ):
        raise ValueError("Start this agent slot first.")
    if not re.fullmatch(r"[a-z0-9-]{1,48}", section):
        raise ValueError("Invalid app section")
    directory = folder(runtime.cache_root(repo), key) / "drafts"
    directory.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            page = browser.new_page(
                locale=(locale.getlocale()[0] or "en").replace("_", "-"),
                viewport={"width": 1440, "height": 920},
            )
            if section == "review-center":
                from scripts.previews.center import URL

                page.goto(URL + "/#" + key, wait_until="domcontentloaded")
                card = page.locator("article.focus")
                card.wait_for()
                if card.locator("summary").count():
                    card.locator("summary").click()
                for image in card.locator("img").all():
                    image.scroll_into_view_if_needed()
                    image.evaluate("el => el.decode()")
                path = directory / "review-center.png"
                region = page.locator("main") if page.locator("article").count() == 1 else card
                region.screenshot(path=str(path), animations="disabled")
                print(path)
                return
            page.goto(job["url"].split("?")[0] + "?view=" + section, wait_until="domcontentloaded")
            page.locator("#preview-identity").wait_for(state="attached")
            page.wait_for_function("document.querySelector('#root')?.childElementCount > 0")
            page.evaluate("document.fonts.ready")
            # Lazy routes can keep the socket open indefinitely. Wait for a visible view.
            page.wait_for_function(
                """() => {
                const text = document.querySelector('#root')?.innerText || '';
                return text.length > 120 && document.querySelectorAll('#root button').length > 8;
            }""",
                timeout=60000,
            )
            if section == "code-review":
                page.locator(".cr-inbox h1").wait_for(timeout=60000)
                page.get_by_test_id("feature-reviews").wait_for(timeout=60000)
                page.wait_for_function(
                    """() => (document.querySelector('.cr-main')?.innerText.length || 0)>2""",
                    timeout=60000,
                )
            page.evaluate("document.fonts.ready")
            for width in (1440, 840):
                page.set_viewport_size({"width": width, "height": 920})
                page.evaluate(
                    "new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"
                )
                path = directory / f"{section}-{width}.png"
                page.screenshot(path=str(path), animations="disabled")
                print(path)
        finally:
            browser.close()
