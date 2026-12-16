import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useEventStore } from "@/store/events";
import {
  SOCKET_FALLBACK_POLL_MS,
  TRIGGER_COALESCE_MS,
  VIEW_INVALIDATED_EVENT,
  isPollDue,
  readViewInvalidation,
  useSocketAwarePoll,
} from "./socketAwarePoll";

const FAST = 4000;

function Poller({ read, topics = ["ide_state"] }: { read: () => unknown; topics?: string[] }) {
  useSocketAwarePoll(read, { fastMs: FAST, topics });
  return null;
}

const advance = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const notice = (topic: string) =>
  act(() => { window.dispatchEvent(new CustomEvent(VIEW_INVALIDATED_EVENT, { detail: { topic, key: "" } })); });

beforeEach(() => {
  vi.useFakeTimers();
  useEventStore.getState().setConnected(false);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  useEventStore.getState().setConnected(false);
});

it("polls at the view's own cadence while the socket is down", async () => {
  const read = vi.fn();
  render(<Poller read={read} />);
  expect(read).toHaveBeenCalledTimes(1);
  await advance(FAST * 3);
  expect(read).toHaveBeenCalledTimes(4);
});

it("slows to the fallback while the socket is live and resumes the moment it drops", async () => {
  const read = vi.fn();
  act(() => useEventStore.getState().setConnected(true));
  render(<Poller read={read} />);
  expect(read).toHaveBeenCalledTimes(1);

  // Twenty-five seconds of a live socket: no poll at all.
  await advance(25_000);
  expect(read).toHaveBeenCalledTimes(1);
  // The fallback still reads, about once per SOCKET_FALLBACK_POLL_MS.
  await advance(SOCKET_FALLBACK_POLL_MS);
  expect(read).toHaveBeenCalledTimes(2);

  // The socket drops: the old cadence is back within one tick.
  act(() => useEventStore.getState().setConnected(false));
  const before = read.mock.calls.length;
  await advance(FAST);
  expect(read.mock.calls.length).toBe(before + 1);
  await advance(FAST * 2);
  expect(read.mock.calls.length).toBe(before + 3);
});

it("reads once on a notice for its topic, coalescing a burst, and ignores other topics", async () => {
  const read = vi.fn();
  act(() => useEventStore.getState().setConnected(true));
  render(<Poller read={read} />);
  expect(read).toHaveBeenCalledTimes(1);

  notice("ide_projects");
  await advance(TRIGGER_COALESCE_MS);
  expect(read).toHaveBeenCalledTimes(1);

  notice("ide_state");
  notice("ide_state");
  notice("ide_state");
  await advance(TRIGGER_COALESCE_MS);
  expect(read).toHaveBeenCalledTimes(2);
});

it("reads once when the socket comes back, since nothing replays what it missed", async () => {
  const read = vi.fn();
  render(<Poller read={read} />);
  expect(read).toHaveBeenCalledTimes(1);
  act(() => useEventStore.getState().setConnected(true));
  await advance(TRIGGER_COALESCE_MS);
  expect(read).toHaveBeenCalledTimes(2);
});

it("never overlaps a read with itself, and reads again after one a notice arrived during", async () => {
  let release!: () => void;
  const read = vi.fn(() => new Promise<void>((resolve) => { release = resolve; }));
  act(() => useEventStore.getState().setConnected(true));
  render(<Poller read={read} />);
  notice("ide_state");
  await advance(TRIGGER_COALESCE_MS);
  expect(read).toHaveBeenCalledTimes(1);
  await act(async () => { release(); await Promise.resolve(); await Promise.resolve(); });
  expect(read).toHaveBeenCalledTimes(2);
});

it("logs a failed read instead of dropping it silently", async () => {
  const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
  render(<Poller read={() => Promise.reject(new Error("offline"))} />);
  await act(async () => { await Promise.resolve(); await Promise.resolve(); });
  expect(warn).toHaveBeenCalledWith("View refresh failed:", expect.any(Error));
  warn.mockRestore();
});

it("decides when a fallback read is due", () => {
  expect(isPollDue(0, 1000, FAST, false)).toBe(true);
  expect(isPollDue(0, 20_000, FAST, true)).toBe(false);
  expect(isPollDue(0, 28_000, FAST, true)).toBe(true);
  expect(isPollDue(0, 10_000, 60_000, true)).toBe(true);
});

it("reads a notice's detail defensively", () => {
  expect(readViewInvalidation({ topic: "ide_state" })).toEqual({ topic: "ide_state", key: "" });
  expect(readViewInvalidation({ topic: "" })).toBeNull();
  expect(readViewInvalidation(null)).toBeNull();
});
