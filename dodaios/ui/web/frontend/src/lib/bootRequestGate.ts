/**
 * First-screen requests go first.
 *
 * The shell and the home view send about fifty `/api/*` reads in the first
 * second after the gate opens (measured 2026-12-15: 46 to 53 within one second
 * of the shell, 65 in eight seconds, ten of them the same read sent twice or
 * three times by different components). Chromium gives one origin six
 * HTTP/1.1 connections and serves them in the order they were asked, so the
 * conversation, the thread list and the workspace wait behind pets, the
 * marketplace identity and the keybindings. The backend answers them all at
 * once too, on one machine that is also starting engines.
 *
 * For the first seconds of a window this gate therefore sits in front of
 * `fetch`:
 *
 * - A read the first screen is drawn from leaves at once.
 * - Every other read waits its turn: two at a time while a first-screen read
 *   is in flight, six once none is.
 * - A read that is already in flight is not sent a second time. Each asker
 *   gets its own copy of the one answer.
 *
 * Writes, requests for other origins, and requests made with a `Request`
 * object or with their own headers pass through untouched. After the window
 * closes, or at the person's first click or key press if that comes sooner,
 * everything waiting is released and `fetch` is the browser's again.
 *
 * - A read the first-screen snapshot holds is answered from it, not sent
 *   (bootSnapshot.ts, ADR-0049 item 8).
 *
 * `bootSettled()` (bootStagger.ts) stays what it is: the four lookups that can
 * wait four seconds wait there, by their own choice. This gate orders what
 * nobody marked.
 */

import { installBootSnapshot, prefetchBootstrap, type BootSnapshot } from "./bootSnapshot";

const BOOT_WINDOW_MS = 6_000;
const SLOTS_WHILE_FIRST_SCREEN_LOADS = 2;
const SLOTS_AFTERWARDS = 6;

/** Reads the first screen is drawn from: the gate, the shell, the conversation, the thread list. */
const FIRST_SCREEN: readonly RegExp[] = [
  /^\/api\/config$/,
  /^\/api\/health$/,
  /^\/api\/ui\//,
  /^\/api\/settings\/(appearance|assistant-name|voice-mode)$/,
  /^\/api\/brain\/status$/,
  /^\/api\/voice\//,
  /^\/api\/onboarding\//,
  /^\/api\/window\//,
  /^\/api\/jarvis-agent\/status$/,
  // Not the per-thread GitHub badges: the sidebar asks for one per row (100
  // in a measured start), and counted as first-screen reads they kept every
  // other read at two at a time for as long as they came.
  /^\/api\/agentic-ide\/(?!git\/)/,
  /^\/api\/team-threads$/,
  /^\/api\/agent-chat\/(lead|voice-chat|catalog|sessions|thread-groups|attention)(\/focus)?$/,
  /^\/api\/agent-chat\/sessions\/[^/]+$/,
];

type Fetch = typeof fetch;

type Waiter = { resolve: (response: Response) => void; reject: (reason: unknown) => void };

export type BootRequestGate = {
  /** The gated `fetch`. */
  fetch: Fetch;
  /** Release everything waiting and stop gating; later calls go straight through. */
  close: () => void;
  /** For tests: how many reads are waiting for a turn. */
  waiting: () => number;
};

export function isFirstScreenRead(pathname: string): boolean {
  return FIRST_SCREEN.some((pattern) => pattern.test(pathname));
}

/** The path and query of a same-origin `/api/` URL given as a string, else null. */
function apiTarget(input: RequestInfo | URL, origin: string): { key: string; pathname: string } | null {
  if (typeof input !== "string" && !(input instanceof URL)) return null;
  let url: URL;
  try {
    url = new URL(String(input), origin);
  } catch {
    return null;
  }
  if (url.origin !== origin || !url.pathname.startsWith("/api/")) return null;
  return { key: url.pathname + url.search, pathname: url.pathname };
}

function abortReason(signal: AbortSignal): unknown {
  return signal.reason ?? new DOMException("The operation was aborted.", "AbortError");
}

/** The shared answer for one asker, ended early for that asker alone when its own signal fires. */
function forAsker(answer: Promise<Response>, signal: AbortSignal | null | undefined): Promise<Response> {
  if (!signal) return answer;
  if (signal.aborted) return Promise.reject(abortReason(signal));
  return new Promise<Response>((resolve, reject) => {
    const onAbort = () => reject(abortReason(signal));
    signal.addEventListener("abort", onAbort, { once: true });
    answer.then(
      (response) => {
        signal.removeEventListener("abort", onAbort);
        resolve(response);
      },
      (reason: unknown) => {
        signal.removeEventListener("abort", onAbort);
        reject(reason);
      },
    );
  });
}

export function createBootRequestGate(
  native: Fetch,
  origin: string,
  snapshot: BootSnapshot | null = null,
): BootRequestGate {
  let open = true;
  let firstScreenInFlight = 0;
  let othersInFlight = 0;
  const queue: (() => void)[] = [];
  const inFlight = new Map<string, Waiter[]>();

  const pump = () => {
    const slots = open ? (firstScreenInFlight > 0 ? SLOTS_WHILE_FIRST_SCREEN_LOADS : SLOTS_AFTERWARDS) : Infinity;
    while (queue.length > 0 && othersInFlight < slots) {
      othersInFlight += 1;
      queue.shift()!();
    }
  };

  const send = (key: string, url: string, init: RequestInit, first: boolean) => {
    const settle = (deliver: (waiters: Waiter[]) => void) => {
      const waiters = inFlight.get(key) ?? [];
      inFlight.delete(key);
      if (first) firstScreenInFlight -= 1;
      else othersInFlight -= 1;
      deliver(waiters);
      pump();
    };
    native(url, init).then(
      (response) =>
        settle((waiters) => {
          // Copies are made before anyone reads, and only as many as there are
          // askers, so no unread copy holds a body in memory.
          const copies = waiters.map((_, index) => (index === 0 ? response : response.clone()));
          waiters.forEach((waiter, index) => waiter.resolve(copies[index]));
        }),
      (reason: unknown) => settle((waiters) => waiters.forEach((waiter) => waiter.reject(reason))),
    );
  };

  const gated: Fetch = (input, init) => {
    if (!open) return native(input, init);
    const method = (init?.method ?? "GET").toUpperCase();
    const target = method === "GET" && !init?.headers && !init?.body ? apiTarget(input, origin) : null;
    if (!target) return native(input, init);
    if (snapshot?.covers(target.key)) {
      // Answered by the first-screen snapshot when it holds this read; sent
      // through the gate as usual when it does not (bootSnapshot.ts).
      const copy = snapshot.answer(target.key).then((answer) => answer ?? network(input, init, target));
      return forAsker(copy, init?.signal);
    }
    return network(input, init, target);
  };

  const network = (
    input: RequestInfo | URL,
    init: RequestInit | undefined,
    target: { key: string; pathname: string },
  ): Promise<Response> => {
    if (!open) return native(input, init);
    const key = `${init?.cache ?? ""}|${init?.credentials ?? ""}|${target.key}`;
    const { signal, ...rest } = init ?? {};
    const answer = new Promise<Response>((resolve, reject) => {
      const waiters = inFlight.get(key);
      if (waiters) {
        waiters.push({ resolve, reject });
        return;
      }
      inFlight.set(key, [{ resolve, reject }]);
      // The selected conversation and its visible launches must not queue
      // behind unrelated boot reads. Keep the full history scan in the queue.
      const focusedChild = /^\/api\/agent-chat\/sessions\/[^/]+\/subagents$/.test(target.pathname)
        && /[?&](thread_id|known)=[^&]+/.test(target.key);
      const first = focusedChild || isFirstScreenRead(target.pathname);
      if (first) {
        firstScreenInFlight += 1;
        send(key, String(input), rest, true);
      } else {
        queue.push(() => send(key, String(input), rest, false));
        pump();
      }
    });
    return forAsker(answer, signal);
  };

  return {
    fetch: gated,
    close: () => {
      open = false;
      pump();
    },
    waiting: () => queue.length,
  };
}

/**
 * Gate this window's `fetch` for its first seconds. Returns the function that
 * ends the gate early; it also ends by itself.
 */
export function installBootRequestGate(target: Window & typeof globalThis = window): () => void {
  const native = target.fetch.bind(target);
  // The shell's bootstrap leaves first, ahead of the snapshot and every read.
  prefetchBootstrap(native);
  const gate = createBootRequestGate(native, target.location.origin, installBootSnapshot(native));
  const gated: Fetch = (input, init) => gate.fetch(input, init);
  target.fetch = gated;
  let ended = false;
  const end = () => {
    if (ended) return;
    ended = true;
    gate.close();
    // Someone else may have wrapped fetch meanwhile; theirs then stays, and
    // the closed gate under it passes everything through.
    if (target.fetch === gated) target.fetch = native;
  };
  target.setTimeout(end, BOOT_WINDOW_MS);
  // The person has started to use the window. What their click asks for must
  // not wait its turn behind reads for views nobody is looking at: measured
  // 2026-12-15, Settings pressed 1.5 s after the page loaded showed its
  // content after 2.9 s with the gate and after 1.4 s without it.
  for (const kind of ["pointerdown", "keydown"] as const) {
    target.addEventListener?.(kind, end, { capture: true, once: true, passive: true });
  }
  return end;
}
