/**
 * React Query hooks for the Folio page.
 *
 * The backend publishes `FolioChanged` whenever a proposal, a run or a project
 * moves, and the WebSocket invalidates `folioKeys.all` (hooks/useWebSocket.ts).
 * A run that only writes a journal line may publish nothing, so the page also
 * reads again every 30 seconds while it is on screen; React Query holds that
 * interval while the window is hidden. While the backend is still reading the
 * project library (`syncing`) the page asks more often, so the list appears
 * soon even if the event is missed.
 *
 * Every action answers beside its own control: `useFolioActions` keeps one
 * busy flag and one error sentence per control key, and never raises a toast.
 */
import { useCallback, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { folioApi, type FolioOverview, type FolioProject } from "@/lib/folioApi";

export const folioKeys = {
  all: ["folio"] as const,
  overview: () => ["folio", "overview"] as const,
  diff: (run: string, head: string) => ["folio", "diff", run, head] as const,
};

export const FOLIO_POLL_MS = 30_000;
/** While the project library is being read: the list should not wait half a minute. */
export const FOLIO_SYNC_POLL_MS = 4_000;

export function useFolio() {
  return useQuery({
    queryKey: folioKeys.overview(),
    queryFn: ({ signal }) => folioApi.overview(signal),
    refetchInterval: (query) => (query.state.data?.syncing ? FOLIO_SYNC_POLL_MS : FOLIO_POLL_MS),
    refetchIntervalInBackground: false,
    retry: false,
  });
}

/** The changes of one run, up to the commit an approval of this page covers (`head`). */
export function useFolioDiff(run: string, head: string, enabled: boolean) {
  return useQuery({
    queryKey: folioKeys.diff(run, head),
    queryFn: ({ signal }) => folioApi.diff(run, signal),
    enabled: enabled && Boolean(run),
    retry: false,
    staleTime: 60_000,
  });
}

export interface FolioActions {
  /**
   * Run one action under a control's key. Resolves true when it went through. When several
   * controls share one key (they must run one at a time), `place` names the one that started
   * it, and `place(key)` says it back.
   */
  run: (key: string, action: () => Promise<unknown>, place?: string) => Promise<boolean>;
  /** Change a project; the answer is written into the page at once. */
  setProject: (key: string, patch: Parameters<typeof folioApi.setProject>[1]) => Promise<boolean>;
  busy: (key: string) => boolean;
  /** The backend's sentence for the last failure of this control, or "". */
  error: (key: string) => string;
  /**
   * Where the last action under this key started, or "" when it named no place. It is kept
   * here with the busy flag and the error, not in the view: a view that is left and opened
   * again still says the answer beside the control that caused it, and nowhere else.
   */
  place: (key: string) => string;
}

export function useFolioActions(): FolioActions {
  const client = useQueryClient();
  const [busyKeys, setBusyKeys] = useState<ReadonlySet<string>>(new Set());
  const [errors, setErrors] = useState<Readonly<Record<string, string>>>({});
  const [places, setPlaces] = useState<Readonly<Record<string, string>>>({});
  // A second click while the first is under way must not send the action twice.
  const inFlight = useRef(new Set<string>());

  const run = useCallback(
    async (key: string, action: () => Promise<unknown>, place = "") => {
      if (inFlight.current.has(key)) return false;
      inFlight.current.add(key);
      setBusyKeys(new Set(inFlight.current));
      // Only an action that starts moves the place: a refused second click leaves the first's.
      setPlaces((old) => (old[key] === place ? old : { ...old, [key]: place }));
      setErrors((old) => {
        if (!(key in old)) return old;
        const next = { ...old };
        delete next[key];
        return next;
      });
      try {
        await action();
        await client.invalidateQueries({ queryKey: folioKeys.all });
        return true;
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        setErrors((old) => ({ ...old, [key]: message }));
        return false;
      } finally {
        inFlight.current.delete(key);
        setBusyKeys(new Set(inFlight.current));
      }
    },
    [client],
  );

  const setProject = useCallback(
    (key: string, patch: Parameters<typeof folioApi.setProject>[1]) =>
      run(`project:${key}`, async () => {
        const answer = (await folioApi.setProject(key, patch)) as FolioProject | null;
        if (!answer || typeof answer !== "object" || answer.key !== key) return;
        client.setQueryData<FolioOverview>(folioKeys.overview(), (old) =>
          old ? { ...old, projects: old.projects.map((p) => (p.key === key ? { ...p, ...answer } : p)) } : old,
        );
      }),
    [client, run],
  );

  return useMemo(
    () => ({
      run,
      setProject,
      busy: (key: string) => busyKeys.has(key),
      error: (key: string) => errors[key] ?? "",
      place: (key: string) => places[key] ?? "",
    }),
    [run, setProject, busyKeys, errors, places],
  );
}
