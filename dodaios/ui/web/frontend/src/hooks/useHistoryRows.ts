import { startTransition, useCallback, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { flushSync } from "react-dom";

const PAGE = 20;
const LARGE = 60;

/** Paint the latest messages first, then prepend history in interruptible batches.
 * The underlying conversation, unread counters and reply identities stay complete. */
export function useHistoryRows<T>(
  rows: T[],
  session: string | null,
  opening: boolean,
  column: RefObject<HTMLDivElement | null>,
  atEnd: boolean,
  autoPrepend = true,
) {
  const anchor = useRef<{ row: Element; offset: number } | null>(null);
  const [range, setWindow] = useState({ session, count: PAGE });
  const count = range.session === session ? range.count : PAGE;
  const pending = rows.length > LARGE && count < rows.length;
  const showAll = useCallback(() => {
    if (pending) flushSync(() => setWindow({ session, count: Infinity }));
  }, [pending, session]);

  useLayoutEffect(() => {
    // The follow hook disables native overflow anchoring. When the reader has
    // left the end, keep the same row at its current position during prepends.
    const node = column.current;
    const saved = anchor.current;
    anchor.current = null;
    if (!atEnd && saved && node?.contains(saved.row)) {
      const viewport = node.closest<HTMLElement>("[data-radix-scroll-area-viewport]");
      if (viewport) {
        const offset = saved.row.getBoundingClientRect().top - node.getBoundingClientRect().top;
        viewport.scrollTop += offset - saved.offset;
      }
    }
    if (!rows.length || opening || count === Infinity) return;
    if (!pending) {
      // A conversation growing live should never lose its first rows.
      setWindow({ session, count: Infinity });
      return;
    }
    node?.addEventListener("complete-chat-history", showAll);
    if (!autoPrepend) {
      // Compact overlays keep only the latest window mounted until the reader
      // actually scrolls near the top, avoiding back-to-back rAF mount storms.
      const viewport = node?.closest<HTMLElement>("[data-radix-scroll-area-viewport]");
      if (!viewport) {
        return () => {
          node?.removeEventListener("complete-chat-history", showAll);
        };
      }
      let loadingMore = false;
      const onScroll = () => {
        if (loadingMore || viewport.scrollTop > 220) return;
        loadingMore = true;
        const row = node?.firstElementChild;
        if (node && row) {
          anchor.current = { row, offset: row.getBoundingClientRect().top - node.getBoundingClientRect().top };
        }
        startTransition(() => {
          setWindow((before) => before.session === session && before.count === Infinity
            ? before : { session, count: count + PAGE });
        });
      };
      viewport.addEventListener("scroll", onScroll, { passive: true });
      return () => {
        viewport.removeEventListener("scroll", onScroll);
        node?.removeEventListener("complete-chat-history", showAll);
      };
    }
    const frame = requestAnimationFrame(() => {
      const row = node?.firstElementChild;
      if (!atEnd && node && row) {
        anchor.current = { row, offset: row.getBoundingClientRect().top - node.getBoundingClientRect().top };
      }
      startTransition(() => {
        setWindow((before) => before.session === session && before.count === Infinity
          ? before : { session, count: count + PAGE });
      });
    });
    return () => {
      cancelAnimationFrame(frame);
      node?.removeEventListener("complete-chat-history", showAll);
    };
  }, [atEnd, autoPrepend, column, count, opening, pending, rows.length, session, showAll]);

  return { shown: pending ? rows.slice(-count) : rows, pending, showAll };
}
