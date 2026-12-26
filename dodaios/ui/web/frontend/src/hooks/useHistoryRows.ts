import { startTransition, useCallback, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { flushSync } from "react-dom";

const PAGE = 20;
const LARGE = 60;
/** This close to the first mounted row, the page before it is mounted. */
const NEAR_TOP = 220;

/** Paint the latest messages first, then prepend history in interruptible batches.
 * The underlying conversation, unread counters and reply identities stay complete.
 *
 * `autoPrepend` mounts the whole history, a page per frame. For a long
 * conversation that is seconds of main-thread work at every start (150 turns:
 * 41,824 DOM nodes, 3.4 s on a fast processor and 15 to 27 s on a busy one,
 * measured 2026-12-15), so the views that open at the end pass `false`: a page
 * is mounted when the reader comes near the first mounted row, and a jump or
 * a selection still mounts everything at once (`showAll`). */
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
      const loadMore = () => {
        if (loadingMore) return;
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
      const onScroll = () => {
        if (viewport.scrollTop <= NEAR_TOP) loadMore();
      };
      viewport.addEventListener("scroll", onScroll, { passive: true });
      // A page of short messages can be lower than the window. Nothing can be
      // scrolled then, so the reader could never reach the top to ask for more.
      const frame = requestAnimationFrame(() => {
        if (viewport.clientHeight > 0 && viewport.scrollHeight <= viewport.clientHeight + NEAR_TOP) loadMore();
      });
      return () => {
        cancelAnimationFrame(frame);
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
