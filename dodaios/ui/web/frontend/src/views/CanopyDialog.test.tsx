import { createHash } from "node:crypto";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import * as threadActions from "@/components/agentic/threads/openCodingThread";
import { useThreadChatStore } from "@/components/agentic/threads/threadModel";
import { translate, useI18nStore } from "@/i18n";
import { installExternalLinkGuard } from "@/lib/externalLinkGuard";
import type { AgentChatSession } from "@/lib/agentChatApi";
import { openExternalUrl } from "@/lib/openExternal";
import CanopyDialog, { canopyOrigin } from "./CanopyDialog";

vi.mock("@/lib/openExternal", async (load) => ({
  ...await load<typeof import("@/lib/openExternal")>(),
  openExternalUrl: vi.fn(),
}));

const request = vi.fn<typeof fetch>();
const ready = { app: "dodaios-canopy", installed: true, version: "1.3.0" };
const origin = "http://127.0.0.1:7820";
const initialSessions = useThreadChatStore.getState().sessions;

beforeEach(() => {
  vi.stubGlobal("fetch", request.mockReset());
});
afterEach(() => {
  cleanup();
  useThreadChatStore.setState({ sessions: initialSessions });
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.clearAllMocks();
  useI18nStore.getState().setUi("en", { push: false });
});

it("keeps the session cookie on the app's own loopback host", () => {
  expect(canopyOrigin("localhost", "47821")).toBe(origin);
  expect(canopyOrigin("[::1]", "47821")).toBe(origin);
  expect(canopyOrigin("127.0.0.1", "47821")).toBe("http://localhost:7820");
  expect(canopyOrigin("localhost", "7820")).toBeNull();
  expect(canopyOrigin("localhost.example.invalid", "47821")).toBeNull();
  expect(canopyOrigin("192.168.10.1", "47821")).toBeNull();
});

function checkIsolatedTab(link: HTMLElement, url: string) {
  const open = vi.spyOn(window, "open").mockReturnValue(null);
  const cleanupGuard = installExternalLinkGuard();
  try {
    expect(link.getAttribute("href")).toBe(url);
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    expect(link.getAttribute("referrerpolicy")).toBe("no-referrer");
    fireEvent.click(link);
    expect(open).toHaveBeenCalledExactlyOnceWith(url, "_blank", "noopener,noreferrer");
    expect(openExternalUrl).not.toHaveBeenCalled();
  } finally {
    cleanupGuard();
  }
}

it("opens the installed extension directly and keeps the browser action on the same fixed address", async () => {
  useI18nStore.getState().setUi("de", { push: false });
  request.mockResolvedValue(Response.json({ ...ready, url: "https://example.invalid" }));
  vi.mocked(openExternalUrl).mockResolvedValue(false);
  render(<CanopyDialog onClose={vi.fn()} />);
  const frame = await screen.findByTitle("Canopy");
  expect(request).toHaveBeenCalledExactlyOnceWith(`${origin}/ready`, {
    cache: "no-store",
    credentials: "omit",
    redirect: "error",
    referrerPolicy: "no-referrer",
    signal: expect.any(AbortSignal),
  });
  const url = `${origin}/?lang=de`;
  expect(frame.getAttribute("src")).toBe(url + "&join=1");
  expect(frame.getAttribute("referrerpolicy")).toBe("no-referrer");
  expect(frame.getAttribute("sandbox")).toContain("allow-scripts");
  expect(frame.getAttribute("sandbox")).toContain("allow-downloads");
  expect(frame.hasAttribute("allowfullscreen")).toBe(true);
  expect(frame.getAttribute("sandbox")).not.toMatch(/allow-(top-navigation|popups)/);
  expect(screen.getByText(ready.version)).toBeTruthy();
  checkIsolatedTab(screen.getByRole("link", { name: translate("sidebar.canopy.browser") }), url);
  expect(request).toHaveBeenCalledTimes(1);
});

it("shows a verified address when the native browser handoff fails", async () => {
  nativeWindows();
  request.mockResolvedValue(Response.json(ready));
  vi.mocked(openExternalUrl).mockResolvedValue(false);
  const open = vi.spyOn(window, "open");
  render(<CanopyDialog onClose={vi.fn()} />);
  const url = `${origin}/?lang=en`;
  fireEvent.click(await screen.findByRole("button", { name: translate("sidebar.canopy.browser") }));
  expect(openExternalUrl).toHaveBeenCalledExactlyOnceWith(url);
  expect(await screen.findByText(url)).toBeTruthy();
  expect(open).not.toHaveBeenCalled();
});

it("returns to the sidebar trigger when the composer took focus before the lazy dialog mounted", async () => {
  request.mockResolvedValue(Response.json(ready));
  render(<><button data-testid="sidebar-canopy">Canopy</button><textarea /></>);
  const trigger = screen.getByTestId("sidebar-canopy");
  trigger.focus();
  screen.getByRole("textbox").focus();
  const dialog = render(<CanopyDialog onClose={vi.fn()} />);
  await screen.findByTitle("Canopy");
  dialog.unmount();
  await waitFor(() => expect(document.activeElement).toBe(trigger));
});

it("shows the extension’s installation panel without starting a download", async () => {
  request.mockResolvedValue(Response.json({ ...ready, installed: false }));
  render(<CanopyDialog onClose={vi.fn()} />);
  const frame = await screen.findByTitle("Install Canopy");
  expect(frame.getAttribute("src")).toBe(`${origin}/?lang=en`);
  expect(request).toHaveBeenCalledTimes(1);
});

it.each([
  { ...ready, app: "other-service" },
  { ...ready, installed: "true" },
  { ...ready, version: "" },
])("never embeds an unrecognized service on the port ($app, $installed, $version)", async (body) => {
  request.mockResolvedValue(Response.json(body));
  render(<CanopyDialog onClose={vi.fn()} />);
  expect(await screen.findByRole("button", { name: "Retry" })).toBeTruthy();
  expect(document.querySelector("iframe")).toBeNull();
  expect(screen.queryByRole("button", { name: "Open in browser" })).toBeNull();
  expect(screen.queryByRole("link", { name: "Open in browser" })).toBeNull();
});

it("offers an isolated link on a browser network error without guessing installation state", async () => {
  request.mockRejectedValueOnce(new TypeError("network")).mockResolvedValueOnce(Response.json(ready));
  render(<CanopyDialog onClose={vi.fn()} />);
  const link = await screen.findByRole("link", { name: translate("sidebar.canopy.browser") });
  expect(link.getAttribute("target")).toBe("_blank");
  checkIsolatedTab(link, origin + "/?lang=en");
  expect(screen.getByRole("status").textContent).toBe(translate("sidebar.canopy.separate"));
  expect(document.querySelector("iframe")).toBeNull();
  expect(openExternalUrl).not.toHaveBeenCalled();
  expect(request).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByTitle("Canopy")).toBeTruthy();
  expect(link.isConnected).toBe(false);
});

it.each([new Response(null, { status: 403 }), new Response("wrong service")])(
  "never offers a tab for a rejected or malformed readiness response",
  async (response) => {
    request.mockResolvedValueOnce(response);
    render(<CanopyDialog onClose={vi.fn()} />);
    expect(await screen.findByRole("button", { name: "Retry" })).toBeTruthy();
    expect(screen.queryByRole("link")).toBeNull();
    expect(document.querySelector("iframe")).toBeNull();
  },
);

it("recovers from a stopped launcher on manual retry", async () => {
  request.mockRejectedValueOnce(new TypeError("offline")).mockResolvedValueOnce(Response.json(ready));
  render(<CanopyDialog onClose={vi.fn()} />);
  const retry = await screen.findByRole("button", { name: "Retry" });
  expect(document.querySelector("iframe")).toBeNull();
  fireEvent.click(retry);
  expect(await screen.findByTitle("Canopy")).toBeTruthy();
  expect(request).toHaveBeenCalledTimes(2);
});

function nativeWindows() {
  vi.spyOn(navigator, "platform", "get").mockReturnValue("Win32");
  vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", true);
}

const savedPath = "D:\\Private\\Downloads\\Canopy-Setup-2.exe";
const saveButton = () => screen.findByRole("button", { name: translate("sidebar.canopy.save") });

const startButton = () => screen.findByRole("button", { name: translate("sidebar.canopy.start") });

it("starts the installed studio only after an explicit desktop click, then waits for local readiness", async () => {
  nativeWindows();
  useI18nStore.getState().setUi("de", { push: false });
  request.mockRejectedValueOnce(new TypeError("offline"))
    .mockResolvedValueOnce(Response.json({ started: true, url: "https://example.invalid" }))
    .mockRejectedValueOnce(new TypeError("warming up"))
    .mockResolvedValueOnce(Response.json(ready));
  render(<CanopyDialog onClose={vi.fn()} />);
  const action = await startButton();
  expect(action.textContent).toBe("Canopy starten");
  expect(request).toHaveBeenCalledTimes(1);
  fireEvent.click(action);
  fireEvent.click(action);
  expect(action.getAttribute("aria-busy")).toBe("true");
  expect(action.hasAttribute("disabled")).toBe(true);
  const frame = await screen.findByTitle("Canopy", {}, { timeout: 3000 });
  expect(frame.getAttribute("src")).toBe(origin + "/?lang=de&host=desktop&join=1");
  expect(request.mock.calls.map(([url]) => url)).toEqual([
    origin + "/ready", "/api/downloads/canopy/start", origin + "/ready", origin + "/ready",
  ]);
  expect(request.mock.calls[1][1]).toEqual({
    method: "POST", mode: "same-origin", credentials: "same-origin", cache: "no-store",
    redirect: "error", signal: expect.any(AbortSignal),
  });
  expect(openExternalUrl).not.toHaveBeenCalled();
});

it.each([403, 404, 409, 200])("keeps local setup available after a rejected launch (%s)", async status => {
  nativeWindows();
  request.mockRejectedValueOnce(new TypeError("offline"))
    .mockResolvedValueOnce(Response.json({ started: "true" }, { status }));
  render(<CanopyDialog onClose={vi.fn()} />);
  fireEvent.click(await startButton());
  expect((await screen.findByRole("alert")).textContent).toBe(translate("sidebar.canopy.start_failed"));
  expect((await saveButton()).hasAttribute("disabled")).toBe(false);
  expect(request).toHaveBeenCalledTimes(2);
  expect(document.querySelector("iframe")).toBeNull();
  expect(openExternalUrl).not.toHaveBeenCalled();
});

it("cancels the launcher check when the dialog is dismissed", async () => {
  nativeWindows();
  let release!: (response: Response) => void;
  request.mockRejectedValueOnce(new TypeError("offline"))
    .mockReturnValueOnce(new Promise((resolve) => { release = resolve; }));
  const { unmount } = render(<CanopyDialog onClose={vi.fn()} />);
  fireEvent.click(await startButton());
  unmount();
  expect(request.mock.calls[1][1]?.signal?.aborted).toBe(true);
  await act(async () => release(Response.json({ started: true })));
  expect(request).toHaveBeenCalledTimes(2);
});

it("saves only on an explicit offline desktop click and reveals the actual saved filename", async () => {
  nativeWindows();
  request.mockRejectedValueOnce(new TypeError("offline"))
    .mockResolvedValueOnce(Response.json({ saved_path: savedPath }))
    .mockResolvedValueOnce(Response.json({ revealed: true }));
  render(<CanopyDialog onClose={vi.fn()} />);
  const action = await saveButton();
  expect(screen.getByText(translate("sidebar.canopy.desktop"))).toBeTruthy();
  expect(screen.queryByRole("link")).toBeNull();
  expect(request).toHaveBeenCalledTimes(1);
  fireEvent.click(action);
  fireEvent.click(action);
  expect(action.getAttribute("aria-busy")).toBe("true");
  expect(action.hasAttribute("disabled")).toBe(true);
  expect(await screen.findByText(translate("sidebar.canopy.saved"))).toBeTruthy();
  expect(request).toHaveBeenCalledTimes(3);
  expect(request).toHaveBeenNthCalledWith(2, "/api/downloads/canopy", {
    method: "POST",
    mode: "same-origin",
    credentials: "same-origin",
    cache: "no-store",
    redirect: "error",
    signal: expect.any(AbortSignal),
  });
  expect(request).toHaveBeenLastCalledWith("/api/downloads/reveal", expect.objectContaining({
    method: "POST", body: JSON.stringify({ path: savedPath }),
  }));
  expect(document.body.innerHTML).not.toContain("Private");
  expect(openExternalUrl).not.toHaveBeenCalled();
});

it.each([true, false])("keeps the native save action in the host header (installed=%s)", async (installed) => {
  nativeWindows();
  useI18nStore.getState().setUi("de", { push: false });
  request.mockResolvedValueOnce(Response.json({ ...ready, installed, saved_path: "private" }))
    .mockResolvedValueOnce(Response.json({ saved_path: savedPath }))
    .mockResolvedValueOnce(Response.json({ revealed: false }));
  vi.mocked(openExternalUrl).mockResolvedValue(true);
  render(<CanopyDialog onClose={vi.fn()} />);
  const action = await saveButton();
  expect(screen.getByTestId("canopy-dialog-header").contains(action)).toBe(true);
  const frame = document.querySelector("iframe")!;
  expect(frame.src).toBe(`${origin}/?lang=de&host=desktop${installed ? "&join=1" : ""}`);
  expect(frame.getAttribute("sandbox")).not.toContain("allow-downloads");
  const outgoing = vi.spyOn(frame.contentWindow!, "postMessage");
  message(frame, { type: "canopy:download", saved_path: savedPath });
  expect(request).toHaveBeenCalledTimes(1);
  fireEvent.click(action);
  expect((await screen.findByRole("alert")).textContent).toBe(translate("sidebar.canopy.reveal_failed"));
  expect(request).toHaveBeenCalledTimes(3);
  expect(document.querySelector("iframe")).toBe(frame);
  expect(outgoing).not.toHaveBeenCalled();
  expect(document.body.innerHTML).not.toContain("Private");
  fireEvent.click(screen.getByRole("button", { name: translate("sidebar.canopy.browser") }));
  expect(openExternalUrl).toHaveBeenCalledExactlyOnceWith(`${origin}/?lang=de`);
});

it.each([
  [404, "Not Found"],
  [405, "Method Not Allowed"],
] as const)("never selects an unverified download with an older desktop process (%s)", async (status, detail) => {
  nativeWindows();
  request.mockRejectedValueOnce(new TypeError("offline"))
    .mockResolvedValueOnce(Response.json({ detail }, { status }));
  render(<CanopyDialog onClose={vi.fn()} />);
  fireEvent.click(await saveButton());
  expect((await screen.findByRole("alert")).textContent).toBe(translate("sidebar.canopy.save_failed"));
  expect(screen.queryByText(translate("sidebar.canopy.saved"))).toBeNull();
  expect(request).toHaveBeenCalledTimes(2);
  expect(openExternalUrl).not.toHaveBeenCalled();
});

it("offers the station's own download on an older running desktop without guessing a filename", async () => {
  nativeWindows();
  request.mockResolvedValueOnce(Response.json(ready))
    .mockResolvedValueOnce(Response.json({ detail: "Not Found" }, { status: 404 }));
  vi.mocked(openExternalUrl).mockResolvedValue(true);
  render(<CanopyDialog onClose={vi.fn()} />);
  fireEvent.click(await saveButton());
  expect(await screen.findByText(translate("sidebar.canopy.manual"))).toBeTruthy();
  expect(request).toHaveBeenCalledTimes(2);
  expect(openExternalUrl).toHaveBeenCalledExactlyOnceWith(origin + "/?lang=en#setupLink");
  expect(document.querySelector("iframe")).not.toBeNull();
});

it("reconnects from the existing dialog after the station quits", async () => {
  nativeWindows();
  request.mockResolvedValueOnce(Response.json(ready)).mockRejectedValueOnce(new Error("offline"));
  render(<CanopyDialog onClose={vi.fn()} />);
  const frame = await screen.findByTitle("Canopy");
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await startButton()).toBeTruthy();
  expect(frame.isConnected).toBe(false);
  expect(request).toHaveBeenCalledTimes(2);
  expect(openExternalUrl).not.toHaveBeenCalled();
});

it.each([
  [403, { detail: "local-desktop-required" }],
  [404, { detail: "native-file-actions-disabled" }],
  [409, { detail: "canopy-installer-unavailable" }],
  [200, { saved_path: "https://example.invalid/Canopy-Setup.exe" }],
  [200, { saved_path: "D:\\Private\\..\\Canopy-Setup.exe" }],
  [200, { saved_path: "D:\\Private\\other.exe" }],
  [200, {}],
] as const)("never reveals anything after a failed or malformed save (%s, %j)", async (status, body) => {
  nativeWindows();
  request.mockRejectedValueOnce(new TypeError("offline"))
    .mockResolvedValueOnce(Response.json(body, { status }));
  render(<CanopyDialog onClose={vi.fn()} />);
  fireEvent.click(await saveButton());
  expect((await screen.findByRole("alert")).textContent).toBe(translate("sidebar.canopy.save_failed"));
  expect(request).toHaveBeenCalledTimes(2);
  expect(document.body.innerHTML).not.toContain("Private");
  expect(openExternalUrl).not.toHaveBeenCalled();
});

it("never opens the file manager after the dialog closes during a save", async () => {
  nativeWindows();
  let release!: (response: Response) => void;
  request.mockRejectedValueOnce(new TypeError("offline"))
    .mockReturnValueOnce(new Promise((resolve) => { release = resolve; }));
  const { unmount } = render(<CanopyDialog onClose={vi.fn()} />);
  fireEvent.click(await saveButton());
  unmount();
  expect(request.mock.calls[1][1]?.signal?.aborted).toBe(true);
  await act(async () => release(Response.json({ saved_path: savedPath })));
  expect(request).toHaveBeenCalledTimes(2);
});

it("allows a manual retry after an interrupted save without retrying the launcher", async () => {
  nativeWindows();
  request.mockRejectedValueOnce(new TypeError("offline"))
    .mockRejectedValueOnce(new TypeError("connection interrupted"))
    .mockResolvedValueOnce(Response.json({ saved_path: savedPath }))
    .mockResolvedValueOnce(Response.json({ revealed: true }));
  render(<CanopyDialog onClose={vi.fn()} />);
  fireEvent.click(await saveButton());
  expect((await screen.findByRole("alert")).textContent).toBe(translate("sidebar.canopy.save_failed"));
  fireEvent.click(await saveButton());
  expect(await screen.findByText(translate("sidebar.canopy.saved"))).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
  expect(request.mock.calls.map(([url]) => url)).toEqual([
    `${origin}/ready`, "/api/downloads/canopy", "/api/downloads/canopy", "/api/downloads/reveal",
  ]);
});

it.each(["Win32", "MacIntel", "Linux"])("leaves browser downloads intact on %s", async (platform) => {
  vi.spyOn(navigator, "platform", "get").mockReturnValue(platform);
  vi.spyOn(navigator, "userAgent", "get").mockReturnValue(platform);
  vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", false);
  request.mockResolvedValueOnce(Response.json(ready));
  render(<CanopyDialog onClose={vi.fn()} />);
  const frame = await screen.findByTitle("Canopy");
  expect(frame.getAttribute("src")).toBe(`${origin}/?lang=en&join=1`);
  expect(frame.getAttribute("sandbox")).toContain("allow-downloads");
  expect(screen.queryByRole("button", { name: translate("sidebar.canopy.save") })).toBeNull();
  expect(request).toHaveBeenCalledTimes(1);
});

it.each([["MacIntel", "Canopy.pkg"], ["Linux x86_64", "Canopy.deb"]])(
  "starts the native %s campus and never offers a Windows installer", async (platform, filename) => {
    vi.spyOn(navigator, "platform", "get").mockReturnValue(platform);
    vi.stubGlobal("__JARVIS_EMBEDDED_DESKTOP", true);
    request.mockRejectedValueOnce(new TypeError("offline"))
      .mockResolvedValueOnce(Response.json({ started: true }))
      .mockResolvedValueOnce(Response.json(ready));
    render(<CanopyDialog onClose={vi.fn()} />);
    const action = await startButton();
    expect(screen.getByText(new RegExp(filename)).textContent).not.toContain(".exe");
    fireEvent.click(action);
    const frame = await screen.findByTitle("Canopy");
    expect(frame.getAttribute("src")).toBe(origin + "/?lang=en&host=desktop&join=1");
    expect(frame.getAttribute("sandbox")).not.toContain("allow-downloads");
    expect(screen.queryByRole("button", { name: translate("sidebar.canopy.save") })).toBeNull();
    expect(request.mock.calls.map(([url]) => url)).toEqual([
      origin + "/ready", "/api/downloads/canopy/start", origin + "/ready",
    ]);
  },
);

it("times out without polling or accepting a late response", async () => {
  vi.useFakeTimers();
  let resolve!: (response: Response) => void;
  request.mockReturnValue(new Promise<Response>((done) => { resolve = done; }));
  render(<CanopyDialog onClose={vi.fn()} />);
  act(() => vi.advanceTimersByTime(3000));
  expect(request.mock.calls[0][1]?.signal?.aborted).toBe(true);
  await act(async () => resolve(Response.json(ready)));
  expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  expect(request).toHaveBeenCalledTimes(1);
  expect(document.querySelector("iframe")).toBeNull();
});

it("cancels the availability check when closed", async () => {
  request.mockReturnValue(new Promise(() => {}));
  const { unmount } = render(<CanopyDialog onClose={vi.fn()} />);
  await waitFor(() => expect(request).toHaveBeenCalledTimes(1));
  unmount();
  expect(request.mock.calls[0][1]?.signal?.aborted).toBe(true);
});

const deskDigest = (id: string) => createHash("sha256").update("canopy/thread/" + id, "utf8").digest("hex");
const realDigest = async (_algorithm: string, value: Uint8Array) =>
  Uint8Array.from(createHash("sha256").update(value).digest()).buffer;

function session(session_id: string, surface: AgentChatSession["surface"] = "agent"): AgentChatSession {
  return {
    session_id, surface, title: "Private title", preview: "Private preview", provider: "local",
    model: "", effort: "", cwd: "/private/project", permission_mode: "", vendor_session: null,
    created_ms: 0, updated_ms: 0, message_count: 1,
  };
}

function message(frame: HTMLIFrameElement, data: unknown, from = origin, source = frame.contentWindow) {
  fireEvent(window, new MessageEvent("message", { data, origin: from, source }));
}

const desk = (digest: unknown) => ({ type: "canopy:desk", digest });
const button = () => screen.queryByRole("button", { name: "Open thread" });

async function openDesk(sessions: AgentChatSession[], hash = realDigest) {
  const digest = vi.fn(hash);
  vi.stubGlobal("crypto", { subtle: { digest } });
  const open = vi.spyOn(threadActions, "openCodingThread").mockImplementation(() => {});
  const close = vi.fn();
  useThreadChatStore.setState({ sessions });
  request.mockResolvedValue(Response.json(ready));
  const { unmount } = render(<CanopyDialog onClose={close} />);
  const frame = await screen.findByTitle("Canopy") as HTMLIFrameElement;
  return { frame, digest, open, close, unmount };
}

it("keeps the existing thread shortcut independent of the native save action", async () => {
  nativeWindows();
  const { frame, open } = await openDesk([session("private")]);
  expect(frame.src).toBe(`${origin}/?lang=en&host=desktop&join=1`);
  message(frame, desk(deskDigest("private")));
  const thread = await screen.findByRole("button", { name: "Open thread" });
  expect(await saveButton()).toBeTruthy();
  fireEvent.click(thread);
  expect(open).toHaveBeenCalledExactlyOnceWith("private");
  expect(request).toHaveBeenCalledTimes(1);
});

it("offers the existing local thread only after a validated selection and explicit user click", async () => {
  const id = "private-session-\u00df42";
  const { frame, digest, open, close } = await openDesk([session("another"), session(id)]);
  const outgoing = vi.spyOn(frame.contentWindow!, "postMessage");
  expect(button()).toBeNull();
  expect(digest).not.toHaveBeenCalled();
  message(frame, desk(deskDigest(id)));
  const action = await screen.findByRole("button", { name: "Open thread" });
  const [algorithm, bytes] = digest.mock.calls[1];
  expect(algorithm).toBe("SHA-256");
  expect(new TextDecoder().decode(bytes)).toBe(`canopy/thread/${id}`);
  expect(outgoing).not.toHaveBeenCalled();
  expect(document.body.innerHTML).not.toMatch(/private-session|Private title|Private preview|private\/project/);
  expect(frame.src).toBe(`${origin}/?lang=en&join=1`);
  expect(request).toHaveBeenCalledTimes(1);
  expect(open).not.toHaveBeenCalled();
  expect(close).not.toHaveBeenCalled();
  fireEvent.click(action);
  expect(open).toHaveBeenCalledExactlyOnceWith(id);
  expect(close).toHaveBeenCalledTimes(1);
  expect(open.mock.invocationCallOrder[0]).toBeLessThan(close.mock.invocationCallOrder[0]);
  expect(outgoing).not.toHaveBeenCalled();
});

it("refuses spoofed frames, origins, direct IDs, malformed messages and unknown digests", async () => {
  const { frame, digest, open, close } = await openDesk([session("a"), session("wrong-surface", "jarvis")]);
  const hash = deskDigest("a");
  for (const other of ["http://localhost:7820", `${origin}.invalid`, "null", window.location.origin]) {
    message(frame, desk(hash), other);
  }
  message(frame, desk(hash), origin, window);
  message(frame, desk(hash), origin, null);
  for (const bad of [null, [], hash, {}, { type: "other", digest: hash }, { type: "canopy:desk", session_id: "a" },
    desk(hash.toUpperCase()), desk(hash + "0"), desk(hash.slice(1)), desk(123), desk({})]) {
    message(frame, bad);
  }
  expect(digest).not.toHaveBeenCalled();
  await act(async () => message(frame, desk(deskDigest("wrong-surface"))));
  await act(async () => message(frame, desk(deskDigest("unknown"))));
  expect(digest).toHaveBeenCalledTimes(1);
  expect(button()).toBeNull();
  expect(open).not.toHaveBeenCalled();
  expect(close).not.toHaveBeenCalled();
  expect(request).toHaveBeenCalledTimes(1);
});

it("tracks loaded session changes without refreshing sessions or exposing stale navigation", async () => {
  const { frame, digest, open, close } = await openDesk([]);
  message(frame, desk(deskDigest("a")));
  expect(button()).toBeNull();
  act(() => useThreadChatStore.setState({ sessions: [session("a")] }));
  const first = await screen.findByRole("button", { name: "Open thread" });
  act(() => useThreadChatStore.setState({ sessions: [{ ...session("a"), title: "Changed" }] }));
  expect(button()).toBe(first);
  expect(digest).toHaveBeenCalledTimes(1);
  act(() => {
    useThreadChatStore.setState({ sessions: [session("b")] });
    fireEvent.click(first);
  });
  expect(button()).toBeNull();
  expect(open).not.toHaveBeenCalled();
  expect(close).not.toHaveBeenCalled();
  message(frame, desk(deskDigest("b")));
  await screen.findByRole("button", { name: "Open thread" });
  message(frame, desk(null));
  expect(button()).toBeNull();
  message(frame, desk(deskDigest("b")));
  fireEvent.click(await screen.findByRole("button", { name: "Open thread" }));
  expect(open).toHaveBeenCalledExactlyOnceWith("b");
  expect(request).toHaveBeenCalledTimes(1);
});

it("discards slow hashes after a selection change, a store switch or unmount", async () => {
  const pending: (() => void)[] = [];
  const delayed = (algorithm: string, input: Uint8Array) =>
    new Promise<ArrayBuffer>((resolve) => pending.push(() => resolve(realDigest(algorithm, input))));
  const { frame, open, unmount, digest } = await openDesk([session("one")], delayed);
  message(frame, desk(deskDigest("one")));
  act(() => useThreadChatStore.setState({ sessions: [session("two")] }));
  message(frame, desk(deskDigest("two")));
  expect(pending).toHaveLength(2);
  await act(async () => pending[1]());
  expect(button()).toBeTruthy();
  await act(async () => pending[0]());
  fireEvent.click(button()!);
  expect(open).toHaveBeenCalledExactlyOnceWith("two");
  message(frame, desk(null));
  message(frame, desk(deskDigest("two")));
  expect(pending).toHaveLength(3);
  unmount();
  await act(async () => pending[2]());
  act(() => useThreadChatStore.setState({ sessions: [session("three")] }));
  expect(digest).toHaveBeenCalledTimes(3);
  expect(open).toHaveBeenCalledTimes(1);
});

it("clears the link on iframe reload and invalidates clicks from a detached frame", async () => {
  const { frame, open, close } = await openDesk([session("one")]);
  message(frame, desk(deskDigest("one")));
  await screen.findByRole("button", { name: "Open thread" });
  fireEvent.load(frame);
  expect(button()).toBeNull();
  message(frame, desk(deskDigest("one")));
  const action = await screen.findByRole("button", { name: "Open thread" });
  vi.spyOn(frame, "isConnected", "get").mockReturnValue(false);
  fireEvent.click(action);
  expect(open).not.toHaveBeenCalled();
  expect(close).not.toHaveBeenCalled();
});

it("ignores the old frame after a language switch and uses the active localized label", async () => {
  const { frame, digest, open } = await openDesk([session("a")]);
  const source = frame.contentWindow;
  message(frame, desk(deskDigest("a")));
  await screen.findByRole("button", { name: "Open thread" });
  act(() => useI18nStore.getState().setUi("de", { push: false }));
  const next = await screen.findByTitle("Canopy") as HTMLIFrameElement;
  expect(next).not.toBe(frame);
  expect(next.src).toBe(`${origin}/?lang=de&join=1`);
  message(next, desk(deskDigest("a")), origin, source);
  expect(digest).toHaveBeenCalledTimes(1);
  expect(button()).toBeNull();
  message(next, desk(deskDigest("a")));
  const label = translate("society.chat.coding_thread_open");
  expect(label).not.toBe("Open thread");
  fireEvent.click(await screen.findByRole("button", { name: label }));
  expect(open).toHaveBeenCalledExactlyOnceWith("a");
  expect(request).toHaveBeenCalledTimes(1);
});

it("does not restore a link when deselection wins a race against Web Crypto", async () => {
  let release!: () => void;
  const { frame, open } = await openDesk([session("a")], (algorithm, input) =>
    new Promise((resolve) => { release = () => resolve(realDigest(algorithm, input)); }));
  message(frame, desk(deskDigest("a")));
  message(frame, desk(null));
  await act(async () => release());
  expect(button()).toBeNull();
  expect(open).not.toHaveBeenCalled();
});

it("does not offer a shortcut if the WebView cannot hash locally", async () => {
  const { frame, open } = await openDesk([session("a")], async () => { throw new Error("unavailable"); });
  await act(async () => message(frame, desk(deskDigest("a"))));
  expect(button()).toBeNull();
  expect(open).not.toHaveBeenCalled();
  expect(request).toHaveBeenCalledTimes(1);
});
