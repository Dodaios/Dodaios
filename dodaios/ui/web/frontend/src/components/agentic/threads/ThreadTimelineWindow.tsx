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

/**
 * Progressive tail window + smooth reveal + scroll-pin restoration for long
 * coding-agent timelines. Newly opened threads paint their newest items first,
 * then reveal the bounded tail window and expand earlier turns on scroll-up
 * without jumping the reader's scroll position.
 */
export function useThreadTimelineWindow<T>({
  items,
  sessionId,
  scroller,
  pinned,
  bottomInset,
  lead,
  onResetAway,
}: {
  items: readonly T[];
  sessionId: string | null;
  scroller: RefObject<HTMLDivElement | null>;
  pinned: MutableRefObject<boolean>;
  bottomInset: number;
  lead?: ReactNode;
  onResetAway: () => void;
}) {
  const [settled, setSettled] = useState<string | null | typeof OPENING>(OPENING);
  const [windowLimit, setWindowLimit] = useState(THREAD_INITIAL_WINDOW);
  const scrollRestoreRef = useRef<{ height: number; top: number } | null>(null);
  const fresh = settled !== sessionId;
  const hasItems = items.length > 0;
  const trimmed = fresh && items.length > OPENING_TAIL;
  const hiddenCount =
    !trimmed && items.length > THREAD_WINDOW_THRESHOLD && items.length > windowLimit
      ? items.length - windowLimit
      : 0;
  const shown = useMemo(
    () => (trimmed ? items.slice(-OPENING_TAIL) : hiddenCount > 0 ? items.slice(hiddenCount) : items),
    [trimmed, hiddenCount, items],
  );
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

  useLayoutEffect(() => {
    pinned.current = true;
    scrollRestoreRef.current = null;
    onResetAway();
    setWindowLimit(THREAD_INITIAL_WINDOW);
    if (scroller.current) scroller.current.scrollTop = scroller.current.scrollHeight;
  }, [sessionId, scroller, pinned, onResetAway]);

  const revealed = useRef<string | null | typeof OPENING>(OPENING);
  const revealAnim = useRef<Animation | null>(null);
  useLayoutEffect(() => {
    if (!hasItems || revealed.current === sessionId) return;
    revealed.current = sessionId;
    revealAnim.current?.cancel();
    revealAnim.current = null;
    const content = scroller.current?.firstElementChild;
    if (
      !content ||
      typeof content.animate !== "function" ||
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches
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
  }, [sessionId, hasItems, scroller]);

  useEffect(() => {
    if (!fresh || !hasItems) return;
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
  }, [fresh, trimmed, sessionId, hasItems]);

  useLayoutEffect(() => {
    const box = scroller.current;
    if (!box) return;
    if (pinned.current) {
      box.scrollTop = box.scrollHeight;
      scrollRestoreRef.current = null;
      return;
    }
    if (scrollRestoreRef.current) {
      const delta = box.scrollHeight - scrollRestoreRef.current.height;
      if (delta > 0) box.scrollTop = scrollRestoreRef.current.top + delta;
      scrollRestoreRef.current = null;
    }
  }, [shown, bottomInset, lead, scroller, pinned]);

  useEffect(() => {
    const box = scroller.current;
    if (!box || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      if (pinned.current) box.scrollTop = box.scrollHeight;
    });
    const content = box.firstElementChild;
    if (content) observer.observe(content);
    return () => observer.disconnect();
  }, [scroller, pinned]);

  const deferThreshold = shown.length > 20 ? shown.length - OPENING_TAIL : 0;
  return { shown, hiddenCount, expandEarlier, revealIndex, deferThreshold };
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
