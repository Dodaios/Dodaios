import { json } from "./agentChatApi";

/**
 * The two-step limit card's API (limit-resume-provider-picker) and the
 * Devin auto-retry progress it carries (devin-queue-auto-retry). Kept out of
 * agentChatApi.ts, which is already over the file-size ratchet.
 */

/** One window's honest reading on a limit-card provider row. */
export interface LimitResumeSideWindow {
  left_pct: number;
  resets_at: string | null;
  severity: string;
}

/** One provider row of the two-step limit card's step 1. */
export interface LimitResumePickerRow {
  provider: string;
  label: string;
  runner: string;
  agent: string;
  billing: "plan" | "local" | "metered";
  rate: { input: number; output: number } | null;
  account_id: string;
  account_label: string;
  extra_accounts: number;
  short: LimitResumeSideWindow | null;
  weekly: LimitResumeSideWindow | null;
  reading: string;
  as_of: number | null;
  spent: boolean;
  pickable: boolean;
  current?: boolean;
}

/** The `limit_resume.picker` block of the limit card (version 1). */
export interface LimitResumePicker {
  version: number;
  spent_provider: string;
  runner: string;
  model: string;
  other_account: { account_id: string; account_label: string } | null;
  providers: LimitResumePickerRow[];
}

/** Live progress of a Devin auto-retry, from `limit_resume_retry` events. */
export interface LimitResumeRetryProgress {
  tries: number;
  next_try_at: string;
  queued: boolean;
  in_flight: boolean;
  credit_warning: boolean;
  stop_reason: string;
  stop_detail: string;
  settled: boolean;
}

/** The `limit_resume` payload of a `question_required` event. */
export interface LimitResumeInfo {
  pending_id: string;
  runner: string;
  provider: string;
  model: string;
  provider_label: string;
  model_label: string;
  resets_at: string;
  picker: LimitResumePicker | null;
  retry: boolean;
  retry_state: Record<string, unknown>;
  progress?: LimitResumeRetryProgress | null;
}

/** What step 2 may offer after a fresh read of one provider. */
export interface LimitResumePreview {
  ok: boolean;
  reason?: string;
  provider?: string;
  provider_label?: string;
  account_id?: string;
  account_label?: string;
  reading?: string;
  as_of?: number | null;
  short?: LimitResumeSideWindow | null;
  weekly?: LimitResumeSideWindow | null;
  models?: {
    id: string;
    label: string;
    suggested: boolean;
    limited: boolean;
    limited_until: string;
    billing: string;
  }[];
}

/** The card's one final decision (ADR-0002 of limit-resume-provider-picker). */
export type LimitResumeDecision =
  | { kind: "wait" }
  | { kind: "never" }
  | { kind: "stop" }
  | { kind: "retry" }
  | { kind: "switch"; provider: string; model: string; account_id?: string };

function limitResumeUrl(sessionId: string): string {
  return `/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/limit-resume`;
}

/** Step 2's read-only preview: fresh usage read plus the account's models. */
export async function previewLimitResume(
  sessionId: string,
  pendingId: string,
  provider: string,
  accountId = "",
): Promise<LimitResumePreview> {
  return json(
    await fetch(`${limitResumeUrl(sessionId)}/preview`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pending_id: pendingId, provider, account_id: accountId }),
    }),
    "limit-resume-failed",
  );
}

/** Apply the card's final decision once; the first completed answer wins. */
export async function decideLimitResume(
  sessionId: string,
  pendingId: string,
  decision: LimitResumeDecision,
): Promise<{ ok: boolean; reason?: string }> {
  return json(
    await fetch(`${limitResumeUrl(sessionId)}/decision`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pending_id: pendingId, decision }),
    }),
    "limit-resume-failed",
  );
}
