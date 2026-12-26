import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { IdeSidePanelFrame } from "./IdeSidePanel";
import { panelModule, preloadVisibleTabs, sidePanelTab } from "./sidePanelTabs";

const delayed = vi.hoisted(() => {
  let resume!: () => void;
  const wait = new Promise<void>((done) => { resume = done; });
  return { resume, wait, mounted: vi.fn() };
});
vi.mock("./explorer/ExplorerPanel", async () => {
  await delayed.wait;
  return { ExplorerPanel: () => <div data-testid="real-tree" /> };
});
vi.mock("./browser/BrowserTab", () => ({
  BrowserTab: () => {
    delayed.mounted();
    return <div data-testid="real-browser" />;
  },
}));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
  useIdeSidePanelStore.setState({ open: false, tabs: [], layout: null, terminals: [] });
});

it("draws the complete strip before a delayed tool and keeps the conversation mounted", async () => {
  useIdeSidePanelStore.setState({ open: false, tabs: ["files", "browser"], active: "files" });
  const view = render(<IdeSidePanelFrame><div data-testid="conversation" /></IdeSidePanelFrame>);
  const chat = screen.getByTestId("conversation");
  act(() => useIdeSidePanelStore.getState().setOpen(true));
  expect(screen.getByTestId("ide-side-panel-tab-files").getAttribute("aria-selected")).toBe("true");
  expect(screen.getByTestId("ide-side-panel-add")).toBeTruthy();
  expect(screen.getByRole("status").getAttribute("aria-busy")).toBe("true");
  expect(screen.queryByTestId("real-tree")).toBeNull();
  expect(screen.queryByTestId("ide-side-panel-column-browser")).toBeNull();
  expect(delayed.mounted).not.toHaveBeenCalled();
  fireEvent.click(screen.getByTestId("ide-side-panel-tab-browser"));
  const browser = await screen.findByTestId("real-browser");
  await act(async () => delayed.resume());
  expect(screen.queryByTestId("real-tree")).toBeNull();
  fireEvent.click(screen.getByTestId("ide-side-panel-tab-files"));
  expect(await screen.findByTestId("real-tree")).toBeTruthy();
  expect(screen.getByTestId("real-browser")).toBe(browser);
  expect(screen.getByTestId("conversation")).toBe(chat);
  view.unmount();
});

it("warms only the restored visible tools and skips a closed activity", () => {
  const files = vi.spyOn(sidePanelTab("files")!, "preload").mockImplementation(() => {});
  const search = vi.spyOn(sidePanelTab("search")!, "preload").mockImplementation(() => {});
  useIdeSidePanelStore.setState({ open: true, tabs: ["files", "search"], active: "search" });
  preloadVisibleTabs();
  expect(files).not.toHaveBeenCalled();
  expect(search).toHaveBeenCalledOnce();
  act(() => useIdeSidePanelStore.getState().toggleSplit());
  preloadVisibleTabs();
  expect(files).toHaveBeenCalledOnce();
  expect(search).toHaveBeenCalledTimes(2);
});

it("shows the launcher on the first frame and prepares a tool without activating it", () => {
  const prepare = vi.spyOn(sidePanelTab("search")!, "preload").mockImplementation(() => {});
  useIdeSidePanelStore.setState({ open: true, tabs: [] });
  render(<IdeSidePanelFrame><div /></IdeSidePanelFrame>);
  const search = screen.getByTestId("ide-side-panel-launch-search");
  fireEvent.focus(search);
  expect(prepare).toHaveBeenCalledOnce();
  expect(useIdeSidePanelStore.getState().tabs).toEqual([]);
});

it("coalesces speculative imports and retries after a failed preload", async () => {
  const read = vi.fn().mockRejectedValueOnce(new Error("offline")).mockResolvedValue({ default: () => null });
  const tool = panelModule(read);
  tool.preload();
  tool.preload();
  expect(read).toHaveBeenCalledOnce();
  await Promise.resolve();
  tool.preload();
  await Promise.resolve();
  tool.preload();
  expect(read).toHaveBeenCalledTimes(2);
});

it("waits for idle before warming a saved selection and cancels a hidden or unmounted view", () => {
  const prepare = vi.spyOn(sidePanelTab("files")!, "preload").mockImplementation(() => {});
  useIdeSidePanelStore.setState({ open: false, tabs: ["files"], active: "files" });
  let paint!: FrameRequestCallback;
  let idle!: IdleRequestCallback;
  const cancel = vi.fn();
  vi.stubGlobal("requestAnimationFrame", (fn: FrameRequestCallback) => { paint = fn; return 3; });
  vi.stubGlobal("cancelAnimationFrame", vi.fn());
  vi.stubGlobal("requestIdleCallback", (fn: IdleRequestCallback) => { idle = fn; return 8; });
  vi.stubGlobal("cancelIdleCallback", cancel);
  const view = render(<IdeSidePanelFrame><div /></IdeSidePanelFrame>);
  expect(prepare).not.toHaveBeenCalled();
  paint(5);
  expect(prepare).not.toHaveBeenCalled();
  view.rerender(<IdeSidePanelFrame onScreen={false}><div /></IdeSidePanelFrame>);
  expect(cancel).toHaveBeenCalledWith(8);
  view.rerender(<IdeSidePanelFrame><div /></IdeSidePanelFrame>);
  paint(6);
  idle({ didTimeout: false, timeRemaining: () => 10 });
  expect(prepare).toHaveBeenCalledOnce();
  expect(screen.queryByTestId("ide-side-panel")).toBeNull();
});
