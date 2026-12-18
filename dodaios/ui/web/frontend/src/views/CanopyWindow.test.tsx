import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { fill, translate, useI18nStore } from "@/i18n";
import CanopyWindow from "./CanopyWindow";

const initialUrl = window.location.href;
beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
  useI18nStore.getState().setUi("de", { push: false });
});
afterEach(() => {
  cleanup();
  document.querySelector("meta#preview-identity")?.remove();
  jsdom.reconfigure({ url: initialUrl });
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  useI18nStore.getState().setUi("en", { push: false });
});

function renderUnreal() {
  const view = render(<CanopyWindow />);
  fireEvent.click(screen.getByRole("button", { name: "Unreal" }));
  return view;
}

it("renders a full window and preserves the verified player across a refocus", async () => {
  vi.mocked(fetch).mockResolvedValueOnce(Response.json({ app: "dodaios-canopy", installed: true, version: "0.5.4" }));
  const { rerender } = renderUnreal();
  const frame = await screen.findByTitle("Canopy");
  expect(screen.getByTestId("canopy-window").contains(frame)).toBe(true);
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(frame.getAttribute("src")).toBe("http://127.0.0.1:7820/?lang=de&join=1");
  expect(frame.getAttribute("sandbox")).not.toMatch(/allow-(popups|top-navigation)/);
  rerender(<CanopyWindow />);
  expect(screen.getByTitle("Canopy")).toBe(frame);
  expect(fetch).toHaveBeenCalledOnce();
});

const installed = { app: "dodaios-canopy", installed: true, version: "0.5.6" };

function nativeWindows() {
  vi.spyOn(navigator, "platform", "get").mockReturnValue("Win32");
  vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", true);
}

it("wakes the verified desktop installation once and joins without a second click", async () => {
  nativeWindows();
  vi.mocked(fetch).mockRejectedValueOnce(new TypeError("offline"))
    .mockResolvedValueOnce(Response.json({ started: true, url: "https://example.invalid" }))
    .mockResolvedValueOnce(Response.json(installed));
  const { rerender } = renderUnreal();
  const frame = await screen.findByTitle("Canopy");
  expect(frame.getAttribute("src")).toBe("http://127.0.0.1:7820/?lang=de&host=desktop&join=1");
  rerender(<CanopyWindow />);
  expect(vi.mocked(fetch).mock.calls.map(([url]) => url)).toEqual([
    "http://127.0.0.1:7820/ready", "/api/downloads/canopy/start", "http://127.0.0.1:7820/ready",
  ]);
  expect(fetch).toHaveBeenNthCalledWith(2, "/api/downloads/canopy/start", expect.objectContaining({
    method: "POST", mode: "same-origin", credentials: "same-origin", redirect: "error",
  }));
  expect(screen.getByTitle("Canopy")).toBe(frame);
});

it("does not automatically download a missing installation or launch it on every retry", async () => {
  nativeWindows();
  useI18nStore.getState().setUi("en", { push: false });
  vi.mocked(fetch).mockRejectedValueOnce(new TypeError("offline"))
    .mockResolvedValueOnce(new Response(null, { status: 409 }))
    .mockRejectedValueOnce(new TypeError("offline"));
  renderUnreal();
  await screen.findByRole("alert");
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  await screen.findByRole("button", { name: "Retry" });
  expect(vi.mocked(fetch).mock.calls.map(([url]) => url)).toEqual([
    "http://127.0.0.1:7820/ready", "/api/downloads/canopy/start", "http://127.0.0.1:7820/ready",
  ]);
  expect(document.querySelector("iframe")).toBeNull();
});

it("never sends a join request to an uninstalled studio", async () => {
  nativeWindows();
  vi.mocked(fetch).mockResolvedValueOnce(Response.json({ ...installed, installed: false }));
  renderUnreal();
  await screen.findByText(installed.version);
  expect(document.querySelector("iframe")?.src).toBe("http://127.0.0.1:7820/?lang=de&host=desktop");
  expect(fetch).toHaveBeenCalledOnce();
});

it("leaves a conflicting local service untouched in the desktop window", async () => {
  nativeWindows();
  vi.mocked(fetch).mockResolvedValueOnce(Response.json({ ...installed, app: "other" }));
  renderUnreal();
  await screen.findByRole("button", { name: "Canopy starten" });
  expect(fetch).toHaveBeenCalledOnce();
  expect(document.querySelector("iframe")).toBeNull();
});

it("offers an explicit same-window handoff on an unrecognized local browser port", async () => {
  vi.mocked(fetch).mockRejectedValueOnce(new TypeError("Unavailable"));
  const open = vi.spyOn(window, "open");
  renderUnreal();
  const handoff = await screen.findByRole("link");
  expect(handoff.getAttribute("target")).toBe("_self");
  expect(handoff.getAttribute("referrerpolicy")).toBe("no-referrer");
  expect(handoff.getAttribute("href")).toBe("http://127.0.0.1:7820/?lang=de");
  expect(open).not.toHaveBeenCalled();
  expect(document.querySelector("iframe")).toBeNull();
});

it("does not offer an unverified player when a different application answers", async () => {
  vi.mocked(fetch).mockResolvedValueOnce(Response.json({ app: "other", installed: true, version: "0.5.4" }));
  renderUnreal();
  await screen.findByRole("status");
  await screen.findByRole("button", { name: translate("common.retry") });
  expect(document.querySelector("iframe")).toBeNull();
  expect(screen.queryByRole("link")).toBeNull();
});

function preview() {
  jsdom.reconfigure({ url: "http://127.0.0.1:61002/?view=canopy&solo=1" });
  const badge = document.createElement("meta");
  badge.id = "preview-identity";
  document.head.appendChild(badge);
  return vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
}

it.each([47821, 47822, 47921, 5173, 5174])("keeps the normal player embedded on port %s", async (port) => {
  const navigate = preview();
  jsdom.reconfigure({ url: `http://127.0.0.1:${port}/?view=canopy&solo=1` });
  vi.mocked(fetch).mockResolvedValueOnce(Response.json(installed));
  renderUnreal();
  expect((await screen.findByTitle("Canopy")).getAttribute("src")).toBe("http://localhost:7820/?lang=de&join=1");
  expect(navigate).not.toHaveBeenCalled();
  expect(fetch).toHaveBeenCalledOnce();
  expect(fetch).toHaveBeenCalledWith("http://localhost:7820/ready", expect.anything());
});

it("joins only a verified local player in the same detached review window", async () => {
  const navigate = preview();
  vi.mocked(fetch).mockResolvedValueOnce(Response.json({ ...installed, url: "https://example.invalid" }));
  const { rerender } = renderUnreal();
  await waitFor(() => expect(navigate).toHaveBeenCalledOnce());
  const link = navigate.mock.contexts[0] as HTMLAnchorElement;
  expect(link.target).toBe("_self");
  expect(link.rel).toBe("noreferrer");
  expect(link.getAttribute("referrerpolicy")).toBe("no-referrer");
  expect(link.href).toBe("http://localhost:7820/?lang=de&join=1");
  expect(screen.queryByRole("link")).toBeNull();
  expect(screen.queryByRole("button", { name: translate("common.retry") })).toBeNull();
  expect(fetch).toHaveBeenCalledOnce();
  expect(fetch).toHaveBeenCalledWith("http://localhost:7820/join-ready", {
    cache: "no-store", credentials: "omit", redirect: "error", referrerPolicy: "no-referrer",
    signal: expect.any(AbortSignal),
  });
  rerender(<CanopyWindow />);
  expect(navigate).toHaveBeenCalledOnce();
  expect(document.querySelector("iframe")).toBeNull();
});

it("offers an explicit retry if browser policy blocks the verified handoff", async () => {
  vi.useFakeTimers();
  const navigate = preview();
  vi.mocked(fetch).mockResolvedValueOnce(Response.json(installed));
  renderUnreal();
  await act(async () => {});
  expect(navigate).toHaveBeenCalledOnce();
  act(() => vi.advanceTimersByTime(3000));
  expect(screen.getByRole("link").getAttribute("target")).toBe("_self");
  expect(screen.getByRole("button", { name: translate("common.retry") })).toBeTruthy();
  expect(navigate).toHaveBeenCalledOnce();
  expect(fetch).toHaveBeenCalledOnce();
  expect(fetch).toHaveBeenCalledWith("http://localhost:7820/join-ready", expect.anything());
});

it.each([
  Response.json({ ...installed, installed: false }), new Response(null, { status: 404 }),
])("preserves manual entry on an older or uninstalled preview station", async (response) => {
  const navigate = preview();
  vi.mocked(fetch).mockResolvedValueOnce(response);
  renderUnreal();
  const link = await screen.findByRole("link");
  expect(link.getAttribute("href")).toBe("http://localhost:7820/?lang=de");
  expect(navigate).not.toHaveBeenCalled();
  expect(fetch).toHaveBeenCalledOnce();
  expect(fetch).toHaveBeenCalledWith("http://localhost:7820/join-ready", expect.anything());
});

it("rejects malformed or unrelated review services before navigation", async () => {
  const navigate = preview();
  vi.mocked(fetch).mockResolvedValueOnce(Response.json({ ...installed, app: "unrelated" }));
  renderUnreal();
  await screen.findByRole("button", { name: translate("common.retry") });
  expect(navigate).not.toHaveBeenCalled();
  expect(screen.queryByRole("link")).toBeNull();
  expect(document.querySelector("iframe")).toBeNull();
  expect(fetch).toHaveBeenCalledOnce();
  expect(fetch).toHaveBeenCalledWith("http://localhost:7820/join-ready", expect.anything());
});

it("cannot trigger a review handoff when a page opens the window with an opener", async () => {
  const navigate = preview();
  vi.stubGlobal("opener", {});
  vi.mocked(fetch).mockRejectedValueOnce(new TypeError("offline"));
  renderUnreal();
  await screen.findByRole("link");
  expect(fetch).toHaveBeenCalledOnce();
  expect(navigate).not.toHaveBeenCalled();
});

it.each([["MacIntel", "Canopy.app"], ["Linux x86_64", "Canopy/Canopy"]])(
  "locates a local package on %s and retries into installation, then the campus",
  async (platform, launcher) => {
    vi.spyOn(navigator, "platform", "get").mockReturnValue(platform);
    vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", true);
    vi.mocked(fetch).mockRejectedValueOnce(new TypeError("offline"))
      .mockResolvedValueOnce(Response.json({ result: "incomplete" }))
      .mockResolvedValueOnce(Response.json({ result: "shown" }))
      .mockResolvedValueOnce(Response.json({ ...installed, installed: false }))
      .mockResolvedValueOnce(Response.json(installed));
    renderUnreal();
    const choose = await screen.findByRole("button", { name: translate("sidebar.canopy.package") });
    expect(screen.getByRole("status").textContent).toContain(launcher);
    expect(fetch).toHaveBeenCalledOnce();
    fireEvent.click(choose);
    expect((await screen.findByRole("alert")).textContent).toContain("Station/Canopy.zip");
    fireEvent.click(choose);
    await screen.findByText(fill(translate("sidebar.canopy.shown"), { launcher }));
    expect(fetch).toHaveBeenNthCalledWith(3, "/api/downloads/canopy/package",
      expect.objectContaining({ method: "POST", mode: "same-origin" }));
    const retry = () => screen.getByRole("button", { name: translate("common.retry") });
    fireEvent.click(retry());
    await screen.findByText(installed.version);
    expect(document.querySelector("iframe")?.src).toBe("http://127.0.0.1:7820/?lang=de");
    fireEvent.click(retry());
    expect((await screen.findByTitle("Canopy")).getAttribute("src")).toContain("&join=1");
    expect(fetch).toHaveBeenCalledTimes(5);
  },
);

it.each(["loading", "offline", "ready"])("returns from the detached desktop while %s", async (phase) => {
  vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", true);
  if (phase === "loading") vi.mocked(fetch).mockReturnValueOnce(new Promise(() => {}));
  else if (phase === "offline") vi.mocked(fetch).mockRejectedValueOnce(new TypeError("offline"));
  else vi.mocked(fetch).mockResolvedValueOnce(Response.json(installed));
  vi.mocked(fetch).mockResolvedValueOnce(Response.json({ focused: true }))
    .mockResolvedValueOnce(Response.json({ ok: true }));
  renderUnreal();
  if (phase === "offline") await screen.findByText(translate("sidebar.canopy.package"));
  if (phase === "ready") await screen.findByTitle("Canopy");
  fireEvent.click(screen.getByRole("button", { name: translate("sidebar.canopy.back") }));
  expect(fetch).toHaveBeenCalledWith("/api/window/focus", expect.objectContaining({ method: "POST" }));
  expect(fetch).toHaveBeenLastCalledWith("/api/window/reattach", expect.objectContaining({
    method: "POST", body: JSON.stringify({ view: "canopy" }),
  }));
});

it.each(["MacIntel", "Win32", "Linux x86_64"])("keeps the launcher optional on %s without WebGL", async (platform) => {
  vi.spyOn(navigator, "platform", "get").mockReturnValue(platform);
  vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", true);
  vi.mocked(fetch).mockResolvedValueOnce(Response.json(installed));
  render(<CanopyWindow />);
  expect(screen.getByRole("status").textContent).toContain("WebGL");
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Unreal" }));
  await screen.findByTitle("Canopy");
  fireEvent.click(screen.getByRole("button", { name: translate("sidebar.canopy.builtin") }));
  expect(screen.queryByTitle("Canopy")).toBeNull();
  expect(screen.getByRole("button", { name: translate("sidebar.canopy.back") })).toBeTruthy();
  expect(fetch).toHaveBeenCalledOnce();
});
