/**
 * The node window's outline and how its code is fetched: the two things the
 * app needs BEFORE the window's own chunk is there.
 *
 * The window has to be on screen at the click (the maintainer, 2026-11-16:
 * it took three to five seconds the first time, behind nothing but a dimmed
 * page). Two things make that so:
 *
 * - its chunk (the stage and everything the stage draws with, some fifty
 *   files) is fetched while the app idles, and again when the pointer reaches
 *   a card that opens it, so the click finds it loaded;
 * - when a click is still faster than that, the window's frame is drawn at
 *   once from these classes with the node's name and a working close button
 *   (`NodePeekHost`), and the content takes its place inside the same frame.
 *
 * Nothing here may import the window: this file is part of the app's entry.
 */

/** The docked split-panel container inside the main sheet, with no dimming scrim. */
export const PEEK_HOST_CLASS = "absolute inset-0 z-[55] flex min-h-0 min-w-0 bg-background";

/** The full-height split frame holding the conversation on the left and the node on the right. */
export const PEEK_FRAME_CLASS =
  "relative flex h-full w-full min-h-0 min-w-0 overflow-hidden bg-background outline-none";

/** The window sliding in from the right when it opens by itself (components/nodes/live/live.css). */
export const LIVE_WINDOW_IN_CLASS = "live-window-in";
/** The request whose window frame was drawn before its chunk: it has slid in already. */
export const framedFirst = { seq: -1 };

type WindowModule = typeof import("./NodePeekWindow");

let pending: Promise<WindowModule> | null = null;

/** The window's chunk, fetched once. A fetch that failed is tried again on the next call. */
export function loadNodePeekWindow(): Promise<WindowModule> {
  pending ??= import("./NodePeekWindow").catch((error: unknown) => {
    pending = null;
    throw error;
  });
  return pending;
}

/**
 * Fetch what the window needs ahead of the click: its own chunk, the
 * conversation it draws beside the node, and the watcher every typed node
 * mounts. Safe to call often; a failure is the click's to report.
 */
export function preloadNodePeek(): void {
  void loadNodePeekWindow().catch(() => undefined);
  void import("@/components/home/ChatStage").catch(() => undefined);
  void import("@/components/nodes/NodeUpkeepBar").catch(() => undefined);
}
