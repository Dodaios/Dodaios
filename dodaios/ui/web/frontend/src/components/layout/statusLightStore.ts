import { create } from "zustand";

import { useAttentionStore } from "@/components/society/attention/attentionStore";

/**
 * The status light's data, held once for the window.
 *
 * One read of `GET /api/status-light` (dodaios/core/status_light.py). It is
 * refreshed when the attention list changes (that list already rides the
 * socket's `AgentAttentionChanged` push), when the window gets focus, and on a
 * slow interval only while the window is visible. It never notifies: this
 * store only feeds the notices on the rail beside the conversation
 * (`railNotices.ts`, drawn by `NavRail`).
 */

export interface StatusLink {
  agent_id?: string;
  session_id?: string;
  ref_id?: string;
  section?: string;
  /** A coding agent's pane: the workspace it is in and its name there. */
  workspace_id?: string;
  pane?: string;
}

export interface StatusRow {
  kind: string;
  id: string;
  /** Durable orchestration fields, present on job activity rows. */
  job_id?: string;
  parent_job_id?: string;
  dependencies?: string[];
  dependency_states?: Record<string, string>;
  runner?: string;
  progress?: string;
  summary?: string;
  error?: string;
  events?: { id?: string; message?: string }[];
  artifact_links?: { label: string; href: string }[];
  title: string;
  state: string;
  since_ms?: number;
  link: StatusLink;
  /** The agent that asks, as the person knows it; on a card and a browser request. */
  agent_name?: string;
  /** A Connect card: the service the agent asks for, and what it does once that is connected. */
  connect?: { kind: string; id: string; label: string; why?: string };
  /** A coding agent's pane: its CLI ("claude"), that CLI's product name, its own name and its workspace. */
  agent?: string;
  agent_label?: string;
  name?: string;
  workspace?: string;
}

export interface StatusTrouble {
  provider: string;
  /** The provider's readable name, when the catalog knows one. */
  label?: string;
  account: string;
  class: string;
  reason: string;
  blocked: boolean;
}

export interface StatusFinding {
  id: string;
  kind: string;
  title: string;
  /** A failing provider's readable name; set only on a provider failure. */
  provider?: string;
  /** That provider's id, which its logo is picked by. */
  provider_id?: string;
  modality?: string;
  /** The raw failure (`model_unavailable`, `bad_key`, `no_credits`). */
  status?: string;
}

export interface StatusLightData {
  counts: { running: number; needs_you: number };
  running: StatusRow[];
  /** Bounded recent ledger jobs, including terminal states. */
  jobs?: StatusRow[];
  needs_you: StatusRow[];
  trouble: StatusTrouble[];
  findings: StatusFinding[];
  tone: "calm" | "warn";
}

interface StatusLightState {
  light: StatusLightData | null;
  error: boolean;
}

export const useStatusLightStore = create<StatusLightState>(() => ({ light: null, error: false }));

/** Slow safety read; the attention push covers the changes that matter most. */
export const STATUS_POLL_MS = 45_000;

let inflight: Promise<void> | null = null;

/** Read the light, one request at a time. A failed read keeps the last good one. */
export function refreshStatusLight(): Promise<void> {
  if (inflight) return inflight;
  inflight = (async () => {
    try {
      const res = await fetch("/api/status-light");
      if (!res.ok) throw new Error(`status-light ${res.status}`);
      const body = (await res.json()) as Partial<StatusLightData>;
      useStatusLightStore.setState({
        error: false,
        light: {
          counts: { running: body.counts?.running ?? 0, needs_you: body.counts?.needs_you ?? 0 },
          running: body.running ?? [],
          jobs: Array.isArray(body.jobs) ? body.jobs : undefined,
          needs_you: body.needs_you ?? [],
          trouble: body.trouble ?? [],
          findings: body.findings ?? [],
          tone: body.tone === "warn" ? "warn" : "calm",
        },
      });
    } catch {
      useStatusLightStore.setState({ error: true });
    } finally {
      inflight = null;
    }
  })();
  return inflight;
}

/** Keep the light fresh while the window is in sight; returns the stop function. */
export function watchStatusLight(): () => void {
  const refresh = () => {
    if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
    void refreshStatusLight();
  };
  refresh();
  const timer = window.setInterval(refresh, STATUS_POLL_MS);
  window.addEventListener("focus", refresh);
  document.addEventListener("visibilitychange", refresh);
  // The attention list changed (a card opened or was answered): read again.
  let last = useAttentionStore.getState().count;
  const unsubscribe = useAttentionStore.subscribe((state) => {
    if (state.count === last) return;
    last = state.count;
    refresh();
  });
  return () => {
    window.clearInterval(timer);
    window.removeEventListener("focus", refresh);
    document.removeEventListener("visibilitychange", refresh);
    unsubscribe();
  };
}
