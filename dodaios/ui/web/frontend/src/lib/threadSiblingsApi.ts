/** One first message for several models (`dodaios/ui/web/agent_chat_routes/siblings.py`). */
import { invalidateAgentChatSessions, type AgentChatSession, type ChatAttachment, type PermissionModeOption } from "@/lib/agentChatApi";

export interface SiblingInput {
  provider: string;
  model: string;
  /** The checkout its worktree is made from. */
  folder: string;
  /** The branch the worktree starts from; "" = the current one. */
  base: string;
  text: string;
  attachments: ChatAttachment[];
}

/** The access mode a further model gets for the one picked, and whether it does more without asking. */
export interface SiblingAccess {
  label: string;
  /** What the mode does, in the words of the access menu. */
  description: string;
  /** The same as the menu's rows, for `useModeText`: the mode, and the one its plan goes on in. */
  modes?: PermissionModeOption[];
  more: boolean;
}

async function read<T>(response: Response): Promise<T> {
  if (response.ok) return (await response.json()) as T;
  const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
  throw new Error(typeof body?.detail === "string" ? body.detail : `HTTP ${response.status}`);
}

/** Start one more thread on `input.text`, in a worktree of its own. */
export async function startSibling(sessionId: string, input: SiblingInput): Promise<AgentChatSession> {
  const session = await read<AgentChatSession>(await fetch(`/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/siblings`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...input, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone }),
  }));
  invalidateAgentChatSessions();
  return session;
}

export async function fetchSiblingAccess(
  first: { provider: string; permissionMode: string; buildMode?: string; accountId?: string }, providers: readonly string[], signal?: AbortSignal,
): Promise<Record<string, SiblingAccess>> {
  const query = new URLSearchParams([["source", first.provider], ["mode", first.permissionMode], ["build", first.buildMode ?? ""], ["account", first.accountId ?? ""], ...providers.map((id) => ["provider", id])]);
  return read(await fetch(`/api/agent-chat/sibling-access?${query}`, { cache: "no-store", signal }));
}
