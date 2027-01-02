import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthGate } from "./AuthGate";
import { useI18nStore } from "@/i18n";

vi.mock("@/hooks/usePets", () => ({
  useActivePet: () => null,
}));

function response(status: number): Response {
  return { ok: status >= 200 && status < 300, status } as Response;
}

describe("AuthGate", () => {
  beforeEach(() => {
    useI18nStore.getState().setUi("en", { push: false });
    window.__JARVIS_TOKEN = undefined;
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.useRealTimers();
    window.__JARVIS_TOKEN = undefined;
  });

  it("shows an honest starting state while the backend is still warming", async () => {
    vi.useFakeTimers();
    // The serve-first bootstrap HOLDS /api/config during warm-up — model that
    // with a never-resolving promise; only /api/health answers (warming: true).
    const held = new Promise<Response>(() => {});
    const fetchMock = vi.fn((url: unknown) => {
      if (url === "/api/health") {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: () => Promise.resolve({ ok: true, warming: true }),
        } as unknown as Response);
      }
      return held;
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<AuthGate><div>Application</div></AuthGate>);
    expect(screen.getByText("Checking access…")).toBeTruthy();

    await act(async () => {
      vi.advanceTimersByTime(1100);
    });
    await act(async () => {
      await Promise.resolve();
    });

    expect(screen.getByText("Starting up…")).toBeTruthy();
    expect(screen.queryByText("Application")).toBeNull();
  });

  it("lets the access check start first and warms assets only during a slow check", async () => {
    vi.useFakeTimers();
    const warm = vi.fn();
    const fetchMock = vi.fn().mockResolvedValueOnce(response(200)).mockReturnValue(new Promise(() => {}));
    vi.stubGlobal("fetch", fetchMock);
    const quick = render(<AuthGate onSlowCheck={warm}>Application</AuthGate>);
    await act(async () => { await Promise.resolve(); });
    await act(async () => { vi.advanceTimersByTime(200); });
    expect(warm).not.toHaveBeenCalled();
    quick.unmount();
    render(<AuthGate onSlowCheck={warm}>Application</AuthGate>);
    expect(fetchMock.mock.calls.at(-1)?.[0]).toBe("/api/config");
    expect(warm).not.toHaveBeenCalled();
    await act(async () => { vi.advanceTimersByTime(200); });
    expect(warm).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("Application")).toBeNull();
  });

  it("releases the splash without animation frames only after access settles", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("requestAnimationFrame", vi.fn(() => 1));
    let answer!: (result: Response) => void;
    const pending = new Promise<Response>((resolve) => { answer = resolve; });
    vi.stubGlobal("fetch", vi.fn(() => pending));
    render(<AuthGate><div>Application</div></AuthGate>);
    await act(async () => { vi.advanceTimersByTime(4000); });
    expect(document.getElementById("jarvis-boot-splash")).toBeTruthy();
    expect(screen.queryByText("Application")).toBeNull();
    await act(async () => { answer(response(200)); });
    await act(async () => { vi.advanceTimersByTime(3000); });
    expect(document.getElementById("jarvis-boot-splash")).toBeNull();
    expect(screen.getByText("Application")).toBeTruthy();
  });

  it("renders the application when the session cookie is authorized", async () => {
    const fetchMock = vi.fn().mockResolvedValue(response(200));
    vi.stubGlobal("fetch", fetchMock);

    render(<AuthGate><div>Application</div></AuthGate>);

    expect(await screen.findByText("Application")).toBeTruthy();
    expect(fetchMock).toHaveBeenCalledWith("/api/config", {
      cache: "no-store",
      credentials: "same-origin",
      signal: expect.any(AbortSignal),
    });
  });

  it("exchanges an injected desktop token before showing the login form", async () => {
    window.__JARVIS_TOKEN = "desktop-session";
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(response(401))
      .mockResolvedValueOnce(response(204));
    vi.stubGlobal("fetch", fetchMock);

    render(<AuthGate><div>Application</div></AuthGate>);

    expect(await screen.findByText("Application")).toBeTruthy();
    expect(fetchMock).toHaveBeenNthCalledWith(2, "/api/ui/session", {
      method: "POST",
      cache: "no-store",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_token: "desktop-session" }),
    });
    expect(window.__JARVIS_TOKEN).toBeUndefined();
  });

  it("waits for the desktop token-ready event before opening the login form", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(response(401))
      .mockResolvedValueOnce(response(204));
    vi.stubGlobal("fetch", fetchMock);

    render(<AuthGate><div>Application</div></AuthGate>);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    await act(async () => Promise.resolve());
    act(() => {
      window.__JARVIS_TOKEN = "late-desktop-session";
      window.dispatchEvent(new Event("jarvis-token-ready"));
    });

    expect(await screen.findByText("Application")).toBeTruthy();
    expect(fetchMock).toHaveBeenNthCalledWith(2, "/api/ui/session", {
      method: "POST",
      cache: "no-store",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_token: "late-desktop-session" }),
    });
  });

  it("accepts a control key without persisting it in the browser", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(response(401))
      .mockResolvedValueOnce(response(204));
    vi.stubGlobal("fetch", fetchMock);

    render(<AuthGate><div>Application</div></AuthGate>);
    const input = await screen.findByLabelText("Control Key");
    fireEvent.change(input, { target: { value: "control-secret" } });
    fireEvent.submit(input.closest("form")!);

    await waitFor(() => expect(screen.getByText("Application")).toBeTruthy());
    expect(fetchMock).toHaveBeenNthCalledWith(2, "/api/ui/session", {
      method: "POST",
      cache: "no-store",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ control_key: "control-secret" }),
    });
  });

  it("falls back to the login form when desktop token exchange is unavailable", async () => {
    window.__JARVIS_TOKEN = "stale-session";
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(response(401))
      .mockRejectedValueOnce(new Error("backend restarted"));
    vi.stubGlobal("fetch", fetchMock);

    render(<AuthGate><div>Application</div></AuthGate>);

    expect(await screen.findByLabelText("Control Key")).toBeTruthy();
    expect(window.__JARVIS_TOKEN).toBeUndefined();
    expect(screen.queryByText("Application")).toBeNull();
  });

  it("tells the user where to find the Control Key on the lock screen", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(response(401));
    vi.stubGlobal("fetch", fetchMock);

    render(<AuthGate><div>Application</div></AuthGate>);

    expect(await screen.findByText("Where do I find the Control Key?")).toBeTruthy();
    expect(screen.getByText(/generated automatically for this Dodaios install/i)).toBeTruthy();
    expect(screen.getByText(/\.control_api_key/)).toBeTruthy();
  });

  it("keeps the gate closed when the control key is rejected", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(response(401))
      .mockResolvedValueOnce(response(401));
    vi.stubGlobal("fetch", fetchMock);

    render(<AuthGate><div>Application</div></AuthGate>);
    const input = await screen.findByLabelText("Control Key");
    fireEvent.change(input, { target: { value: "wrong" } });
    fireEvent.submit(input.closest("form")!);

    expect((await screen.findByRole("alert")).textContent).toBe(
      "That Control Key was not accepted.",
    );
    expect(screen.queryByText("Application")).toBeNull();
  });

  it("scrolls the lock screen internally so the root viewport can stay overflow-hidden", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(response(401));
    vi.stubGlobal("fetch", fetchMock);

    render(<AuthGate><div>Application</div></AuthGate>);
    const main = (await screen.findByLabelText("Control Key")).closest("main");
    expect(main).not.toBeNull();
    expect(main!.className).toContain("h-screen");
    expect(main!.className).toContain("overflow-y-auto");
  });
});
