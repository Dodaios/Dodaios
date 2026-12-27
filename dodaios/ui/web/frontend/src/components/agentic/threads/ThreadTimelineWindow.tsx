import {
  startTransition,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type MutableRefObject,
  type ReactNode,
  type RefObject,
  type UIEvent,
} from "react";
import { useT } from "@/i18n";

/** How many of a just-opened thread's newest items paint before the rest. */
export const OPENING_TAIL = 6;
/** Long threads stay bounded to a sliding tail window and expand as you scroll up. */
const THREAD_WINDOW_THRESHOLD = 80;
const THREAD_INITIAL_WINDOW = 60;
const THREAD_WINDOW_STEP = 40;
/** No thread painted yet: the column just mounted. */
const OPENING = Symbol("opening");
/** Within this distance from the bottom the reader is considered at the end. */
const NEAR_END_PX = 48;
/** Maximum number of threads whose scrolled-up position is remembered in memory. */
const MAX_SAVED_THREADS = 200;
/** Frames after a pin in which late layout growth is re-pinned. */
const SETTLE_FRAMES = 4;
/** Maximum time a smooth jump-to-end glide is allowed to run before snapping. */
const GLIDE_MAX_MS = 650;
/** Consecutive still frames that mean a smooth glide has stopped. */
const GLIDE_STILL_FRAMES = 3;
/** Window after user input (wheel/touch/pointer/key) during which the reader owns the position. */
const HAND_MS = 260;

interface SavedThreadScroll {
  top: number;
  windowLimit: number;
  itemCount: number;
  anchorId: string | null;
  anchorOffset: number;
}

const threadScrollMemory = new Map<string, SavedThreadScroll>();

/** Clear remembered per-thread scroll positions (primarily for tests). */
export function clearThreadScrollMemory(): void {
  threadScrollMemory.clear();
}

function readThreadScroll(sessionId: string | null): SavedThreadScroll | undefined {
  if (!sessionId) return undefined;
  return threadScrollMemory.get(sessionId);
}

function saveThreadScroll(sessionId: string | null, entry: SavedThreadScroll): void {
  if (!sessionId) return;
  threadScrollMemory.delete(sessionId);
  threadScrollMemory.set(sessionId, entry);
  while (threadScrollMemory.size > MAX_SAVED_THREADS) {
    const oldest = threadScrollMemory.keys().next().value;
    if (oldest === undefined) break;
    threadScrollMemory.delete(oldest);
  }
}

function clearThreadScroll(sessionId: string | null): void {
  if (!sessionId) return;
  threadScrollMemory.delete(sessionId);
}

function nowMs(): number {
  return typeof performance !== "undefined" ? performance.now() : Date.now();
}

function prefersReducedMotion(): boolean {
  return typeof window !== "undefined" && Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)").matches);
}

function isNearEnd(top: number, height: number, clientHeight: number): boolean {
  return height - top - clientHeight < NEAR_END_PX;
}

function isAtEnd(box: HTMLElement): boolean {
  return box.scrollHeight - box.scrollTop - box.clientHeight <= 1;
}

function escapeAttrValue(value: string): string {
  if (typeof CSS !== "undefined" && typeof CSS.escape === "function") return CSS.escape(value);
  return value.replace(/\\/g, "\\\\").replace(/"/g, '\\"');
}

function captureScrollAnchor(box: HTMLDivElement): { anchorId: string | null; anchorOffset: number } {
  if (box.clientHeight <= 0) return { anchorId: null, anchorOffset: 0 };
  const boxRect = box.getBoundingClientRect();
  if (boxRect.height <= 0) return { anchorId: null, anchorOffset: 0 };
  const nodes = box.querySelectorAll<HTMLElement>("[data-timeline-item-id]");
  for (const node of nodes) {
    const rect = node.getBoundingClientRect();
    if (rect.height <= 0) continue;
    if (rect.bottom > boxRect.top + 1) {
      return {
        anchorId: node.dataset.timelineItemId ?? null,
        anchorOffset: boxRect.top - rect.top,
      };
    }
  }
  return { anchorId: null, anchorOffset: 0 };
}

function restoreScrollAnchor(box: HTMLDivElement, saved: SavedThreadScroll): void {
  if (saved.anchorId && box.clientHeight > 0) {
    const boxRect = box.getBoundingClientRect();
    if (boxRect.height > 0) {
      const target = box.querySelector<HTMLElement>(
        `[data-timeline-item-id="${escapeAttrValue(saved.anchorId)}"]`,
      );
      if (target) {
        const rect = target.getBoundingClientRect();
        if (rect.height > 0) {
          const delta = rect.top - boxRect.top;
          box.scrollTop = Math.max(0, box.scrollTop + delta + saved.anchorOffset);
          return;
        }
      }
    }
  }
  box.scrollTop = saved.top;
}

/**
 * Progressive tail window + smooth reveal + per-thread scroll memory and
 * bottom-pinning for coding-agent timelines.
 *
 * Opening or switching to a thread always lands at the very bottom — unless
 * the reader previously scrolled up in that thread, in which case their exact
 * reading position is restored while the thread continues streaming below.
 */
export function useThreadTimelineWindow<T>({
  items,
  opening = false,
  sessionId,
  scroller,
  pinned,
  bottomInset,
  lead,
  onAwayChange,
  lastUserItemId = null,
  showTaskFirst = false,
  instant = false,
}: {
  items: readonly T[];
  opening?: boolean;
  sessionId: string | null;
  scroller: RefObject<HTMLDivElement | null>;
  pinned: MutableRefObject<boolean>;
  bottomInset: number;
  lead?: ReactNode;
  onAwayChange: (away: boolean) => void;
  /** ID of the newest user message in the thread; a new one snaps back to the bottom. */
  lastUserItemId?: string | null;
  /** Open a delegated conversation at its task even when a long history follows. */
  showTaskFirst?: boolean;
  /** The first items are the person's own fresh message: no fade-in. */
  instant?: boolean;
}) {
  const [settled, setSettled] = useState<string | null | typeof OPENING>(OPENING);
  const [windowLimit, setWindowLimit] = useState(THREAD_INITIAL_WINDOW);
  const scrollRestoreRef = useRef<{ height: number; top: number } | null>(null);
  const pendingRestoreRef = useRef<{ sessionId: string; saved: SavedThreadScroll } | null>(null);
  const lastHeightRef = useRef(0);
  const lastTopRef = useRef(0);
  const glideRef = useRef<{ startedAt: number; lastTop: number; still: number } | null>(null);
  const glideTimerRef = useRef(0);
  const settleFrameRef = useRef(0);
  const settleLeftRef = useRef(0);
  const handAtRef = useRef(Number.NEGATIVE_INFINITY);
  const lastUserRef = useRef<string | null>(null);
  const windowLimitRef = useRef(windowLimit);
  windowLimitRef.current = windowLimit;
  const itemsLengthRef = useRef(items.length);
  itemsLengthRef.current = items.length;
  const sessionIdRef = useRef(sessionId);
  sessionIdRef.current = sessionId;

  const savedForSession = readThreadScroll(sessionId);
  const restoringSaved = Boolean(savedForSession);
  const fresh = settled !== sessionId;
  const hasItems = items.length > 0;
  // Never trim to the last 6 items when returning to a scrolled-up position:
  // the message the reader left off at must be present on the first frame.
  const trimmed = fresh && !restoringSaved && items.length > OPENING_TAIL;
  const effectiveWindowLimit =
    savedForSession && pendingRestoreRef.current?.sessionId === sessionId
      ? Math.max(windowLimit, savedForSession.windowLimit + Math.max(0, items.length - savedForSession.itemCount))
      : windowLimit;
  const hiddenCount =
    !trimmed && items.length > THREAD_WINDOW_THRESHOLD && items.length > effectiveWindowLimit
      ? items.length - effectiveWindowLimit
      : 0;
  const shown = useMemo(
    () => (trimmed ? items.slice(-OPENING_TAIL) : hiddenCount > 0 ? items.slice(hiddenCount) : items),
    [trimmed, hiddenCount, items],
  );
  const hiddenCountRef = useRef(hiddenCount);
  hiddenCountRef.current = hiddenCount;

  const pinToEnd = useCallback((box: HTMLDivElement) => {
    box.scrollTop = box.scrollHeight;
    lastHeightRef.current = box.scrollHeight;
    lastTopRef.current = box.scrollTop;
  }, []);

  const endGlide = useCallback(() => {
    glideRef.current = null;
    if (typeof window !== "undefined") window.clearTimeout(glideTimerRef.current);
  }, []);

  const cancelSettle = useCallback(() => {
    if (settleFrameRef.current && typeof cancelAnimationFrame === "function") {
      cancelAnimationFrame(settleFrameRef.current);
    }
    settleFrameRef.current = 0;
    settleLeftRef.current = 0;
  }, []);

  const settle = useCallback(() => {
    settleLeftRef.current = SETTLE_FRAMES;
    if (settleFrameRef.current || typeof requestAnimationFrame !== "function") return;
    const tick = () => {
      settleFrameRef.current = 0;
      const box = scroller.current;
      if (!box || !pinned.current) return;
      if (box.clientHeight === 0 && box.scrollHeight === 0) return;
      const glide = glideRef.current;
      if (glide) {
        const top = box.scrollTop;
        glide.still = Math.abs(top - glide.lastTop) < 1 ? glide.still + 1 : 0;
        glide.lastTop = top;
        const over =
          isNearEnd(top, box.scrollHeight, box.clientHeight) ||
          glide.still >= GLIDE_STILL_FRAMES ||
          nowMs() - glide.startedAt > GLIDE_MAX_MS;
        if (!over) {
          settleFrameRef.current = requestAnimationFrame(tick);
          return;
        }
        endGlide();
        pinToEnd(box);
        onAwayChange(false);
        clearThreadScroll(sessionIdRef.current);
        settleLeftRef.current = SETTLE_FRAMES;
      } else if (nowMs() - handAtRef.current < HAND_MS) {
        return;
      } else if (!isAtEnd(box)) {
        pinToEnd(box);
        onAwayChange(false);
      }
      settleLeftRef.current -= 1;
      if (settleLeftRef.current > 0) settleFrameRef.current = requestAnimationFrame(tick);
    };
    settleFrameRef.current = requestAnimationFrame(tick);
  }, [scroller, pinned, endGlide, pinToEnd, onAwayChange]);

  const expandEarlier = useCallback(() => {
    const box = scroller.current;
    if (box && !pinned.current) {
      scrollRestoreRef.current = { height: box.scrollHeight, top: box.scrollTop };
    }
    startTransition(() => {
      setWindowLimit((current) => current + THREAD_WINDOW_STEP);
    });
  }, [scroller, pinned]);

  /** Widen the window so `items[index]` and everything after it are on the page; the caller places the scroll. */
  const itemCount = items.length;
  const revealIndex = useCallback((index: number) => {
    const needed = itemCount - Math.max(0, index);
    setSettled(sessionId);
    setWindowLimit((current) => Math.max(current, needed));
  }, [itemCount, sessionId]);

  const jumpToEnd = useCallback(() => {
    const box = scroller.current;
    if (!box) return;
    clearThreadScroll(sessionIdRef.current);
    pendingRestoreRef.current = null;
    pinned.current = true;
    onAwayChange(false);
    if (!prefersReducedMotion() && typeof box.scrollTo === "function") {
      glideRef.current = { startedAt: nowMs(), lastTop: box.scrollTop, still: 0 };
      box.scrollTo({ top: box.scrollHeight, behavior: "smooth" });
      if (typeof window !== "undefined") {
        window.clearTimeout(glideTimerRef.current);
        glideTimerRef.current = window.setTimeout(() => {
          if (!glideRef.current) return;
          endGlide();
          pinToEnd(box);
          onAwayChange(false);
          clearThreadScroll(sessionIdRef.current);
          settle();
        }, GLIDE_MAX_MS + 200);
      }
      settle();
    } else {
      endGlide();
      pinToEnd(box);
      settle();
    }
  }, [scroller, pinned, onAwayChange, endGlide, pinToEnd, settle]);

  const handleScroll = useCallback(
    (event: UIEvent<HTMLDivElement>) => {
      const box = event.currentTarget;
      // Ignore 0x0 measurements while the view is hidden (display: none).
      if (box.clientHeight === 0 && box.scrollHeight === 0) return;
      if (glideRef.current) {
        pinned.current = true;
        if (isNearEnd(box.scrollTop, box.scrollHeight, box.clientHeight)) {
          endGlide();
          pinToEnd(box);
          onAwayChange(false);
          clearThreadScroll(sessionIdRef.current);
          settle();
        }
        return;
      }
      if (pendingRestoreRef.current && pendingRestoreRef.current.sessionId === sessionIdRef.current) {
        return;
      }
      const height = box.scrollHeight;
      const top = box.scrollTop;
      const hadLayout = lastHeightRef.current > 0;
      const grew = hadLayout && height > lastHeightRef.current;
      const scrolledUp = hadLayout && top + 1 < lastTopRef.current;
      // Content grew while pinned (e.g. opening tail expansion, streaming,
      // content-visibility settling) — not a manual scroll-up. Stay pinned.
      if (pinned.current && grew && !scrolledUp) {
        pinToEnd(box);
        onAwayChange(false);
        clearThreadScroll(sessionIdRef.current);
        return;
      }
      lastHeightRef.current = height;
      lastTopRef.current = top;
      const atBottom = isNearEnd(top, height, box.clientHeight);
      pinned.current = atBottom;
      onAwayChange(!atBottom);
      const currentSession = sessionIdRef.current;
      if (currentSession) {
        if (atBottom) {
          clearThreadScroll(currentSession);
        } else {
          const anchor = captureScrollAnchor(box);
          saveThreadScroll(currentSession, {
            top,
            windowLimit: windowLimitRef.current,
            itemCount: itemsLengthRef.current,
            ...anchor,
          });
        }
      }
      if (!atBottom && hiddenCountRef.current > 0 && top < 240) expandEarlier();
    },
    [pinned, endGlide, pinToEnd, onAwayChange, settle, expandEarlier],
  );

  // Switching threads: restore a previously scrolled-up position if one exists,
  // otherwise show the initial task for a child or the newest line in a regular chat.
  useLayoutEffect(() => {
    endGlide();
    cancelSettle();
    scrollRestoreRef.current = null;
    lastHeightRef.current = 0;
    lastTopRef.current = 0;
    lastUserRef.current = null;
    const saved = readThreadScroll(sessionId);
    if (saved && sessionId) {
      pinned.current = false;
      onAwayChange(true);
      pendingRestoreRef.current = { sessionId, saved };
      const needed = Math.max(
        THREAD_INITIAL_WINDOW,
        saved.windowLimit + Math.max(0, itemsLengthRef.current - saved.itemCount),
      );
      setWindowLimit(needed);
      setSettled(sessionId);
      return;
    }
    pinned.current = !showTaskFirst;
    onAwayChange(false);
    pendingRestoreRef.current = null;
    setWindowLimit(THREAD_INITIAL_WINDOW);
    const box = scroller.current;
    if (!box) return;
    if (showTaskFirst) {
      box.scrollTop = 0;
      return;
    }
    pinToEnd(box);
    settle();
  }, [sessionId, showTaskFirst, scroller, pinned, onAwayChange, endGlide, cancelSettle, pinToEnd, settle]);

  const revealed = useRef<string | null | typeof OPENING>(OPENING);
  const revealAnim = useRef<Animation | null>(null);
  useLayoutEffect(() => {
    if (!hasItems || revealed.current === sessionId) return;
    revealed.current = sessionId;
    revealAnim.current?.cancel();
    revealAnim.current = null;
    const content = scroller.current?.firstElementChild;
    if (
      instant ||
      !content ||
      typeof content.animate !== "function" ||
      prefersReducedMotion()
    ) {
      return;
    }
    revealAnim.current = content.animate(
      [
        { opacity: 0, transform: "translate3d(0, 4px, 0)" },
        { opacity: 1, transform: "none" },
      ],
      { duration: 130, easing: "cubic-bezier(0.2, 0, 0, 1)" },
    );
  }, [sessionId, hasItems, scroller, instant]);

  useEffect(() => {
    // An excerpt is already small. Keep the first full paint bounded too,
    // instead of rendering the whole window when the snapshot catches up.
    if (!fresh || !hasItems || opening) return;
    let cancelled = false;
    let frame: number | undefined;
    const schedule = () => {
      if (!cancelled) frame = requestAnimationFrame(() => startTransition(() => setSettled(sessionId)));
    };
    const anim = trimmed ? revealAnim.current : null;
    if (anim && anim.playState === "running") void anim.finished.then(schedule, () => undefined);
    else schedule();
    return () => {
      cancelled = true;
      if (frame !== undefined) cancelAnimationFrame(frame);
    };
  }, [fresh, trimmed, sessionId, hasItems, opening]);

  useLayoutEffect(() => {
    const box = scroller.current;
    if (!box) return;
    // The opening excerpt has provisional message IDs and too little
    // height to restore a saved anchor. Wait for the complete history.
    if (opening) {
      if (pinned.current && !glideRef.current) pinToEnd(box);
      return;
    }
    // Sending a new user message snaps back to the bottom even if scrolled up.
    if (lastUserItemId) {
      const previousUser = lastUserRef.current;
      lastUserRef.current = lastUserItemId;
      if (previousUser !== null && lastUserItemId !== previousUser) {
        clearThreadScroll(sessionId);
        pendingRestoreRef.current = null;
        endGlide();
        pinned.current = true;
        onAwayChange(false);
        pinToEnd(box);
        settle();
        return;
      }
    }
    // Restore a saved scrolled-up position as soon as the thread's items are painted.
    const pending = pendingRestoreRef.current;
    if (pending && pending.sessionId === sessionId) {
      if (!hasItems) return;
      const needed = Math.max(
        THREAD_INITIAL_WINDOW,
        pending.saved.windowLimit + Math.max(0, items.length - pending.saved.itemCount),
      );
      if (windowLimit < needed) {
        setWindowLimit(needed);
        return;
      }
      restoreScrollAnchor(box, pending.saved);
      lastHeightRef.current = box.scrollHeight;
      lastTopRef.current = box.scrollTop;
      pendingRestoreRef.current = null;
      if (box.clientHeight > 0 && isNearEnd(box.scrollTop, box.scrollHeight, box.clientHeight)) {
        pinned.current = true;
        onAwayChange(false);
        clearThreadScroll(sessionId);
      } else {
        pinned.current = false;
        onAwayChange(true);
      }
      return;
    }
    if (pinned.current) {
      if (!glideRef.current) pinToEnd(box);
      scrollRestoreRef.current = null;
      settle();
      return;
    }
    if (showTaskFirst && box.scrollTop === 0) {
      // Late transcript data can push the task above the fold after first paint.
      onAwayChange(!isNearEnd(0, box.scrollHeight, box.clientHeight));
    }
    if (scrollRestoreRef.current) {
      const delta = box.scrollHeight - scrollRestoreRef.current.height;
      if (delta > 0) box.scrollTop = scrollRestoreRef.current.top + delta;
      lastHeightRef.current = box.scrollHeight;
      lastTopRef.current = box.scrollTop;
      scrollRestoreRef.current = null;
    }
  }, [
    shown,
    opening,
    bottomInset,
    lead,
    scroller,
    pinned,
    sessionId,
    hasItems,
    items.length,
    windowLimit,
    lastUserItemId,
    showTaskFirst,
    endGlide,
    onAwayChange,
    pinToEnd,
    settle,
  ]);

  useEffect(() => {
    const box = scroller.current;
    if (!box) return;
    const previousAnchor = box.style.overflowAnchor;
    box.style.overflowAnchor = "none";
    const byHand = () => {
      handAtRef.current = nowMs();
      if (glideRef.current) endGlide();
    };
    const handEvents = ["wheel", "touchmove", "pointerdown", "keydown"] as const;
    for (const name of handEvents) box.addEventListener(name, byHand, { passive: true });
    const onScrollEnd = () => {
      if (!glideRef.current) return;
      endGlide();
      if (pinned.current) pinToEnd(box);
      onAwayChange(false);
      clearThreadScroll(sessionIdRef.current);
      settle();
    };
    box.addEventListener("scrollend", onScrollEnd);

    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      observer = new ResizeObserver(() => {
        if (box.clientHeight === 0 && box.scrollHeight === 0) return;
        if (pinned.current) {
          if (!glideRef.current) pinToEnd(box);
          return;
        }
        // Returning from a hidden view (display: none): restore the saved position
        // if the browser reset scrollTop to 0 when the container reappeared.
        if (!pendingRestoreRef.current && lastHeightRef.current === 0) {
          const saved = readThreadScroll(sessionIdRef.current);
          if (saved) restoreScrollAnchor(box, saved);
        }
        lastHeightRef.current = box.scrollHeight;
        lastTopRef.current = box.scrollTop;
      });
      observer.observe(box);
      const content = box.firstElementChild;
      if (content) observer.observe(content, { box: "border-box" });
    }
    return () => {
      observer?.disconnect();
      for (const name of handEvents) box.removeEventListener(name, byHand);
      box.removeEventListener("scrollend", onScrollEnd);
      box.style.overflowAnchor = previousAnchor;
      endGlide();
      cancelSettle();
    };
  }, [scroller, pinned, endGlide, cancelSettle, pinToEnd, onAwayChange, settle]);

  const deferThreshold = shown.length > 20 ? shown.length - OPENING_TAIL : 0;
  return { shown, hiddenCount, expandEarlier, revealIndex, deferThreshold, handleScroll, jumpToEnd };
}

export function ThreadTimelineShowEarlier({
  hiddenCount,
  onExpand,
}: {
  hiddenCount: number;
  onExpand: () => void;
}) {
  const t = useT();
  if (hiddenCount <= 0) return null;
  return (
    <div className="flex justify-center">
      <button
        type="button"
        data-testid="thread-timeline-show-earlier"
        onClick={onExpand}
        className="rounded-full border border-border bg-secondary/60 px-3 py-1 text-xs font-medium text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        {t("sidebar.show_more")} ({hiddenCount})
      </button>
    </div>
  );
}
