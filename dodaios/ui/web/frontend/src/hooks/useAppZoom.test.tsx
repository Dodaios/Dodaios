/**
 * Ctrl + Plus / Minus / 0 zoom the desktop window through the shell, and leave
 * the keys alone wherever they belong to someone else.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, renderHook, waitFor } from "@testing-library/react";

import {
  APP_ZOOM_RETRY_MS,
  resetAppZoomApplyState,
  useAppZoom,
  useAppZoomSupport,
  useZoomIndicator,
} from "./useAppZoom";
import {
  APP_ZOOM_STORAGE_KEY,
  readAppZoomSettings,
  useAppZoomSettings,
} from "@/store/appZoomSettings";

type Host = {
  __JARVIS_EMBEDDED_DESKTOP?: boolean;
  dodaiosDesktop?: { shell: string; setZoom: (factor: number) => Promise<unknown> };
};

function answer(body: unknown) {
  return vi.fn(async () => new Response(JSON.stringify(body), { status: 200 }));
}

function sentFactors(fetchMock: ReturnType<typeof vi.fn>): number[] {
  return fetchMock.mock.calls.map((call) => JSON.parse(String((call[1] as RequestInit).body)).factor);
}

describe("useAppZoom", () => {
  beforeEach(() => {
    window.localStorage.removeItem(APP_ZOOM_STORAGE_KEY);
    useAppZoomSettings.setState(readAppZoomSettings());
    useAppZoomSupport.setState({ support: "unknown" });
    useZoomIndicator.setState({ open: false, seq: 0 });
    resetAppZoomApplyState();
    (window as Host).__JARVIS_EMBEDDED_DESKTOP = true;
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    delete (window as Host).__JARVIS_EMBEDDED_DESKTOP;
    delete (window as Host).dodaiosDesktop;
  });

  it("zooms the Electron window over its own bridge, without the backend", async () => {
    const fetchMock = answer({ ok: false, reason: "no_desktop_shell" });
    vi.stubGlobal("fetch", fetchMock);
    const setZoom = vi.fn(async (factor: number) => ({ ok: true, zoom: factor }));
    (window as Host).dodaiosDesktop = { shell: "electron", setZoom };
    renderHook(() => useAppZoom());
    await waitFor(() => expect(useAppZoomSupport.getState().support).toBe("native"));

    fireEvent.keyDown(document.body, { key: "+", code: "BracketRight", ctrlKey: true });
    await waitFor(() => expect(setZoom.mock.calls.map((call) => call[0])).toEqual([1, 1.1]));
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("keeps the keys and the wheel after a request that failed, and tries again", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const answers = [
      { ok: false, reason: "shell_not_running" },
      { ok: false, reason: "zoom_failed" },
      { ok: true, zoom: 1 },
    ];
    const fetchMock = vi.fn(async () => new Response(JSON.stringify(answers.shift() ?? { ok: true }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    renderHook(() => useAppZoom());
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(useAppZoomSupport.getState().support).toBe("unknown");

    // Still the app's: claimed, stepped, and never handed to the engine.
    expect(fireEvent.keyDown(document.body, { key: "+", code: "BracketRight", ctrlKey: true })).toBe(false);
    expect(fireEvent.wheel(document.body, { deltaY: -100, ctrlKey: true })).toBe(false);
    expect(useAppZoomSettings.getState().level).toBe(1.25);
    await waitFor(() => expect(useAppZoomSupport.getState().support).toBe("native"), {
      timeout: APP_ZOOM_RETRY_MS * 4,
    });
    expect(sentFactors(fetchMock).at(-1)).toBe(1.25);
    warn.mockRestore();
  });

  it("treats a backend error page as a hiccup, not as an engine that cannot zoom", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    vi.stubGlobal("fetch", vi.fn(async () => new Response("busy", { status: 503 })));
    renderHook(() => useAppZoom());
    await new Promise((resolve) => setTimeout(resolve, 20));

    expect(useAppZoomSupport.getState().support).toBe("unknown");
    expect(fireEvent.keyDown(document.body, { key: "+", code: "BracketRight", ctrlKey: true })).toBe(false);
    warn.mockRestore();
  });

  it("zooms the window in on Ctrl+Plus (German key) and out on Ctrl+Minus", async () => {
    const fetchMock = answer({ ok: true, zoom: 1 });
    vi.stubGlobal("fetch", fetchMock);
    renderHook(() => useAppZoom());
    await waitFor(() => expect(useAppZoomSupport.getState().support).toBe("native"));

    expect(fireEvent.keyDown(document.body, { key: "+", code: "BracketRight", ctrlKey: true })).toBe(false);
    expect(useAppZoomSettings.getState().level).toBe(1.1);
    fireEvent.keyDown(document.body, { key: "-", code: "Slash", ctrlKey: true });
    fireEvent.keyDown(document.body, { key: "-", code: "Slash", ctrlKey: true });
    expect(useAppZoomSettings.getState().level).toBe(0.9);
    fireEvent.keyDown(document.body, { key: "0", code: "Digit0", ctrlKey: true });
    expect(useAppZoomSettings.getState().level).toBe(1);

    // Steps pressed while a request is out are folded into the newest one; the
    // last factor sent is always the level the user ended on.
    await waitFor(() => expect(sentFactors(fetchMock).at(-1)).toBe(1));
    expect(sentFactors(fetchMock)[0]).toBe(1);
    expect(readAppZoomSettings().level).toBe(1);
    expect(useZoomIndicator.getState().open).toBe(true);
  });

  it("never lets the requests of a held-down key overtake each other", async () => {
    const pending: (() => void)[] = [];
    const sent: number[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((_url: string, init: RequestInit) => {
        sent.push(JSON.parse(String(init.body)).factor);
        return new Promise<Response>((resolve) => {
          pending.push(() => resolve(new Response(JSON.stringify({ ok: true }), { status: 200 })));
        });
      }),
    );
    renderHook(() => useAppZoom());
    await waitFor(() => expect(sent).toEqual([1]));

    for (let i = 0; i < 4; i++) {
      fireEvent.keyDown(document.body, { key: "+", code: "BracketRight", ctrlKey: true });
    }
    expect(sent).toEqual([1]); // still one in flight
    pending.shift()?.();
    await waitFor(() => expect(sent).toEqual([1, 1.75])); // 1.1, 1.25, 1.5 skipped
    pending.shift()?.();
  });

  it("zooms the window in on Ctrl + wheel away and out on Ctrl + wheel back", async () => {
    const fetchMock = answer({ ok: true, zoom: 1 });
    vi.stubGlobal("fetch", fetchMock);
    renderHook(() => useAppZoom());
    await waitFor(() => expect(useAppZoomSupport.getState().support).toBe("native"));

    expect(fireEvent.wheel(document.body, { deltaY: -100, ctrlKey: true })).toBe(false);
    expect(useAppZoomSettings.getState().level).toBe(1.1);
    expect(useZoomIndicator.getState().open).toBe(true);
    fireEvent.wheel(document.body, { deltaY: 100, ctrlKey: true });
    fireEvent.wheel(document.body, { deltaY: 100, ctrlKey: true });
    expect(useAppZoomSettings.getState().level).toBe(0.9);
    await waitFor(() => expect(sentFactors(fetchMock).at(-1)).toBe(0.9));

    // Plain scrolling stays scrolling.
    expect(fireEvent.wheel(document.body, { deltaY: 100 })).toBe(true);
    expect(useAppZoomSettings.getState().level).toBe(0.9);
  });

  it("leaves Ctrl + wheel to the browser in a browser tab", () => {
    delete (window as Host).__JARVIS_EMBEDDED_DESKTOP;
    vi.stubGlobal("fetch", answer({ ok: false }));
    renderHook(() => useAppZoom());

    expect(fireEvent.wheel(document.body, { deltaY: -100, ctrlKey: true })).toBe(true);
    expect(useAppZoomSettings.getState().level).toBe(1);
  });

  it("re-applies a remembered level when the window opens", async () => {
    useAppZoomSettings.getState().setLevel(1.25);
    const fetchMock = answer({ ok: true, zoom: 1.25 });
    vi.stubGlobal("fetch", fetchMock);
    renderHook(() => useAppZoom());
    await waitFor(() => expect(sentFactors(fetchMock)).toEqual([1.25]));
  });

  it("takes the start level of the screen an Electron window was moved to", async () => {
    const setZoom = vi.fn(async () => ({ ok: true }));
    (window as Host).dodaiosDesktop = { shell: "electron", setZoom };
    renderHook(() => useAppZoom());
    await waitFor(() => expect(setZoom).toHaveBeenLastCalledWith(1));

    vi.stubGlobal("screen", { width: 2560, height: 1440 });
    fireEvent(window, new Event("resize"));
    await waitFor(() => expect(setZoom).toHaveBeenLastCalledWith(1.1));
    expect(useZoomIndicator.getState().open).toBe(false);
  });

  it("yields to a terminal pane that claimed the chord first", async () => {
    vi.stubGlobal("fetch", answer({ ok: true, zoom: 1 }));
    const terminal = (event: Event) => event.stopPropagation();
    window.addEventListener("keydown", terminal, true);
    renderHook(() => useAppZoom());

    fireEvent.keyDown(document.body, { key: "+", code: "BracketRight", ctrlKey: true });
    expect(useAppZoomSettings.getState().level).toBe(1);
    window.removeEventListener("keydown", terminal, true);
  });

  it("leaves the keys to a recorder that is capturing", async () => {
    vi.stubGlobal("fetch", answer({ ok: true, zoom: 1 }));
    const recorder = document.createElement("div");
    recorder.setAttribute("data-keybind-recording", "true");
    document.body.appendChild(recorder);
    renderHook(() => useAppZoom());

    expect(fireEvent.keyDown(document.body, { key: "+", code: "BracketRight", ctrlKey: true })).toBe(true);
    expect(useAppZoomSettings.getState().level).toBe(1);
    recorder.remove();
  });

  it("leaves the keys to the browser in a browser tab", () => {
    delete (window as Host).__JARVIS_EMBEDDED_DESKTOP;
    const fetchMock = answer({ ok: false });
    vi.stubGlobal("fetch", fetchMock);
    renderHook(() => useAppZoom());

    expect(fireEvent.keyDown(document.body, { key: "+", code: "BracketRight", ctrlKey: true })).toBe(true);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(useAppZoomSupport.getState().support).toBe("browser");
  });

  it("stops claiming the keys when the engine cannot zoom", async () => {
    vi.stubGlobal("fetch", answer({ ok: false, reason: "zoom_unsupported" }));
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    renderHook(() => useAppZoom());
    await waitFor(() => expect(useAppZoomSupport.getState().support).toBe("unsupported"));

    expect(fireEvent.keyDown(document.body, { key: "+", code: "BracketRight", ctrlKey: true })).toBe(true);
    warn.mockRestore();
  });

  it("does nothing when switched off", () => {
    vi.stubGlobal("fetch", answer({ ok: true, zoom: 1 }));
    useAppZoomSettings.getState().setEnabled(false);
    renderHook(() => useAppZoom());

    expect(fireEvent.keyDown(document.body, { key: "+", code: "BracketRight", ctrlKey: true })).toBe(true);
  });
});
