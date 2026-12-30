import type { AgentChatSession } from "@/lib/agentChatApi";
import type { ThreadGroup, ThreadGroupColor } from "@/lib/threadGroupsApi";
import { THREAD_ASKS, asksPerson, type ThreadAsk, type ThreadRowState } from "./threadModel";

/** What a dragged group heading carries: its group id. */
export const THREAD_GROUP_DRAG_MIME = "application/x-jarvis-thread-group";

/** A group's colour, from the theme's status hues so it reads in light and dark. */
export const THREAD_GROUP_TINT: Record<ThreadGroupColor, string> = {
  "": "text-muted-foreground",
  red: "text-destructive",
  orange: "text-warning",
  green: "text-success",
  blue: "text-info",
};

/** A group with those of its chats that stand in the project's list. */
export interface GroupRows {
  group: ThreadGroup;
  rows: AgentChatSession[];
}

/**
 * Which project each chat is listed under: a grouped chat stands where its
 * group does, whatever folder it runs in.
 */
export function projectsWithGroups(projectOf: Readonly<Record<string, string>>, groups: readonly ThreadGroup[]): Record<string, string> {
  const out = { ...projectOf };
  for (const group of groups) for (const id of group.session_ids) out[id] = group.project_id;
  return out;
}

/** A project's rows, told apart into its groups and the chats in none. Both keep the list's order. */
export function splitByGroup(rows: readonly AgentChatSession[], projectId: string, groups: readonly ThreadGroup[]): {
  sections: GroupRows[]; loose: AgentChatSession[];
} {
  const sections = groups.filter((group) => group.project_id === projectId).map((group) => ({ group, rows: [] as AgentChatSession[] }));
  const home = new Map(sections.flatMap((section) => section.group.session_ids.map((id) => [id, section.rows] as const)));
  const loose: AgentChatSession[] = [];
  for (const row of rows) (home.get(row.session_id) ?? loose).push(row);
  return { sections, loose };
}

/** The first `limit` rows, plus every one that must stay in sight. */
export function foldedRows(rows: AgentChatSession[], limit: number, all: boolean, keep: (row: AgentChatSession) => boolean): AgentChatSession[] {
  return all ? rows : rows.filter((row, index) => index < limit || keep(row));
}

/** What a shut group says for its chats: what one needs from the person, else work, else news. */
export function groupState(states: readonly ThreadRowState[]): ThreadAsk | "running" | "unseen" | "idle" {
  return THREAD_ASKS.find((ask) => states.some((state) => asksPerson(state) && state === ask))
    ?? (states.includes("running") ? "running" : states.includes("unseen") ? "unseen" : "idle");
}
