import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, expect, it, vi } from "vitest";

import type { NewOrder, OrderSource } from "../data/source";

/**
 * A new order goes to the folder the person chose on the handheld. The folders
 * are buttons in the handheld's own look: the app's projects, led by the
 * folder in use when that one is no project yet.
 */

/** What the next reads of the agent list give; the last entry repeats. */
const reads = { next: [] as (() => Promise<unknown>)[] };
const CATALOG = { providers: [{ id: "provider-a", label: "Agent A", agent: "agent-a" }], default_cwd: "C:\\work\\scratch\\" };

let Handheld: typeof import("./Handheld").Handheld;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/components/agentic/AgentMark", () => ({ AgentMark: () => null }));
  vi.doMock("@/lib/agentChatApi", () => ({
    fetchAgentChatCatalog: () => (reads.next.length > 1 ? reads.next.shift()! : reads.next[0])(),
    pickAgentChatFolder: async () => "D:\\elsewhere\\picked",
  }));
  vi.doMock("@/lib/agenticIdeApi", () => ({
    fetchIdeProjects: async () => ({
      projects: [
        { id: "p1", name: "Site", path: "C:\\work\\site", archived: false },
        { id: "p2", name: "Old", path: "C:\\work\\old", archived: true },
      ],
    }),
  }));
  ({ Handheld } = await import("./Handheld"));
});

afterAll(() => {
  vi.doUnmock("@/components/agentic/AgentMark");
  vi.doUnmock("@/lib/agentChatApi");
  vi.doUnmock("@/lib/agenticIdeApi");
  vi.resetModules();
});

beforeEach(() => { reads.next = [async () => CATALOG]; });
afterEach(() => { cleanup(); vi.useRealTimers(); });

function open(kind: OrderSource["kind"] = "live") {
  const placed: NewOrder[] = [];
  const source: OrderSource = {
    kind,
    read: async () => [],
    answer: async () => undefined,
    decide: async () => undefined,
    send: async () => undefined,
    dispatch: async (order) => { placed.push(order); return "new-thread"; },
    askAssistant: async () => undefined,
  };
  const nothing = () => undefined;
  render(
    <Handheld say={(key) => key} orders={[]} source={source} tab="new" onTab={nothing} selected={null} onSelect={nothing}
      followed={null} stopOf={() => null} onFollow={nothing} onTram={nothing} onReplay={nothing} onOpenThread={nothing}
      settings={{ quality: "balanced", calm: false }} onSettings={nothing} onStartOver={nothing} onClose={nothing} />,
  );
  return placed;
}

const folders = () => screen.getAllByTestId("factory-folder-choice").map((el) => `${el.textContent}:${el.getAttribute("aria-checked")}`);

it("offers the folder in use and the open projects, and places the order in the chosen one", async () => {
  const placed = open();
  await waitFor(() => expect(folders()).toEqual(["scratch:true", "Site:false"]));
  fireEvent.click(screen.getByText("Site"));
  expect(folders()).toEqual(["scratch:false", "Site:true"]);
  fireEvent.click(await screen.findByTestId("factory-agent-choice"));
  fireEvent.change(screen.getByTestId("factory-new-text"), { target: { value: "Build the page" } });
  fireEvent.click(screen.getByTestId("factory-place-order"));
  await waitFor(() => expect(placed).toEqual([
    { provider: "provider-a", agent: "agent-a", agentLabel: "Agent A", cwd: "C:\\work\\site", text: "Build the page" },
  ]));
});

it("adds a folder picked from the disk to the list and selects it", async () => {
  open();
  await waitFor(() => expect(folders()).toHaveLength(2));
  fireEvent.click(screen.getByTestId("factory-pick-folder"));
  await waitFor(() => expect(folders()).toEqual(["picked:true", "scratch:false", "Site:false"]));
});

it("says the agents are being read until the list is there, and reads again after a failure", async () => {
  vi.useFakeTimers();
  reads.next = [async () => { throw new Error("starting"); }, async () => CATALOG];
  open();
  await act(async () => { await vi.advanceTimersByTimeAsync(50); });
  expect(screen.getByTestId("factory-agents-note").textContent).toBe("handheld.new.agents_loading");
  expect(screen.queryByTestId("factory-agent-choice")).toBeNull();
  await act(async () => { await vi.advanceTimersByTimeAsync(4100); });
  expect(screen.getByTestId("factory-agent-choice").textContent).toContain("Agent A");
  expect(screen.queryByTestId("factory-agents-note")).toBeNull();
});

it("says no agent is set up only of a list that was read, and places nothing without a folder", async () => {
  reads.next = [async () => ({ providers: [], default_cwd: "" })];
  open();
  await waitFor(() => expect(screen.getByTestId("factory-agents-note").textContent).toBe("handheld.new.no_agents"));
  fireEvent.change(screen.getByTestId("factory-new-text"), { target: { value: "Build the page" } });
  expect((screen.getByTestId("factory-place-order") as HTMLButtonElement).disabled).toBe(true);
});

it("has no folder dialog on the sample orders", async () => {
  open("fixture");
  await waitFor(() => expect(folders()).toHaveLength(2));
  expect(screen.queryByTestId("factory-pick-folder")).toBeNull();
});
