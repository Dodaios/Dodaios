/**
 * React Query hooks for the learning book.
 *
 * The book reads four loops, and each of them already tells the window when it
 * changed (`SelfBuildChanged`, `SelfChangeChanged`, `FolioChanged`): the
 * WebSocket invalidates `learningBookKeys.all` with them. The memory has no
 * such event, so a slow poll brings its new notes.
 *
 * "Since your last look" is kept in this window's storage, not in the backend:
 * the book has no store of its own (docs/learning-book.md).
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { learningBookApi, type BookAction, type Track } from "@/lib/learningBookApi";

export const learningBookKeys = {
  all: ["learning-book"] as const,
  first: (sinceMs: number | null) => ["learning-book", "first", sinceMs] as const,
  older: (track: Track, beforeMs: number) => ["learning-book", "older", track, beforeMs] as const,
};

/** The loops' own pages: an action from the book makes them read again too. */
const LOOP_KEYS = [["self-build"], ["self-improvement"], ["folio"], ["soul"]] as const;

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

/** The head and the newest page of both tracks. */
export function useLearningBook(sinceMs: number | null) {
  return useQuery({
    queryKey: learningBookKeys.first(sinceMs),
    queryFn: ({ signal }) => learningBookApi.read({ sinceMs }, signal),
    refetchInterval: SAFETY_POLL_MS,
    retry: false,
  });
}

/** One page further back in one track. */
export function useOlderEntries(track: Track, beforeMs: number, enabled: boolean) {
  return useQuery({
    queryKey: learningBookKeys.older(track, beforeMs),
    queryFn: ({ signal }) => learningBookApi.read({ track, beforeMs }, signal),
    enabled,
    retry: false,
  });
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
