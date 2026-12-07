export type ServiceStatus =
  | "not_connected"
  | "waiting_for_sign_in"
  | "connected_awaiting_verification"
  | "verified"
  | "expired"
  | "failed"
  | "unsupported";

export interface AccountServiceSpec {
  id: string;
  label: string;
  connection_method: string;
  connection_summary: string;
  plugin_id?: string | null;
  cli_platform?: string | null;
  official_url?: string | null;
  supports_identity_check: boolean;
  supported: boolean;
  support_reason?: string | null;
}

export interface AccountServiceState {
  service_id: string;
  label: string;
  status_label: string;
  connection_method: string;
  status: ServiceStatus;
  verified_email?: string | null;
  expected_email: string;
  identity_mismatch: boolean;
  mismatch_message?: string | null;
  capability_state?: string | null;
  capability_reason?: string | null;
  last_error?: string | null;
  last_checked_at?: string | null;
  flow_id?: string | null;
  custom_connector_id?: string | null;
  custom_url?: string | null;
  supported: boolean;
  support_reason?: string | null;
}

export interface ApprovedAccount {
  id: string;
  email: string;
  display_name: string;
  selected: boolean;
  chrome_profile_dir?: string | null;
  chrome_profile_name?: string | null;
  character_id?: string | null;
  agent_account_ids: Record<string, string>;
  selected_services: string[];
  services: Record<string, AccountServiceState>;
  custom_services: Array<{ id: string; label: string; url: string; method: string }>;
}

export interface ChromeProfileMetadata {
  directory: string;
  name: string;
  gaia_name: string;
  email: string;
  active_time: number;
  hosted_domain: string;
  is_managed: boolean;
  avatar_icon: string;
  matched_account_id?: string | null;
  matched_account_email?: string | null;
}

export interface ChromeDiscoveryResponse {
  available: boolean;
  metadata_only: boolean;
  last_used?: string | null;
  profiles: ChromeProfileMetadata[];
}

export interface WizardSummary {
  total_approved: number;
  selected_count: number;
  status_counts: Record<ServiceStatus, number>;
  mismatches: Array<{
    account_id: string;
    expected_email: string;
    verified_email?: string | null;
    service_id: string;
    label?: string;
    message?: string;
  }>;
  service_catalog: AccountServiceSpec[];
}

export interface AccountsPayload {
  accounts: ApprovedAccount[];
  summary: WizardSummary;
  approved_emails: string[];
  service_catalog: AccountServiceSpec[];
  statuses: ServiceStatus[];
}

export interface AgentAccountContext {
  agent_id: string;
  account_id?: string | null;
  account_email?: string | null;
  chrome_profile_dir?: string | null;
  agent_account_ids: Record<string, string>;
}

function formatHttpError(body: { detail?: unknown }, status: number): string {
  const detail = body.detail;
  let message = "";
  if (typeof detail === "string" && detail.trim()) {
    message = detail.trim();
  } else if (Array.isArray(detail) && detail[0] && typeof detail[0] === "object" && "msg" in detail[0]) {
    message = String((detail[0] as { msg?: unknown }).msg ?? "");
  }
  if (status === 401) {
    return message ? `${message} (HTTP 401)` : "Authentication required (HTTP 401)";
  }
  if (status === 503) {
    return message ? `${message} (HTTP 503)` : "Accounts service unavailable (HTTP 503)";
  }
  if (status === 400) {
    return message ? `${message} (HTTP 400)` : "Invalid account request (HTTP 400)";
  }
  return message || `HTTP ${status}`;
}

async function reqJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
  if (!res.ok) {
    throw new Error(formatHttpError(body, res.status));
  }
  return body as T;
}

export function fetchAccounts(): Promise<AccountsPayload> {
  return reqJson<AccountsPayload>("/api/accounts");
}

export function discoverChromeProfiles(autoBind = false): Promise<ChromeDiscoveryResponse> {
  return reqJson<ChromeDiscoveryResponse>(
    `/api/accounts/chrome-profiles?auto_bind=${autoBind ? "true" : "false"}`,
  );
}

export function selectApprovedAccount(
  accountId: string,
  input: { selected: boolean; services?: string[]; display_name?: string },
): Promise<{ ok: boolean; account: ApprovedAccount; summary: WizardSummary }> {
  return reqJson(`/api/accounts/${encodeURIComponent(accountId)}/select`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
}

export function bindAccountChromeProfile(
  accountId: string,
  input: { profile_dir: string | null; profile_name?: string | null },
): Promise<{ ok: boolean; account: ApprovedAccount }> {
  return reqJson(`/api/accounts/${encodeURIComponent(accountId)}/chrome-profile`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
}

export function bindAccountCharacter(
  accountId: string,
  characterId: string | null,
): Promise<{ ok: boolean; account: ApprovedAccount }> {
  return reqJson(`/api/accounts/${encodeURIComponent(accountId)}/character`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ character_id: characterId }),
  });
}

export function registerAccountCustomService(
  accountId: string,
  input: { service_id: string; label: string; url?: string; method?: string },
): Promise<{ ok: boolean; account: ApprovedAccount }> {
  return reqJson(`/api/accounts/${encodeURIComponent(accountId)}/custom-services`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
}

export function startAccountServiceConnect(
  accountId: string,
  serviceId: string,
  openBrowser = true,
): Promise<{
  ok: boolean;
  kind?: string;
  flow_id?: string;
  open_url?: string | null;
  opened_by_server?: boolean;
  user_code?: string | null;
  state: AccountServiceState;
  error?: string;
}> {
  return reqJson(
    `/api/accounts/${encodeURIComponent(accountId)}/services/${encodeURIComponent(serviceId)}/connect/start`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ open_browser: openBrowser }),
    },
  );
}

export function verifyAccountService(
  accountId: string,
  serviceId: string,
  confirmBrowser = false,
): Promise<{ ok: boolean; state: AccountServiceState }> {
  return reqJson(
    `/api/accounts/${encodeURIComponent(accountId)}/services/${encodeURIComponent(serviceId)}/verify`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirm_browser: confirmBrowser }),
    },
  );
}

export function disconnectAccountService(
  accountId: string,
  serviceId: string,
): Promise<{ ok: boolean; state: AccountServiceState }> {
  return reqJson(
    `/api/accounts/${encodeURIComponent(accountId)}/services/${encodeURIComponent(serviceId)}`,
    { method: "DELETE" },
  );
}

export function bindAgentAccount(
  agentId: string,
  accountId: string | null,
): Promise<{
  ok: boolean;
  binding: {
    agent_id: string;
    account_id: string | null;
    account_email: string | null;
    chrome_profile_dir?: string | null;
  };
}> {
  return reqJson(`/api/accounts/agents/${encodeURIComponent(agentId)}/binding`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ account_id: accountId }),
  });
}

export function fetchAgentAccountContext(agentId: string): Promise<AgentAccountContext> {
  return reqJson<AgentAccountContext>(`/api/accounts/agents/${encodeURIComponent(agentId)}/context`);
}
