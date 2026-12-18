"""Render the real detached campus route against an empty, isolated desktop."""

import io

from PIL import Image
from playwright.sync_api import Route, expect, sync_playwright


def main() -> None:
    with sync_playwright() as driver:
        browser = driver.chromium.launch(args=["--enable-unsafe-swiftshader"])
        page = browser.new_page(locale="en-US", viewport={"width": 960, "height": 640})
        errors: list[str] = []
        probes: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/api/**", lambda route: route.fulfill(json={}))
        def reject_station(route: Route) -> None:
            probes.append(route.request.url)
            route.abort()

        page.route("**:7820/**", reject_station)
        page.goto("http://127.0.0.1:5174/?view=canopy&solo=1", timeout=90000)
        campus = page.get_by_test_id("canopy-campus")
        canvas = campus.locator("canvas")
        expect(canvas).to_be_visible(timeout=60000)
        page.wait_for_function(
            """() => {
              const canvas = document.querySelector('canvas');
              const gl = canvas?.getContext('webgl2');
              return gl && gl.getParameter(gl.CURRENT_PROGRAM) && !gl.isContextLost();
            }"""
        )
        with Image.open(io.BytesIO(canvas.screenshot())) as frame:
            colors = frame.convert("RGB").resize((64, 40)).getcolors(64 * 40)
            assert colors and len(colors) > 60
        page.get_by_role("button", name="Pause motion").click()
        expect(page.get_by_role("button", name="Resume motion")).to_be_visible()
        menu = campus.get_by_role("combobox")
        for district in ("Rain Circuit", "Foundry Quay", "Sienna Mesa", "Redwood Grove"):
            menu.click()
            page.get_by_role("option", name=district).click()
            expect(menu).to_contain_text(district)
        for index in range(1, 7):
            desk = campus.get_by_role("button", name=f"Desk {index}", exact=True)
            desk.click()
            expect(desk).to_have_attribute("aria-pressed", "true")
            expect(campus.get_by_role("status")).to_have_text("Available")
        assert not probes
        page.get_by_role("button", name="Unreal", exact=True).click()
        expect(page.get_by_role("button", name="Retry")).to_be_visible()
        assert probes
        page.get_by_role("button", name="Built-in 3D").click()
        expect(canvas).to_be_visible()
        expect(page.get_by_role("button", name="Back to Dodaios")).to_be_visible()
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
