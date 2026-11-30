/** A Devin thread's gate state and the answers to its two dialogs. */

export interface DevinCloudState {
  session_id: string;
  url: string;
  end_confirmed: boolean;
  may_still_be_working: boolean;
  history_choice: "" | "send" | "omit";
  history_decided_through_seq: number;
  history_choice_required: boolean;
  repository_warnings: string[];
  repository_check_digest: string;
  send_confirmation_required: boolean;
}

export interface DevinThreadState {
  mode: string;
  /** null when the CLI could not say. */
  signed_in: boolean | null;
  folder_trust: { required: boolean; settings_digest: string };
  cloud: DevinCloudState;
}

const base = (sessionId: string) => `/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/devin`;

/** The state, or null when this thread has none (the backend then decides on the send). */
export async function fetchDevinState(sessionId: string): Promise<DevinThreadState | null> {
  const res = await fetch(base(sessionId));
  return res.ok ? ((await res.json()) as DevinThreadState) : null;
}

/** false when what was shown is out of date and has to be asked again. */
async function answer(url: string, body: unknown): Promise<boolean> {
  const res = await fetch(url, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (res.status === 409) return false;
  if (!res.ok) throw new Error(`Devin answer refused (${res.status})`);
  return true;
}

export function trustDevinFolder(sessionId: string, digest: string): Promise<boolean> {
  return answer(`${base(sessionId)}/folder-trust`, { settings_digest: digest });
}

export function recordDevinCloudConsent(
  sessionId: string,
  cloud: DevinCloudState,
  historyChoice: "send" | "omit",
): Promise<boolean> {
  return answer(`${base(sessionId)}/cloud-consent`, {
    history_choice: historyChoice,
    history_decided_through_seq: cloud.history_decided_through_seq,
    repository_warnings: cloud.repository_warnings,
    repository_check_digest: cloud.repository_check_digest,
  });
}
