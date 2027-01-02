import { useEffect, useRef, useState, type ReactNode } from "react";
import { MoveHorizontal } from "lucide-react";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { useResizablePane } from "@/hooks/useResizablePane";
import { PaneResizer } from "@/components/layout/PaneResizer";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { columnCount } from "@/store/sidePanelLayout";
import type { TerminalAppearance } from "../terminalThemes";
import { useExplorerPathRouting } from "@/store/ideExplorer";
import { usePaneReviewTracking } from "@/store/paneReviews";
import { SIDE_PANEL_ID } from "./sidePanelIds";
import { preloadVisibleTabs } from "./sidePanelTabs";
import { IdeSidePanel } from "./IdeSidePanelContent";

const WIDTH_KEY = "jarvis.agenticIde.sidePanelWidth.v1";
const DEFAULT_PX = 340;
const MIN_PX = 260;
/**
 * Ceiling before the frame has been measured. The real limit is the frame
 * minus `GRID_RESERVED_PX`: a fixed cap here stopped the drag halfway across a
 * wide window, and it must stay high so the first, unmeasured render does not
 * clip a wider stored width.
 */
const UNMEASURED_MAX_PX = 4096;
/** Panes side by side need room: each column of a split asks for this much, once. */
const SPLIT_COLUMN_PX = 360;
/** Strip of terminal grid kept beside the panel, so its grip always stays reachable. */
const GRID_RESERVED_PX = 120;
/** Dragging the grip toward the right edge past this width and letting go closes the panel. */
const COLLAPSE_BELOW_PX = 160;

// Preserve the existing public export without coupling caption chrome to the panel.
export { SIDE_PANEL_ID } from "./sidePanelIds";

/**
 * The Agentic IDE's workspace with its right-hand side panel.
 *
 * `children` (the terminal grid) takes the free width; the panel host on the
 * right is ALWAYS mounted and only its width moves between 0 and the stored
 * size, so opening or closing it never changes the sibling identity of a live
 * terminal or its PTY socket — the same trick the legacy explorer used.
 *
 * `markInUse`: frame the panel in the signal blue while the reader works in it,
 * the way a focused terminal tile is framed (the minimal pane style).
 */
export function IdeSidePanelFrame({ children, markInUse = false, appearance, onScreen = true }: {
  children: ReactNode; markInUse?: boolean; appearance?: TerminalAppearance; onScreen?: boolean;
}) {
  const t = useT();
  const open = useIdeSidePanelStore((state) => state.open);
  const inUse = useIdeSidePanelStore((state) => state.inUse);
  const setInUse = useIdeSidePanelStore((state) => state.setInUse);
  const setOpen = useIdeSidePanelStore((state) => state.setOpen);
  const layout = useIdeSidePanelStore((state) => state.layout);
  const maximized = useIdeSidePanelStore((state) => state.maximized);
  const hasTerminals = useIdeSidePanelStore((state) => state.terminals.length > 0);
  // A closed panel with a saved selection is a likely next click. Wait
  // for the chat to paint and an actual idle slot. Never mount a hidden
  // surface or start its data polling, browser or terminal as a warmup.
  useEffect(() => {
    if (open || !onScreen || !window.requestIdleCallback || !useIdeSidePanelStore.getState().tabs.length) return;
    let idle: number | undefined;
    const frame = requestAnimationFrame(() => {
      idle = window.requestIdleCallback(() => {
        if (!document.hidden && !useIdeSidePanelStore.getState().open) preloadVisibleTabs();
      });
    });
    return () => {
      cancelAnimationFrame(frame);
      if (idle !== undefined) window.cancelIdleCallback(idle);
    };
  }, [open, onScreen]);
  // Ctrl+click on a path in any terminal opens it in the Explorer tab.
  useExplorerPathRouting();
  // A click on a pane in the grid counts as reviewing that agent.
  usePaneReviewTracking();
  const frame = useRef<HTMLDivElement>(null);
  const [frameWidth, setFrameWidth] = useState(0);

  useEffect(() => {
    const node = frame.current;
    if (!node || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => setFrameWidth(Math.round(entry.contentRect.width)));
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  const max = Math.max(MIN_PX, frameWidth ? frameWidth - GRID_RESERVED_PX : UNMEASURED_MAX_PX);
  const paneOptions = {
    min: MIN_PX,
    max,
    axis: "x" as const,
    // The panel sits on the right, so its grip is its LEFT edge.
    handle: "start" as const,
    // Push the grip against the right edge to close the panel; it reopens at
    // the width it had before the drag.
    collapseBelow: COLLAPSE_BELOW_PX,
    onCollapse: () => setOpen(false),
  };
  // Reviewing a file tree beside code, or a pull request, needs more room than
  // the other tools. Keep the two drag widths independent, including across reloads.
  const normalPane = useResizablePane({ ...paneOptions, storageKey: WIDTH_KEY, defaultSize: DEFAULT_PX });
  const reviewPane = useResizablePane({ ...paneOptions, storageKey: WIDTH_KEY + ".changes", defaultSize: 760 });
  const reviewing = useIdeSidePanelStore((state) => state.active === "changes" || state.active === "pull-request");
  const pane = frameWidth >= 1120 && !layout && reviewing ? reviewPane : normalPane;
  // Past this point a release closes the panel: fade it as the hint.
  const closing = pane.isResizing && pane.size < COLLAPSE_BELOW_PX;
  // Keep a wider stored preference intact while the window is narrow.
  const width = Math.min(pane.size, max);

  const paneRef = useRef(pane);
  paneRef.current = pane;
  // A split widens a narrow panel once: panes side by side in a 340px panel
  // would all be cramped. The user can drag it back.
  const columns = open ? columnCount(layout) : 1;
  const maxRef = useRef(max);
  maxRef.current = max;
  useEffect(() => {
    const target = Math.min(columns * SPLIT_COLUMN_PX, maxRef.current);
    if (columns > 1 && paneRef.current.size < target) paneRef.current.resize(target);
  }, [columns]);

  return (
    <div ref={frame} className="relative flex h-full min-h-0 w-full">
      {/* Hidden, not removed, under a maximized panel: the glass theme's panel is
          see-through, and the live terminals keep their size and sockets. */}
      <div data-testid="ide-side-panel-grid" className={cn("h-full min-h-0 min-w-0 flex-1", maximized && "invisible")}>{children}</div>
      {/* Maximized, the host keeps its width in the row so the terminals behind
          it never resize, and stops being the positioning box: the panel then
          anchors to the frame and covers the whole view. */}
      <div
        data-testid="ide-side-panel-host"
        // Change width once. Animating it laid the entire chat out on every frame.
        className={cn("h-full shrink-0", !maximized && "relative")}
        style={{ width: open ? width : 0 }}
        aria-hidden={!open}
      >
        {(open || hasTerminals) && (
          <>
            {open && !maximized && (
              <div className="group absolute inset-y-0 left-0 z-20 flex -translate-x-1/2">
                <PaneResizer
                  testId="ide-side-panel-resizer"
                  orientation="vertical"
                  active={pane.isResizing}
                  title={t("ide_side_panel.resize")}
                  onPointerDown={pane.startResize}
                  onDoubleClick={pane.reset}
                  // A start-edge grip: Left grows the panel, so the delta flips.
                  onNudge={(delta) => pane.nudge(-delta)}
                  valueNow={width}
                  valueMin={MIN_PX}
                  valueMax={max}
                  controls={SIDE_PANEL_ID}
                  className="h-full"
                  showLine={false}
                />
                <MoveHorizontal
                  aria-hidden
                  className={cn(
                    "pointer-events-none absolute left-1/2 top-1/2 h-5 w-5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-secondary p-0.5 text-foreground transition-opacity",
                    pane.isResizing ? "opacity-100" : "opacity-0 group-hover:opacity-100 group-focus-within:opacity-100",
                  )}
                />
              </div>
            )}
            {pane.isResizing && (
              <div
                data-hides-native-browser=""
                data-testid="ide-side-panel-resize-shield"
                className="fixed inset-0 z-50 cursor-col-resize"
              />
            )}
            {/* Same element either way, so a maximized panel is never remounted.
                A press anywhere in it (capture phase: the terminals in it stop
                their own events) makes it the area in use. */}
            <div hidden={!open} data-testid="ide-side-panel-body" data-closing={closing ? "true" : undefined}
              className={cn(maximized ? "absolute inset-0 z-30" : "relative h-full", closing && "opacity-40")}
              onPointerDownCapture={() => setInUse(true)}>
              <IdeSidePanel appearance={appearance} onScreen={onScreen} />
              {/* The "you are here" frame, drawn over everything in the panel so
                  no tab header or scene can cover part of it. */}
              {markInUse && inUse && (
                <div aria-hidden="true" data-testid="ide-side-panel-in-use"
                  className="pointer-events-none absolute inset-0 z-40 ring-2 ring-inset ring-accent" />
              )}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
