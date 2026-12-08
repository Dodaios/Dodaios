import type { TeamThreadMode } from "@/lib/teamThreadsApi";

/**
 * `/teamwork` (and `/team`) in a coding thread starts a multi-agent team
 * thread directly from the composer, or opens the team setup form when no task
 * is given.
 *
 * Examples:
 * - `/teamwork` -> open the team setup form
 * - `/teamwork Refactor auth middleware` -> start a peers team thread
 * - `/teamwork --mode planner_builder Add OAuth PKCE` -> start a planner/builder team
 */
const TEAMWORK_COMMAND = /^\s*\/(?:teamwork|team)(?:\s+([\s\S]*))?$/i;

export interface ParsedTeamworkCommand {
  mode: TeamThreadMode;
  task: string;
}

/** Parse a `/teamwork` or `/team` slash command, or null for any other text. */
export function parseTeamworkCommand(text: string): ParsedTeamworkCommand | null {
  const match = TEAMWORK_COMMAND.exec(text);
  if (!match) return null;
  let rest = (match[1] ?? "").trim();
  let mode: TeamThreadMode = "peers";
  while (rest.startsWith("--")) {
    const space = rest.search(/\s/);
    const head = (space === -1 ? rest : rest.slice(0, space)).toLowerCase();
    const tail = (space === -1 ? "" : rest.slice(space)).trimStart();
    if (head === "--peers" || head === "--peer") {
      mode = "peers";
      rest = tail;
    } else if (head === "--planned" || head === "--planner-builder" || head === "--planner_builder" || head === "--plan") {
      mode = "planner_builder";
      rest = tail;
    } else if (head === "--mode") {
      const nextSpace = tail.search(/\s/);
      const val = (nextSpace === -1 ? tail : tail.slice(0, nextSpace)).toLowerCase();
      const after = (nextSpace === -1 ? "" : tail.slice(nextSpace)).trimStart();
      if (val === "peers" || val === "peer") {
        mode = "peers";
      } else if (val === "planner_builder" || val === "planner-builder" || val === "planned" || val === "plan") {
        mode = "planner_builder";
      } else {
        break;
      }
      rest = after;
    } else {
      break;
    }
  }
  return { mode, task: rest.trim() };
}
