import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { loadLocaleChunk, translate } from "@/i18n";
import { useEventStore } from "@/store/events";

import { DictationTab } from "./DictationTab";

function deferred() {
  let release!: () => void;
  const wait = new Promise<void>((resolve) => { release = resolve; });
  return { wait, release };
}

function backend(stopResponse?: Promise<void>) {
  const details = deferred();
  const acceptance = deferred();
  const snapshot = { available: true, active: false, capture_phase: "idle", hotkey: "" };
  const request = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/dictation/status?quick=true") return Response.json(snapshot);
    if (url === "/api/dictation/status") {
      await details.wait;
      return Response.json({ active: false, insertion: { can_insert: false } });
    }
    if (url === "/api/dictation/start") {
      await acceptance.wait;
      return Response.json({ active: true, capture_phase: "starting" });
    }
    if (url === "/api/dictation/stop") {
      await stopResponse;
      return Response.json({ stopped: true });
    }
    if (init?.method === "POST") throw new Error("Unexpected POST");
    return Response.json({ settings: {}, entries: [] });
  });
  vi.stubGlobal("fetch", request);
  return { details, acceptance, snapshot, request };
}

const headline = () => screen.getByTestId("dictation-headline").textContent;
const toggle = () => screen.getByTestId("dictation-toggle") as HTMLButtonElement;
const waveform = () => screen.queryByTestId("dictation-waveform");

beforeAll(async () => {
  await loadLocaleChunk("voice");
});

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
  useEventStore.setState({ dictationCapture: "idle", connected: true });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("REST microphone in the dictation view", () => {
  it("recovers Stop from a quick snapshot when both the socket and POST response are lost", async () => {
    const { snapshot } = backend(deferred().wait);
    Object.assign(snapshot, { active: true, capture_phase: "recording" });
    useEventStore.setState({ connected: false });
    await act(async () => { render(<DictationTab />); });
    fireEvent.click(toggle());
    expect(toggle().disabled).toBe(true);
    Object.assign(snapshot, { active: false, capture_phase: "idle" });
    await act(async () => { await vi.advanceTimersByTimeAsync(300); });
    expect(toggle().disabled).toBe(false);
    expect(waveform()).toBeNull();
  });

  it("acknowledges the click immediately and accepts Stop on readiness before slow responses", async () => {
    const { details, acceptance, request } = backend();
    await act(async () => { render(<DictationTab />); });
    expect(request).toHaveBeenCalledWith("/api/dictation/status");
    expect(request.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);
    fireEvent.click(toggle());
    expect(headline()).toBe(translate("chats_view.dictation_starting"));
    expect(toggle().disabled).toBe(true);
    expect(waveform()).toBeNull();
    expect(request).toHaveBeenCalledWith("/api/dictation/start", expect.objectContaining({
      method: "POST",
      body: JSON.stringify({ target: "auto" }),
    }));

    act(() => useEventStore.setState({ dictationCapture: "starting" }));
    expect(waveform()).toBeNull();
    expect(toggle().disabled).toBe(false);
    act(() => useEventStore.setState({ dictationCapture: "recording" }));
    expect(headline()).toBe("Listening");
    expect(waveform()).toBeTruthy();
    await act(async () => { details.release(); });
    expect(screen.getByTestId("dictation-cannot-type")).toBeTruthy();
    expect(headline()).toBe("Listening");

    await act(async () => { fireEvent.click(toggle()); });
    expect(waveform()).toBeNull();
    expect(headline()).toBe(translate("chats_view.dictation_transcribing"));
    await act(async () => {
      useEventStore.setState({ dictationCapture: "idle" });
      acceptance.release();
    });
    expect(headline()).toBe("Click the microphone to dictate");
    expect(request.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(2);
  });

  it("checks readiness and completion without a socket or another provider probe", async () => {
    useEventStore.setState({ connected: false });
    const { snapshot, acceptance, request } = backend();
    acceptance.release();
    await act(async () => { render(<DictationTab />); });
    await act(async () => { fireEvent.click(toggle()); });
    expect(headline()).toBe(translate("chats_view.dictation_starting"));
    expect(toggle().disabled).toBe(false);
    expect(waveform()).toBeNull();
    Object.assign(snapshot, { active: true, capture_phase: "recording" });
    await act(async () => { await vi.advanceTimersByTimeAsync(250); });
    expect(waveform()).toBeTruthy();
    await act(async () => { fireEvent.click(toggle()); });
    Object.assign(snapshot, { active: false, capture_phase: "idle" });
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(waveform()).toBeNull();
    expect(toggle().disabled).toBe(false);
    expect(request.mock.calls.filter(([url]) => url === "/api/dictation/status")).toHaveLength(1);
  });

  it("recovers Stop from the quick snapshot if both the socket and the start reply are lost", async () => {
    const { snapshot, request, acceptance } = backend();
    await act(async () => { render(<DictationTab />); });
    fireEvent.click(toggle());
    act(() => useEventStore.setState({ connected: false }));
    Object.assign(snapshot, { active: true, capture_phase: "starting" });
    await act(async () => { await vi.advanceTimersByTimeAsync(250); });
    expect(toggle().disabled).toBe(false);
    expect(waveform()).toBeNull();
    snapshot.capture_phase = "recording";
    await act(async () => { await vi.advanceTimersByTimeAsync(250); });
    await act(async () => { acceptance.release(); });
    expect(waveform()).toBeTruthy();
    await act(async () => { fireEvent.click(toggle()); });
    expect(request).toHaveBeenCalledWith("/api/dictation/stop", { method: "POST" });
    Object.assign(snapshot, { active: false, capture_phase: "idle" });
    await act(async () => { useEventStore.setState({ connected: true }); });
    expect(headline()).toBe("Click the microphone to dictate");
  });
});
