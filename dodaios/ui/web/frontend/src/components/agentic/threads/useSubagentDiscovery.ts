import { createContext, useCallback, useContext, useEffect, useMemo, useRef } from "react";
import type { TimelineItem } from "@/components/agentchat/reduce";
import { QueryClient, QueryClientContext, useQuery } from "@tanstack/react-query";
import { isWindowPaused, useWindowActive } from "@/lib/windowActivity";
import { fetchDiscoveredAgents, type DiscoveredAgent, type SubagentEntry } from "./subagents";

const EMPTY: DiscoveredAgent[] = [];
// Ten times the old poll cadence, but only for compact rows with live work.
// Idle, hidden and non-discovery sessions must not pay that price.
const SUMMARY_ACTIVE_MS = 400;
const SUMMARY_IDLE_MS = 4000;
const DETAIL_ACTIVE_MS = 1800;
const REFRESH_ON_REOPEN_MS = 750;
const CACHE_MS = 30_000;

type Source = { client: QueryClient; id: string; root: string };

function summaryKey(source: Source) {
  return ["thread-subagents", source.id, source.root];
}

/** A slow snapshot cannot regress a fresh finish or erase the original task. */
export function reconcileAgent(previous: DiscoveredAgent | undefined, row: DiscoveredAgent) {
  if (!previous || previous.thread_id !== row.thread_id || previous.started_ms !== row.started_ms) return row;
  if (previous.updated_ms > row.updated_ms ||
    (previous.updated_ms === row.updated_ms && previous.status !== "running" && row.status === "running")) return previous;
  return row.prompt || !previous.prompt ? row : { ...row, prompt: previous.prompt };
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
      source.client.setQueryData<DiscoveredAgent[]>(summaryKey(source), (current) => current?.map((row) =>
        row.thread_id === threadId && row.started_ms === full.started_ms
          ? reconcileAgent(row, { ...full, events: row.events })
          : row,
      ));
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
  const cancel = useCallback(() => window.clearTimeout(timer.current), []);
  useEffect(() => cancel, [cancel, prepare]);
  return (threadId?: string) => {
    if (!prepare || !threadId) return {};
    return {
      onPointerEnter: () => {
        cancel();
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
      const rows = await fetchDiscoveredAgents(id, undefined, "summary");
      const previous = client.getQueryData<DiscoveredAgent[]>(summaryKey(source));
      if (!previous?.length) return rows;
      const byThread = new Map(previous.map((row) => [row.thread_id, row]));
      return rows.map((row) => reconcileAgent(byThread.get(row.thread_id), row));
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
  const finalRevision = watching && !live && (stale || full === null) && !result.isFetching && !result.isError
    ? JSON.stringify([source.id, source.root, threadId, row?.started_ms, row?.updated_ms, selected?.status])
    : null;
  const checked = useRef<string | null>(null);
  const refetch = result.refetch;
  useEffect(() => {
    if (finalRevision && checked.current !== finalRevision) {
      checked.current = finalRevision;
      void refetch();
    }
  }, [finalRevision, refetch]);
  return {
    data: stale ? null : full,
    pending: watching && (result.isPending || (stale && result.isFetching)),
    failed: watching && result.isError && (!full || stale),
    retry: refetch,
  };
}
