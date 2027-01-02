/**
 * Thin client & target helpers for provider-cloud coding threads
 * (`/api/agent-chat/cloud/*` and `/api/agent-chat/sessions/{id}/cloud/*`).
 */
import type { AgentChatSurface } from "./agentChatApi";

/** Provider-cloud execution metadata published per runner by `/api/agent-chat/catalog`. */
export interface CloudCapability {
  label: string;
  mode: "stream" | "session" | "task";
  requires_env: boolean;
  supports_env: boolean;
  portal_url: string;
  /** One session's web page is this prefix plus the vendor's session id. */
  session_url_prefix?: string;
  supports_apply: boolean;
  supports_diff: boolean;
  supports_model?: boolean;
  supports_effort?: boolean;
  supports_live_reattach?: boolean;
  supports_approvals?: boolean;
  supports_permission_mode?: boolean;
  /** A cloud session can come to this computer with its branch and conversation (teleport). */
  continues_locally?: boolean;
}

export interface CloudEnvironmentOption {
  id: string;
  label: string;
  detail: string;
}

export interface CloudEnvironmentsResponse {
  capability: CloudCapability | null;
  environments: CloudEnvironmentOption[];
  portal_url: string;
}

export interface CloudStatusResponse {
  runner: string;
  mode: string;
  task_id: string;
  status: string;
  url: string;
  summary: string;
  can_diff: boolean;
  can_apply: boolean;
}

export interface CloudDiffResponse {
  task_id: string;
  diff: string;
}

export interface CloudApplyResponse {
  ok: boolean;
  applied: boolean;
  task_id: string;
  output: string;
  command: string;
  url: string;
}

export interface CloudSyncResponse {
  ok: boolean;
  syncing: boolean;
  running: boolean;
}

export interface CloudSyncResponse {
  ok: boolean;
  syncing: boolean;
  running: boolean;
}

/**
 * The web page of one cloud session (Claude Cloud, Codex Cloud, Devin Cloud):
 * the vendor's own address when it reported one, else the capability's session
 * prefix plus its id, else the cloud's home page. Empty when nothing is known.
 */
export function cloudSessionUrl(cloud: CloudCapability | null | undefined, vendorSession?: string | null): string {
  if (!cloud) return "";
  const sid = (vendorSession ?? "").trim();
  if (sid.startsWith("https://") || sid.startsWith("http://")) return sid;
  if (sid && cloud.session_url_prefix) return `${cloud.session_url_prefix}${encodeURIComponent(sid)}`;
  const portal = cloud.portal_url ?? "";
  // A catalog from before `session_url_prefix` still gives the usual address.
  if (sid && portal && cloud.mode === "session") return `${portal.replace(/\/$/, "")}/${encodeURIComponent(sid)}`;
  if (sid && portal && cloud.mode === "task") return `${portal.replace(/\/$/, "")}/tasks/${encodeURIComponent(sid)}`;
  return portal;
}

export const CLOUD_TARGET = "cloud";
export const CLOUD_PREFIX = "cloud:";

/** Whether a thread's `computerId` targets its provider's subscription cloud. */
export function isCloudTarget(computerId?: string | null): boolean {
  const raw = (computerId ?? "").trim();
  return raw === CLOUD_TARGET || raw.startsWith(CLOUD_PREFIX);
}

/** Extract the optional environment/project ID from `cloud:<env>`. */
export function cloudEnvOf(computerId?: string | null): string {
  const raw = (computerId ?? "").trim();
  return raw.startsWith(CLOUD_PREFIX) ? raw.slice(CLOUD_PREFIX.length).trim() : "";
}

/** Build the wire target string (`cloud` or `cloud:<env>`). */
export function makeCloudTarget(env = ""): string {
  const cleaned = env.trim();
  return cleaned ? `${CLOUD_PREFIX}${cleaned}` : CLOUD_TARGET;
}

async function readJson<T>(res: Response, fallback: string): Promise<T> {
  if (!res.ok) {
    let detail = fallback;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body?.detail === "string" && body.detail.trim()) detail = body.detail;
    } catch {
      /* non-JSON error body; keep fallback message */
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export async function fetchCloudEnvironments(
  provider: string,
  surface: AgentChatSurface = "agent",
  accountId = "",
): Promise<CloudEnvironmentsResponse> {
  const params = new URLSearchParams({ provider, surface });
  if (accountId) params.set("account_id", accountId);
  return readJson(
    await fetch(`/api/agent-chat/cloud/environments?${params.toString()}`, { cache: "no-store" }),
    "cloud-environments-failed",
  );
}

export async function fetchSessionCloudStatus(sessionId: string): Promise<CloudStatusResponse> {
  return readJson(
    await fetch(`/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/cloud/status`, { cache: "no-store" }),
    "cloud-status-failed",
  );
}

export async function fetchSessionCloudDiff(sessionId: string): Promise<CloudDiffResponse> {
  return readJson(
    await fetch(`/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/cloud/diff`, { cache: "no-store" }),
    "cloud-diff-failed",
  );
}

export async function applySessionCloudResult(sessionId: string): Promise<CloudApplyResponse> {
  return readJson(
    await fetch(`/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/cloud/apply`, { method: "POST" }),
    "cloud-apply-failed",
  );
}

export async function syncSessionCloud(sessionId: string): Promise<CloudSyncResponse> {
  return readJson(
    await fetch(`/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/cloud/sync`, { method: "POST" }),
    "cloud-sync-failed",
  );
}
