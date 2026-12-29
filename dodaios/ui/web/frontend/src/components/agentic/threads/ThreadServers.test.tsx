import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DevServer, DevServers } from "@/lib/devServersApi";
import { ServerRow, useDevServers } from "./ThreadServers";

const VITE: DevServer = { id: "7:1:5173", port: 5173, url: "http://localhost:5173", name: "vite", since_ms: Date.now() - 65_000 };
const found = (servers: DevServer[], more: Partial<DevServers> = {}): DevServers => ({ available: true, local: true, servers, ...more });
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

const request = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>();
const reads = () => request.mock.calls.filter(([url]) => !url.endsWith("/stop")).length;

beforeEach(() => {
  request.mockReset();
  vi.stubGlobal("fetch", request);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  Object.defineProperty(document, "hidden", { configurable: true, value: false });
});

describe("useDevServers", () => {
  it("looks when the card shows, after a step, on a beat and never while hidden", async () => {
    vi.useFakeTimers();
    request.mockImplementation(async () => json(found([VITE])));
    const { result, rerender } = renderHook(({ stamp, on }) => useDevServers("s 1", stamp, on), { initialProps: { stamp: 1, on: false } });
    await act(() => vi.advanceTimersByTimeAsync(30_000));
    expect(reads()).toBe(0);

    rerender({ stamp: 1, on: true });
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(request.mock.calls[0][0]).toBe("/api/agentic-ide/resources/servers?session_id=s%201");
    expect(result.current.servers).toEqual([VITE]);
    rerender({ stamp: 2, on: true });
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(reads()).toBe(2);
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(reads()).toBe(3);

    Object.defineProperty(document, "hidden", { configurable: true, value: true });
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(reads()).toBe(3);
  });

  it.each([
    ["a thread on another computer", () => json(found([], { available: false }))],
    ["a backend without the feature", () => json({ detail: "Not Found" }, 404)],
  ])("asks once for %s", async (_case, answer) => {
    vi.useFakeTimers();
    request.mockImplementation(async () => answer());
    const { result } = renderHook(() => useDevServers("s1", 1, true));
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(reads()).toBe(1);
    expect(result.current.servers).toEqual([]);
  });

  it("never shows one thread's servers as another's", async () => {
    request.mockImplementation((url) => (url.endsWith("s1") ? Promise.resolve(json(found([VITE]))) : new Promise(() => {})));
    const { result, rerender } = renderHook(({ id }) => useDevServers(id, 1, true), { initialProps: { id: "s1" } });
    await waitFor(() => expect(result.current.servers).toHaveLength(1));
    rerender({ id: "s2" });
    expect(result.current.servers).toEqual([]);
  });
});

describe("ServerRow", () => {
  const onOpen = vi.fn();
  const onStopped = vi.fn();
  const show = (local = true) => render(<ServerRow server={VITE} local={local} row="" onOpen={onOpen} onStopped={onStopped} />);
  beforeEach(() => { onOpen.mockReset(); onStopped.mockReset(); });

  it("names the address and what runs, and opens it", () => {
    show();
    expect(screen.getByTestId("thread-overview-server").textContent).toContain("localhost:5173vite");
    fireEvent.click(screen.getByText("localhost:5173"));
    expect(onOpen).toHaveBeenCalledOnce();
  });

  it("stops it by its handle and has the list read again", async () => {
    request.mockResolvedValue(json({ stopped: true }));
    show();
    fireEvent.click(screen.getByRole("button", { name: "Stop vite on port 5173" }));
    await waitFor(() => expect(onStopped).toHaveBeenCalledOnce());
    const [url, init] = request.mock.calls[0];
    expect(url).toBe("/api/agentic-ide/resources/servers/stop");
    expect(JSON.parse(String(init?.body))).toEqual({ id: "7:1:5173" });
    expect(screen.queryByRole("alert")).toBeNull();
    expect(onOpen).not.toHaveBeenCalled();
  });

  it("takes a server that is not listed any more as stopped", async () => {
    request.mockResolvedValue(json({ detail: "server not listed" }, 404));
    show();
    fireEvent.click(screen.getByRole("button", { name: /^Stop/ }));
    await waitFor(() => expect(onStopped).toHaveBeenCalled());
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it.each([
    ["it is still there", () => Promise.resolve(json({ stopped: false }))],
    ["the request failed", () => Promise.reject(new TypeError("network"))],
  ])("says so when %s", async (_case, answer) => {
    request.mockImplementation(answer);
    show();
    fireEvent.click(screen.getByRole("button", { name: /^Stop/ }));
    expect((await screen.findByRole("alert")).textContent).toBe("vite on port 5173 is still running.");
  });

  it("only says what runs when the app is looked at from another device", () => {
    show(false);
    fireEvent.click(screen.getByText("localhost:5173"));
    expect(onOpen).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: /^Stop/ })).toBeNull();
  });
});
