import { useCallback, useSyncExternalStore } from "react";
import { isWindowPaused, subscribeWindowActivity } from "@/lib/windowActivity";
import type { PullRequestRef } from "@/store/idePullRequest";
import type { PullRequestState } from "./sidePanel/git/gitOverviewApi";

export interface PullRequestStateEntry {
  repo: string;
  number: number;
  state: PullRequestState;
  title: string;
  url: string;
  additions: number;
  deletions: number;
}

interface CachedEntry {
  entry: PullRequestStateEntry;
  fetchedAt: number;
}

const ENDPOINT = "/api/agentic-ide/git/github/review/states";
const MAX_CACHE = 400;
const BATCH_DEBOUNCE_MS = 50;
const POLL_MS = 20_000;
const MAX_BACKOFF_MS = 160_000;
const FRESH_LIVE_MS = 15_000;
const FRESH_CLOSED_MS = 60_000;
const FRESH_MERGED_MS = 300_000;

const VALID_STATES = new Set<PullRequestState>(["open", "draft", "queued", "merged", "closed"]);

export function prStateKey(ref: Pick<PullRequestRef, "repo" | "number">): string {
  return `${ref.repo.toLowerCase()}#${ref.number}`;
}

function freshnessMs(state: PullRequestState | undefined): number {
  if (state === "merged") return FRESH_MERGED_MS;
  if (state === "closed") return FRESH_CLOSED_MS;
  return FRESH_LIVE_MS;
}

function sameEntry(a: PullRequestStateEntry | undefined, b: PullRequestStateEntry): boolean {
  return !!a
    && a.state === b.state
    && a.title === b.title
    && a.url === b.url
    && a.additions === b.additions
    && a.deletions === b.deletions;
}

const cache = new Map<string, CachedEntry>();
const listeners = new Map<string, Set<() => void>>();
const activeRefs = new Map<string, PullRequestRef>();

let debounceTimer: ReturnType<typeof setTimeout> | undefined;
let pollTimer: ReturnType<typeof setTimeout> | undefined;
let inflight = false;
let pendingFlush = false;
let consecutiveFailures = 0;
let disconnected = false;
let windowHooksActive = false;
let unsubscribeActivity: (() => void) | null = null;

function notify(key: string): void {
  const subs = listeners.get(key);
  if (!subs) return;
  for (const listener of subs) listener();
}

function remember(entry: PullRequestStateEntry, now = Date.now()): void {
  const key = prStateKey(entry);
  const existing = cache.get(key);
  cache.delete(key);
  cache.set(key, { entry, fetchedAt: now });
  while (cache.size > MAX_CACHE) {
    const oldest = cache.keys().next().value;
    if (oldest === undefined) break;
    cache.delete(oldest);
  }
  if (!sameEntry(existing?.entry, entry)) {
    notify(key);
  }
}

/** Seed a known pull request state from another live source (thread status or PR tab). */
export function seedPullRequestState(entry: PullRequestStateEntry): void {
  if (!entry.repo || !entry.number || !VALID_STATES.has(entry.state)) return;
  remember(entry);
}

/** Seed multiple pull request states at once. */
export function seedPullRequestStates(entries: readonly PullRequestStateEntry[]): void {
  const now = Date.now();
  for (const entry of entries) {
    if (!entry.repo || !entry.number || !VALID_STATES.has(entry.state)) continue;
    remember(entry, now);
  }
}

/** Mark one pull request as stale so active inline badges refresh it immediately. */
export function invalidatePullRequestState(ref: PullRequestRef): void {
  const key = prStateKey(ref);
  const existing = cache.get(key);
  if (existing) {
    cache.set(key, { entry: existing.entry, fetchedAt: 0 });
  }
  if (activeRefs.has(key)) {
    disconnected = false;
    consecutiveFailures = 0;
    scheduleFlush();
  }
}

function isPaused(): boolean {
  return typeof document !== "undefined" && (document.hidden || isWindowPaused());
}

function hasLiveSubscribers(): boolean {
  for (const key of activeRefs.keys()) {
    const cached = cache.get(key);
    if (!cached || cached.entry.state !== "merged") return true;
  }
  return false;
}

function staleActiveRefs(now: number): PullRequestRef[] {
  const refs: PullRequestRef[] = [];
  for (const [key, ref] of activeRefs) {
    const cached = cache.get(key);
    if (!cached || now - cached.fetchedAt >= freshnessMs(cached.entry.state)) {
      refs.push(ref);
    }
  }
  return refs;
}

function stopTimers(): void {
  clearTimeout(debounceTimer);
  debounceTimer = undefined;
  clearTimeout(pollTimer);
  pollTimer = undefined;
}

function schedulePoll(): void {
  clearTimeout(pollTimer);
  pollTimer = undefined;
  if (activeRefs.size === 0 || disconnected || isPaused() || !hasLiveSubscribers()) return;
  const delay = consecutiveFailures > 0
    ? Math.min(MAX_BACKOFF_MS, POLL_MS * 2 ** Math.min(3, consecutiveFailures - 1))
    : POLL_MS;
  pollTimer = setTimeout(() => {
    pollTimer = undefined;
    void flush();
  }, delay);
}

function scheduleFlush(): void {
  if (activeRefs.size === 0 || disconnected || isPaused()) return;
  if (debounceTimer !== undefined) return;
  debounceTimer = setTimeout(() => {
    debounceTimer = undefined;
    void flush();
  }, BATCH_DEBOUNCE_MS);
}

async function flush(): Promise<void> {
  if (activeRefs.size === 0 || disconnected || isPaused()) return;
  if (inflight) {
    pendingFlush = true;
    return;
  }
  const now = Date.now();
  const refs = staleActiveRefs(now);
  if (refs.length === 0) {
    schedulePoll();
    return;
  }
  inflight = true;
  pendingFlush = false;
  try {
    // Batch in chunks of 50 (the backend cap).
    for (let offset = 0; offset < refs.length; offset += 50) {
      const chunk = refs.slice(offset, offset + 50);
      const response = await fetch(ENDPOINT, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prs: chunk }),
      });
      if (!response.ok) {
        consecutiveFailures += 1;
        break;
      }
      const data = await response.json() as {
        states?: Record<string, Partial<PullRequestStateEntry>>;
        connected?: boolean;
        error?: string;
      };
      if (data.connected === false) {
        disconnected = true;
        break;
      }
      if (data.error) {
        consecutiveFailures += 1;
        break;
      }
      consecutiveFailures = 0;
      const stampedAt = Date.now();
      const returned = data.states ?? {};
      for (const ref of chunk) {
        const key = prStateKey(ref);
        const raw = returned[key];
        if (raw && typeof raw.state === "string" && VALID_STATES.has(raw.state as PullRequestState)) {
          remember({
            repo: typeof raw.repo === "string" && raw.repo ? raw.repo : ref.repo,
            number: ref.number,
            state: raw.state as PullRequestState,
            title: typeof raw.title === "string" ? raw.title : "",
            url: typeof raw.url === "string" && raw.url ? raw.url : `https://github.com/${ref.repo}/pull/${ref.number}`,
            additions: typeof raw.additions === "number" ? raw.additions : 0,
            deletions: typeof raw.deletions === "number" ? raw.deletions : 0,
          }, stampedAt);
        }
      }
    }
  } catch {
    consecutiveFailures += 1;
  } finally {
    inflight = false;
    if (pendingFlush && activeRefs.size > 0 && !disconnected && !isPaused()) {
      pendingFlush = false;
      scheduleFlush();
    } else {
      schedulePoll();
    }
  }
}

function handleResume(): void {
  if (isPaused()) {
    stopTimers();
    return;
  }
  if (activeRefs.size === 0) return;
  disconnected = false;
  consecutiveFailures = 0;
  scheduleFlush();
}

function attachWindowHooks(): void {
  if (windowHooksActive || typeof window === "undefined" || typeof document === "undefined") return;
  windowHooksActive = true;
  document.addEventListener("visibilitychange", handleResume);
  window.addEventListener("online", handleResume);
  unsubscribeActivity = subscribeWindowActivity(handleResume);
}

function detachWindowHooks(): void {
  if (!windowHooksActive || typeof window === "undefined" || typeof document === "undefined") return;
  windowHooksActive = false;
  document.removeEventListener("visibilitychange", handleResume);
  window.removeEventListener("online", handleResume);
  unsubscribeActivity?.();
  unsubscribeActivity = null;
}

function subscribe(ref: PullRequestRef, listener: () => void): () => void {
  const key = prStateKey(ref);
  let subs = listeners.get(key);
  if (!subs) {
    subs = new Set();
    listeners.set(key, subs);
  }
  subs.add(listener);
  activeRefs.set(key, ref);
  attachWindowHooks();

  const cached = cache.get(key);
  const needsFetch = !cached || Date.now() - cached.fetchedAt >= freshnessMs(cached.entry.state);
  if (needsFetch) {
    scheduleFlush();
  } else {
    schedulePoll();
  }

  return () => {
    const current = listeners.get(key);
    if (!current) return;
    current.delete(listener);
    if (current.size === 0) {
      listeners.delete(key);
      activeRefs.delete(key);
    }
    if (activeRefs.size === 0) {
      stopTimers();
      detachWindowHooks();
    }
  };
}

/**
 * Live pull request state for any inline PR link in chat. Shares one batched
 * background read across all visible badges and updates retroactively whenever
 * the PR's state changes on GitHub or via the Pull Request side panel.
 */
export function usePullRequestState(ref: PullRequestRef | null): PullRequestStateEntry | null {
  const key = ref ? prStateKey(ref) : "";
  const repo = ref?.repo ?? "";
  const number = ref?.number ?? 0;
  const sub = useCallback(
    (listener: () => void) => (key ? subscribe({ repo, number }, listener) : () => {}),
    [key, repo, number],
  );
  const snap = useCallback(
    () => (key ? cache.get(key)?.entry ?? null : null),
    [key],
  );
  return useSyncExternalStore(sub, snap, () => null);
}

/** Reset cached pull request states and timers; tests only. */
export function resetPullRequestStatesForTests(): void {
  stopTimers();
  detachWindowHooks();
  cache.clear();
  listeners.clear();
  activeRefs.clear();
  inflight = false;
  pendingFlush = false;
  consecutiveFailures = 0;
  disconnected = false;
}
