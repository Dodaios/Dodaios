/**
 * One request for every thread row's GitHub status and done gate.
 *
 * The thread list shows a pull request badge and a done-gate verdict per row,
 * and each row used to poll its own `/thread-status` and `/thread-done-gate`
 * every 15–20 s: twenty threads meant forty requests per interval, each one
 * reading git on the backend (ADR-0049, item 6). Rows now hand their question
 * to this module instead. Questions asked within {@link GATHER_MS} of each
 * other leave together as one `POST /thread-status/batch`, the same thread
 * asked twice is asked once, and every row gets exactly the answer its own
 * route would have given.
 *
 * The rows poll on a shared grid ({@link alignedDelay}) rather than with the
 * per-client jitter `connectBudget` recommends: jitter keeps many requests
 * apart, and here they are meant to meet, since together they are one
 * request. That one request still passes through the connection budget.
 *
 * A backend without the batch route (404 or 405) is asked per thread, on the
 * single routes, for the rest of the window's life.
 */
import { requestConnect } from "@/lib/connectBudget";

export const BATCH_ROUTE = "/api/agentic-ide/git/thread-status/batch";
/** How long the first question waits for others before the request leaves. */
export const GATHER_MS = 30;
/** Threads per request and kind; the backend refuses more. */
const MAX_IDS = 200;
const TIMEOUT_MS = 30_000;

/** What `/thread-status` answers, as the GitHub hook reads it. */
export interface ThreadStatusAnswer {
  panes: Record<string, unknown>;
  refreshing?: boolean;
  age?: number | null;
  waiting?: string[];
  failed?: boolean;
}

/** What `/thread-done-gate` answers. */
export interface ThreadDoneGateAnswer {
  panes?: unknown;
}

type Kind = "threads" | "done_gate";

interface Ask {
  kind: Kind;
  id: string;
  wait: number;
  resolve: (value: unknown) => void;
  reject: (reason: unknown) => void;
}

interface BatchAnswer {
  threads?: Record<string, ThreadStatusAnswer>;
  done_gate?: Record<string, ThreadDoneGateAnswer>;
  errors?: Partial<Record<Kind, Record<string, { status?: number; detail?: unknown }>>>;
}

let queue: Ask[] = [];
let gatherTimer: ReturnType<typeof setTimeout> | undefined;
let unsupported = false;

const aborted = () => new DOMException("The request was aborted.", "AbortError");

/**
 * Wait this long to land on the shared grid of `intervalMs`: the next grid
 * point at least half an interval away, so a row that just answered is not
 * asked again at once and every row polling on the same interval asks
 * together.
 */
export function alignedDelay(intervalMs: number, now: number = Date.now()): number {
  if (intervalMs <= 0) return 0;
  const earliest = now + intervalMs / 2;
  const point = Math.ceil(earliest / intervalMs) * intervalMs;
  return point - now;
}

/** A thread's GitHub status, as `/thread-status?instant=1[&wait=]` answers it. */
export function askThreadStatus(sessionId: string, wait = 0, signal?: AbortSignal): Promise<ThreadStatusAnswer> {
  return ask("threads", sessionId, wait, signal) as Promise<ThreadStatusAnswer>;
}

/** A thread's done-gate verdict, as `/thread-done-gate` answers it. */
export function askThreadDoneGate(sessionId: string, signal?: AbortSignal): Promise<ThreadDoneGateAnswer> {
  return ask("done_gate", sessionId, 0, signal) as Promise<ThreadDoneGateAnswer>;
}

function ask(kind: Kind, id: string, wait: number, signal?: AbortSignal): Promise<unknown> {
  if (signal?.aborted) return Promise.reject(aborted());
  return new Promise((resolve, reject) => {
    const item: Ask = { kind, id, wait, resolve, reject };
    // The row stops listening; the request for the others goes on.
    signal?.addEventListener("abort", () => {
      queue = queue.filter((queued) => queued !== item);
      reject(aborted());
    }, { once: true });
    queue.push(item);
    gatherTimer ??= setTimeout(flush, GATHER_MS);
  });
}

function flush(): void {
  gatherTimer = undefined;
  const asks = queue;
  queue = [];
  if (!asks.length) return;
  // A follow-up waits on the backend for a read to land; it must not hold up
  // the quick answers, so it travels in its own request.
  const quick = asks.filter((item) => item.wait <= 0);
  const waiting = asks.filter((item) => item.wait > 0);
  for (const group of [quick, waiting]) {
    for (const chunk of chunks(group)) {
      requestConnect(() => { void send(chunk); });
    }
  }
}

/** Split asks so no request names more than {@link MAX_IDS} threads of one kind. */
function chunks(asks: Ask[]): Ask[][] {
  const out: Ask[][] = [];
  let current: Ask[] = [];
  const ids = { threads: new Set<string>(), done_gate: new Set<string>() };
  for (const item of asks) {
    const seen = ids[item.kind];
    if (!seen.has(item.id) && seen.size >= MAX_IDS) {
      out.push(current);
      current = [];
      ids.threads.clear();
      ids.done_gate.clear();
    }
    ids[item.kind].add(item.id);
    current.push(item);
  }
  if (current.length) out.push(current);
  return out;
}

async function send(asks: Ask[]): Promise<void> {
  if (unsupported) {
    await Promise.all(asks.map(single));
    return;
  }
  const sessionIds = [...new Set(asks.filter((item) => item.kind === "threads").map((item) => item.id))];
  const gateIds = [...new Set(asks.filter((item) => item.kind === "done_gate").map((item) => item.id))];
  const wait = Math.max(0, ...asks.map((item) => item.wait));
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), TIMEOUT_MS);
  try {
    const response = await fetch(BATCH_ROUTE, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_ids: sessionIds, done_gate_ids: gateIds, ...(wait ? { wait } : {}) }),
      signal: controller.signal,
    });
    if (response.status === 404 || response.status === 405) {
      // An older backend: the single routes still answer.
      unsupported = true;
      await Promise.all(asks.map(single));
      return;
    }
    if (!response.ok) throw new Error(`Thread status could not be read (${response.status}).`);
    const data = await response.json() as BatchAnswer;
    for (const item of asks) {
      const answer = item.kind === "threads" ? data.threads?.[item.id] : data.done_gate?.[item.id];
      if (answer !== undefined) {
        item.resolve(answer);
      } else {
        const error = data.errors?.[item.kind]?.[item.id];
        item.reject(new Error(`Thread status could not be read (${error?.status ?? "no answer"}).`));
      }
    }
  } catch (error) {
    asks.forEach((item) => item.reject(error));
  } finally {
    clearTimeout(timeout);
  }
}

/** The same question on its own route, for a backend without the batch. */
async function single(item: Ask): Promise<void> {
  const query = new URLSearchParams({ session_id: item.id });
  if (item.kind === "threads") {
    query.set("instant", "1");
    if (item.wait > 0) query.set("wait", String(item.wait));
  }
  const route = item.kind === "threads" ? "thread-status" : "thread-done-gate";
  try {
    const response = await fetch(`/api/agentic-ide/git/${route}?${query}`);
    if (!response.ok) throw new Error(`Thread status could not be read (${response.status}).`);
    item.resolve(await response.json());
  } catch (error) {
    item.reject(error);
  }
}

/** Forget queued questions and whether the batch route exists; tests only. */
export function resetThreadStatusBatchForTests(): void {
  clearTimeout(gatherTimer);
  gatherTimer = undefined;
  queue = [];
  unsupported = false;
}
