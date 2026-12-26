import { act, fireEvent, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { fetchFileVersion } from "@/components/agentic/editor/editorApi";
import { useCodeEditorStore } from "@/store/codeEditor";
import { useEventStore, type SectionId } from "@/store/events";
import { useIdeChatStore } from "@/store/ideChat";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useSideFileStore } from "@/store/sideFile";
import { goBack, goForward, resetViewHistory, useNavState, useViewHistory } from "./viewHistory";

vi.mock("@/components/agentic/editor/editorApi", async (original) => ({
  ...(await original<typeof import("@/components/agentic/editor/editorApi")>()),
  fetchFileVersion: vi.fn(async () => "v1"),
}));

const WS = "ws1";
const section = () => useEventStore.getState().activeSection;
const visit = (id: SectionId) => useEventStore.getState().setActiveSection(id);
const press = (action: () => void) => act(() => { fireEvent.pointerDown(document.body); action(); });
const back = () => act(() => goBack());
const forward = () => act(() => goForward());
const openFile = (path: string) => press(() => useCodeEditorStore.getState().openFile(WS, path));
const openThread = (id: string) => press(() => useIdeThreadsStore.getState().openThread(id, "p1"));
const thread = () => useIdeThreadsStore.getState().selection.sessionId;
/** The file the editor shows, or null while it is hidden. */
const file = () => {
  const { visible, active, tabs } = useCodeEditorStore.getState();
  return visible ? tabs.find((tab) => tab.key === active[WS])?.path ?? null : null;
};
const watch = () => renderHook(() => useViewHistory()).result;

beforeEach(() => {
  localStorage.clear();
  useEventStore.setState({ activeSection: "agentic-ide" });
  useIdeThreadsStore.setState({ layout: "threads", selection: { projectId: "p1", sessionId: null }, pane: null, split: [], mainAt: 0 });
  useIdeChatStore.setState({ threadWorkspace: { id: WS, name: "one", path: "C:/one" }, workspace: null });
  useIdeSidePanelStore.setState({ open: false, tabs: [], active: "agents", layout: null, focusedPane: null });
  useSideFileStore.setState({ file: null });
  useCodeEditorStore.setState({ tabs: [], active: {}, files: {}, visible: false, layout: {}, groupActive: {}, focusedGroup: {}, diffBases: {} });
  vi.mocked(fetchFileVersion).mockResolvedValue("v1");
  resetViewHistory();
});
afterEach(() => vi.useRealTimers());

describe("view history", () => {
  it("returns to the file opened before, then to where it all started, and forward again", async () => {
    const history = watch();
    expect(history.current).toEqual({ canGoBack: false, canGoForward: false });
    openFile("a.ts");
    openFile("b.ts");

    await back();
    expect(file()).toBe("a.ts");
    await back();
    expect(file()).toBeNull();
    expect(section()).toBe("agentic-ide");
    expect(history.current).toEqual({ canGoBack: false, canGoForward: true });

    await forward();
    await forward();
    expect(file()).toBe("b.ts");
    expect(history.current.canGoForward).toBe(false);
  });

  it("drops the forward way when something new is opened", async () => {
    const history = watch();
    openFile("a.ts");
    openFile("b.ts");
    await back();
    openFile("c.ts");
    expect(history.current.canGoForward).toBe(false);
    await back();
    expect(file()).toBe("a.ts");
  });

  it("reopens a closed file and passes over one that no longer exists", async () => {
    watch();
    openFile("a.ts");
    openFile("gone.ts");
    openFile("c.ts");
    press(() => useCodeEditorStore.getState().closeTabs(useCodeEditorStore.getState().tabs.map((tab) => tab.key)));
    vi.mocked(fetchFileVersion).mockImplementation(async (_ws, path) => (path === "gone.ts" ? null : "v1"));

    await back();
    expect(file()).toBe("c.ts");
    await back();
    expect(file()).toBe("a.ts");
  });

  it("walks files of the side panel's File tab", async () => {
    watch();
    const show = (path: string) => press(() => useSideFileStore.getState().show({ path, folder: "C:/one", diff: null }));
    show("a.md");
    show("b.md");
    await back();
    expect(useSideFileStore.getState().file?.path).toBe("a.md");
    await back();
    expect(useIdeSidePanelStore.getState().open).toBe(false);
    await forward();
    expect(useIdeSidePanelStore.getState()).toMatchObject({ open: true, active: "file" });
    expect(useSideFileStore.getState().file?.path).toBe("a.md");
  });

  it("returns to the thread, from another thread and from another page", async () => {
    watch();
    openThread("t1");
    openThread("t2");
    press(() => visit("dictation"));
    await back();
    expect([section(), thread()]).toEqual(["agentic-ide", "t2"]);
    await back();
    expect(thread()).toBe("t1");
  });

  it("switches between the terminal grid and the threads", async () => {
    watch();
    openThread("t1");
    press(() => {
      useIdeThreadsStore.getState().setLayout("grid");
      visit("agentic-ide-classic");
    });
    await back();
    expect([section(), useIdeThreadsStore.getState().layout, thread()]).toEqual(["agentic-ide", "threads", "t1"]);
    await forward();
    expect([section(), useIdeThreadsStore.getState().layout]).toEqual(["agentic-ide-classic", "grid"]);
  });

  it("counts one press as one step, however many stores it moves", async () => {
    visit("chats");
    resetViewHistory();
    watch();
    press(() => {
      useIdeThreadsStore.getState().openThread("t1", "p1");
      visit("agentic-ide");
      useIdeSidePanelStore.getState().openTab("git");
    });
    await back();
    expect(section()).toBe("chats");
  });

  it("does not count what the app does on its own, nor typing", async () => {
    const history = watch();
    openThread("t1");
    vi.useFakeTimers({ now: performance.now() + 60_000 });
    act(() => {
      fireEvent.keyDown(document.body, { key: "a" });
      useIdeSidePanelStore.getState().openTab("browser");
    });
    await back();
    // One step only: the panel that opened by itself did not become another one.
    expect(thread()).toBeNull();
    expect(history.current.canGoBack).toBe(false);
  });

  it("keeps a draft and the thread it became as one step", async () => {
    watch();
    openThread("t1");
    press(() => useIdeThreadsStore.getState().newThread("p1"));
    press(() => useIdeThreadsStore.getState().adoptThread("t2", "p1"));
    await back();
    expect(thread()).toBe("t1");
    await forward();
    expect(thread()).toBe("t2");
  });

  it("forgets a deleted thread", async () => {
    watch();
    openThread("t1");
    openThread("t2");
    openThread("t3");
    press(() => useIdeThreadsStore.getState().forgetThread("t2"));
    await back();
    expect(thread()).toBe("t1");
  });

  it("returns to a page's own detail, also after the page was left", async () => {
    visit("clis");
    resetViewHistory();
    watch();
    const page = () => renderHook(() => useNavState<string | null>("clis", "test-open", null));
    const first = page();
    press(() => first.result.current[1]("one"));
    press(() => first.result.current[1]("two"));
    await back();
    expect(first.result.current[0]).toBe("one");

    press(() => visit("dictation"));
    first.unmount();
    await back();
    expect(section()).toBe("clis");
    expect(page().result.current[0]).toBe("one");
  });
});
