/**
 * Client for `/api/cu/runs` — active and recent Computer-Use runs on Home Activity.
 */

export type ComputerUseRunStatus =
  | "queued"
  | "running"
  | "finished"
  | "cancelled"
  | "error"
  | "timeout";

export interface ComputerUseRun {
  run_id: string;
  mission_id: string;
  goal: string;
  source: string;
  status: ComputerUseRunStatus | string;
  started_at: number;
  ended_at: number | null;
  exit_code: number | null;
  result_text: string;
  stoppable: boolean;
}

export interface ComputerUseRunsResponse {
  runs: ComputerUseRun[];
  active: number;
  total: number;
}

export interface StopComputerUseRunResponse {
  run_id: string;
  mission_id: string;
  status: string;
  stopped: boolean;
  newly_stopped: boolean;
  already_stopped: boolean;
}

export async function fetchComputerUseRuns(limit = 10): Promise<ComputerUseRunsResponse> {
  const response = await fetch(`/api/cu/runs?limit=${encodeURIComponent(String(limit))}`);
  if (!response.ok) {
    return { runs: [], active: 0, total: 0 };
  }
  const data = (await response.json().catch(() => null)) as ComputerUseRunsResponse | null;
  if (!data || !Array.isArray(data.runs)) {
    return { runs: [], active: 0, total: 0 };
  }
  return data;
}

export async function stopComputerUseRun(runId: string): Promise<StopComputerUseRunResponse> {
  const response = await fetch(`/api/cu/runs/${encodeURIComponent(runId)}/stop`, {
    method: "POST",
  });
  const body = (await response.json().catch(() => null)) as
    | StopComputerUseRunResponse
    | { detail?: string }
    | null;
  if (!response.ok) {
    const detail =
      body && typeof body === "object" && "detail" in body && typeof body.detail === "string"
        ? body.detail
        : `Failed to stop run (${response.status})`;
    throw new Error(detail);
  }
  return body as StopComputerUseRunResponse;
}
