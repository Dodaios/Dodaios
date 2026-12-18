// Thin client for the work summary REST API
// (dodaios/ui/web/work_resume_routes.py). Shapes mirror
// dodaios/work_resume/service.py one-to-one; nothing here decides behaviour.
import { useThreadFlagsStore } from "@/store/threadFlags";

export type FrontState = "needs_you" | "interrupted" | "running" | "open" | "finished";
export type FrontKind = "coding" | "team" | "conversation" | "terminal" | "routine";
export type QuickTab = "recent" | "progress" | "finished" | "all";

export interface WorkFront {
  key: string;
  kind: FrontKind;
  title: string;
  project: string;
  state: FrontState;
  reason: string;
  line: string;
  last_activity_ms: number;
  open: {
    session_id?: string;
    team_id?: string;
    workspace_id?: string;
    history_id?: string;
    name?: string;
    mission_id?: string;
  };
  resumable: boolean;
  resume_via: "chat" | "team" | "pane" | "";
  cost: "included" | "billed" | "unknown";
  scheduled_resume_at: number | null;
  provider: string;
  concluded_ms: number;
  owner_started: boolean;
  focused: boolean;
}

export interface WorkSummary {
  sections: Record<FrontState | "recently_finished", WorkFront[]>;
  all: WorkFront[];
  counts: Record<FrontState, number>;
  unreadable: string[];
  last_visit_ms: number;
  ai_line_pending: boolean;
  ai_line_unavailable: boolean;
}

export interface ResumeAllPreview {
  count: number;
  included: number;
  billed: number;
  unknown_cost: number;
  scheduled_out: number;
  unresumable: number;
  fronts: WorkFront[];
}

export interface ResumeAllResult {
  ok: boolean;
  resumed?: number;
  failed?: { key: string; error?: string; detail?: string }[];
  scheduled_out?: number;
  unresumable?: number;
}

export interface WorkResumeSettings {
  ai_front_lines: {
    enabled: boolean;
    provider: string;
    model: string;
    billing: string;
  };
}

async function json<T>(res: Response, what: string): Promise<T> {
  if (!res.ok) {
    // `what` is already the full generic code ("summary-failed"); do not suffix it again.
    let detail = what;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      /* keep the generic detail */
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

const post = (url: string, body?: unknown) =>
  fetch(url, {
    method: "POST",
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

function focusParams(): URLSearchParams {
  const params = new URLSearchParams();
  const red = Object.entries(useThreadFlagsStore.getState().flags)
    .filter(([, kind]) => kind === "red")
    .slice(0, 50);
  for (const [sessionId] of red) {
    params.append("focus", sessionId);
  }
  return params;
}

function focusIds(): string[] {
  return [...focusParams().getAll("focus")].slice(0, 50);
}

export function fetchWorkSummary(refresh = false): Promise<WorkSummary> {
  const params = focusParams();
  if (refresh) params.set("refresh", "true");
  return fetch(`/api/work-resume/summary?${params}`, { cache: "no-store" }).then((r) => json<WorkSummary>(r, "summary-failed"));
}

export function fetchWorkTile(): Promise<{ count: number; needs_you: boolean }> {
  return fetch(`/api/work-resume/tile?${focusParams()}`, { cache: "no-store" }).then((r) => json(r, "tile-failed"));
}

export function fetchWorkQuick(tab: QuickTab): Promise<{
  tab: QuickTab;
  fronts: WorkFront[];
  unreadable: string[];
  ai_line_pending?: boolean;
  ai_line_unavailable?: boolean;
}> {
  const params = focusParams();
  params.set("tab", tab);
  return fetch(`/api/work-resume/quick?${params}`, { cache: "no-store" }).then((r) => json(r, "quick-failed"));
}

export function fetchWorkNotice(): Promise<{ show: boolean; counts: Partial<Record<FrontState, number>> }> {
  return fetch(`/api/work-resume/notice?${focusParams()}`, { cache: "no-store" }).then((r) => json(r, "notice-failed"));
}

export function concludeFront(key: string): Promise<{ ok: boolean }> {
  return post("/api/work-resume/fronts/conclude", { key }).then((r) => json(r, "conclude-failed"));
}

export function reopenFront(key: string): Promise<{ ok: boolean }> {
  return post("/api/work-resume/fronts/reopen", { key }).then((r) => json(r, "reopen-failed"));
}

export function resumeFront(key: string): Promise<{ ok: boolean }> {
  return post("/api/work-resume/fronts/resume", { key, focus: focusIds() }).then((r) => json(r, "resume-failed"));
}

export function fetchResumeAllPreview(): Promise<ResumeAllPreview> {
  return fetch(`/api/work-resume/resume-all?${focusParams()}`, { cache: "no-store" }).then((r) => json(r, "resume-all-failed"));
}

export function resumeAllFronts(): Promise<ResumeAllResult> {
  return post("/api/work-resume/resume-all", { confirm: true, focus: focusIds() }).then((r) => json(r, "resume-all-failed"));
}

export function fetchWorkResumeSettings(): Promise<WorkResumeSettings> {
  return fetch("/api/work-resume/settings", { cache: "no-store" }).then((r) => json(r, "settings-failed"));
}

/** An agent that can write front lines; the app picks its fast model. */
export interface SummaryAgent {
  id: string;
  label: string;
  model: string;
  billing: string;
  subscription: boolean;
}

export function fetchSummaryAgents(): Promise<{ agents: SummaryAgent[] }> {
  return fetch("/api/work-resume/ai-agents", { cache: "no-store" }).then((r) => json(r, "ai-agents-failed"));
}

export function putWorkResumeSettings(aiFrontLines: boolean, aiAgent = ""): Promise<WorkResumeSettings> {
  return fetch("/api/work-resume/settings", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ai_front_lines: aiFrontLines, ai_agent: aiAgent }),
  }).then((r) => json(r, "settings-failed"));
}
