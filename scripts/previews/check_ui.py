"""Exercise review UI decisions in an isolated browser. Never contact an app or GitHub."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit

from scripts.previews.center import ASSETS, URL


def check(output: Path, head: str, language: str) -> None:
    from playwright.sync_api import sync_playwright

    output.mkdir(parents=True, exist_ok=True)
    labels = json.loads((ASSETS / "locales/reviews.json").read_text(encoding="utf-8"))[language]
    calls, syncs = [], []
    key = f"42-{head}"
    row = dict(
        number=42,
        head=head,
        agent="Demo · UI",
        title=labels["title"],
        stage="ready",
        feedback="",
        evidence="",
        photos=[],
    )
    snapshot = {"rows": {key: row}, "jobs": {}}

    def route(request):
        path = urlsplit(request.request.url).path
        if path == "/state":
            request.fulfill(json=snapshot)
        elif path == "/user":
            call = request.request.post_data_json
            # Opening the page only asks the service to follow GitHub and name the agent.
            (syncs if call["action"] in ("sync", "who") else calls).append(call)
            request.fulfill(json={})
        elif path in {"/", "/review.js", "/review.css", "/locales.json"}:
            name = {"/": "review.html", "/locales.json": "locales/reviews.json"}.get(path, path[1:])
            request.fulfill(path=ASSETS / name)
        else:
            request.abort()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            page = browser.new_page(locale=language, viewport={"width": 1220, "height": 630})
            page.route("**/*", route)
            page.goto(URL + "/#" + key)
            page.locator("#detail h2").wait_for()
            assert not calls and syncs
            page.screenshot(path=str(output / "choices.png"))
            page.get_by_role("button", name=labels["feedback"], exact=True).click()
            page.locator("#notes").fill(labels["feedback"])
            page.screenshot(path=str(output / "feedback.png"))
            page.locator("#cancel").click()
            assert not calls
            for index, (action, mode) in enumerate(
                (("test", "browser"), ("launchDesktop", "desktop")), 1
            ):
                with page.expect_response(URL + "/user"):
                    page.get_by_role("button", name=labels[action], exact=True).click()
                assert len(calls) == index
                assert calls[-1] == {"action": "test", "keys": [key], "mode": mode}
                page.reload()
                page.locator("#detail h2").wait_for()
            with page.expect_response(URL + "/user"):
                page.get_by_role("button", name=labels["merge"], exact=True).click()
            assert calls[2:] == [{"action": "merge", "key": key, "body": head}]
            print(
                "PASS: no implicit preview, feedback cancellation, explicit mode selection "
                "and one merge request for the shown commit"
            )
        finally:
            browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("head")
    parser.add_argument("language", choices=["de", "en", "es", "pt", "zh"])
    args = parser.parse_args()
    check(args.output, args.head, args.language)
