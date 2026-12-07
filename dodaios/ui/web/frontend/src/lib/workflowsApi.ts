export interface WorkflowSummary {
  id: string;
  name: string;
  description: string;
  enabled: boolean;
  trigger_type: "manual" | "cron";
  cron_expression?: string | null;
  created_at_ns?: number | null;
  created_by: string;
  last_run_at_ns?: number | null;
  last_run_state?: string | null;
  next_run_at_ns?: number | null;
  step_count: number;
  tags: string[];
  account_email?: string | null;
  agent_id?: string | null;
}

export interface WorkflowRunSummary {
  id: string;
  workflow_id: string;
  state: string;
  trigger: string;
  started_at_ns?: number | null;
  finished_at_ns?: number | null;
  error?: string | null;
}

export interface WorkflowsListPayload {
  workflows: WorkflowSummary[];
  summary: {
    total: number;
    enabled: number;
    cron_enabled: number;
    next_run_at_ns?: number | null;
  };
  recent_runs: WorkflowRunSummary[];
}

async function wfJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
  if (!res.ok) {
    const detail = body.detail;
    let msg = "";
    if (typeof detail === "string" && detail.trim()) {
      msg = detail.trim();
    } else if (Array.isArray(detail) && detail[0] && typeof detail[0] === "object" && "msg" in detail[0]) {
      msg = String((detail[0] as { msg?: unknown }).msg ?? "");
    }
    if (res.status === 503) {
      throw new Error(msg ? `${msg} (HTTP 503)` : "Workflows service unavailable (HTTP 503)");
    }
    if (res.status === 401) {
      throw new Error(msg ? `${msg} (HTTP 401)` : "Authentication required (HTTP 401)");
    }
    throw new Error(msg || `HTTP ${res.status}`);
  }
  return body as T;
}

export function fetchWorkflows(): Promise<WorkflowsListPayload> {
  return wfJson<WorkflowsListPayload>("/api/workflows");
}

export function toggleWorkflowEnabled(workflowId: string, enabled: boolean): Promise<unknown> {
  return wfJson(`/api/workflows/${encodeURIComponent(workflowId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled }),
  });
}

export function triggerWorkflowRun(
  workflowId: string,
  input: Record<string, unknown> = {},
): Promise<{ run_id: string }> {
  return wfJson(`/api/workflows/${encodeURIComponent(workflowId)}/run`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
}

export function createWorkflowDef(def: {
  name: string;
  description?: string;
  trigger: { type: "manual" } | { type: "cron"; expression: string; timezone?: string };
  steps: Array<Record<string, unknown>>;
  enabled?: boolean;
  account_email?: string | null;
  agent_id?: string | null;
}): Promise<{ id: string }> {
  return wfJson("/api/workflows", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(def),
  });
}

export function deleteWorkflowDef(workflowId: string): Promise<unknown> {
  return wfJson(`/api/workflows/${encodeURIComponent(workflowId)}`, { method: "DELETE" });
}
