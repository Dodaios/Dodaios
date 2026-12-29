import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { NetworkResumeLine } from "./NetworkResumeLine";
import { EMPTY_TIMELINE, reduceEvent, type Timeline, type NoticeItem } from "./reduce";

afterEach(cleanup);

function event(tl: Timeline, kind: string, data = {}) {
  return reduceEvent(tl, { kind, seq: tl.lastSeq + 1, ts_ms: tl.lastSeq + 1, payload: { turn_id: "one", ...data } });
}

/** The turn's work log and the standalone notices must tell the same story. */
function draw(tl: Timeline) {
  const turn = tl.items[0];
  const notices = tl.items.slice(1) as NoticeItem[];
  expect(turn.type === "turn" && turn.networkNotices).toEqual(notices);
  return <>{notices.map((notice) => <NetworkResumeLine key={notice.id} item={notice} />)}</>;
}

const offline = () => event(event(EMPTY_TIMELINE, "turn_started"), "notice", { kind: "network_waiting", attempt: 1 });

it("shines on one line while the agent waits for the network", () => {
  render(draw(offline()));
  expect(screen.getByRole("status").textContent).toBe("Reconnecting… waiting for network");
  expect(screen.getByText(/waiting for network/).className).toContain("live-tool-shine");
});

it.each([
  ["the turn is stopped", "turn_finished", { status: "cancelled" }, "Paused while offline"],
  ["the network returns", "notice", { kind: "network_resumed" }, "Reconnected"],
])("keeps that one line, at rest, when %s", (_name, kind, data, said) => {
  render(draw(event(offline(), kind, data)));
  expect(screen.getByRole("status").textContent).toBe(said);
  expect(screen.getByText(said).className).not.toContain("live-tool-shine");
});

it("gives a second outage in the same turn its own line", () => {
  const back = event(offline(), "notice", { kind: "network_resumed" });
  render(draw(event(back, "notice", { kind: "network_waiting", attempt: 2 })));
  expect(screen.getAllByRole("status").map((row) => row.textContent)).toEqual([
    "Reconnected", "Reconnecting… waiting for network",
  ]);
});
