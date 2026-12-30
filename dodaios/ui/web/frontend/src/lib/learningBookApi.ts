/**
 * Typed client for the learning book (dodaios/ui/web/learning_book_routes.py).
 *
 * One read: `GET /api/learning-book`. The shapes mirror `build()` in
 * dodaios/learning_book/book.py, pinned by tests/unit/learning_book/; the
 * backend stays the authority. The book itself changes nothing: an entry and a
 * loop each name the loop's own route for their button, and `runAction` calls
 * that route. Errors arrive as `{detail: "..."}` and are rethrown with the HTTP
 * status.
 *
 * `normalizeBook` fills what an answer leaves out, so a backend that is older
 * or younger than this page never takes the page down.
 */
import type { SectionId } from "@/store/events";

export const LOOPS = ["memory", "folio", "self_build", "self_improvement"] as const;
export type LoopName = (typeof LOOPS)[number];

export const TRACKS = ["learned", "changed"] as const;
export type Track = (typeof TRACKS)[number];

export type EntryState = "on_trial" | "in_effect" | "taken_back" | "archived" | "locked";
export type LoopState = "running" | "paused" | "stopped" | "unreadable";

/** A loop's own route, as the page calls it. */
export interface BookAction {
  method: string;
  path: string;
  body: Record<string, unknown> | null;
}

/** The lock route of a change; `locked` says which way the button goes. */
export interface LockAction extends BookAction {
  locked: boolean;
}

export interface LoopHead {
  loop: LoopName | string;
  /** The section of the app that shows the loop in full. */
  section: SectionId | string;
  /** False when the loop is not running or could not be read: its entries are missing. */
  readable: boolean;
  state: LoopState | string;
  /** Why it is in that state, as a word the page has a sentence for; "" for none. */
  reason: string;
  /** The loop's own one button; null where the loop has none. */
  control: BookAction | null;
  entries: number;
}

export interface BookEntry {
  id: string;
  loop: LoopName | string;
  track: Track;
  /** memory, note, lesson, check, parameter, coding_policy, folio_policy, skill, routine, agent, code, … */
  kind: string;
  /** One sentence in the loop's own words; "" when the page words it from `facts`. */
  what: string;
  source: {
    loop: string;
    section: SectionId | string;
    /** The id the loop knows it by. */
    ref: string;
    /** What it rests on, in the loop's or the person's own words. */
    evidence: string;
    /** How many requests or tasks it rests on; null when the loop keeps no count. */
    count: number | null;
  };
  /** What it was expected to do, as facts the page words; null when nothing was stated. */
  expected: ({ kind: string } & Record<string, unknown>) | null;
  /** What was seen so far, in counts; `measured` false means "not measured". */
  observed: { measured: boolean; kind?: string } & Record<string, unknown>;
  /** When it was learned or went into effect; an entry that ends keeps it (its row shows `newsMs`). */
  at_ms: number;
  state: EntryState | string;
  /** When an entry that is no longer in effect ended; null in effect, or where the loop keeps no time. */
  ended_ms: number | null;
  /** Who ended it, where the loop says: "assistant", "person", or "". */
  ended_by: string;
  actions: { take_back: BookAction | null; lock: LockAction | null };
  /** The loop's own row, for wording. */
  facts: Record<string, unknown>;
}

export interface TrackPage {
  entries: BookEntry[];
  total: number;
  /** Pass it as `before_ms` for the next page back in time; null at the end. */
  next_before_ms: number | null;
}

export interface LearningBook {
  now_ms: number;
  page_size: number;
  loops: LoopHead[];
  unreadable: string[];
  /** What is newer than the person's last look; null on a first look. */
  since: { since_ms: number; learned: number; changed: number } | null;
  learned: TrackPage | null;
  changed: TrackPage | null;
}

export class LearningBookApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "LearningBookApiError";
  }
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: init?.body ? { "Content-Type": "application/json", ...init.headers } : init?.headers,
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === "string" && body.detail.trim()) detail = body.detail;
    } catch {
      /* not JSON: the status line is all there is to say */
    }
    throw new LearningBookApiError(detail, res.status);
  }
  const body = await res.text();
  return (body ? JSON.parse(body) : null) as T;
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

function count(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

function words(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function action(value: unknown): BookAction | null {
  const found = record(value);
  if (typeof found.path !== "string" || !found.path.startsWith("/api/")) return null;
  const body = found.body === null || found.body === undefined ? null : record(found.body);
  return { method: words(found.method) || "POST", path: found.path, body };
}

function entry(value: unknown, track: Track): BookEntry | null {
  const row = record(value);
  if (typeof row.id !== "string" || !row.id) return null;
  const source = record(row.source);
  const actions = record(row.actions);
  const lock = action(actions.lock);
  const expected = record(row.expected);
  return {
    id: row.id,
    loop: words(row.loop),
    track,
    kind: words(row.kind),
    what: words(row.what),
    source: {
      loop: words(source.loop) || words(row.loop),
      section: words(source.section),
      ref: words(source.ref),
      evidence: words(source.evidence),
      count: typeof source.count === "number" ? source.count : null,
    },
    expected: typeof expected.kind === "string" ? (expected as BookEntry["expected"]) : null,
    observed: { ...record(row.observed), measured: record(row.observed).measured === true },
    at_ms: count(row.at_ms),
    state: words(row.state) || "in_effect",
    ended_ms: count(row.ended_ms) > 0 ? count(row.ended_ms) : null,
    ended_by: words(row.ended_by),
    actions: {
      take_back: action(actions.take_back),
      lock: lock ? { ...lock, locked: record(actions.lock).locked === true } : null,
    },
    facts: record(row.facts),
  };
}

function page(value: unknown, track: Track): TrackPage | null {
  if (value === null || value === undefined) return null;
  const found = record(value);
  const entries = (Array.isArray(found.entries) ? found.entries : [])
    .map((row) => entry(row, track))
    .filter((row): row is BookEntry => row !== null);
  return {
    entries,
    total: Math.max(count(found.total), entries.length),
    next_before_ms: typeof found.next_before_ms === "number" ? found.next_before_ms : null,
  };
}

/** The answer with every field the page reads in place. */
export function normalizeBook(value: unknown): LearningBook {
  const raw = record(value);
  const since = raw.since === null || raw.since === undefined ? null : record(raw.since);
  return {
    now_ms: count(raw.now_ms) || Date.now(),
    page_size: count(raw.page_size) || 20,
    loops: (Array.isArray(raw.loops) ? raw.loops : []).map((value) => {
      const head = record(value);
      return {
        loop: words(head.loop),
        section: words(head.section),
        readable: head.readable !== false,
        state: words(head.state) || "unreadable",
        reason: words(head.reason),
        control: action(head.control),
        entries: count(head.entries),
      };
    }),
    unreadable: (Array.isArray(raw.unreadable) ? raw.unreadable : []).filter(
      (name): name is string => typeof name === "string",
    ),
    since: since
      ? { since_ms: count(since.since_ms), learned: count(since.learned), changed: count(since.changed) }
      : null,
    learned: page(raw.learned, "learned"),
    changed: page(raw.changed, "changed"),
  };
}

export interface BookQuery {
  /** When the person last opened the page; the head counts what is newer. */
  sinceMs?: number | null;
  /** Page back in time from here. */
  beforeMs?: number | null;
  track?: Track;
  /** Only this loop's entries (the heads still name all four); null for every loop. */
  loop?: string | null;
}

/**
 * When an entry last changed: when it began, or when it ended if that came later
 * (book.py `news_ms`). It is the time a row shows, and the lists are ordered and
 * paged by it, so they read newest first by the times they show.
 */
export function newsMs(entry: BookEntry): number {
  return Math.max(entry.at_ms, entry.ended_ms ?? 0);
}

/** New since the person's last look: it began or ended after it. */
export function isNewSince(entry: BookEntry, lastLook: number | null): boolean {
  return lastLook !== null && newsMs(entry) > lastLook;
}

/** The backend's order: newest first by the time a row shows, then by id (dodaios/learning_book/book.py). */
function newestFirst(a: BookEntry, b: BookEntry): number {
  return newsMs(b) - newsMs(a) || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0);
}

/**
 * The pages of one track as one list, in the order the backend pages in, each
 * entry once. Pages are read at different moments: an entry that moved between
 * two of them while the loops changed must still show only once.
 */
export function joinPages(pages: (TrackPage | null | undefined)[]): BookEntry[] {
  const seen = new Set<string>();
  const out: BookEntry[] = [];
  for (const page of pages) {
    for (const row of page?.entries ?? []) {
      if (seen.has(row.id)) continue;
      seen.add(row.id);
      out.push(row);
    }
  }
  return out.sort(newestFirst);
}

export const learningBookApi = {
  async read(query: BookQuery = {}, signal?: AbortSignal): Promise<LearningBook> {
    const params = new URLSearchParams();
    if (typeof query.sinceMs === "number") params.set("since_ms", String(Math.max(0, Math.round(query.sinceMs))));
    if (typeof query.beforeMs === "number") params.set("before_ms", String(Math.max(0, Math.round(query.beforeMs))));
    if (query.track) params.set("track", query.track);
    if (query.loop) params.set("loop", query.loop);
    const suffix = params.toString();
    return normalizeBook(await call<unknown>(`/api/learning-book${suffix ? `?${suffix}` : ""}`, { signal }));
  },

  /** Call a loop's own route: take back, lock, unlock, or the loop's one button. */
  runAction(what: BookAction): Promise<unknown> {
    return call<unknown>(what.path, { method: what.method, body: JSON.stringify(what.body ?? {}) });
  },
};
