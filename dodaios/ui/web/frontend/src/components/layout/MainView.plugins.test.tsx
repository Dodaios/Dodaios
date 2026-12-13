import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { MainView } from "./MainView";
import { useEventStore } from "@/store/events";

vi.mock("@/views/ChatsSurface", () => ({
  ChatsSurface: () => <input aria-label="Unsent message" defaultValue="A draft" />,
}));
vi.mock("@/views/AgenticIdeView", () => ({
  AgenticIdeView: ({ onScreen }: { onScreen: boolean }) => (
    <div data-testid="mock-ide" data-on-screen={String(onScreen)} />
  ),
}));
vi.mock("@/views/PluginsView", () => ({
  PluginsView: () => <div>Catalog</div>,
  // The section sidebar lists installed plugins from the shared catalog.
  usePluginCatalog: () => ({ plugins: [], isLoading: false, error: null, refetch: () => {} }),
  BrandTile: () => null,
  matchesQuery: () => true,
  sortPluginsByName: () => 0,
}));
vi.mock("@/views/SkillsView", () => ({ SkillsView: () => <input aria-label="Skill search" /> }));
vi.mock("@/views/McpsView", () => ({ McpsView: () => <div>MCP content</div> }));

beforeEach(() => { useEventStore.setState({ activeSection: "chats", solo: false }); });
afterEach(() => { cleanup(); vi.clearAllMocks(); });

it("opens as a centered modal over the dimmed stage while preserving the current draft and restores that view on close", async () => {
  render(<MainView />);
  const draft = screen.getByLabelText("Unsent message");
  fireEvent.change(draft, { target: { value: "Keep this draft" } });
  act(() => useEventStore.getState().setActiveSection("plugins"));
  const surface = await screen.findByTestId("plugin-catalog-dialog");
  expect(surface.getAttribute("role")).toBe("dialog");
  expect(screen.getByTestId("plugin-catalog-dialog-backdrop")).toBeTruthy();
  expect(screen.getByText("Catalog")).toBeDefined();
  expect(screen.getByLabelText("Unsent message")).toBe(draft);
  fireEvent.click(screen.getByRole("button", { name: "Close" }));
  await waitFor(() => expect(screen.queryByTestId("plugin-catalog-dialog")).toBeNull());
  expect(useEventStore.getState().activeSection).toBe("chats");
  expect((screen.getByLabelText("Unsent message") as HTMLInputElement).value).toBe("Keep this draft");
});

it("routes Skills and MCPs into the same surface and keeps the original background", async () => {
  render(<MainView />);
  const draft = screen.getByLabelText("Unsent message");
  draft.focus();
  act(() => useEventStore.getState().setActiveSection("skills"));
  await screen.findByLabelText("Skill search");
  const surface = screen.getByTestId("plugin-catalog-dialog");
  expect(screen.getByRole("button", { name: "Skills" }).getAttribute("aria-current")).toBe("page");
  act(() => useEventStore.getState().setActiveSection("mcps"));
  await screen.findByText("MCP content");
  expect(screen.getByTestId("plugin-catalog-dialog")).toBe(surface);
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

it("marks the sticky IDE off-screen while Plugins is open so native browser surfaces hide", async () => {
  useEventStore.setState({ activeSection: "agentic-ide", solo: false });
  render(<MainView />);
  expect((await screen.findByTestId("mock-ide")).dataset.onScreen).toBe("true");
  act(() => useEventStore.getState().setActiveSection("plugins"));
  await screen.findByTestId("plugin-catalog-dialog");
  expect(screen.getByTestId("mock-ide").dataset.onScreen).toBe("false");
  fireEvent.click(screen.getByRole("button", { name: "Close" }));
  await waitFor(() => expect(screen.getByTestId("mock-ide").dataset.onScreen).toBe("true"));
});

it.each(["plugins", "mcps", "skills"] as const)("provides a home background and close action for direct %s navigation", async (activeSection) => {
  useEventStore.setState({ activeSection });
  render(<MainView />);
  await screen.findByTestId("plugin-catalog-dialog");
  fireEvent.click(screen.getByRole("button", { name: "Close" }));
  await waitFor(() => expect(useEventStore.getState().activeSection).toBe("chats"));
});
