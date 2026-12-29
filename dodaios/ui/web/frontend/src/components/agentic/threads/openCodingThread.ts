import { useEffect } from "react";
import type { TimelineItem } from "@/components/agentchat/reduce";
import { IDE_SECTIONS } from "@/lib/ideSections";
import { reportIdeView } from "@/lib/ideViewApi";
import { useEventStore } from "@/store/events";
import { useIdeThreadsStore } from "@/store/ideThreads";

/** The section id that names the terminal grid itself; the address keeps it over a reload. */
export const GRID_SECTION = "agentic-ide-classic";

/**
 * Bring the thread view into the main area, from whatever page is there.
 * The sidebar's list calls it after it picked what the view shows, so a click
 * on a thread reads the same on every page. Already there, nothing moves.
 */
export function showCodingThreads(): void {
  const wasThreads = useIdeThreadsStore.getState().layout === "threads";
  const events = useEventStore.getState();
  const wasOnIde = IDE_SECTIONS.includes(events.activeSection) && events.activeSection !== GRID_SECTION;
  if (!wasThreads) useIdeThreadsStore.getState().setLayout("threads");
  // Also off the grid's own id, so a reload comes back to the thread.
  if (!wasOnIde) events.setActiveSection("agentic-ide");
  if (!wasThreads || !wasOnIde) {
    void reportIdeView("chat", true).catch((error) => console.warn("Agentic IDE view report failed:", error));
  }
}

/**
 * Bring the terminal grid into the main area, from whatever page is there.
 * The sidebar's Terminals group calls it before it picks a workspace. The
 * grid has a section id of its own (older links and the voice command "open
 * the terminal grid" use it), which the window's address remembers.
 */
export function showCodingGrid(): void {
  const wasGrid = useIdeThreadsStore.getState().layout === "grid";
  const events = useEventStore.getState();
  const wasOnGrid = events.activeSection === GRID_SECTION;
  if (!wasGrid) useIdeThreadsStore.getState().setLayout("grid");
  if (!wasOnGrid) events.setActiveSection(GRID_SECTION);
  if (!wasGrid || !wasOnGrid) {
    void reportIdeView("grid", true).catch((error) => console.warn("Agentic IDE view report failed:", error));
  }
}

/**
 * A window that lands on the grid's own section id shows the grid: a reload,
 * an older link (`?view=agentic-ide-classic`), the quick switcher's "Terminal
 * grid" and the voice command all name it by that id. The plain coding id
 * says nothing about the layout, so it changes none.
 */
export function useGridSectionLayout(): void {
  const onGrid = useEventStore((state) => state.activeSection === GRID_SECTION);
  useEffect(() => {
    if (onGrid) useIdeThreadsStore.getState().setLayout("grid");
  }, [onGrid]);
}

/**
 * Show one coding thread in the main area — the jump from an agent's chat to
 * the thread it started. The thread view finds the thread's project itself,
 * so none is passed.
 */
export function openCodingThread(sessionId: string): void {
  if (!sessionId) return;
  useIdeThreadsStore.getState().openThread(sessionId, "");
  showCodingThreads();
}

/** The thread a coding-thread report came from (`coding-thread:<id>` sender ids). */
export function codingThreadOf(senderId: string): string {
  return senderId.startsWith("coding-thread:") ? senderId.slice("coding-thread:".length) : "";
}

/**
 * Drop a coding thread's status line that only repeats the last one shown for
 * that thread — "waits for an approval" again after a restart replayed the
 * same card. An unchanged state stays one row; a new state (another
 * approval, a question, a finished turn) is a row of its own.
 */
export function foldRepeatedThreadStatus(items: TimelineItem[]): TimelineItem[] {
  const last = new Map<string, string>();
  const out = items.filter((item) => {
    if (item.type !== "internal") return true;
    const thread = codingThreadOf(item.message.sender_id);
    if (!thread) return true;
    const text = item.message.text.trim();
    if (last.get(thread) === text) return false;
    last.set(thread, text);
    return true;
  });
  return out.length === items.length ? items : out;
}

/** What `foldInSidebar` raises; the sidebar's list owns which of its rows are folded. */
export const SIDEBAR_FOLD_EVENT = "jarvis:sidebar-fold";

/** Open or fold a project or a chat group in the sidebar, by its id. */
export function foldInSidebar(id: string, open: boolean): void {
  window.dispatchEvent(new CustomEvent(SIDEBAR_FOLD_EVENT, { detail: { id, open } }));
}
