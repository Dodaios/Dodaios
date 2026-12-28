import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { translate, useI18nStore } from "@/i18n";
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

it("renders a full window and preserves the verified player across a refocus", async () => {
  vi.mocked(fetch).mockResolvedValueOnce(Response.json({ app: "dodaios-canopy", installed: true, version: "0.5.4" }));
  const { rerender } = render(<CanopyWindow />);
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
  vi.mocked(fetch).mockResolvedValueOnce(Response.json({ state: "current" }));
}
const UPDATE = "/api/downloads/canopy/update";

it.each(["Win32", "MacIntel", "Linux x86_64"])("wakes the verified %s desktop once and joins without a second click", async platform => {
  vi.spyOn(navigator, "platform", "get").mockReturnValue(platform);
  vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", true);
  // Only the Windows package can replace an older installation by itself.
  const first = platform === "Win32" ? [UPDATE] : [];
  if (first.length) vi.mocked(fetch).mockResolvedValueOnce(Response.json({ state: "current" }));
  vi.mocked(fetch).mockRejectedValueOnce(new TypeError("offline"))
    .mockResolvedValueOnce(Response.json({ started: true, url: "https://example.invalid" }))
    .mockResolvedValueOnce(Response.json(installed));
  const { rerender } = render(<CanopyWindow />);
  const frame = await screen.findByTitle("Canopy");
  expect(frame.getAttribute("src")).toBe("http://127.0.0.1:7820/?lang=de&host=desktop&join=1");
  rerender(<CanopyWindow />);
  expect(vi.mocked(fetch).mock.calls.map(([url]) => url)).toEqual([
    ...first, "http://127.0.0.1:7820/ready", "/api/downloads/canopy/start", "http://127.0.0.1:7820/ready",
  ]);
  expect(fetch).toHaveBeenNthCalledWith(first.length + 2, "/api/downloads/canopy/start", expect.objectContaining({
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
  render(<CanopyWindow />);
  await screen.findByRole("alert");
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  await screen.findByRole("button", { name: "Retry" });
  expect(vi.mocked(fetch).mock.calls.map(([url]) => url)).toEqual([
    UPDATE, "http://127.0.0.1:7820/ready", "/api/downloads/canopy/start", "http://127.0.0.1:7820/ready",
  ]);
  expect(document.querySelector("iframe")).toBeNull();
});

it("never sends a join request to an uninstalled studio", async () => {
  nativeWindows();
  vi.mocked(fetch).mockResolvedValueOnce(Response.json({ ...installed, installed: false }));
  render(<CanopyWindow />);
  await screen.findByText(installed.version);
  expect(document.querySelector("iframe")?.src).toBe("http://127.0.0.1:7820/?lang=de&host=desktop");
  expect(vi.mocked(fetch).mock.calls.map(([url]) => url)).toEqual([UPDATE, "http://127.0.0.1:7820/ready"]);
});

it("leaves a conflicting local service untouched in the desktop window", async () => {
  nativeWindows();
  vi.mocked(fetch).mockResolvedValueOnce(Response.json({ ...installed, app: "other" }));
  render(<CanopyWindow />);
  await screen.findByRole("button", { name: translate("sidebar.canopy.start") });
  expect(vi.mocked(fetch).mock.calls.map(([url]) => url)).toEqual([UPDATE, "http://127.0.0.1:7820/ready"]);
  expect(document.querySelector("iframe")).toBeNull();
});

it("replaces an older installation before it opens the campus", async () => {
  nativeWindows();
  useI18nStore.getState().setUi("en", { push: false });
  vi.mocked(fetch).mockReset();
  let finish: (reply: Response) => void = () => {};
  vi.mocked(fetch).mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }))
    .mockResolvedValueOnce(Response.json(installed));
  render(<CanopyWindow />);
  await screen.findByText(/Updating the campus to the current version/, {}, { timeout: 3000 });
  expect(vi.mocked(fetch).mock.calls.map(([url]) => url)).toEqual([UPDATE]);
  expect(document.querySelector("iframe")).toBeNull();
  await act(async () => finish(Response.json({ state: "updated" })));
  await screen.findByTitle("Canopy");
  expect(screen.queryByText(/Updating the campus to the current version/)).toBeNull();
});

it.each([
  [() => Response.json({ state: "missing" }), /its package is not on this computer/],
  [() => new Response(null, { status: 409 }), /could not be updated/],
])("opens the installed version and says that it is an older one", async (reply, text) => {
  nativeWindows();
  useI18nStore.getState().setUi("en", { push: false });
  vi.mocked(fetch).mockReset();
  vi.mocked(fetch).mockResolvedValueOnce(reply()).mockResolvedValueOnce(Response.json(installed));
  render(<CanopyWindow />);
  await screen.findByTitle("Canopy");
  expect(screen.getByRole("alert").textContent).toMatch(text);
});

it("offers an explicit same-window handoff on an unrecognized local browser port", async () => {
  vi.mocked(fetch).mockRejectedValueOnce(new TypeError("Unavailable"));
  const open = vi.spyOn(window, "open");
  render(<CanopyWindow />);
  const handoff = await screen.findByRole("link");
  expect(handoff.getAttribute("target")).toBe("_self");
  expect(handoff.getAttribute("referrerpolicy")).toBe("no-referrer");
  expect(handoff.getAttribute("href")).toBe("http://127.0.0.1:7820/?lang=de");
  expect(open).not.toHaveBeenCalled();
  expect(document.querySelector("iframe")).toBeNull();
});

it("does not offer an unverified player when a different application answers", async () => {
  vi.mocked(fetch).mockResolvedValueOnce(Response.json({ app: "other", installed: true, version: "0.5.4" }));
  render(<CanopyWindow />);
  await screen.findByRole("status");
  await screen.findByRole("button");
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
  render(<CanopyWindow />);
  expect((await screen.findByTitle("Canopy")).getAttribute("src")).toBe("http://localhost:7820/?lang=de&join=1");
  expect(navigate).not.toHaveBeenCalled();
  expect(fetch).toHaveBeenCalledOnce();
  expect(fetch).toHaveBeenCalledWith("http://localhost:7820/ready", expect.anything());
});

it("joins only a verified local player in the same detached review window", async () => {
  const navigate = preview();
  vi.mocked(fetch).mockResolvedValueOnce(Response.json({ ...installed, url: "https://example.invalid" }));
  const { rerender } = render(<CanopyWindow />);
  await waitFor(() => expect(navigate).toHaveBeenCalledOnce());
  const link = navigate.mock.contexts[0] as HTMLAnchorElement;
  expect(link.target).toBe("_self");
  expect(link.rel).toBe("noreferrer");
  expect(link.getAttribute("referrerpolicy")).toBe("no-referrer");
  expect(link.href).toBe("http://localhost:7820/?lang=de&join=1");
  expect(screen.queryByRole("link")).toBeNull();
  expect(screen.queryByRole("button")).toBeNull();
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
  await act(async () => { render(<CanopyWindow />); });
  expect(navigate).toHaveBeenCalledOnce();
  act(() => vi.advanceTimersByTime(3000));
  expect(screen.getByRole("link").getAttribute("target")).toBe("_self");
  expect(screen.getByRole("button")).toBeTruthy();
  expect(navigate).toHaveBeenCalledOnce();
  expect(fetch).toHaveBeenCalledOnce();
  expect(fetch).toHaveBeenCalledWith("http://localhost:7820/join-ready", expect.anything());
});

it.each([
  Response.json({ ...installed, installed: false }), new Response(null, { status: 404 }),
])("preserves manual entry on an older or uninstalled preview station", async (response) => {
  const navigate = preview();
  vi.mocked(fetch).mockResolvedValueOnce(response);
  render(<CanopyWindow />);
  const link = await screen.findByRole("link");
  expect(link.getAttribute("href")).toBe("http://localhost:7820/?lang=de");
  expect(navigate).not.toHaveBeenCalled();
  expect(fetch).toHaveBeenCalledOnce();
  expect(fetch).toHaveBeenCalledWith("http://localhost:7820/join-ready", expect.anything());
});

it("rejects malformed or unrelated review services before navigation", async () => {
  const navigate = preview();
  vi.mocked(fetch).mockResolvedValueOnce(Response.json({ ...installed, app: "unrelated" }));
  render(<CanopyWindow />);
  await screen.findByRole("button");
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
  render(<CanopyWindow />);
  await screen.findByRole("link");
  expect(fetch).toHaveBeenCalledOnce();
  expect(navigate).not.toHaveBeenCalled();
});

it.each(["MacIntel", "Linux x86_64"])("previews the campus and opens the %s installer only on request", async platform => {
  vi.spyOn(navigator, "platform", "get").mockReturnValue(platform);
  vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", true);
  vi.mocked(fetch).mockRejectedValueOnce(new TypeError("offline"))
    .mockResolvedValueOnce(new Response(null, { status: 409 }))
    .mockResolvedValueOnce(Response.json({ opened: false }))
    .mockResolvedValueOnce(new Response(null, { status: 409 }))
    .mockResolvedValueOnce(Response.json({ opened: true }))
    .mockResolvedValueOnce(Response.json({ started: true }))
    .mockResolvedValueOnce(Response.json(installed));
  render(<CanopyWindow />);
  const button = await screen.findByRole("button", { name: translate("sidebar.canopy.install") });
  expect(screen.getByRole("img", { name: translate("sidebar.canopy.preview") })).toBeTruthy();
  expect(fetch).toHaveBeenCalledTimes(2);
  fireEvent.click(button);
  expect(button.hasAttribute("disabled")).toBe(true);
  await waitFor(() => expect(button.hasAttribute("disabled")).toBe(false));
  expect(screen.queryByRole("alert")).toBeNull();
  fireEvent.click(button);
  expect((await screen.findByRole("alert")).textContent).toContain(translate("sidebar.canopy.package_error"));
  fireEvent.click(button);
  await screen.findByText(translate("sidebar.canopy.package_opened"));
  expect(screen.queryByTitle("Canopy")).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(5);
  expect(fetch).toHaveBeenLastCalledWith("/api/downloads/canopy/install", expect.objectContaining({
    method: "POST", mode: "same-origin", redirect: "error",
  }));
  fireEvent.click(screen.getByRole("button", { name: translate("sidebar.canopy.start") }));
  await screen.findByTitle("Canopy");
});
