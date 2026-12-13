import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { NetworkResumeLine } from "./NetworkResumeLine";
import { EMPTY_TIMELINE, reduceEvent, type Timeline, type NoticeItem } from "./reduce";

afterEach(() => { cleanup(); vi.useRealTimers(); });

function event(tl: Timeline, kind: string, data = {}) {
  const seq = kind === "network_probe" ? 0 : tl.lastSeq + 1;
  return reduceEvent(tl, { kind, seq, ts_ms: Date.now(), payload: { turn_id: "one", ...data } });
}

function draw(tl: Timeline) {
  const turn = tl.items[0];
  const notice = tl.items[1] as NoticeItem;
  expect(turn.type === "turn" && turn.networkNotices?.[0]).toBe(notice);
  return <NetworkResumeLine item={notice} />;
}

it.each(["stop", "resume"])("tracks real checks in one row until %s", (end) => {
  vi.useFakeTimers();
  let tl = event(EMPTY_TIMELINE, "turn_started");
  tl = event(tl, "notice", { kind: "network_waiting", attempt: 1 });
  const update = { attempt: 1, probe: 1, next_check_ms: Date.now() + 3000 };
  tl = event(tl, "network_probe", update);
  const view = render(draw(tl));
  expect(screen.getByRole("timer").textContent).toContain("3 s");
  act(() => vi.advanceTimersByTime(2000));
  expect(screen.getByRole("timer").textContent).toContain("1 s");
  tl = event(tl, "network_probe", { ...update, next_check_ms: 0 });
  view.rerender(draw(tl));
  expect(screen.getByRole("timer").textContent).toContain("Checking");
  tl = event(tl, "network_probe", { ...update, probe: 2, next_check_ms: Date.now() + 4500 });
  view.rerender(draw(tl));
  expect(screen.getByText("Attempt 2")).toBeTruthy();
  expect(tl.items).toHaveLength(2);
  tl = end === "stop" ? event(tl, "turn_finished", { status: "cancelled" })
    : event(tl, "notice", { kind: "network_resumed" });
  view.rerender(draw(event(tl, "network_probe", update)));
  expect(screen.queryByRole("timer")).toBeNull();
  expect(screen.getByText("Paused while offline")).toBeTruthy();
  expect(vi.getTimerCount()).toBe(0);
});
