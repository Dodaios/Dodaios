/**
 * Client for the sidebar's thread groups — `/api/agent-chat/thread-groups`.
 *
 * A group bundles chats of one project under a name. It is not a folder: it
 * changes nothing about where its chats run.
 */

export const THREAD_GROUP_COLORS = ["", "red", "orange", "green", "blue"] as const;
export type ThreadGroupColor = (typeof THREAD_GROUP_COLORS)[number];

export const THREAD_GROUP_NAME_MAX = 80;

export interface ThreadGroup {
  group_id: string;
  project_id: string;
  name: string;
  color: ThreadGroupColor;
  /** An icon's name or one emoji; empty until somebody picks one. */
  icon: string;
  position: number;
  created_ms: number;
  /** Its chats. One may be archived, pinned or not loaded in this window. */
  session_ids: string[];
}

export class ThreadGroupError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
    this.name = "ThreadGroupError";
  }
}

/** Also a first-screen read, spelled the same in `bootSnapshot.ts`. */
const THREAD_GROUPS_PATH = "/api/agent-chat/thread-groups";

async function call<T>(path: string, method: string, body?: unknown): Promise<T> {
  const response = await fetch(THREAD_GROUPS_PATH + path, body === undefined ? { method } : {
    method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const answer = (await response.json().catch(() => null)) as { detail?: unknown } | null;
  if (!response.ok) {
    throw new ThreadGroupError(response.status, typeof answer?.detail === "string" ? answer.detail : `HTTP ${response.status}`);
  }
  return answer as T;
}

const at = (groupId: string) => `/${encodeURIComponent(groupId)}`;

export async function fetchThreadGroups(): Promise<ThreadGroup[]> {
  const answer = await call<{ groups?: ThreadGroup[] } | null>("", "GET");
  // The whole sidebar is drawn from this list, so an answer without one is refused here.
  if (!Array.isArray(answer?.groups)) throw new ThreadGroupError(200, "The answer holds no groups");
  return answer.groups;
}
export const createThreadGroup = (input: { project_id: string; name: string; session_ids: string[] }) =>
  call<ThreadGroup>("", "POST", input);
export const updateThreadGroup = (groupId: string, input: { name?: string; color?: ThreadGroupColor; icon?: string }) =>
  call<ThreadGroup>(at(groupId), "PATCH", input);
export const deleteThreadGroup = (groupId: string) => call<{ removed: boolean }>(at(groupId), "DELETE");
export const reorderThreadGroups = (projectId: string, groupIds: string[]) =>
  call<{ groups: ThreadGroup[] }>("/order", "PUT", { project_id: projectId, group_ids: groupIds });
export const addToThreadGroup = (groupId: string, sessionIds: string[]) =>
  call<ThreadGroup>(`${at(groupId)}/chats`, "POST", { session_ids: sessionIds });
export const removeFromThreadGroup = (groupId: string, sessionIds: string[]) =>
  call<ThreadGroup>(`${at(groupId)}/chats/remove`, "POST", { session_ids: sessionIds });
