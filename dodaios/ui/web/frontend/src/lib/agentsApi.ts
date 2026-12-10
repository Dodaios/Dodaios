/**
 * Typed REST + WebSocket client for Dodaios Agents (`/api/agents`).
 *
 * Wire shapes mirror `dodaios/agent_studio/models.py` and `agents_routes.py`
 * verbatim using snake_case JSON fields. WebSocket connections share Dodaios's
 * tab-wide connect budget (`connectBudget.ts`) and WebKit one-time ticket
 * retry on 4401 (`mintWsTicket` from `ws.ts`).
 */

import {
  MAX_BACKOFF_MS,
  MIN_BACKOFF_MS,
  jitteredDelay,
  requestConnect,
} from "@/lib/connectBudget";
import { mintWsTicket } from "@/lib/ws";

// ── Shared Domain Types ────────────────────────────────────────────────────

export type RunnerKind = "brain" | "api" | "cli" | "acp";
export type CostMeteringMode = "metered" | "plan_included" | "none";

export interface RunnerCapabilities {
  streaming: boolean;
  mid_run_steer: boolean;
  tool_approval: boolean;
  subthreads: boolean;
  cost_metering: CostMeteringMode;
}

export interface RunnerDescriptor {
  id: string;
  kind: RunnerKind;
  label: string;
  available: boolean;
  capabilities: RunnerCapabilities;
  unavailable_reason: string | null;
}

export type EnvironmentTier = "local_workspace" | "container_sandbox" | "remote_ssh";
export type WorkspaceMode = "isolated_dir" | "git_worktree" | "attached_repo";
export type NetworkPolicy = "default" | "none" | "limited";

export interface EnvironmentConfig {
  tier: EnvironmentTier;
  workspace_mode: WorkspaceMode;
  repo_path: string | null;
  network_policy: NetworkPolicy;
  pinned_packages: string[];
}

export type TeamRole = "standalone" | "coordinator" | "specialist";
export type AgentStatus = "idle" | "running" | "waiting_approval" | "rescheduled" | "error";
export type ToolPolicy = "ask" | "auto_review" | "always_ask" | "bypass_safe";
export type ToolOverrideMode = "always_allow" | "always_ask";
export type RoutineAutonomy = "approval_required" | "budget_autonomous" | "manual_only";

export interface AgentSummary {
  id: string;
  name: string;
  description: string;
  team_id: string | null;
  team_role: TeamRole;
  status: AgentStatus;
  current_version: number;
  runner_id: string;
  model_override: string | null;
  environment: EnvironmentConfig;
  tool_policy: ToolPolicy;
  tool_overrides: Record<string, ToolOverrideMode>;
  review_rules: string[];
  routine_autonomy: RoutineAutonomy;
  budget_usd_cap: number;
  tint_index: number | null;
  active_session_id: string | null;
  pending_approvals: number;
  unread_attention: boolean;
  last_active_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface AgentVersionRecord {
  version: number;
  instructions: string;
  runner_id: string;
  model_override: string | null;
  environment: EnvironmentConfig;
  tool_policy: ToolPolicy;
  tool_overrides: Record<string, ToolOverrideMode>;
  skills: string[];
  review_rules?: string[];
  routine_autonomy?: RoutineAutonomy;
  budget_usd_cap?: number;
  change_note: string;
  created_at: string;
}

export interface AgentDetail extends AgentSummary {
  instructions: string;
  skills: string[];
  versions: AgentVersionRecord[];
}

export interface TeamSummary {
  id: string;
  name: string;
  description: string;
  hub_agent_id: string;
  member_ids: string[];
  budget_usd_cap: number;
  created_at: string;
}

export type SessionState =
  | "idle"
  | "running"
  | "waiting_approval"
  | "rescheduled"
  | "terminated";

export type RetryStatus = "retrying" | "exhausted" | "terminal";

export type SessionErrorCode =
  | "rate_limit"
  | "network"
  | "provider_error"
  | "sandbox_unavailable"
  | "budget_exceeded"
  | "permission_denied"
  | "timeout"
  | "internal";

export interface SessionErrorPayload {
  code: SessionErrorCode | string;
  retry_status: RetryStatus;
  message: string;
  recoverable: boolean;
}

export interface AgentSession {
  id: string;
  agent_id: string;
  agent_version: number;
  title: string;
  state: SessionState;
  step_count: number;
  total_tokens: number;
  total_cost_usd: number;
  last_seq: number;
  retry_status: RetryStatus | null;
  last_error: string | SessionErrorPayload | null;
  workspace_root: string;
  created_at: string;
  updated_at: string;
}

export type AgentEventKind =
  | "user_message"
  | "assistant_delta"
  | "assistant_message"
  | "thinking_delta"
  | "tool_call"
  | "tool_result"
  | "approval_requested"
  | "approval_resolved"
  | "steer_queued"
  | "session_state"
  | "session_error"
  | "artifact_created"
  | "system_notice";

export interface ArtifactRef {
  name: string;
  rel_path: string;
  size: number;
  sha256: string;
}

export interface UserMessagePayload {
  text: string;
  attachments?: ArtifactRef[];
}

export interface AssistantDeltaPayload {
  turn_id: string;
  delta: string;
}

export interface AssistantMessagePayload {
  turn_id: string;
  text: string;
  tokens: number;
  cost_usd: number;
  step_count: number;
}

export interface ThinkingDeltaPayload {
  turn_id: string;
  delta: string;
}

export interface ToolCallPayload {
  turn_id: string;
  call_id: string;
  tool_name: string;
  arguments: Record<string, unknown>;
  step: number;
}

export interface ToolResultPayload {
  turn_id: string;
  call_id: string;
  tool_name: string;
  ok: boolean;
  output: string;
  duration_ms: number;
  diff: string | null;
}

export type ApprovalRiskTier = "ask" | "confirm";
export type ApprovalDecision = "allow_once" | "always_allow" | "deny";
export type ApprovalStatus = "pending" | "allow_once" | "always_allow" | "deny";

export interface ApprovalRequestedPayload {
  approval_id: string;
  call_id?: string;
  tool_name: string;
  summary: string;
  target: string;
  arguments: Record<string, unknown>;
  risk_tier: ApprovalRiskTier;
  created_at_ms: number;
}

export interface ApprovalResolvedPayload {
  approval_id: string;
  decision: ApprovalDecision;
  rule_saved: string | null;
}

export interface SteerQueuedPayload {
  text: string;
  applied: boolean;
}

export interface SessionStatePayload {
  state: SessionState;
  step_count?: number;
  total_cost_usd?: number;
  total_tokens?: number;
}

export type ArtifactBucket = "uploads" | "outputs";

export interface ArtifactEntry extends ArtifactRef {
  bucket: ArtifactBucket;
  created_at?: string;
}

export interface AgentEvent {
  session_id: string;
  seq: number;
  kind: AgentEventKind;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface AgentApproval {
  id: string;
  session_id: string;
  agent_id: string;
  call_id?: string;
  tool_name: string;
  summary: string;
  target: string;
  arguments: Record<string, unknown>;
  risk_tier: ApprovalRiskTier;
  status: ApprovalStatus;
  decision: ApprovalDecision | null;
  rule_saved: string | null;
  created_at_ms: number;
  created_at: string;
  resolved_at: string | null;
}

export interface StarterTemplate {
  id: string;
  name: string;
  description: string;
  is_team: boolean;
  team_role: TeamRole;
  default_runner_id: string;
  default_tool_policy: ToolPolicy;
  default_environment: EnvironmentConfig;
  instructions: string;
  skills: string[];
  suggested_prompt: string;
}

export interface DailyOverviewPoint {
  date: string;
  sessions: number;
  errors: number;
  spend_usd: number;
}

export interface EnvironmentProbeStatus {
  available: boolean;
  detail: string;
}

export interface OverviewMetrics {
  window_days: number;
  sessions_total: number;
  active_sessions: number;
  error_rate: number | null;
  terminal_errors: number;
  total_runs: number;
  agents_total: number;
  agents_active: number;
  spend_usd: number;
  active_seconds: number;
  pending_approvals: number;
  daily_series: DailyOverviewPoint[];
  environment_probes: {
    local_workspace: EnvironmentProbeStatus;
    container_sandbox: EnvironmentProbeStatus;
    remote_ssh: EnvironmentProbeStatus;
  };
}

// ── Request & Response DTOs ────────────────────────────────────────────────

export interface AgentsListResponse {
  agents: AgentSummary[];
  teams: TeamSummary[];
}

export interface CreateAgentRequest {
  prompt?: string;
  template_id?: string;
  name?: string;
  description?: string;
  instructions?: string;
  runner_id?: string;
  model_override?: string | null;
  environment?: Partial<EnvironmentConfig>;
  tool_policy?: ToolPolicy;
  tool_overrides?: Record<string, ToolOverrideMode | string>;
  review_rules?: string[];
  skills?: string[];
  routine_autonomy?: RoutineAutonomy;
  budget_usd_cap?: number;
  tint_index?: number | null;
}

export interface CreateAgentResponse {
  agent: AgentDetail;
  session: AgentSession;
}

export interface CreateTeamRequest {
  prompt?: string;
  template_id?: string;
  name?: string;
  description?: string;
  runner_id?: string;
  budget_usd_cap?: number;
}

export interface CreateTeamResponse {
  team: TeamSummary;
  agents: AgentDetail[];
  hub_session: AgentSession;
}

export interface UpdateAgentRequest {
  name?: string;
  description?: string;
  instructions?: string;
  runner_id?: string;
  model_override?: string | null;
  clear_model_override?: boolean;
  environment?: Partial<EnvironmentConfig>;
  tool_policy?: ToolPolicy;
  tool_overrides?: Record<string, ToolOverrideMode | string>;
  review_rules?: string[];
  routine_autonomy?: RoutineAutonomy;
  skills?: string[];
  budget_usd_cap?: number;
  tint_index?: number | null;
  clear_tint_index?: boolean;
  change_note?: string;
}

export interface SessionSnapshotResponse {
  session: AgentSession;
  events: AgentEvent[];
  pending_approvals: AgentApproval[];
  artifacts: ArtifactEntry[];
}

export interface SendMessageResponse {
  event: AgentEvent;
  session: AgentSession;
}

export type SessionControlAction = "pause" | "resume" | "steer" | "stop";

export interface SessionControlRequest {
  action: SessionControlAction;
  text?: string;
}

export interface SessionControlResponse {
  session: AgentSession;
}

export interface ResolveApprovalRequest {
  decision: ApprovalDecision;
  save_rule?: string;
}

export interface ResolveApprovalResponse {
  approval: AgentApproval;
  session: AgentSession;
}

export interface SessionArtifactsResponse {
  uploads: ArtifactEntry[];
  outputs: ArtifactEntry[];
}

// ── HTTP Helper ────────────────────────────────────────────────────────────

export class AgentsApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code: string = "",
  ) {
    super(message);
    this.name = "AgentsApiError";
  }
}

const BASE = "/api/agents";
const enc = encodeURIComponent;

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const isForm = typeof FormData !== "undefined" && init?.body instanceof FormData;
  const headers: HeadersInit | undefined =
    init?.body && !isForm
      ? { "Content-Type": "application/json", ...init.headers }
      : init?.headers;

  const res = await fetch(`${BASE}${path}`, {
    credentials: "same-origin",
    ...init,
    headers,
  });

  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    let code = "";
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === "string" && body.detail.trim()) {
        detail = body.detail;
      } else if (body.detail && typeof body.detail === "object") {
        const structured = body.detail as { code?: unknown; message?: unknown };
        if (typeof structured.code === "string") code = structured.code;
        if (typeof structured.message === "string" && structured.message.trim()) {
          detail = structured.message;
        }
      }
    } catch {
      /* non-JSON error body: fall back to HTTP status */
    }
    throw new AgentsApiError(detail, res.status, code);
  }

  const raw = await res.text();
  return (raw ? JSON.parse(raw) : null) as T;
}

// ── REST Functions ─────────────────────────────────────────────────────────

export function fetchAgentsOverview(days = 30, signal?: AbortSignal): Promise<OverviewMetrics> {
  const clamped = Math.max(1, Math.min(365, Math.round(days)));
  return apiFetch<OverviewMetrics>(`/overview?days=${clamped}`, { signal });
}

export async function fetchAgentRunners(signal?: AbortSignal): Promise<RunnerDescriptor[]> {
  const data = await apiFetch<{ runners?: RunnerDescriptor[] }>("/runners", { signal });
  return Array.isArray(data.runners) ? data.runners : [];
}

export async function fetchAgentTemplates(signal?: AbortSignal): Promise<StarterTemplate[]> {
  const data = await apiFetch<{ templates?: StarterTemplate[] }>("/templates", { signal });
  return Array.isArray(data.templates) ? data.templates : [];
}

export async function fetchAgentsList(signal?: AbortSignal): Promise<AgentsListResponse> {
  const data = await apiFetch<Partial<AgentsListResponse>>("", { signal });
  return {
    agents: Array.isArray(data.agents) ? data.agents : [],
    teams: Array.isArray(data.teams) ? data.teams : [],
  };
}

export function createAgent(input: CreateAgentRequest): Promise<CreateAgentResponse> {
  return apiFetch<CreateAgentResponse>("", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export function createAgentTeam(input: CreateTeamRequest): Promise<CreateTeamResponse> {
  return apiFetch<CreateTeamResponse>("/teams", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export function fetchAgentDetail(agentId: string, signal?: AbortSignal): Promise<AgentDetail> {
  return apiFetch<AgentDetail>(`/${enc(agentId)}`, { signal });
}

export function updateAgent(agentId: string, patch: UpdateAgentRequest): Promise<AgentDetail> {
  return apiFetch<AgentDetail>(`/${enc(agentId)}`, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
}

export function rollbackAgent(agentId: string, version: number): Promise<AgentDetail> {
  return apiFetch<AgentDetail>(`/${enc(agentId)}/rollback`, {
    method: "POST",
    body: JSON.stringify({ version }),
  });
}

export function deleteAgent(agentId: string): Promise<{ deleted: boolean }> {
  return apiFetch<{ deleted: boolean }>(`/${enc(agentId)}`, {
    method: "DELETE",
  });
}

export async function fetchAgentSessions(
  agentId: string,
  signal?: AbortSignal,
): Promise<AgentSession[]> {
  const data = await apiFetch<{ sessions?: AgentSession[] }>(`/${enc(agentId)}/sessions`, {
    signal,
  });
  return Array.isArray(data.sessions) ? data.sessions : [];
}

export function createAgentSession(agentId: string, title?: string): Promise<AgentSession> {
  return apiFetch<AgentSession>(`/${enc(agentId)}/sessions`, {
    method: "POST",
    body: JSON.stringify(title ? { title } : {}),
  });
}

export async function fetchAgentSession(
  sessionId: string,
  signal?: AbortSignal,
): Promise<SessionSnapshotResponse> {
  const data = await apiFetch<SessionSnapshotResponse>(`/sessions/${enc(sessionId)}`, { signal });
  return {
    session: data.session,
    events: Array.isArray(data.events) ? data.events : [],
    pending_approvals: Array.isArray(data.pending_approvals) ? data.pending_approvals : [],
    artifacts: Array.isArray(data.artifacts) ? data.artifacts : [],
  };
}

export function sendAgentMessage(
  sessionId: string,
  text: string,
  attachments?: string[],
): Promise<SendMessageResponse> {
  return apiFetch<SendMessageResponse>(`/sessions/${enc(sessionId)}/messages`, {
    method: "POST",
    body: JSON.stringify(attachments && attachments.length > 0 ? { text, attachments } : { text }),
  });
}

export function uploadSessionAttachment(sessionId: string, file: File): Promise<ArtifactEntry> {
  const form = new FormData();
  form.append("file", file, file.name);
  return apiFetch<ArtifactEntry>(`/sessions/${enc(sessionId)}/attachments`, {
    method: "POST",
    body: form,
  });
}

export function controlAgentSession(
  sessionId: string,
  req: SessionControlRequest,
): Promise<SessionControlResponse> {
  return apiFetch<SessionControlResponse>(`/sessions/${enc(sessionId)}/control`, {
    method: "POST",
    body: JSON.stringify(req),
  });
}

export function resolveAgentApproval(
  sessionId: string,
  approvalId: string,
  req: ResolveApprovalRequest,
): Promise<ResolveApprovalResponse> {
  return apiFetch<ResolveApprovalResponse>(
    `/sessions/${enc(sessionId)}/approvals/${enc(approvalId)}`,
    {
      method: "POST",
      body: JSON.stringify(req),
    },
  );
}

export async function fetchSessionArtifacts(
  sessionId: string,
  signal?: AbortSignal,
): Promise<SessionArtifactsResponse> {
  const data = await apiFetch<Partial<SessionArtifactsResponse>>(
    `/sessions/${enc(sessionId)}/artifacts`,
    { signal },
  );
  return {
    uploads: Array.isArray(data.uploads) ? data.uploads : [],
    outputs: Array.isArray(data.outputs) ? data.outputs : [],
  };
}

export const agentsApi = {
  fetchOverview: fetchAgentsOverview,
  fetchRunners: fetchAgentRunners,
  fetchTemplates: fetchAgentTemplates,
  fetchList: fetchAgentsList,
  createAgent,
  createTeam: createAgentTeam,
  fetchDetail: fetchAgentDetail,
  updateAgent,
  rollbackAgent,
  deleteAgent,
  fetchSessions: fetchAgentSessions,
  createSession: createAgentSession,
  fetchSession: fetchAgentSession,
  sendMessage: sendAgentMessage,
  uploadAttachment: uploadSessionAttachment,
  controlSession: controlAgentSession,
  resolveApproval: resolveAgentApproval,
  fetchArtifacts: fetchSessionArtifacts,
};

// ── Per-Session WebSocket Client ───────────────────────────────────────────

const WS_CLOSE_BAD_REQUEST = 4400;
const WS_CLOSE_UNAUTHORIZED = 4401;
const WS_CLOSE_NOT_FOUND = 4404;
const MAX_FAST_AUTH_RETRIES = 3;

export type AgentSocketState = "idle" | "connecting" | "open" | "reconnecting" | "closed";

export interface AgentSessionSocketOptions {
  sessionId: string;
  afterSeq?: number;
  onEvent: (event: AgentEvent) => void;
  onStateChange?: (state: AgentSocketState) => void;
}

export function agentSessionSocketUrl(
  sessionId: string,
  afterSeq = 0,
  ticket?: string | null,
): string {
  const proto = window.location.protocol === "https:" ? "wss" : "ws";
  const params = new URLSearchParams();
  params.set("after_seq", String(Math.max(0, Math.floor(afterSeq))));
  if (ticket) params.set("ticket", ticket);
  return `${proto}://${window.location.host}${BASE}/sessions/${enc(sessionId)}/ws?${params.toString()}`;
}

function isAgentEventFrame(value: unknown): value is AgentEvent {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Partial<AgentEvent>;
  return (
    typeof candidate.session_id === "string" &&
    typeof candidate.seq === "number" &&
    typeof candidate.kind === "string" &&
    candidate.payload !== null &&
    typeof candidate.payload === "object"
  );
}

/**
 * Resilient per-session event stream supporting `?after_seq=` replay,
 * WebKit cookie-less `4401` ticket minting, and shared-budget reconnects.
 */
export class AgentSessionSocket {
  private ws: WebSocket | null = null;
  private cancelReconnect: (() => void) | null = null;
  private stopped = false;
  private reconnectAttempt = 0;
  private authRetryStreak = 0;
  private pendingTicket: string | null = null;
  private lastSeq: number;
  private readonly sessionId: string;
  private readonly onEvent: (event: AgentEvent) => void;
  private readonly onStateChange?: (state: AgentSocketState) => void;

  constructor(opts: AgentSessionSocketOptions) {
    this.sessionId = opts.sessionId;
    this.lastSeq = Math.max(0, Math.floor(opts.afterSeq ?? 0));
    this.onEvent = opts.onEvent;
    this.onStateChange = opts.onStateChange;
  }

  connect(): void {
    this.stopped = false;
    this.onStateChange?.("connecting");
    this.openSocket();
  }

  advanceSeq(seq: number): void {
    if (seq > this.lastSeq) this.lastSeq = seq;
  }

  close(): void {
    this.stopped = true;
    this.cancelReconnect?.();
    this.cancelReconnect = null;
    const socket = this.ws;
    this.ws = null;
    try {
      socket?.close();
    } catch {
      /* socket already closed */
    }
    this.onStateChange?.("closed");
  }

  private openSocket(): void {
    if (this.stopped) return;
    const ticket = this.pendingTicket;
    this.pendingTicket = null;
    const url = agentSessionSocketUrl(this.sessionId, this.lastSeq, ticket);

    let socket: WebSocket;
    try {
      socket = new WebSocket(url);
    } catch {
      this.scheduleReconnect();
      return;
    }
    this.ws = socket;
    const isCurrent = () => this.ws === socket && !this.stopped;

    socket.addEventListener("open", () => {
      if (!isCurrent()) return;
      this.reconnectAttempt = 0;
      this.authRetryStreak = 0;
      this.onStateChange?.("open");
    });

    socket.addEventListener("message", (ev) => {
      if (!isCurrent()) return;
      this.authRetryStreak = 0;
      if (typeof ev.data !== "string") return;
      if (ev.data === "ping") {
        try {
          socket.send("pong");
        } catch {
          /* ignore closed socket on keepalive reply */
        }
        return;
      }
      if (ev.data === "pong") return;

      let parsed: unknown;
      try {
        parsed = JSON.parse(ev.data);
      } catch {
        return;
      }

      if (parsed && typeof parsed === "object") {
        const obj = parsed as { type?: unknown; event?: unknown };
        if (obj.type === "ping") {
          try {
            socket.send(JSON.stringify({ type: "pong" }));
          } catch {
            /* ignore closed socket on keepalive reply */
          }
          return;
        }
        if (obj.type === "pong") return;
        const candidate = isAgentEventFrame(obj.event) ? obj.event : parsed;
        if (isAgentEventFrame(candidate)) {
          if (candidate.seq > this.lastSeq) this.lastSeq = candidate.seq;
          this.onEvent(candidate);
        }
      }
    });

    socket.addEventListener("close", (ev) => {
      if (!isCurrent()) return;
      this.ws = null;
      const code = (ev as CloseEvent).code;
      if (code === WS_CLOSE_UNAUTHORIZED) {
        void this.handleAuthReject();
        return;
      }
      if (code === WS_CLOSE_NOT_FOUND || code === WS_CLOSE_BAD_REQUEST) {
        this.stopped = true;
        this.onStateChange?.("closed");
        return;
      }
      this.onStateChange?.("reconnecting");
      this.scheduleReconnect();
    });

    socket.addEventListener("error", () => {
      if (!isCurrent()) return;
      try {
        socket.close();
      } catch {
        /* already closing */
      }
    });
  }

  private async handleAuthReject(): Promise<void> {
    this.authRetryStreak += 1;
    const ticket = await mintWsTicket();
    if (this.stopped) return;
    if (ticket) this.pendingTicket = ticket;
    if (ticket && this.authRetryStreak <= MAX_FAST_AUTH_RETRIES) {
      this.onStateChange?.("reconnecting");
      this.queueReconnect(jitteredDelay(0, MIN_BACKOFF_MS, MIN_BACKOFF_MS));
      return;
    }
    this.onStateChange?.("reconnecting");
    this.scheduleReconnect();
  }

  private scheduleReconnect(): void {
    if (this.stopped || this.cancelReconnect) return;
    const delay = jitteredDelay(this.reconnectAttempt++, MIN_BACKOFF_MS, MAX_BACKOFF_MS);
    this.queueReconnect(delay);
  }

  private queueReconnect(delayMs: number): void {
    if (this.stopped || this.cancelReconnect) return;
    this.cancelReconnect = requestConnect(() => {
      this.cancelReconnect = null;
      this.openSocket();
    }, delayMs);
  }
}
