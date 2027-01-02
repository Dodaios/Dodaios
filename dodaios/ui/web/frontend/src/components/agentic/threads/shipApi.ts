import { revision, type Detail } from "@/views/codeReview/api";
import { invalidatePullRequestState } from "../pullRequestStates";

export const roles = ["review", "security", "privacy", "approve"] as const;
export type Role = typeof roles[number];
export type Team = Record<Role, string>;

export type ShipEvent =
  | { stage: "reviewing"; round: number }
  | { stage: "report"; role: Role; verdict: "pass" | "block"; reason: string }
  | { stage: "decision"; decision: "merge" | "feedback" | "retry"; reason: string }
  | { stage: "error"; code: string }
  | { stage: "deciding" | "checking" | "merging" | "merged" | "queued" | "feedback" | "approved" | "blocked" | "limit" };

export async function runShip(
  pr: Detail, team: Team, language: string, allowMerge: boolean, signal: AbortSignal,
  receive: (event: ShipEvent) => void,
) {
  const response = await fetch("/api/agentic-ide/git/github/review/ship", {
    method: "POST", headers: { "Content-Type": "application/json" }, signal,
    body: JSON.stringify({ ...revision(pr), target: pr.baseRefName, team, language, allow_merge: allowMerge }),
  });
  if (!response.ok || !response.body || !response.headers.get("content-type")?.includes("application/x-ndjson")) {
    throw new Error("unavailable");
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  let finished = false;
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      const lines = buffer.split("\n");
      buffer = lines.pop() ?? "";
      for (const line of lines) {
        if (!line.trim()) continue;
        const event: ShipEvent = JSON.parse(line);
        if (event.stage === "merged" || event.stage === "queued") invalidatePullRequestState(pr);
        finished = ["merged", "queued", "feedback", "approved", "blocked", "limit", "error"].includes(event.stage);
        receive(event);
      }
    }
    if (!finished || buffer.trim()) throw new Error("incomplete stream");
  } finally {
    reader.releaseLock();
  }
}
