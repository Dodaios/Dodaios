import { useEffect, useRef } from "react";
import { useEventStore } from "@/store/events";

/**
 * Poll slowly while the WebSocket is live, at the old cadence while it is not.
 *
 * Several views kept themselves current by polling every 4 to 10 seconds, also
 * while the window's socket was connected (ADR-0049, item 7). With twenty
 * agents those reads were a steady load on the one process that also answers
 * clicks. Now the backend says when a view's data changed
 * (`UiViewInvalidated`, delivered here as `VIEW_INVALIDATED_EVENT` with a
 * topic), and the view reads once. The poll stays as the fallback:
 *
 * - socket live: at most one read per `SOCKET_FALLBACK_POLL_MS`, plus one per
 *   notice (several notices close together become one read);
 * - socket down: the view's own cadence, exactly as before;
 * - socket back: one read at once, because nothing replays what it missed.
 */
export const SOCKET_FALLBACK_POLL_MS = 30_000;

/** The window event `useWebSocket` raises for `UiViewInvalidated`. */
export const VIEW_INVALIDATED_EVENT = "jarvis:view-invalidated";

/** What the Agentic-IDE view re-reads on: grid or tree notices, a workspace changed elsewhere. */
export const IDE_VIEW_TOPICS = ["ide_state", "ide_projects"] as const;
export const IDE_VIEW_EVENTS = ["jarvis:agentic-ide-changed"] as const;

/** Notices and other triggers closer together than this become one read. */
export const TRIGGER_COALESCE_MS = 250;

export interface ViewInvalidation {
  topic: string;
  key: string;
}

/** The notice's detail, or null for a malformed one. */
export function readViewInvalidation(detail: unknown): ViewInvalidation | null {
  if (!detail || typeof detail !== "object") return null;
  const value = detail as { topic?: unknown; key?: unknown };
  if (typeof value.topic !== "string" || !value.topic) return null;
  return { topic: value.topic, key: typeof value.key === "string" ? value.key : "" };
}

/**
 * Is a fallback read due at this tick? Ticks come every `fastMs`; with the
 * socket down every tick reads, with it live only once the slow interval has
 * passed since the last read (whatever caused that read).
 */
export function isPollDue(lastReadAt: number, now: number, fastMs: number, socketLive: boolean): boolean {
  // A view that already polls this slowly keeps its own cadence.
  if (!socketLive || fastMs >= SOCKET_FALLBACK_POLL_MS) return true;
  // Half a tick of slack, so a read lands on the tick nearest the interval
  // instead of one tick after it.
  return now - lastReadAt >= SOCKET_FALLBACK_POLL_MS - fastMs / 2;
}

export interface SocketAwarePollOptions {
  /** The view's own cadence, used while the socket is down. */
  fastMs: number;
  /** False holds no timer and no listener (a hidden view). */
  enabled?: boolean;
  /** `UiViewInvalidated` topics that mean "read again". */
  topics?: readonly string[];
  /** Other window events that mean "read again". */
  events?: readonly string[];
  /** Read once when enabled (default true). */
  immediate?: boolean;
}

/**
 * Run `read` on the schedule described above. Returns a function that reads
 * now, for callers with triggers of their own (an explicit refresh, the window
 * coming back from a pause).
 *
 * A read never overlaps itself: a request during a read runs one more read
 * after it, so a change that lands mid-read is not lost.
 */
export function useSocketAwarePoll(
  read: () => unknown,
  { fastMs, enabled = true, topics = [], events = [], immediate = true }: SocketAwarePollOptions,
): () => void {
  const readRef = useRef(read);
  readRef.current = read;
  // Read through a selector (not `getState`), so a test double of the store
  // that only answers selectors still works: no `connected` reads as "down",
  // which is the old cadence.
  const connected = useEventStore((state) => state.connected) === true;
  const connectedRef = useRef(connected);
  connectedRef.current = connected;
  const runRef = useRef<() => void>(() => undefined);
  const triggerRef = useRef<() => void>(() => undefined);
  const topicsKey = topics.join("\u0000");
  const eventsKey = events.join("\u0000");

  useEffect(() => {
    if (!enabled) {
      runRef.current = () => undefined;
      triggerRef.current = () => undefined;
      return undefined;
    }
    let gone = false;
    let inFlight = false;
    let again = false;
    // Counted from now: a view that does not read at once waits a full interval.
    let lastReadAt = Date.now();
    let pendingTrigger: number | null = null;

    const run = () => {
      if (gone) return;
      if (inFlight) {
        again = true;
        return;
      }
      inFlight = true;
      lastReadAt = Date.now();
      let result: unknown;
      try {
        // Called right here, not a tick later: a view's first read leaves at once.
        result = readRef.current();
      } catch (error) {
        result = Promise.reject(error);
      }
      Promise.resolve(result)
        .catch((error: unknown) => console.warn("View refresh failed:", error))
        .finally(() => {
          inFlight = false;
          if (again) {
            again = false;
            run();
          }
        });
    };
    const trigger = () => {
      if (gone || pendingTrigger !== null) return;
      pendingTrigger = window.setTimeout(() => {
        pendingTrigger = null;
        run();
      }, TRIGGER_COALESCE_MS);
    };
    runRef.current = run;
    triggerRef.current = trigger;

    if (immediate) run();
    const timer = window.setInterval(() => {
      if (isPollDue(lastReadAt, Date.now(), fastMs, connectedRef.current)) run();
    }, fastMs);
    const wanted = new Set(topicsKey ? topicsKey.split("\u0000") : []);
    const onInvalidated = (event: Event) => {
      const notice = readViewInvalidation((event as CustomEvent).detail);
      if (notice && wanted.has(notice.topic)) trigger();
    };
    if (wanted.size > 0) window.addEventListener(VIEW_INVALIDATED_EVENT, onInvalidated);
    const extra = eventsKey ? eventsKey.split("\u0000") : [];
    for (const name of extra) window.addEventListener(name, trigger);
    return () => {
      gone = true;
      runRef.current = () => undefined;
      triggerRef.current = () => undefined;
      window.clearInterval(timer);
      if (pendingTrigger !== null) window.clearTimeout(pendingTrigger);
      if (wanted.size > 0) window.removeEventListener(VIEW_INVALIDATED_EVENT, onInvalidated);
      for (const name of extra) window.removeEventListener(name, trigger);
    };
  }, [enabled, fastMs, immediate, topicsKey, eventsKey]);

  // Back from a dropped socket: whatever changed meanwhile was never said.
  const wasConnected = useRef(connected);
  useEffect(() => {
    const reconnected = connected && !wasConnected.current;
    wasConnected.current = connected;
    if (reconnected) triggerRef.current();
  }, [connected]);

  const stable = useRef(() => runRef.current());
  return stable.current;
}
