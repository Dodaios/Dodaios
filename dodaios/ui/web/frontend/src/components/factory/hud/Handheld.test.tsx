import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import type { NewOrder, OrderSource } from "../data/source";
import { Handheld } from "./Handheld";

/**
 * A new order goes to the folder the person chose on the handheld. The folders
 * are buttons in the handheld's own look: the app's projects, led by the
 * folder in use when that one is no project yet.
 */

vi.mock("@/components/agentic/AgentMark", () => ({ AgentMark: () => null }));
vi.mock("@/lib/agentChatApi", () => ({
  fetchAgentChatCatalog: async () => ({
    providers: [{ id: "provider-a", label: "Agent A", agent: "agent-a" }],
    default_cwd: "C:\\work\\scratch\\",
  }),
  pickAgentChatFolder: async () => "D:\\elsewhere\\picked",
}));
vi.mock("@/lib/agenticIdeApi", () => ({
  fetchIdeProjects: async () => ({
    projects: [
      { id: "p1", name: "Site", path: "C:\\work\\site", archived: false },
      { id: "p2", name: "Old", path: "C:\\work\\old", archived: true },
    ],
  }),
}));

afterEach(cleanup);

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

it("has no folder dialog on the sample orders", async () => {
  open("fixture");
  await waitFor(() => expect(folders()).toHaveLength(2));
  expect(screen.queryByTestId("factory-pick-folder")).toBeNull();
});
