import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, expect, it, vi } from "vitest";

let MainView: typeof import("./MainView").MainView;
let useEventStore: typeof import("@/store/events").useEventStore;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/views/ChatsSurface", () => ({
    ChatsSurface: () => <input aria-label="Unsent message" defaultValue="A draft" />,
  }));
  vi.doMock("@/views/PluginsView", () => ({
    PluginsView: () => <div>Catalog</div>,
    // The section sidebar lists installed plugins from the shared catalog.
    usePluginCatalog: () => ({ plugins: [], isLoading: false, error: null, refetch: () => {} }),
    BrandTile: () => null,
    matchesQuery: () => true,
    sortPluginsByName: () => 0,
  }));
  vi.doMock("@/views/SkillsView", () => ({ SkillsView: () => <input aria-label="Skill search" /> }));
  vi.doMock("@/views/McpsView", () => ({ McpsView: () => <div>MCP content</div> }));
  ({ MainView } = await import("./MainView"));
  ({ useEventStore } = await import("@/store/events"));
});

afterAll(() => {
  vi.doUnmock("@/views/ChatsSurface");
  vi.doUnmock("@/views/PluginsView");
  vi.doUnmock("@/views/SkillsView");
  vi.doUnmock("@/views/McpsView");
  vi.resetModules();
});

beforeEach(() => { useEventStore.setState({ activeSection: "chats", solo: false }); });
afterEach(() => { cleanup(); vi.clearAllMocks(); });

it("opens a bounded dialog while preserving the current draft and restores that view on close", async () => {
  render(<MainView />);
  const draft = screen.getByLabelText("Unsent message");
  fireEvent.change(draft, { target: { value: "Keep this draft" } });
  act(() => useEventStore.getState().setActiveSection("plugins"));
  await screen.findByRole("dialog", { name: "Plugins" });
  expect(screen.getByText("Catalog")).toBeDefined();
  expect(screen.getByLabelText("Unsent message")).toBe(draft);
  fireEvent.click(screen.getByRole("button", { name: "Close" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(useEventStore.getState().activeSection).toBe("chats");
  expect((screen.getByLabelText("Unsent message") as HTMLInputElement).value).toBe("Keep this draft");
});

it("routes Skills and MCPs into the same dialog and keeps the original background", async () => {
  render(<MainView />);
  const draft = screen.getByLabelText("Unsent message");
  draft.focus();
  act(() => useEventStore.getState().setActiveSection("skills"));
  await screen.findByLabelText("Skill search");
  const dialog = screen.getByRole("dialog");
  expect(screen.getByRole("button", { name: "Skills" }).getAttribute("aria-current")).toBe("page");
  act(() => useEventStore.getState().setActiveSection("mcps"));
  await screen.findByText("MCP content");
  expect(screen.getByRole("dialog")).toBe(dialog);
  expect(screen.getByRole("button", { name: "MCPs" }).getAttribute("aria-current")).toBe("page");
  const areas = screen.getByRole("navigation", { name: "Plugins, MCPs & Skills" });
  expect(within(areas).getAllByRole("button").map((area) => area.textContent)).toEqual(["Plugins", "MCPs", "Skills"]);
  fireEvent.click(screen.getByRole("button", { name: "Plugins" }));
  await screen.findByText("Catalog");
  expect(useEventStore.getState().activeSection).toBe("plugins");
  expect(screen.getByLabelText("Unsent message")).toBe(draft);
  fireEvent.keyDown(document, { key: "Escape" });
  await waitFor(() => expect(useEventStore.getState().activeSection).toBe("chats"));
  await waitFor(() => expect(document.activeElement).toBe(draft));
});

it.each(["plugins", "mcps", "skills"] as const)("provides a home background and close action for direct %s navigation", async (activeSection) => {
  useEventStore.setState({ activeSection });
  render(<MainView />);
  await screen.findByRole("dialog");
  fireEvent.click(screen.getByRole("button", { name: "Close" }));
  await waitFor(() => expect(useEventStore.getState().activeSection).toBe("chats"));
});
