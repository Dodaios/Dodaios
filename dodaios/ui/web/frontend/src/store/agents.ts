/**
 * Zustand store for Dodaios Agents (Phase 1 Core MVP).
 *
 * Lives in the lazy Agents chunk — never imported by the startup shell so the
 * entry bundle stays within budget. Global ambient rail indicators travel via
 * `store/events.ts` (`agentAttention`).
 */

import { create } from "zustand";
import {
  AgentSessionSocket,
  agentsApi,
  type AgentApproval,
  type AgentDetail,
  type AgentEvent,
  type AgentSession,
  type AgentSocketState,
  type AgentStatus,
  type AgentSummary,
  type ApprovalDecision,
  type ApprovalRequestedPayload,
  type ApprovalResolvedPayload,
  type ArtifactEntry,
  type AssistantMessagePayload,
  type CreateAgentRequest,
  type CreateAgentResponse,
  type CreateTeamRequest,
  type CreateTeamResponse,
  type OverviewMetrics,
  type ResolveApprovalResponse,
  type RunnerDescriptor,
  type SendMessageResponse,
  type SessionControlAction,
  type SessionErrorPayload,
  type SessionStatePayload,
  type StarterTemplate,
  type TeamSummary,
  type UpdateAgentRequest,
} from "@/lib/agentsApi";

export type AgentsStageView = "chat" | "overview" | "inspector";
export type AgentsDrawerTab = "trace" | "files" | "environment";
export type RosterFilter = "all" | "attention";

const TINT_STORAGE_KEY = "dodaios.agents.tint";

function readTintPref(): boolean {
  try {
    return localStorage.getItem(TINT_STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}

function writeTintPref(enabled: boolean): void {
  try {
    localStorage.setItem(TINT_STORAGE_KEY, enabled ? "1" : "0");
  } catch {
    /* ignore storage failures in private/test environments */
  }
}

function toSummary(detail: AgentDetail): AgentSummary {
  const { instructions: _i, skills: _s, versions: _v, ...summary } = detail;
  return summary;
}

function mergeEventsBySeq(existing: AgentEvent[], incoming: AgentEvent[]): AgentEvent[] {
  if (incoming.length === 0) return existing;
  if (
    incoming.length === 1 &&
    (existing.length === 0 || incoming[0].seq > existing[existing.length - 1].seq)
  ) {
    return [...existing, incoming[0]];
  }
  const bySeq = new Map<number, AgentEvent>();
  for (const ev of existing) bySeq.set(ev.seq, ev);
  for (const ev of incoming) bySeq.set(ev.seq, ev);
  return [...bySeq.values()].sort((a, b) => a.seq - b.seq);
}

function maxEventSeq(events: AgentEvent[], session: AgentSession | null): number {
  let max = session?.last_seq ?? 0;
  for (const ev of events) {
    if (ev.seq > max) max = ev.seq;
  }
  return max;
}

function sessionStateToAgentStatus(
  state: AgentSession["state"],
  retryStatus?: AgentSession["retry_status"],
): AgentStatus {
  if (state === "terminated") return "idle";
  if (state === "idle" && (retryStatus === "terminal" || retryStatus === "exhausted")) {
    return "error";
  }
  return state;
}

function errorMessage(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

let activeSocket: AgentSessionSocket | null = null;
let openSessionEpoch = 0;

function closeActiveSocket(): void {
  if (activeSocket) {
    activeSocket.close();
    activeSocket = null;
  }
}

export interface AgentsStoreState {
  agents: AgentSummary[];
  teams: TeamSummary[];
  runners: RunnerDescriptor[];
  templates: StarterTemplate[];
  overview: OverviewMetrics | null;
  agentDetails: Record<string, AgentDetail>;
  sessionsByAgent: Record<string, AgentSession[]>;

  selectedAgentId: string | null;
  selectedTeamId: string | null;
  activeView: AgentsStageView;
  rosterFilter: RosterFilter;

  activeSessionId: string | null;
  activeSession: AgentSession | null;
  events: AgentEvent[];
  pendingApprovals: AgentApproval[];
  artifacts: ArtifactEntry[];
  socketState: AgentSocketState;

  drawerOpen: boolean;
  drawerTab: AgentsDrawerTab;
  tintEnabled: boolean;
  createModalOpen: boolean;

  loading: boolean;
  sessionLoading: boolean;
  overviewLoading: boolean;
  error: string | null;

  hydrateAll: () => Promise<void>;
  loadAgents: () => Promise<void>;
  loadRunners: () => Promise<void>;
  loadTemplates: () => Promise<void>;
  loadOverview: (days?: number) => Promise<void>;
  loadAgentDetail: (agentId: string) => Promise<AgentDetail | null>;
  loadAgentSessions: (agentId: string) => Promise<AgentSession[]>;

  selectAgent: (agentId: string | null, opts?: { view?: AgentsStageView }) => Promise<void>;
  selectTeam: (teamId: string | null) => Promise<void>;
  setActiveView: (view: AgentsStageView) => void;
  setRosterFilter: (filter: RosterFilter) => void;

  setDrawerOpen: (open: boolean) => void;
  toggleDrawer: () => void;
  setDrawerTab: (tab: AgentsDrawerTab) => void;
  setTintEnabled: (enabled: boolean) => void;
  toggleTint: () => void;
  setCreateModalOpen: (open: boolean) => void;
  clearError: () => void;

  openSession: (sessionId: string) => Promise<void>;
  connectSession: (sessionId: string, afterSeq?: number) => void;
  disconnectSession: () => void;
  ingestSessionEvent: (event: AgentEvent) => void;

  createAgent: (input: CreateAgentRequest) => Promise<CreateAgentResponse>;
  createTeam: (input: CreateTeamRequest) => Promise<CreateTeamResponse>;
  updateAgent: (agentId: string, patch: UpdateAgentRequest) => Promise<AgentDetail>;
  rollbackAgent: (agentId: string, version: number) => Promise<AgentDetail>;
  deleteAgent: (agentId: string) => Promise<void>;
  createNewSession: (agentId: string, title?: string) => Promise<AgentSession>;
  sendMessage: (text: string, attachments?: string[]) => Promise<SendMessageResponse | null>;
  uploadAttachment: (file: File) => Promise<ArtifactEntry | null>;
  controlSession: (action: SessionControlAction, text?: string) => Promise<AgentSession | null>;
  resolveApproval: (
    approvalId: string,
    decision: ApprovalDecision,
    saveRule?: string,
  ) => Promise<ResolveApprovalResponse | null>;

  reset: () => void;
}

const INITIAL_STATE = {
  agents: [] as AgentSummary[],
  teams: [] as TeamSummary[],
  runners: [] as RunnerDescriptor[],
  templates: [] as StarterTemplate[],
  overview: null as OverviewMetrics | null,
  agentDetails: {} as Record<string, AgentDetail>,
  sessionsByAgent: {} as Record<string, AgentSession[]>,

  selectedAgentId: null as string | null,
  selectedTeamId: null as string | null,
  activeView: "chat" as AgentsStageView,
  rosterFilter: "all" as RosterFilter,

  activeSessionId: null as string | null,
  activeSession: null as AgentSession | null,
  events: [] as AgentEvent[],
  pendingApprovals: [] as AgentApproval[],
  artifacts: [] as ArtifactEntry[],
  socketState: "idle" as AgentSocketState,

  drawerOpen: false,
  drawerTab: "trace" as AgentsDrawerTab,
  createModalOpen: false,

  loading: false,
  sessionLoading: false,
  overviewLoading: false,
  error: null as string | null,
};

export const useAgentsStore = create<AgentsStoreState>((set, get) => ({
  ...INITIAL_STATE,
  tintEnabled: readTintPref(),

  hydrateAll: async () => {
    set({ loading: true, error: null });
    try {
      const [listRes, runners, templates] = await Promise.all([
        agentsApi.fetchList(),
        agentsApi.fetchRunners().catch(() => [] as RunnerDescriptor[]),
        agentsApi.fetchTemplates().catch(() => [] as StarterTemplate[]),
      ]);
      const currentSelected = get().selectedAgentId;
      const stillExists =
        currentSelected !== null && listRes.agents.some((a) => a.id === currentSelected);
      const nextSelected = stillExists ? currentSelected : (listRes.agents[0]?.id ?? null);
      set({
        agents: listRes.agents,
        teams: listRes.teams,
        runners,
        templates,
        selectedAgentId: nextSelected,
        loading: false,
      });
      if (nextSelected && get().activeSessionId === null) {
        await get().selectAgent(nextSelected, { view: get().activeView });
      }
    } catch (err) {
      set({ loading: false, error: errorMessage(err) });
    }
  },

  loadAgents: async () => {
    set({ loading: true, error: null });
    try {
      const { agents, teams } = await agentsApi.fetchList();
      set({ agents, teams, loading: false });
    } catch (err) {
      set({ loading: false, error: errorMessage(err) });
    }
  },

  loadRunners: async () => {
    try {
      const runners = await agentsApi.fetchRunners();
      set({ runners });
    } catch (err) {
      set({ error: errorMessage(err) });
    }
  },

  loadTemplates: async () => {
    try {
      const templates = await agentsApi.fetchTemplates();
      set({ templates });
    } catch (err) {
      set({ error: errorMessage(err) });
    }
  },

  loadOverview: async (days = 30) => {
    set({ overviewLoading: true });
    try {
      const overview = await agentsApi.fetchOverview(days);
      set({ overview, overviewLoading: false });
    } catch (err) {
      set({ overviewLoading: false, error: errorMessage(err) });
    }
  },

  loadAgentDetail: async (agentId) => {
    try {
      const detail = await agentsApi.fetchDetail(agentId);
      const summary = toSummary(detail);
      set((state) => ({
        agentDetails: { ...state.agentDetails, [agentId]: detail },
        agents: state.agents.some((a) => a.id === agentId)
          ? state.agents.map((a) => (a.id === agentId ? summary : a))
          : state.agents,
      }));
      return detail;
    } catch (err) {
      set({ error: errorMessage(err) });
      return null;
    }
  },

  loadAgentSessions: async (agentId) => {
    try {
      const sessions = await agentsApi.fetchSessions(agentId);
      set((state) => ({
        sessionsByAgent: { ...state.sessionsByAgent, [agentId]: sessions },
      }));
      return sessions;
    } catch (err) {
      set({ error: errorMessage(err) });
      return [];
    }
  },

  selectAgent: async (agentId, opts) => {
    if (!agentId) {
      closeActiveSocket();
      set({
        selectedAgentId: null,
        selectedTeamId: null,
        activeSessionId: null,
        activeSession: null,
        events: [],
        pendingApprovals: [],
        artifacts: [],
        socketState: "idle",
        ...(opts?.view ? { activeView: opts.view } : {}),
      });
      return;
    }

    const summary = get().agents.find((a) => a.id === agentId);
    set({
      selectedAgentId: agentId,
      selectedTeamId: summary?.team_id ?? null,
      ...(opts?.view ? { activeView: opts.view } : { activeView: "chat" }),
      error: null,
    });

    const detailPromise = get().loadAgentDetail(agentId);
    let sessionId = summary?.active_session_id ?? null;

    if (!sessionId) {
      const sessions = await get().loadAgentSessions(agentId);
      sessionId = sessions[0]?.id ?? null;
    } else {
      void get().loadAgentSessions(agentId);
    }

    await detailPromise;
    if (get().selectedAgentId !== agentId) return;

    if (sessionId) {
      await get().openSession(sessionId);
    } else {
      closeActiveSocket();
      set({
        activeSessionId: null,
        activeSession: null,
        events: [],
        pendingApprovals: [],
        artifacts: [],
        socketState: "idle",
      });
    }
  },

  selectTeam: async (teamId) => {
    if (!teamId) {
      set({ selectedTeamId: null });
      return;
    }
    const team = get().teams.find((t) => t.id === teamId);
    set({ selectedTeamId: teamId });
    if (team?.hub_agent_id) {
      await get().selectAgent(team.hub_agent_id, { view: "chat" });
    }
  },

  setActiveView: (view) => {
    set({ activeView: view });
    if (view === "overview") {
      void get().loadOverview();
    } else if (view === "inspector") {
      const agentId = get().selectedAgentId;
      if (agentId) void get().loadAgentDetail(agentId);
      if (get().runners.length === 0) void get().loadRunners();
    }
  },

  setRosterFilter: (filter) => set({ rosterFilter: filter }),
  setDrawerOpen: (open) => set({ drawerOpen: open }),
  toggleDrawer: () => set((state) => ({ drawerOpen: !state.drawerOpen })),
  setDrawerTab: (tab) => set({ drawerTab: tab }),
  setTintEnabled: (enabled) => {
    writeTintPref(enabled);
    set({ tintEnabled: enabled });
  },
  toggleTint: () => {
    const next = !get().tintEnabled;
    writeTintPref(next);
    set({ tintEnabled: next });
  },
  setCreateModalOpen: (open) => set({ createModalOpen: open }),
  clearError: () => set({ error: null }),

  openSession: async (sessionId) => {
    const epoch = ++openSessionEpoch;
    closeActiveSocket();
    set({
      activeSessionId: sessionId,
      sessionLoading: true,
      socketState: "connecting",
      error: null,
    });

    try {
      const snapshot = await agentsApi.fetchSession(sessionId);
      if (epoch !== openSessionEpoch) return;
      const sorted = mergeEventsBySeq([], snapshot.events);
      const lastSeq = maxEventSeq(sorted, snapshot.session);
      set({
        activeSessionId: snapshot.session.id,
        activeSession: snapshot.session,
        events: sorted,
        pendingApprovals: snapshot.pending_approvals,
        artifacts: snapshot.artifacts,
        sessionLoading: false,
      });
      get().connectSession(snapshot.session.id, lastSeq);
    } catch (err) {
      if (epoch !== openSessionEpoch) return;
      set({ sessionLoading: false, socketState: "closed", error: errorMessage(err) });
    }
  },

  connectSession: (sessionId, afterSeq) => {
    closeActiveSocket();
    const state = get();
    const startSeq =
      typeof afterSeq === "number"
        ? afterSeq
        : state.activeSessionId === sessionId
          ? maxEventSeq(state.events, state.activeSession)
          : 0;

    const socket = new AgentSessionSocket({
      sessionId,
      afterSeq: startSeq,
      onEvent: (event) => {
        if (get().activeSessionId !== sessionId) return;
        get().ingestSessionEvent(event);
      },
      onStateChange: (socketState) => {
        if (get().activeSessionId !== sessionId) return;
        set({ socketState });
      },
    });
    activeSocket = socket;
    socket.connect();
  },

  disconnectSession: () => {
    openSessionEpoch += 1;
    closeActiveSocket();
    set({ socketState: "idle" });
  },

  ingestSessionEvent: (event) => {
    set((state) => {
      if (state.activeSessionId && event.session_id !== state.activeSessionId) {
        return state;
      }
      const events = mergeEventsBySeq(state.events, [event]);
      activeSocket?.advanceSeq(event.seq);

      let activeSession = state.activeSession
        ? {
            ...state.activeSession,
            last_seq: Math.max(state.activeSession.last_seq, event.seq),
            updated_at: event.created_at || state.activeSession.updated_at,
          }
        : null;
      let pendingApprovals = state.pendingApprovals;
      let artifacts = state.artifacts;
      let agents = state.agents;

      const patchAgent = (agentId: string, patch: Partial<AgentSummary>) => {
        agents = agents.map((a) => (a.id === agentId ? { ...a, ...patch } : a));
      };

      if (event.kind === "session_state") {
        const p = event.payload as unknown as Partial<SessionStatePayload>;
        if (activeSession && typeof p.state === "string") {
          activeSession = {
            ...activeSession,
            state: p.state,
            ...(typeof p.step_count === "number" ? { step_count: p.step_count } : {}),
            ...(typeof p.total_cost_usd === "number" ? { total_cost_usd: p.total_cost_usd } : {}),
            ...(typeof p.total_tokens === "number" ? { total_tokens: p.total_tokens } : {}),
            ...(p.state === "running" ? { retry_status: null, last_error: null } : {}),
          };
          patchAgent(activeSession.agent_id, {
            status: sessionStateToAgentStatus(p.state, activeSession.retry_status),
            last_active_at: event.created_at,
          });
        }
      } else if (event.kind === "assistant_message") {
        const p = event.payload as unknown as Partial<AssistantMessagePayload>;
        if (activeSession) {
          activeSession = {
            ...activeSession,
            ...(typeof p.step_count === "number" ? { step_count: p.step_count } : {}),
            ...(typeof p.tokens === "number"
              ? { total_tokens: Math.max(activeSession.total_tokens, p.tokens) }
              : {}),
            ...(typeof p.cost_usd === "number"
              ? { total_cost_usd: Math.max(activeSession.total_cost_usd, p.cost_usd) }
              : {}),
          };
        }
      } else if (event.kind === "approval_requested") {
        const p = event.payload as unknown as Partial<ApprovalRequestedPayload>;
        if (typeof p.approval_id === "string" && !pendingApprovals.some((a) => a.id === p.approval_id)) {
          const approval: AgentApproval = {
            id: p.approval_id,
            session_id: event.session_id,
            agent_id: activeSession?.agent_id ?? state.selectedAgentId ?? "",
            call_id: typeof p.call_id === "string" ? p.call_id : "",
            tool_name: typeof p.tool_name === "string" ? p.tool_name : "",
            summary: typeof p.summary === "string" ? p.summary : "",
            target: typeof p.target === "string" ? p.target : "",
            arguments:
              p.arguments && typeof p.arguments === "object"
                ? (p.arguments as Record<string, unknown>)
                : {},
            risk_tier: p.risk_tier === "confirm" ? "confirm" : "ask",
            status: "pending",
            decision: null,
            rule_saved: null,
            created_at_ms: typeof p.created_at_ms === "number" ? p.created_at_ms : Date.now(),
            created_at: event.created_at,
            resolved_at: null,
          };
          pendingApprovals = [...pendingApprovals, approval];
          if (activeSession) {
            activeSession = { ...activeSession, state: "waiting_approval" };
            patchAgent(activeSession.agent_id, {
              status: "waiting_approval",
              pending_approvals: pendingApprovals.length,
              unread_attention: true,
            });
          }
        }
      } else if (event.kind === "approval_resolved") {
        const p = event.payload as unknown as Partial<ApprovalResolvedPayload>;
        if (typeof p.approval_id === "string") {
          pendingApprovals = pendingApprovals.filter((a) => a.id !== p.approval_id);
          if (activeSession) {
            patchAgent(activeSession.agent_id, {
              pending_approvals: pendingApprovals.length,
              unread_attention: pendingApprovals.length > 0,
            });
          }
        }
      } else if (event.kind === "session_error") {
        const p = event.payload as unknown as Partial<SessionErrorPayload>;
        const retryStatus =
          p.retry_status === "retrying" ||
          p.retry_status === "exhausted" ||
          p.retry_status === "terminal"
            ? p.retry_status
            : "terminal";
        const errPayload: SessionErrorPayload = {
          code: typeof p.code === "string" ? p.code : "internal",
          retry_status: retryStatus,
          message: typeof p.message === "string" ? p.message : "Session error",
          recoverable: Boolean(p.recoverable),
        };
        if (activeSession) {
          activeSession = {
            ...activeSession,
            retry_status: retryStatus,
            last_error: errPayload,
          };
          if (retryStatus !== "retrying") {
            patchAgent(activeSession.agent_id, {
              status: "error",
              unread_attention: true,
            });
          }
        }
      } else if (event.kind === "artifact_created") {
        const p = event.payload as unknown as Partial<ArtifactEntry>;
        if (typeof p.rel_path === "string" && typeof p.name === "string") {
          const entry: ArtifactEntry = {
            bucket: p.bucket === "outputs" ? "outputs" : "uploads",
            name: p.name,
            rel_path: p.rel_path,
            size: typeof p.size === "number" ? p.size : 0,
            sha256: typeof p.sha256 === "string" ? p.sha256 : "",
            created_at: event.created_at,
          };
          artifacts = [
            ...artifacts.filter((a) => a.rel_path !== entry.rel_path),
            entry,
          ];
        }
      }

      return { events, activeSession, pendingApprovals, artifacts, agents };
    });
  },

  createAgent: async (input) => {
    set({ error: null });
    const created = await agentsApi.createAgent(input);
    const summary = toSummary(created.agent);
    set((state) => ({
      agents: [summary, ...state.agents.filter((a) => a.id !== summary.id)],
      agentDetails: { ...state.agentDetails, [created.agent.id]: created.agent },
      sessionsByAgent: { ...state.sessionsByAgent, [created.agent.id]: [created.session] },
      selectedAgentId: created.agent.id,
      selectedTeamId: created.agent.team_id,
      activeView: "chat",
      activeSessionId: created.session.id,
      activeSession: created.session,
      events: [],
      pendingApprovals: [],
      artifacts: [],
      createModalOpen: false,
    }));
    get().connectSession(created.session.id, created.session.last_seq);
    return created;
  },

  createTeam: async (input) => {
    set({ error: null });
    const created = await agentsApi.createTeam(input);
    const summaries = created.agents.map(toSummary);
    const detailsPatch: Record<string, AgentDetail> = {};
    for (const detail of created.agents) detailsPatch[detail.id] = detail;
    const hubId = created.team.hub_agent_id;

    set((state) => {
      const existingIds = new Set(summaries.map((s) => s.id));
      return {
        teams: [created.team, ...state.teams.filter((t) => t.id !== created.team.id)],
        agents: [...summaries, ...state.agents.filter((a) => !existingIds.has(a.id))],
        agentDetails: { ...state.agentDetails, ...detailsPatch },
        sessionsByAgent: { ...state.sessionsByAgent, [hubId]: [created.hub_session] },
        selectedTeamId: created.team.id,
        selectedAgentId: hubId,
        activeView: "chat",
        activeSessionId: created.hub_session.id,
        activeSession: created.hub_session,
        events: [],
        pendingApprovals: [],
        artifacts: [],
        createModalOpen: false,
      };
    });
    get().connectSession(created.hub_session.id, created.hub_session.last_seq);
    return created;
  },

  updateAgent: async (agentId, patch) => {
    set({ error: null });
    const updated = await agentsApi.updateAgent(agentId, patch);
    const summary = toSummary(updated);
    set((state) => ({
      agentDetails: { ...state.agentDetails, [agentId]: updated },
      agents: state.agents.map((a) => (a.id === agentId ? summary : a)),
    }));
    return updated;
  },

  rollbackAgent: async (agentId, version) => {
    set({ error: null });
    const updated = await agentsApi.rollbackAgent(agentId, version);
    const summary = toSummary(updated);
    set((state) => ({
      agentDetails: { ...state.agentDetails, [agentId]: updated },
      agents: state.agents.map((a) => (a.id === agentId ? summary : a)),
    }));
    return updated;
  },

  deleteAgent: async (agentId) => {
    set({ error: null });
    await agentsApi.deleteAgent(agentId);
    const wasSelected = get().selectedAgentId === agentId;
    let nextSelected: string | null = null;
    set((state) => {
      const remaining = state.agents.filter((a) => a.id !== agentId);
      const nextDetails = { ...state.agentDetails };
      delete nextDetails[agentId];
      const nextSessions = { ...state.sessionsByAgent };
      delete nextSessions[agentId];
      nextSelected = wasSelected ? (remaining[0]?.id ?? null) : state.selectedAgentId;
      return {
        agents: remaining,
        agentDetails: nextDetails,
        sessionsByAgent: nextSessions,
        selectedAgentId: nextSelected,
      };
    });
    if (wasSelected) {
      await get().selectAgent(nextSelected);
    }
  },

  createNewSession: async (agentId, title) => {
    const session = await agentsApi.createSession(agentId, title);
    set((state) => ({
      sessionsByAgent: {
        ...state.sessionsByAgent,
        [agentId]: [session, ...(state.sessionsByAgent[agentId] ?? [])],
      },
      agents: state.agents.map((a) =>
        a.id === agentId ? { ...a, active_session_id: session.id } : a,
      ),
      activeSessionId: session.id,
      activeSession: session,
      events: [],
      pendingApprovals: [],
      artifacts: [],
      activeView: "chat",
    }));
    get().connectSession(session.id, session.last_seq);
    return session;
  },

  sendMessage: async (text, attachments) => {
    let sessionId = get().activeSessionId;
    if (!sessionId) {
      const agentId = get().selectedAgentId;
      if (!agentId) return null;
      const created = await get().createNewSession(agentId);
      sessionId = created.id;
    }
    const res = await agentsApi.sendMessage(sessionId, text, attachments);
    set((state) => ({
      activeSession: res.session,
      events: mergeEventsBySeq(state.events, [res.event]),
      agents: state.agents.map((a) =>
        a.id === res.session.agent_id
          ? { ...a, status: sessionStateToAgentStatus(res.session.state, res.session.retry_status) }
          : a,
      ),
    }));
    activeSocket?.advanceSeq(res.event.seq);
    return res;
  },

  uploadAttachment: async (file) => {
    let sessionId = get().activeSessionId;
    if (!sessionId) {
      const agentId = get().selectedAgentId;
      if (!agentId) return null;
      const created = await get().createNewSession(agentId);
      sessionId = created.id;
    }
    const entry = await agentsApi.uploadAttachment(sessionId, file);
    set((state) => ({
      artifacts: [...state.artifacts.filter((a) => a.rel_path !== entry.rel_path), entry],
    }));
    return entry;
  },

  controlSession: async (action, text) => {
    const sessionId = get().activeSessionId;
    if (!sessionId) return null;
    const { session } = await agentsApi.controlSession(sessionId, { action, text });
    set((state) => ({
      activeSession: session,
      agents: state.agents.map((a) =>
        a.id === session.agent_id
          ? { ...a, status: sessionStateToAgentStatus(session.state, session.retry_status) }
          : a,
      ),
    }));
    return session;
  },

  resolveApproval: async (approvalId, decision, saveRule) => {
    const sessionId = get().activeSessionId;
    if (!sessionId) return null;
    const res = await agentsApi.resolveApproval(sessionId, approvalId, {
      decision,
      ...(saveRule ? { save_rule: saveRule } : {}),
    });
    set((state) => {
      const pendingApprovals = state.pendingApprovals.filter((a) => a.id !== approvalId);
      return {
        activeSession: res.session,
        pendingApprovals,
        agents: state.agents.map((a) =>
          a.id === res.session.agent_id
            ? {
                ...a,
                status: sessionStateToAgentStatus(res.session.state, res.session.retry_status),
                pending_approvals: pendingApprovals.length,
                unread_attention: pendingApprovals.length > 0,
              }
            : a,
        ),
      };
    });
    return res;
  },

  reset: () => {
    openSessionEpoch += 1;
    closeActiveSocket();
    set({ ...INITIAL_STATE, tintEnabled: readTintPref() });
  },
}));
