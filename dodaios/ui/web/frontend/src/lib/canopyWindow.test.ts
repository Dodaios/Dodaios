import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { CANOPY_WINDOW, openCanopyWindow } from "./canopyWindow";
import { hasEmbeddedDesktopBridge } from "./embeddedDesktop";

vi.mock("./embeddedDesktop", () => ({ hasEmbeddedDesktopBridge: vi.fn() }));
vi.mock("@/views/canopyLink", () => ({ listenForCanopy: vi.fn() }));

const original = window.open;
beforeEach(() => {
  vi.mocked(hasEmbeddedDesktopBridge).mockReturnValue(false);
  vi.stubGlobal("fetch", vi.fn());
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function popup() {
  const child = {
    closed: false,
    opener: window as Window | null,
    close() { this.closed = true; },
    focus: vi.fn(),
    location: { replace: vi.fn() },
  };
  return child;
}

it("requests a separate window synchronously and never reloads a running scene on repeat clicks", async () => {
  const first = popup();
  const next = popup();
  const open = vi.fn<typeof original>()
    .mockReturnValueOnce(first as unknown as Window)
    .mockReturnValueOnce(next as unknown as Window);
  vi.stubGlobal("open", open);
  const pending = openCanopyWindow();
  expect(open).toHaveBeenCalledWith("about:blank", "_blank", expect.stringContaining("popup=yes"));
  expect(first.opener).toBeNull();
  expect(first.location.replace).toHaveBeenCalledWith(window.location.origin + CANOPY_WINDOW);
  expect(await pending).toBe(true);
  expect(await openCanopyWindow()).toBe(true);
  expect(first.focus).toHaveBeenCalledOnce();
  expect(first.location.replace).toHaveBeenCalledOnce();
  expect(open).toHaveBeenCalledOnce();
  first.close();
  expect(await openCanopyWindow()).toBe(true);
  expect(open).toHaveBeenCalledTimes(2);
  expect(next.opener).toBeNull();
  next.close();
  expect(fetch).not.toHaveBeenCalled();
});

it("retains a fallback if the browser blocks popups", async () => {
  vi.stubGlobal("open", vi.fn().mockReturnValue(null));
  expect(await openCanopyWindow()).toBe(false);
  expect(fetch).not.toHaveBeenCalled();
});

it("never loads the player with an opener if a browser refuses isolation", async () => {
  const child = popup();
  Object.defineProperty(child, "opener", { get: () => window, set: () => undefined });
  vi.stubGlobal("open", vi.fn().mockReturnValue(child));
  expect(await openCanopyWindow()).toBe(false);
  expect(child.closed).toBe(true);
  expect(child.location.replace).not.toHaveBeenCalled();
});

it.each(["Win32", "MacIntel", "Linux x86_64"])("uses a single native tool window on %s", async (platform) => {
  vi.spyOn(navigator, "platform", "get").mockReturnValue(platform);
  vi.mocked(hasEmbeddedDesktopBridge).mockReturnValue(true);
  vi.stubGlobal("open", vi.fn());
  vi.mocked(fetch).mockImplementation(async (url) => Response.json(
    url === "/api/window/detach" ? { ok: true, view: "canopy" } : { started: true },
  ));
  const first = openCanopyWindow();
  expect(openCanopyWindow()).toBe(first);
  expect(await first).toBe(true);
  await vi.waitFor(() => expect(vi.mocked(fetch).mock.calls.map(([url]) => url))
    .toEqual(["/api/downloads/canopy/update", "/api/window/detach", "/api/downloads/canopy/start"]));
  expect(fetch).toHaveBeenCalledWith("/api/window/detach", expect.objectContaining({
    method: "POST", credentials: "same-origin", mode: "same-origin", redirect: "error",
    body: JSON.stringify({ view: "canopy" }),
  }));
  expect(window.open).not.toHaveBeenCalled();
});

it("declines an unrelated desktop window and ignores any returned URLs", async () => {
  vi.mocked(hasEmbeddedDesktopBridge).mockReturnValue(true);
  vi.stubGlobal("open", vi.fn());
  vi.mocked(fetch).mockImplementation(async () =>
    Response.json({ ok: true, view: "other", fallback_url: "https://example.invalid" }));
  expect(await openCanopyWindow()).toBe(false);
  expect(window.open).not.toHaveBeenCalled();
});

it("still opens the window when the studio cannot start", async () => {
  vi.mocked(hasEmbeddedDesktopBridge).mockReturnValue(true);
  vi.mocked(fetch).mockImplementation(async (url) => {
    if (url === "/api/downloads/canopy/update") throw new TypeError("offline");
    return Response.json({ ok: true, view: "canopy" });
  });
  expect(await openCanopyWindow()).toBe(true);
});
