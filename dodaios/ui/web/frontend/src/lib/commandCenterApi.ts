/**
 * Client for the Command Center routes (`dodaios/ui/web/command_center_routes.py`):
 * the work-ledger briefing, idea-to-project intake and staged memory
 * proposals. Work surfaces only — a consumer profile answers 404.
 */

const BASE = "/api/command-center";

export interface LedgerEntry {
  kind: string;
  ref_id: string;
  title: string;
  state: string;
  detail: string;
  updated_ms: number;
}

export interface Briefing {
  entries: LedgerEntry[];
  counts: Record<string, number>;
  briefing: string;
}

export interface IntakeResult {
  memory_id: string;
  action: string;
  composer_text: string;
}

export interface MemoryProposal {
  id: string;
  text: string;
  kind: string;
  origin: string;
  source: Record<string, unknown>;
  proposed_at: number;
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, {
    ...init,
    headers: init?.body ? { "Content-Type": "application/json", ...init.headers } : init?.headers,
  });
  let payload: unknown = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok) {
    const detail = (payload as { detail?: unknown } | null)?.detail;
    throw new Error(typeof detail === "string" ? detail : `HTTP ${response.status}`);
  }
  return payload as T;
}

export const fetchBriefing = () => request<Briefing>(`${BASE}/briefing`);

export const submitIntake = (title: string, idea: string, tags: string[]) =>
  request<IntakeResult>(`${BASE}/intake`, {
    method: "POST",
    body: JSON.stringify({ title, idea, tags }),
  });

export const fetchProposals = () =>
  request<{ proposals: MemoryProposal[] }>(`${BASE}/proposals`);

export const decideProposal = (id: string, decision: "approve" | "reject") =>
  request<{ ok?: boolean; action?: string }>(`${BASE}/proposals/${id}/${decision}`, {
    method: "POST",
  });
