import { startTransition, useCallback, useLayoutEffect, useState, type RefObject } from "react";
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
) {
  const [range, setWindow] = useState({ session, count: PAGE });
  const count = range.session === session ? range.count : PAGE;
  const pending = rows.length > LARGE && count < rows.length;
  const showAll = useCallback(() => {
    if (pending) flushSync(() => setWindow({ session, count: Infinity }));
  }, [pending, session]);

  useLayoutEffect(() => {
    if (!rows.length || opening || count === Infinity) return;
    if (!pending) {
      // A conversation growing live should never lose its first rows.
      setWindow({ session, count: Infinity });
      return;
    }
    const node = column.current;
    node?.addEventListener("complete-chat-history", showAll);
    const frame = requestAnimationFrame(() => startTransition(() => {
      setWindow((before) => before.session === session && before.count === Infinity
        ? before : { session, count: count + PAGE });
    }));
    return () => {
      cancelAnimationFrame(frame);
      node?.removeEventListener("complete-chat-history", showAll);
    };
  }, [column, count, opening, pending, rows.length, session, showAll]);

  return { shown: pending ? rows.slice(-count) : rows, pending, showAll };
}
