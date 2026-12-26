export type TeamEvent = "update" | "check" | "resumed";

/** The frame the team engine puts on a lead's managing turn (dodaios/society/team_lead.py `_frame`). */
const TEAM_FRAME = /^\[team (update|goal check|goal resumed) for team /;
const TEAM_EVENTS: Record<string, TeamEvent> = { update: "update", "goal check": "check", "goal resumed": "resumed" };

export function teamEventOf(prompt: string): TeamEvent | undefined {
  const match = TEAM_FRAME.exec(prompt);
  return match ? TEAM_EVENTS[match[1]] : undefined;
}
