import { createContext, useCallback, useContext, useEffect, useMemo, useRef } from "react";
import type { TimelineItem } from "@/components/agentchat/reduce";
import { QueryClient, QueryClientContext, useQuery } from "@tanstack/react-query";
import { isWindowPaused, useWindowActive } from "@/lib/windowActivity";
import { fetchDiscoveredAgents, type DiscoveredAgent, type SubagentEntry } from "./subagents";

const EMPTY: DiscoveredAgent[] = [];
// Only compact rows with live work need the short cadence.
const SUMMARY_ACTIVE_MS = 200;
const SUMMARY_IDLE_MS = 4000;
const DETAIL_ACTIVE_MS = 1800;
const REFRESH_ON_REOPEN_MS = 750;
const CACHE_MS = 30_000;
const SLOW_SUMMARY_MS = 24;

type Source = { client: QueryClient; id: string; root: string };

function summaryKey(source: Source) {
  return ["thread-subagents", source.id, source.root];
}

/** A slow snapshot cannot regress a fresh finish or erase the original task. */
export function reconcileAgent(previous: DiscoveredAgent | undefined, row: DiscoveredAgent) {
  if (!previous || previous.thread_id !== row.thread_id || previous.started_ms !== row.started_ms) return row;
  if (previous.updated_ms > row.updated_ms ||
    (previous.updated_ms === row.updated_ms && previous.status !== "running" && row.status === "running")) return previous;
  const prompt = row.prompt || previous.prompt;
  const prompt_encrypted = !prompt && Boolean(row.prompt_encrypted || previous.prompt_encrypted);
  if (prompt === row.prompt && Boolean(row.prompt_encrypted) === prompt_encrypted) return row;
  return { ...row, prompt, ...(prompt_encrypted ? { prompt_encrypted: true } : { prompt_encrypted: false }) };
}

/** Publish a selected child even if its parent is still reading the initial list.
 * The sidebar, dock, cards and open chat all consume the same compact rows. */
function publish(source: Source, updates: DiscoveredAgent[]) {
  if (!updates.length) return;
  source.client.setQueryData<DiscoveredAgent[]>(summaryKey(source), (current) => {
    const rows = new Map(current?.map((row) => [row.thread_id, row]));
    for (const update of updates) {
      const previous = rows.get(update.thread_id);
      if (previous && previous.started_ms > update.started_ms) continue;
      rows.set(update.thread_id, reconcileAgent(previous, { ...update, events: [] }));
    }
    return [...rows.values()];
  });
}

/** A vendor thread id is meaningful only within its parent session and vendor root. */
function detail(source: Source, threadId: string) {
  return {
    queryKey: ["thread-subagent", source.id, source.root, threadId],
    queryFn: async ({ signal }: { signal: AbortSignal }) => {
      const rows = await fetchDiscoveredAgents(source.id, signal, { threadId });
      // Older backends can return all of the siblings. Never pick the first one.
      const full = rows.find((row) => row.thread_id === threadId);
      if (!full || signal.aborted) return null;
      // A final result can reach this request ahead of the next summary poll.
      // Keep every status surface in sync without retaining full event lists there.
      publish(source, [full]);
      return full;
    },
    staleTime: REFRESH_ON_REOPEN_MS,
    gcTime: CACHE_MS,
    retry: false,
  };
}

export type PrepareAgent = (threadId: string) => void;
export const PrepareSubagent = createContext<PrepareAgent | undefined>(undefined);

/** Hover intent has one pending timer per visible list and never warms unrelated siblings. */
export function useSubagentIntent(prepare: PrepareAgent | undefined) {
  const timer = useRef<number | undefined>(undefined);
  const cancel = useCallback(() => {
    window.clearTimeout(timer.current);
    timer.current = undefined;
  }, []);
  useEffect(() => cancel, [cancel, prepare]);
  return (threadId?: string) => {
    if (!prepare || !threadId) return {};
    return {
      // Expanding a list can move a different row under a stationary pointer.
      // Only real movement within the row indicates interest in that transcript.
      onPointerMove: () => {
        if (timer.current !== undefined) return;
        timer.current = window.setTimeout(() => prepare(threadId), 100);
      },
      onPointerLeave: cancel,
      onFocus: () => { cancel(); prepare(threadId); },
    };
  };
}

/** Read just the in-progress turn. A new spawn after an empty poll should
 * invalidate that poll immediately without refetching on every token. */
function liveSpawns(items: readonly TimelineItem[]) {
  for (let i = items.length - 1; i >= 0; --i) {
    const item = items[i];
    if (item.type !== "turn" || item.status !== "running") continue;
    const ids: string[] = [];
    for (const block of item.blocks) {
      if (block.kind === "tool" && block.subagent?.threadId && block.subagent.status === "running") {
        ids.push(block.subagent.threadId);
      }
    }
    return ids;
  }
  return [];
}

export function useSubagentDiscovery(
  id: string, root: string, visible: boolean, running: boolean, items: readonly TimelineItem[] = [],
) {
  const provided = useContext(QueryClientContext);
  const client = useMemo(() => provided ?? new QueryClient(), [provided]);
  const source = useMemo(() => ({ client, id, root }), [client, id, root]);
  const active = useWindowActive();
  const enabled = Boolean(id && visible && active);
  const spawns = useMemo(() => enabled && running ? liveSpawns(items) : [], [enabled, items, running]);
  const spawnKey = spawns.length ? JSON.stringify(spawns) : "";
  const summary = useQuery({
    queryKey: summaryKey(source),
    enabled,
    // A quick switch back should reuse an in-flight metadata read instead
    // of aborting it on unmount and immediately repeating the disk scan.
    // These small responses are scoped to the parent and its current root.
    queryFn: async () => {
      const before = client.getQueryData<DiscoveredAgent[]>(summaryKey(source));
      const rows = await fetchDiscoveredAgents(id, undefined, "summary");
      const previous = client.getQueryData<DiscoveredAgent[]>(summaryKey(source));
      if (!previous?.length) return rows;
      const byThread = new Map(previous.map((row) => [row.thread_id, row]));
      const merged = rows.map((row) => reconcileAgent(byThread.get(row.thread_id), row));
      if (previous !== before) {
        // A launch or detail finished after this scan took its snapshot.
        const old = new Map(before?.map((row) => [row.thread_id, row]));
        const received = new Set(rows.map((row) => row.thread_id));
        for (const row of previous) {
          if (!received.has(row.thread_id) && old.get(row.thread_id) !== row) merged.push(row);
        }
      }
      return merged;
    },
    // Never hold back a new launch or a final update. The lifecycle effect
    // below refreshes those even when a recent snapshot is still fresh.
    staleTime: running ? SUMMARY_ACTIVE_MS : REFRESH_ON_REOPEN_MS,
    gcTime: CACHE_MS,
    retry: false,
    refetchInterval: (query) => {
      if (!running) return false;
      const rows = query.state.data;
      if (rows?.some((agent) => agent.status === "running")) return SUMMARY_ACTIVE_MS;
      return spawns.some((key) => !rows?.some((row) => row.thread_id === key)) ? SUMMARY_ACTIVE_MS : SUMMARY_IDLE_MS;
    },
  }, client);
  useEffect(() => {
    if (!enabled || !spawnKey) return;
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      const state = client.getQueryState<DiscoveredAgent[]>(summaryKey(source));
      if (state?.fetchStatus !== "fetching" || isWindowPaused() || document.hidden) return;
      const seen = new Set(state.data?.map((row) => row.thread_id));
      const known = (JSON.parse(spawnKey) as string[]).filter((key) => !seen.has(key) &&
        key.length <= 120 && !key.includes(",")).slice(-32);
      if (!known.length) return;
      try {
        const rows = await fetchDiscoveredAgents(id, controller.signal, { known });
        if (!controller.signal.aborted) publish(source, rows.filter((row) => known.includes(row.thread_id)));
      } catch {
        // Optional acceleration only. The authoritative summary owns retries.
      }
    }, SLOW_SUMMARY_MS);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [client, source, enabled, id, spawnKey]);
  const last = useRef({ source, running, spawnKey });
  const refresh = summary.refetch;
  useEffect(() => {
    const previous = last.current;
    last.current = { source, running, spawnKey };
    if (!enabled || source !== previous.source ||
      (running === previous.running && spawnKey === previous.spawnKey)) return;
    let cancelled = false;
    const pending = client.getQueryState(summaryKey(source))?.fetchStatus === "fetching";
    // Join the current snapshot before asking once for the new state. In
    // particular, a final finish must survive an older in-flight response.
    if (pending) {
      void refresh({ cancelRefetch: false }).then(() => { if (!cancelled) void refresh({ cancelRefetch: false }); });
    } else {
      void refresh();
    }
    return () => { cancelled = true; };
  }, [client, source, running, enabled, refresh, spawnKey]);
  const prepare = useCallback((threadId: string) => {
    if (enabled && !isWindowPaused() && !document.hidden) void client.prefetchQuery(detail(source, threadId));
  }, [client, enabled, source]);
  return { source, enabled, rows: summary.data ?? EMPTY, prepare: enabled ? prepare : undefined };
}

/** Only an opened child gets a transcript observer. Switching agents detaches the
 * previous request and the parent timeline never needs to reduce its history. */
export function useSubagentTranscript(
  discovery: ReturnType<typeof useSubagentDiscovery>, selected: SubagentEntry | null,
) {
  const { source, enabled, rows } = discovery;
  const threadId = selected?.block.subagent?.threadId ?? "";
  const live = selected?.status === "running";
  const watching = enabled && !!threadId;
  const result = useQuery({
    ...detail(source, threadId),
    enabled: watching,
    refetchInterval: watching && live ? DETAIL_ACTIVE_MS : false,
  }, source.client);
  const row = threadId ? rows.find((agent) => agent.thread_id === threadId) : undefined;
  const full = result.data;
  const wrongRun = !!full && !!row && row.started_ms !== full.started_ms;
  const stale = wrongRun || (
    !live && !!full && (full.status === "running" || (row?.updated_ms ?? 0) > full.updated_ms)
  );
  // If a terminal status overtakes the first read, refetching immediately
  // would only join that stale request. Wait for it, then check once per
  // final revision. Never let a provisional last line hide the final answer.
  const advanced = row && (full === null || (full && row.updated_ms > full.updated_ms));
  const revision = watching && (advanced || wrongRun || (!live && (stale || full === null))) && !result.isFetching && !result.isError
    ? JSON.stringify([source.id, source.root, threadId, row?.started_ms, row?.updated_ms, selected?.status])
    : null;
  const checked = useRef<string | null>(null);
  const refetch = result.refetch;
  useEffect(() => {
    if (revision && checked.current !== revision) {
      checked.current = revision;
      void refetch();
    }
  }, [revision, refetch]);
  const unavailable = !full || stale;
  return {
    data: stale ? null : full,
    pending: watching && unavailable && (result.isPending || result.isFetching),
    failed: watching && unavailable && !result.isPending && !result.isFetching,
    retry: refetch,
  };
}
