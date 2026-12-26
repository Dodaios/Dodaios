/**
 * Which panes a change in the grid re-renders.
 *
 * `AgenticTerminal` is memoized, but every pane used to be handed arrows and
 * menu arrays written in the grid's render, so a poll that changed one pane's
 * recap, or a click that selected a pane, re-rendered every terminal of the
 * workspace. These count renders of a memoized stand-in to pin that a change
 * reaches only the panes it is about.
 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, render } from "@testing-library/react";
import type { SessionState } from "@/lib/agenticIdeApi";

const renders = vi.hoisted(() => new Map<string, number>());
const toast = vi.hoisted(() => ({ push: () => {} }));
vi.mock("@/lib/agenticIdeApi", () => ({ moveTerminal: vi.fn(), renameTerminal: vi.fn(), saveLayoutWeights: vi.fn() }));
vi.mock("@/store/events", () => ({ useEventStore: Object.assign(
  (select: (state: unknown) => unknown) => select({ pushToast: toast.push }),
  { getState: () => ({ pushToast: toast.push, assistantName: "Jarvis" }) },
) }));
vi.mock("@/hooks/useTheme", () => ({ useThemeValue: () => "dark" }));
const NO_COMPUTERS: never[] = [];
vi.mock("@/hooks/useComputers", () => ({ useComputerChoices: () => NO_COMPUTERS }));
vi.mock("./AgenticTerminal", async () => {
  const { memo: memoize } = await import("react");
  return {
    AgenticTerminal: memoize(function CountingPane({ name }: { name: string }) {
      renders.set(name, (renders.get(name) ?? 0) + 1);
      return <div data-testid={`pane-${name}`} />;
    }),
  };
});
import { WorkspaceTerminalGrid } from "./WorkspaceTerminalGrid";
import { balancedLayout } from "./workspaceDocking";

const names = Array.from({ length: 8 }, (_, index) => `T${index}`);
const session = (recap = "") => ({
  id: "w1", folder: "/code", layout: balancedLayout(names),
  terminals: names.map((name, index) => ({
    name, key: name, history_id: name, display_name: "Agent", agent: "agent",
    recap: index === 3 ? recap : "",
  })),
}) as unknown as SessionState;
// A poll re-reads the whole IDE state: the same workspaces, as a new list.
const workspaces = () => [{ id: "w1", name: "One", folder: "/code" }, { id: "w2", name: "Two", folder: "/code" }];
const props = { onChanged: vi.fn(), onAdd: vi.fn(), onClose: vi.fn(), onSelect: vi.fn(), fontSize: 15, appearance: "dark" as const };

class ResizeObserverStub { observe() {} disconnect() {} }
beforeEach(() => {
  renders.clear();
  vi.stubGlobal("ResizeObserver", ResizeObserverStub);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const since = (before: Map<string, number>) =>
  names.filter((name) => (renders.get(name) ?? 0) !== (before.get(name) ?? 0));

it("re-renders only the pane whose recap a poll changed", () => {
  const view = render(<WorkspaceTerminalGrid {...props} selected="T0" session={session()} workspaces={workspaces()} />);
  const before = new Map(renders);
  view.rerender(<WorkspaceTerminalGrid {...props} selected="T0" session={session("running the tests")} workspaces={workspaces()} />);
  expect(since(before)).toEqual(["T3"]);
});

it("re-renders only the two panes a selection moves between", () => {
  const view = render(<WorkspaceTerminalGrid {...props} selected="T0" session={session()} workspaces={workspaces()} />);
  const before = new Map(renders);
  view.rerender(<WorkspaceTerminalGrid {...props} selected="T5" session={session()} workspaces={workspaces()} />);
  expect(since(before)).toEqual(["T0", "T5"]);
});
