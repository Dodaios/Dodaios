/**
 * React Query hooks for the learning book.
 *
 * The book reads four loops, and each of them already tells the window when it
 * changed (`SelfBuildChanged`, `SelfChangeChanged`, `FolioChanged`): the
 * WebSocket invalidates `learningBookKeys.all` with them. The memory has no
 * such event, so a slow poll brings its new notes.
 *
 * A track opened in full, or filtered by one loop, is one infinite query: every
 * refetch reads its pages again from the newest one down, each anchored at the
 * page before it as it reads now. So an entry that arrives, leaves or moves in
 * time while earlier pages are open is never lost and never shown twice.
 *
 * "Since your last look" is kept in this window's storage, not in the backend:
 * the book has no store of its own (docs/learning-book.md).
 */
import {
  type InfiniteData,
  useInfiniteQuery,
  useIsFetching,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { TRACKS, learningBookApi, type BookAction, type BookEntry, type LearningBook, type Track } from "@/lib/learningBookApi";

export const learningBookKeys = {
  all: ["learning-book"] as const,
  first: (sinceMs: number | null) => ["learning-book", "first", sinceMs] as const,
  /** One track, all of its pages read so far; `loop` null for every loop. */
  track: (track: Track, loop: string | null) => ["learning-book", "track", track, loop] as const,
};

/** The loops' own pages: an action from the book makes them read again too. */
const LOOP_KEYS = [["self-build"], ["self-improvement"], ["folio"], ["soul"], ["memory-vault"]] as const;

const SAFETY_POLL_MS = 5 * 60_000;

const LAST_LOOK_KEY = "dodaios.learning_book.last_look_ms";

/** When the person last opened the book; null on a first look and where the window has no storage. */
export function readLastLook(): number | null {
  try {
    const raw = window.localStorage.getItem(LAST_LOOK_KEY);
    const last = raw === null ? Number.NaN : Number(raw);
    return Number.isFinite(last) && last > 0 ? last : null;
  } catch {
    // No storage (a locked-down WebView): every look is a first look.
    return null;
  }
}

/** Note that the person opened the book now. */
export function noteLook(now = Date.now()): void {
  try {
    window.localStorage.setItem(LAST_LOOK_KEY, String(now));
  } catch {
    // No storage: the next look is a first look again, which the page says.
  }
}

/** The head and the newest page of both tracks, over every loop. */
export function useLearningBook(sinceMs: number | null) {
  return useQuery({
    queryKey: learningBookKeys.first(sinceMs),
    queryFn: ({ signal }) => learningBookApi.read({ sinceMs }, signal),
    refetchInterval: SAFETY_POLL_MS,
    retry: false,
  });
}

/**
 * One track page by page back in time, for every loop (`loop` null) or one.
 *
 * `seed` is an answer already in hand whose newest page of this track stands in
 * for the first page until the query has read its own (the head's, for every
 * loop), so opening a section in full shows its rows at once. It is never
 * stored as the query's data. `enabled` false keeps the query idle: a folded
 * section under "All" reads the head's page and costs nothing.
 */
export function useTrackPages(
  track: Track,
  loop: string | null,
  { enabled, seed }: { enabled: boolean; seed?: LearningBook | null },
) {
  return useInfiniteQuery({
    queryKey: learningBookKeys.track(track, loop),
    queryFn: ({ pageParam, signal }) => learningBookApi.read({ track, loop, beforeMs: pageParam }, signal),
    initialPageParam: null as number | null,
    // The next page starts below the last entry of the page before it, as it reads now.
    getNextPageParam: (last) => last[track]?.next_before_ms ?? null,
    placeholderData: seed ? { pages: [seed], pageParams: [null] } : undefined,
    enabled,
    refetchInterval: SAFETY_POLL_MS,
    retry: false,
  });
}

/** The answers a cached query holds: one for the head, one per page of a track. */
function answersOf(data: unknown): LearningBook[] {
  if (!data || typeof data !== "object") return [];
  const pages = (data as Partial<InfiniteData<LearningBook>>).pages;
  return Array.isArray(pages) ? pages : [data as LearningBook];
}

/**
 * The newest answer that holds an entry, from whatever page of the book is in
 * the cache: the detail of an entry follows the loop after an action, also when
 * the entry came from a page further back.
 */
export function useFreshEntry(snapshot: BookEntry | null): BookEntry | null {
  const client = useQueryClient();
  // Read again whenever a page of the book starts or ends a fetch.
  useIsFetching({ queryKey: learningBookKeys.all });
  if (!snapshot) return null;
  // Newest answer first: a page left over from an earlier visit must not win.
  const cached = client
    .getQueryCache()
    .findAll({ queryKey: learningBookKeys.all })
    .sort((a, b) => b.state.dataUpdatedAt - a.state.dataUpdatedAt);
  for (const query of cached) {
    for (const book of answersOf(query.state.data)) {
      for (const track of TRACKS) {
        const found = book[track]?.entries.find((entry) => entry.id === snapshot.id);
        if (found) return found;
      }
    }
  }
  return snapshot;
}

/**
 * Take back, lock, unlock, or a loop's own button. Nothing is written into the
 * cache: the refetch is the answer, so the page never shows what the loop did
 * not do.
 */
export function useBookAction() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ action }: { id: string; action: BookAction }) => learningBookApi.runAction(action),
    onSuccess: () => {
      for (const queryKey of LOOP_KEYS) void client.invalidateQueries({ queryKey });
      return client.invalidateQueries({ queryKey: learningBookKeys.all });
    },
  });
}
