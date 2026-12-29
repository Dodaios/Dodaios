/**
 * Thin REST client for per-turn git checkpoints and revert
 * (`dodaios/ui/web/checkpoint_routes.py`).
 */

export interface TurnCheckpointSummary {
  ref: string;
  commit: string;
  filesChanged: number;
}

export interface TurnCheckpointRow {
  session_id: string;
  turn_id: string;
  ref: string;
  commit: string;
  head: string;
  created_at: number;
  files_changed: number;
  files_to_restore: string[];
  files_to_restore_count: number;
}

export interface RevertCheckpointResult {
  ok: boolean;
  session_id: string;
  turn_id: string;
  ref: string;
  restore_code: boolean;
  safety_ref: string | null;
  files_restored: string[];
  restored_count: number;
  not_restored?: string[];
}

export interface TurnCheckpointDiffFile {
  path: string;
  added: number;
  removed: number;
}

export interface TurnCheckpointDiff {
  turn_id: string;
  ref: string;
  base_ref: string;
  files: TurnCheckpointDiffFile[];
  patch: string;
  truncated: boolean;
  left_out?: string[];
}

/** File names for one line of text; the first eight, and how many more there are. */
export function nameFiles(files: string[]): string {
  return files.slice(0, 8).join(", ") + (files.length > 8 ? ` +${files.length - 8}` : "");
}

async function parseJson<T>(response: Response, fallback: string): Promise<T> {
  if (response.ok) return (await response.json()) as T;
  let detail = fallback;
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string" && body.detail.trim()) detail = body.detail;
  } catch {
    // non-JSON error body; keep fallback
  }
  throw new Error(detail);
}

export async function fetchSessionCheckpoints(sessionId: string): Promise<TurnCheckpointRow[]> {
  const res = await fetch(
    `/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/checkpoints`,
    { cache: "no-store" },
  );
  const data = await parseJson<{ checkpoints?: TurnCheckpointRow[] }>(
    res,
    "Could not load checkpoints",
  );
  return Array.isArray(data.checkpoints) ? data.checkpoints : [];
}

export async function revertSessionCheckpoint(
  sessionId: string,
  turnId: string,
  restoreCode: boolean,
): Promise<RevertCheckpointResult> {
  const res = await fetch(
    `/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/checkpoints/revert`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ turn_id: turnId, restore_code: restoreCode }),
    },
  );
  return parseJson<RevertCheckpointResult>(res, "Could not revert to checkpoint");
}

export async function fetchTurnCheckpointDiff(
  sessionId: string,
  turnId: string,
): Promise<TurnCheckpointDiff> {
  const res = await fetch(
    `/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/checkpoints/${encodeURIComponent(turnId)}/diff`,
    { cache: "no-store" },
  );
  return parseJson<TurnCheckpointDiff>(res, "Could not load turn diff");
}
