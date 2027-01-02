// Thin client for the trust layer (dodaios/ui/web/trust_routes.py). Shapes
// mirror dodaios/trust/* one-to-one; nothing here decides behaviour.
import { warnUnreadableCopy } from "@/lib/unreadableCopy";

export type TrustRuleKind = "tool" | "action" | "folder" | "command";

export interface TrustRule {
  id: string;
  tool: string;
  kind: TrustRuleKind;
  target: string;
  label: string;
  app: string;
  source: string;
  created_ms: number;
}

export interface AgentRule {
  agent_id: string;
  agent: string;
  pattern: string;
  app: string;
  verb: string;
  label: string;
}

export interface TrustRules {
  rules: TrustRule[];
  agent_rules: AgentRule[];
  hard_limits: string[];
}

export interface ConnectedAccount {
  id: string;
  label: string;
  category: string;
  status: "connected" | "needs_reauth";
}

export interface ProviderInUse {
  role: string;
  provider: string;
  label: string;
  local: boolean;
}

export interface PrivacyOverview {
  accounts: ConnectedAccount[];
  memory: { available: boolean; count: number; learning_paused: boolean; paused_until: string | null };
  providers: ProviderInUse[];
  cloud: ProviderInUse[];
  channels: string[];
  screen_context: boolean;
  known_recipients: number;
}

export interface KnownRecipient {
  recipient: string;
  first_ms: number;
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === "string" && body.detail) detail = body.detail;
    } catch {
      /* a plain error body is fine */
    }
    throw new Error(detail);
  }
  return warnUnreadableCopy((await res.json()) as T);
}

const json = (body: unknown): RequestInit => ({
  method: "PUT",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const fetchTrustRules = () => request<TrustRules>("/api/trust/rules");

export const revokeTrustRule = (id: string) =>
  request<{ ok: boolean; rule: TrustRule }>(`/api/trust/rules/${encodeURIComponent(id)}`, { method: "DELETE" });

export const revokeAgentRule = (agentId: string, pattern: string) =>
  request<{ ok: boolean }>(
    `/api/trust/agent-rules/${encodeURIComponent(agentId)}?pattern=${encodeURIComponent(pattern)}`,
    { method: "DELETE" },
  );

export const fetchPrivacyOverview = () => request<PrivacyOverview>("/api/trust/privacy");

export const fetchKnownRecipients = async () =>
  (await request<{ recipients: KnownRecipient[] }>("/api/trust/recipients")).recipients;

export const forgetRecipient = (recipient: string) =>
  request<{ ok: boolean }>(`/api/trust/recipients?recipient=${encodeURIComponent(recipient)}`, { method: "DELETE" });

export interface ActionReceipt {
  id: string;
  state: "backed" | "none" | "read";
  kind: string;
  summary: string;
  evidence: Record<string, unknown>;
  links: string[];
}

export interface AuditEntry {
  seq: number;
  id: string;
  ts_ms: number;
  day: string;
  tool: string;
  action: string;
  origin: "owner" | "routine" | "trigger" | "agent";
  origin_detail: string;
  approval: string;
  approval_by: string;
  tier: string;
  effect: string;
  outcome: string;
  error: string;
  duration_ms: number;
  args_preview: string;
  receipt: ActionReceipt | null;
}

export interface AuditPage {
  entries: AuditEntry[];
  next_before: number | null;
  days: string[];
  tools: string[];
  chain: { ok: boolean; rows: number; broken_at: number | null; unsealed?: [number, number][] };
}

export interface AuditFilter {
  day?: string;
  tool?: string;
  origin?: string;
  before?: number;
}

export function auditQuery(filter: AuditFilter): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filter)) {
    if (value) params.set(key, String(value));
  }
  const text = params.toString();
  return text ? `?${text}` : "";
}

/** Read-only: the audit log has no write route. */
export const fetchAudit = (filter: AuditFilter) => request<AuditPage>(`/api/trust/audit${auditQuery(filter)}`);

export const auditExportUrl = (format: "csv" | "json", filter: AuditFilter) => {
  const query = auditQuery({ ...filter, before: undefined });
  return `/api/trust/audit/export${query ? `${query}&` : "?"}format=${format}`;
};

export type SelfChangeState = "proposed" | "trial" | "live" | "reverted" | "blocked";
export type SelfChangeSurface =
  | "skill"
  | "prompt"
  | "instructions"
  | "tool"
  | "code"
  | "config"
  | "routine"
  | "agent"
  | "coding_policy"
  | "folio_policy"
  | "parameter"
  | "lesson";

export interface SelfChange {
  id: string;
  surface: SelfChangeSurface;
  target: string;
  version: number;
  diff: string;
  author: string;
  turn: string;
  reason: string;
  state: SelfChangeState;
  /** What a proposed change waits for: a measurement, or a check nothing here can make. */
  waits: "" | "measurement" | "check";
  core: boolean;
  core_reasons: string[];
  gate: { status?: string; checks?: { name: string; status: string; detail: string }[] };
  note: string;
  created_ms: number;
  updated_ms: number;
}

export interface SelfChangeSummary {
  total: number;
  candidates: number;
  not_applied: number;
  on_trial: number;
  live: number;
  reverted: number;
  blocked: number;
}

/** The self-change registry (dodaios/self_change). Recording and grading have no route. */
export const fetchSelfChanges = () =>
  request<{ changes: SelfChange[]; summary: SelfChangeSummary }>("/api/self-change");

const post = (url: string, body?: unknown) =>
  request<{ ok: boolean; reverted?: SelfChange[] }>(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

export const decideSelfChange = (id: string, action: "keep" | "rollback") =>
  post(`/api/self-change/${encodeURIComponent(id)}/${action}`);

export const rollbackSelfChangesSince = (sinceMs: number) =>
  post("/api/self-change/rollback-since", { since_ms: sinceMs });

// ---- Credentials (dodaios/credential_broker): handles and states, never values.

export interface CredentialBackendStatus {
  name: "local" | "bitwarden" | "1password";
  installed: boolean;
  unlocked: boolean;
  state: "ready" | "locked" | "not_installed" | "unavailable";
}

export interface CredentialHandle {
  handle: string;
  domain: string;
  account: string;
  label: string;
  backend: string;
  has_totp: boolean;
  agent_id: string;
  agent: string;
}

export interface CredentialSiteRule {
  id: string;
  agent_id: string;
  agent: string;
  domain: string;
  handle: string;
  otp_from_mail: boolean;
  created_ms: number;
}

export interface CredentialsOverview {
  backend: string;
  backends: CredentialBackendStatus[];
  handles: CredentialHandle[];
  rules: CredentialSiteRule[];
  error: string;
}

export const fetchCredentials = () => request<CredentialsOverview>("/api/trust/credentials");

export const setCredentialBackend = (name: string) =>
  request<{ ok: boolean }>("/api/trust/credentials/backend", json({ name }));

/** The owner's own unlock key, kept in memory by the server; an empty key locks. */
export const setCredentialSession = (backend: string, key: string) =>
  request<{ ok: boolean }>("/api/trust/credentials/session", json({ backend, key }));

export const revokeCredentialRule = (id: string) =>
  request<{ ok: boolean }>(`/api/trust/credentials/rules/${encodeURIComponent(id)}`, { method: "DELETE" });

export const setCredentialOtpMail = (id: string, on: boolean) =>
  request<{ ok: boolean }>(`/api/trust/credentials/rules/${encodeURIComponent(id)}/otp-mail`, json({ on }));

// ---- Vault (dodaios/society/credentials.py, the owner's own): names and kinds, never values.

export type SecretKind =
  | "api_key"
  | "token"
  | "client_id"
  | "client_secret"
  | "password"
  | "connection_string"
  | "webhook_url"
  | "private_key"
  | "other";

export interface VaultSecret {
  /** The environment variable the assistant uses it by. */
  env: string;
  label: string;
  kind: SecretKind;
  note?: string;
  created_ms: number;
  updated_ms: number;
  /** False when the index lists it but the system store lost the value. */
  present: boolean;
}

export interface VaultLogin {
  key: string;
  label: string;
  url: string;
  domain: string;
  created_ms: number;
  updated_ms: number;
  /** False when the index lists it but the system store lost a value. */
  present?: boolean;
  /** Bound to one address, and only the site's front page was given for it. */
  front_page_only?: boolean;
}

export interface VaultOverview {
  secrets: VaultSecret[];
  logins: VaultLogin[];
  kinds: SecretKind[];
}

export const fetchVault = () => request<VaultOverview>("/api/trust/vault");

/** Saves (or replaces) one secret; the value goes one way, the reply carries only its name. */
export const storeVaultSecret = (env: string, body: { value: string; label: string; kind: SecretKind; note: string }) =>
  request<{ ok: boolean; secret: Omit<VaultSecret, "present"> }>(`/api/trust/vault/secrets/${encodeURIComponent(env)}`, json(body));

export const deleteVaultSecret = (env: string) =>
  request<{ ok: boolean }>(`/api/trust/vault/secrets/${encodeURIComponent(env)}`, { method: "DELETE" });

export const storeVaultLogin = (body: { label: string; url: string; username: string; password: string }) =>
  request<{ ok: boolean; login: VaultLogin }>("/api/trust/vault/logins", json(body));

export const deleteVaultLogin = (key: string) =>
  request<{ ok: boolean }>(`/api/trust/vault/logins/${encodeURIComponent(key)}`, { method: "DELETE" });

/** "Google AI Studio API key" → "GOOGLE_AI_STUDIO_API_KEY", the name the assistant uses. */
export function envNameFor(label: string): string {
  const base = label
    .normalize("NFKD")
    .replace(/[̀-ͯ]/g, "")
    .toUpperCase()
    .replace(/[^A-Z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 60)
    .replace(/_+$/g, "");
  if (!base) return "";
  return /^[A-Z]/.test(base) ? base : `SECRET_${base}`.slice(0, 64);
}
