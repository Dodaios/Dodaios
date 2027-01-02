import { useCallback, useEffect, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { createPortal } from "react-dom";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { normalizeQuoteText } from "./threadQuotes";

const VIEWPORT_MARGIN = 8;
const ANCHOR_GAP = 8;
const FALLBACK_WIDTH = 210;
const FALLBACK_HEIGHT = 36;

interface SelectionSnapshot {
  text: string;
  rect: DOMRect;
  containerRect: DOMRect;
}

function elementOf(node: Node | null): Element | null {
  if (!node) return null;
  return node.nodeType === Node.ELEMENT_NODE ? (node as Element) : node.parentElement;
}

function isDisallowedNode(node: Node | null): boolean {
  const el = elementOf(node);
  return Boolean(el?.closest("input, textarea, [contenteditable='true'], [contenteditable=''], [data-selection-action-bar]"));
}

function isContainerHidden(container: HTMLElement): boolean {
  if (container.closest("[hidden], [aria-hidden='true'], .invisible")) return true;
  if (typeof window.getComputedStyle === "function") {
    const style = window.getComputedStyle(container);
    if (style.display === "none" || style.visibility === "hidden") return true;
  }
  return false;
}

const ZERO_RECT = { top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0 } as DOMRect;

function selectionRect(range: Range, fallback: Element): DOMRect {
  if (typeof range.getBoundingClientRect === "function") {
    const rect = range.getBoundingClientRect();
    if (rect.width > 0 || rect.height > 0) return rect;
    if (typeof range.getClientRects === "function") {
      const list = range.getClientRects();
      for (let i = 0; i < list.length; i += 1) {
        const candidate = list.item(i);
        if (candidate && (candidate.width > 0 || candidate.height > 0)) return candidate;
      }
    }
    return rect;
  }
  return typeof fallback.getBoundingClientRect === "function" ? fallback.getBoundingClientRect() : ZERO_RECT;
}

/** Read a non-empty browser text selection wholly contained inside `container`. */
function readSelection(container: HTMLElement): SelectionSnapshot | null {
  if (isContainerHidden(container)) return null;
  const selection = window.getSelection();
  if (!selection || selection.isCollapsed || selection.rangeCount === 0) return null;
  const text = normalizeQuoteText(selection.toString());
  if (!text) return null;
  const range = selection.getRangeAt(0);
  const start = elementOf(range.startContainer);
  const end = elementOf(range.endContainer);
  if (!start || !end || !container.contains(start) || !container.contains(end)) return null;
  if (isDisallowedNode(start) || isDisallowedNode(end)) return null;
  const rect = selectionRect(range, start);
  const containerRect = container.getBoundingClientRect();
  // When layout geometry exists (real browser), hide once the highlighted lines scroll out of sight.
  if (containerRect.height > 0 && (rect.width > 0 || rect.height > 0)) {
    if (rect.bottom < containerRect.top || rect.top > containerRect.bottom) return null;
    if (rect.right < containerRect.left || rect.left > containerRect.right) return null;
  }
  return { text, rect, containerRect };
}

/** Place the toolbar centered above the selection, flipping below when near the top edge. */
export function computeToolbarPosition(
  rect: Pick<DOMRect, "top" | "bottom" | "left" | "width" | "height">,
  containerRect: Pick<DOMRect, "top" | "bottom" | "left" | "width" | "height">,
  barWidth: number,
  barHeight: number,
  viewport: { width: number; height: number } = { width: window.innerWidth || 1024, height: window.innerHeight || 768 },
): { left: number; top: number } {
  const width = barWidth > 0 ? barWidth : FALLBACK_WIDTH;
  const height = barHeight > 0 ? barHeight : FALLBACK_HEIGHT;
  const centerX = rect.width > 0
    ? rect.left + rect.width / 2
    : containerRect.width > 0
      ? containerRect.left + containerRect.width / 2
      : viewport.width / 2;
  const left = Math.max(VIEWPORT_MARGIN, Math.min(centerX - width / 2, viewport.width - width - VIEWPORT_MARGIN));

  const safeTop = containerRect.height > 0 ? Math.max(VIEWPORT_MARGIN, containerRect.top + 4) : VIEWPORT_MARGIN;
  const safeBottom = containerRect.height > 0
    ? Math.min(viewport.height - VIEWPORT_MARGIN, containerRect.bottom - 4)
    : viewport.height - VIEWPORT_MARGIN;
  const aboveTop = rect.top - height - ANCHOR_GAP;
  const belowTop = rect.bottom + ANCHOR_GAP;

  let top: number;
  if (aboveTop >= safeTop) top = aboveTop;
  else if (belowTop + height <= safeBottom) top = belowTop;
  else top = Math.max(safeTop, Math.min(safeBottom - height, aboveTop));

  return { left: Math.round(left), top: Math.round(top) };
}

export interface SelectionActionBarProps {
  /** Conversation or trace container whose text selections activate this bar. */
  containerRef: RefObject<HTMLElement | null>;
  /** Attach the selected passage as a compact quote chip in this surface's composer. */
  onQuote?: (text: string) => void;
  /** Open the Agentic IDE right-hand Side Chat tab with the selected passage attached. */
  onAskSideChat?: (text: string) => void;
}

/**
 * Floating pill anchored above selected text inside an Agentic IDE timeline:
 * offers "Ask in side chat" and "Quote" for any selected reasoning trace,
 * code snippet, diff, notice, or message.
 */
export function SelectionActionBar({ containerRef, onQuote, onAskSideChat }: SelectionActionBarProps) {
  const t = useT();
  const enabled = Boolean(onQuote || onAskSideChat);
  const [snapshot, setSnapshot] = useState<SelectionSnapshot | null>(null);
  const [barSize, setBarSize] = useState({ width: FALLBACK_WIDTH, height: FALLBACK_HEIGHT });
  const barRef = useRef<HTMLDivElement | null>(null);
  const pointerDownRef = useRef(false);
  const rafRef = useRef<number | null>(null);
  const snapshotRef = useRef<SelectionSnapshot | null>(null);
  snapshotRef.current = snapshot;

  const sync = useCallback(() => {
    const container = containerRef.current;
    if (!enabled || !container) {
      setSnapshot(null);
      return;
    }
    setSnapshot(readSelection(container));
  }, [containerRef, enabled]);

  const scheduleSync = useCallback(() => {
    if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    rafRef.current = requestAnimationFrame(() => {
      rafRef.current = null;
      if (!pointerDownRef.current) sync();
    });
  }, [sync]);

  useEffect(() => {
    if (!enabled) {
      setSnapshot(null);
      return;
    }
    const onPointerDown = (event: PointerEvent) => {
      if (event.target instanceof Node && barRef.current?.contains(event.target)) return;
      setSnapshot(null);
      if (event.button !== 0) return;
      pointerDownRef.current = true;
    };
    const onPointerUp = () => {
      if (!pointerDownRef.current) return;
      pointerDownRef.current = false;
      scheduleSync();
    };
    const onSelectionChange = () => {
      if (pointerDownRef.current) return;
      sync();
    };
    const onScrollOrResize = () => {
      if (snapshotRef.current) scheduleSync();
    };
    const dismiss = () => setSnapshot(null);
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && snapshotRef.current) setSnapshot(null);
    };

    document.addEventListener("pointerdown", onPointerDown, true);
    window.addEventListener("pointerup", onPointerUp, true);
    window.addEventListener("pointercancel", onPointerUp, true);
    document.addEventListener("selectionchange", onSelectionChange);
    document.addEventListener("scroll", onScrollOrResize, true);
    window.addEventListener("resize", onScrollOrResize);
    document.addEventListener("contextmenu", dismiss, true);
    window.addEventListener("blur", dismiss);
    window.addEventListener("keydown", onKeyDown);

    return () => {
      if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
      document.removeEventListener("pointerdown", onPointerDown, true);
      window.removeEventListener("pointerup", onPointerUp, true);
      window.removeEventListener("pointercancel", onPointerUp, true);
      document.removeEventListener("selectionchange", onSelectionChange);
      document.removeEventListener("scroll", onScrollOrResize, true);
      window.removeEventListener("resize", onScrollOrResize);
      document.removeEventListener("contextmenu", dismiss, true);
      window.removeEventListener("blur", dismiss);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [enabled, scheduleSync, sync]);

  useLayoutEffect(() => {
    const node = barRef.current;
    if (!snapshot || !node) return;
    const rect = node.getBoundingClientRect();
    if (rect.width > 0 && rect.height > 0) {
      setBarSize((prev) => (prev.width === rect.width && prev.height === rect.height ? prev : { width: rect.width, height: rect.height }));
    }
  }, [snapshot]);

  if (!snapshot || !enabled) return null;

  const pos = computeToolbarPosition(snapshot.rect, snapshot.containerRect, barSize.width, barSize.height);
  const runAction = (action: (text: string) => void) => {
    const text = snapshot.text;
    window.getSelection()?.removeAllRanges();
    setSnapshot(null);
    action(text);
  };

  return createPortal(
    <div
      ref={barRef}
      role="toolbar"
      aria-label={t("ide_threads.selection.actions_aria")}
      data-testid="selection-action-bar"
      data-selection-action-bar=""
      style={{ left: pos.left, top: pos.top }}
      onMouseDown={(event) => event.preventDefault()}
      onPointerDown={(event) => event.stopPropagation()}
      className={cn(
        "fixed z-50 inline-flex items-center gap-0.5 rounded-xl border border-border-strong/80 bg-popover p-1",
        "text-[13px] font-medium leading-none text-popover-foreground shadow-float",
        "animate-in fade-in-0 zoom-in-95 duration-100 motion-reduce:animate-none",
      )}
    >
      {onAskSideChat && (
        <button
          type="button"
          data-testid="selection-ask-side-chat"
          onClick={() => runAction(onAskSideChat)}
          className="whitespace-nowrap rounded-lg px-2.5 py-1.5 text-popover-foreground transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          {t("ide_threads.selection.ask_side_chat")}
        </button>
      )}
      {onAskSideChat && onQuote && (
        <span aria-hidden className="mx-0.5 h-4 w-px shrink-0 bg-border" />
      )}
      {onQuote && (
        <button
          type="button"
          data-testid="selection-quote"
          onClick={() => runAction(onQuote)}
          className="whitespace-nowrap rounded-lg px-2.5 py-1.5 text-popover-foreground transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          {t("ide_threads.selection.quote")}
        </button>
      )}
    </div>,
    document.body,
  );
}
