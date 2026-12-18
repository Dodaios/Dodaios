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
        page.set_default_timeout(90000)
        page.route("**/*redwood*.glb", lambda route: route.abort())
        page.goto("http://127.0.0.1:5174/?view=canopy&solo=1")
        campus = page.get_by_test_id("canopy-campus")
        back = page.get_by_role("button", name="Back to Dodaios")
        expect(back).to_be_visible(timeout=60000)
        expect(campus.get_by_role("button", name="Retry")).to_be_visible(timeout=30000)
        page.unroute("**/*redwood*.glb")
        campus.get_by_role("button", name="Retry").click()
        menu, camera = (campus.get_by_role("combobox").nth(i) for i in range(2))
        canvas = campus.locator("canvas")

        def frame():
            expect(camera).to_be_visible(timeout=60000)
            page.evaluate(
                "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"
            )
            with Image.open(io.BytesIO(canvas.screenshot())) as image:
                sample = image.convert("RGB").resize((64, 40))
                assert len(sample.getcolors(64 * 40) or []) > 60
                return sample.tobytes()

        overview = frame()
        expect(menu).to_contain_text("Timber studio")
        camera.click()
        page.get_by_role("option", name="Apex", exact=True).click()
        assert frame() != overview
        for district in ("Rain circuit", "Estuary rail works", "High desert cableway"):
            menu.click()
            page.get_by_role("option", name=district).click()
            expect(menu).to_contain_text(district)
            assert frame() != overview
            expect(camera).to_contain_text("Overview")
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
