import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import AgentsView, { AgentsView as NamedAgentsView } from "@/views/agents/AgentsView";
import { APPROVAL_ARM_DELAY_MS, ApprovalRequestCard } from "@/views/agents/ApprovalRequestCard";
import { OpsOverviewView } from "@/views/agents/OpsOverviewView";
import {
  agentsApi,
  type AgentApproval,
  type AgentDetail,
  type AgentEvent,
  type AgentSession,
  type AgentSummary,
  type ArtifactEntry,
  type OverviewMetrics,
  type RunnerDescriptor,
  type StarterTemplate,
  type TeamSummary,
} from "@/lib/agentsApi";
import { useAgentsStore } from "@/store/agents";

// Stub WebSocket so jsdom never attempts real network sockets during unit tests.
class FakeWebSocket {
  static readonly OPEN = 1;
  readyState = FakeWebSocket.OPEN;
  private listeners = new Map<string, Array<(ev: unknown) => void>>();
  constructor(public readonly url: string) {}
  addEventListener(type: string, cb: (ev: unknown) => void) {
    const list = this.listeners.get(type) ?? [];
    list.push(cb);
    this.listeners.set(type, list);
  }
  removeEventListener(type: string, cb: (ev: unknown) => void) {
    const list = this.listeners.get(type) ?? [];
    this.listeners.set(
      type,
      list.filter((fn) => fn !== cb),
    );
  }
  send(_data: string) {}
  close() {}
}

const DEFAULT_ENV = {
  tier: "local_workspace" as const,
  workspace_mode: "isolated_dir" as const,
  repo_path: null,
  network_policy: "default" as const,
  pinned_packages: [] as string[],
};

const RUNNERS: RunnerDescriptor[] = [
  {
    id: "brain:default",
    kind: "brain",
    label: "Default Brain",
    available: true,
    capabilities: {
      streaming: true,
      mid_run_steer: true,
      tool_approval: true,
      subthreads: true,
      cost_metering: "metered",
    },
    unavailable_reason: null,
  },
  {
    id: "cli:sample",
    kind: "cli",
    label: "Sample CLI",
    available: false,
    capabilities: {
      streaming: true,
      mid_run_steer: false,
      tool_approval: true,
      subthreads: false,
      cost_metering: "plan_included",
    },
    unavailable_reason: "Binary not installed on PATH",
  },
];

const TEMPLATES: StarterTemplate[] = [
  {
    id: "research-analyst",
    name: "Research analyst",
    description: "Gathers sources and writes structured summaries.",
    is_team: false,
    team_role: "standalone",
    default_runner_id: "brain:default",
    default_tool_policy: "ask",
    default_environment: DEFAULT_ENV,
    instructions: "Gather sources and summarize findings.",
    skills: [],
    suggested_prompt: "Research recent changes and draft a structured brief.",
  },
  {
    id: "repo-maintainer",
    name: "Repository maintainer",
    description: "Inspects codebases and runs checks in a worktree.",
    is_team: false,
    team_role: "standalone",
    default_runner_id: "brain:default",
    default_tool_policy: "ask",
    default_environment: { ...DEFAULT_ENV, workspace_mode: "git_worktree" },
    instructions: "Review diffs and verify tests.",
    skills: [],
    suggested_prompt: "Inspect repo health and verify test suites.",
  },
  {
    id: "ops-monitor",
    name: "Operations monitor",
    description: "Tracks logs and prepares incident notes.",
    is_team: false,
    team_role: "standalone",
    default_runner_id: "brain:default",
    default_tool_policy: "ask",
    default_environment: DEFAULT_ENV,
    instructions: "Watch runtime health and flag errors.",
    skills: [],
    suggested_prompt: "Monitor runtime checks and flag regressions.",
  },
  {
    id: "starter-team-3",
    name: "Starter team · 3 agents",
    description: "One coordinator hub paired with research and execution specialists.",
    is_team: true,
    team_role: "coordinator",
    default_runner_id: "brain:default",
    default_tool_policy: "ask",
    default_environment: DEFAULT_ENV,
    instructions: "Coordinate specialists on shared tasks.",
    skills: [],
    suggested_prompt: "Coordinate research and execution across three agents.",
  },
];

function makeAgentDetail(overrides: Partial<AgentDetail> = {}): AgentDetail {
  return {
    id: "agt_1",
    name: "Repository Maintainer",
    description: "Monitors repository health and drafts fixes.",
    team_id: null,
    team_role: "standalone",
    status: "running",
    current_version: 2,
    runner_id: "brain:default",
    model_override: null,
    environment: DEFAULT_ENV,
    tool_policy: "ask",
    tool_overrides: { run_tests: "always_allow" },
    review_rules: ["Ask before pushing commits"],
    routine_autonomy: "approval_required",
    budget_usd_cap: 2.0,
    tint_index: null,
    active_session_id: "ses_1",
    pending_approvals: 1,
    unread_attention: true,
    last_active_at: "2026-12-10T10:00:00Z",
    created_at: "2026-12-10T09:00:00Z",
    updated_at: "2026-12-10T10:00:00Z",
    instructions: "Inspect diffs carefully.\nRun unit tests before proposing fixes.",
    skills: ["repo-audit"],
    versions: [
      {
        version: 1,
        instructions: "Inspect diffs carefully.",
        runner_id: "brain:default",
        model_override: null,
        environment: DEFAULT_ENV,
        tool_policy: "ask",
        tool_overrides: {},
        skills: [],
        change_note: "Initial version",
        created_at: "2026-12-10T09:00:00Z",
      },
      {
        version: 2,
        instructions: "Inspect diffs carefully.\nRun unit tests before proposing fixes.",
        runner_id: "brain:default",
        model_override: null,
        environment: DEFAULT_ENV,
        tool_policy: "ask",
        tool_overrides: { run_tests: "always_allow" },
        skills: ["repo-audit"],
        change_note: "Require test runs",
        created_at: "2026-12-10T09:30:00Z",
      },
    ],
    ...overrides,
  };
}

function makeSummary(detail: AgentDetail): AgentSummary {
  const { instructions: _i, skills: _s, versions: _v, ...summary } = detail;
  return summary;
}

function makeSession(overrides: Partial<AgentSession> = {}): AgentSession {
  return {
    id: "ses_1",
    agent_id: "agt_1",
    agent_version: 2,
    title: "Release verification",
    state: "waiting_approval",
    step_count: 3,
    total_tokens: 4200,
    total_cost_usd: 0.04,
    last_seq: 7,
    retry_status: null,
    last_error: null,
    workspace_root: "/workspace/agt_1",
    created_at: "2026-12-10T09:50:00Z",
    updated_at: "2026-12-10T10:00:00Z",
    ...overrides,
  };
}

function makeApproval(overrides: Partial<AgentApproval> = {}): AgentApproval {
  return {
    id: "apr_1",
    session_id: "ses_1",
    agent_id: "agt_1",
    tool_name: "write_file",
    summary: "Update docs/release-notes.md with verified changes.",
    target: "docs/release-notes.md",
    arguments: { path: "docs/release-notes.md", mode: "replace" },
    risk_tier: "confirm",
    status: "pending",
    decision: null,
    rule_saved: null,
    created_at_ms: Date.now(),
    created_at: "2026-12-10T10:00:00Z",
    resolved_at: null,
    ...overrides,
  };
}

const SAMPLE_EVENTS: AgentEvent[] = [
  {
    session_id: "ses_1",
    seq: 1,
    kind: "user_message",
    payload: { text: "Verify open regressions and draft release notes." },
    created_at: "2026-12-10T09:55:00Z",
  },
  {
    session_id: "ses_1",
    seq: 2,
    kind: "thinking_delta",
    payload: { turn_id: "t1", delta: "Checking git diff and test status." },
    created_at: "2026-12-10T09:55:01Z",
  },
  {
    session_id: "ses_1",
    seq: 3,
    kind: "tool_call",
    payload: { turn_id: "t1", call_id: "c1", tool_name: "git_diff", arguments: { base: "main" }, step: 1 },
    created_at: "2026-12-10T09:55:02Z",
  },
  {
    session_id: "ses_1",
    seq: 4,
    kind: "tool_result",
    payload: {
      turn_id: "t1",
      call_id: "c1",
      tool_name: "git_diff",
      ok: true,
      output: "2 files changed",
      duration_ms: 400,
      diff: "-old line\n+new line",
    },
    created_at: "2026-12-10T09:55:03Z",
  },
  {
    session_id: "ses_1",
    seq: 5,
    kind: "tool_call",
    payload: { turn_id: "t1", call_id: "c2", tool_name: "run_pytest", arguments: {}, step: 2 },
    created_at: "2026-12-10T09:55:04Z",
  },
  {
    session_id: "ses_1",
    seq: 6,
    kind: "tool_result",
    payload: {
      turn_id: "t1",
      call_id: "c2",
      tool_name: "run_pytest",
      ok: true,
      output: "42 passed",
      duration_ms: 1100,
      diff: null,
    },
    created_at: "2026-12-10T09:55:05Z",
  },
  {
    session_id: "ses_1",
    seq: 7,
    kind: "assistant_message",
    payload: {
      turn_id: "t1",
      text: "All 42 checks passed. Ready to update docs/release-notes.md.",
      tokens: 4200,
      cost_usd: 0.04,
      step_count: 3,
    },
    created_at: "2026-12-10T09:55:06Z",
  },
];

const SAMPLE_ARTIFACTS: ArtifactEntry[] = [
  {
    bucket: "uploads",
    name: "spec.md",
    rel_path: "uploads/spec.md",
    size: 2048,
    sha256: "abcdef1234567890abcdef",
  },
  {
    bucket: "outputs",
    name: "release-notes.md",
    rel_path: "outputs/release-notes.md",
    size: 4096,
    sha256: "1234567890abcdef123456",
  },
];

const SAMPLE_OVERVIEW: OverviewMetrics = {
  window_days: 30,
  sessions_total: 12,
  active_sessions: 2,
  error_rate: 0.083,
  terminal_errors: 1,
  total_runs: 12,
  agents_total: 3,
  agents_active: 1,
  spend_usd: 1.45,
  active_seconds: 5400,
  pending_approvals: 1,
  daily_series: [
    { date: "2026-12-08", sessions: 4, errors: 0, spend_usd: 0.45 },
    { date: "2026-12-09", sessions: 5, errors: 1, spend_usd: 0.65 },
    { date: "2026-12-10", sessions: 3, errors: 0, spend_usd: 0.35 },
  ],
  environment_probes: {
    local_workspace: { available: true, detail: "Isolated workspace & Git worktree ready" },
    container_sandbox: { available: false, detail: "Docker daemon not running (Phase 3 optional)" },
    remote_ssh: { available: false, detail: "No remote computers paired yet" },
  },
};

describe("AgentsView", () => {
  beforeEach(() => {
    vi.stubGlobal("WebSocket", FakeWebSocket);
    window.localStorage.clear();
    useAgentsStore.getState().reset();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.useRealTimers();
    useAgentsStore.getState().reset();
  });

  it("exports both default and named AgentsView for lazy route unwrapping", () => {
    expect(AgentsView).toBe(NamedAgentsView);
  });

  it("renders empty state and creates a first agent from plain-language prompt", async () => {
    const createdAgent = makeAgentDetail({ id: "agt_new", name: "Release Helper", pending_approvals: 0 });
    const createdSession = makeSession({ id: "ses_new", agent_id: "agt_new", state: "idle" });

    vi.spyOn(agentsApi, "fetchList").mockResolvedValue({ agents: [], teams: [] });
    vi.spyOn(agentsApi, "fetchRunners").mockResolvedValue(RUNNERS);
    vi.spyOn(agentsApi, "fetchTemplates").mockResolvedValue(TEMPLATES);
    const createSpy = vi.spyOn(agentsApi, "createAgent").mockResolvedValue({
      agent: createdAgent,
      session: createdSession,
    });

    render(<AgentsView />);

    await screen.findByTestId("empty-agents-hero");
    expect(screen.getByText("Create your first agent")).toBeTruthy();

    fireEvent.change(screen.getByTestId("empty-agent-prompt"), {
      target: { value: "Summarize pull requests every afternoon." },
    });
    fireEvent.click(screen.getByTestId("empty-create-agent-btn"));

    await waitFor(() => {
      expect(createSpy).toHaveBeenCalledWith({
        prompt: "Summarize pull requests every afternoon.",
      });
    });

    await screen.findByTestId("agent-chat-pane");
    expect(screen.getByRole("heading", { name: "Release Helper" })).toBeTruthy();
  });

  it("opens Hub-and-Spoke Starter team preview from empty state and creates a 3-agent team", async () => {
    const team: TeamSummary = {
      id: "team_1",
      name: "Starter Operations Team",
      description: "Hub and specialists",
      hub_agent_id: "agt_hub",
      member_ids: ["agt_hub", "agt_res", "agt_exe"],
      budget_usd_cap: 2.0,
      created_at: "2026-12-10T10:00:00Z",
    };
    const hub = makeAgentDetail({
      id: "agt_hub",
      name: "Operations Coordinator",
      team_id: "team_1",
      team_role: "coordinator",
      pending_approvals: 0,
      status: "idle",
    });
    const res = makeAgentDetail({
      id: "agt_res",
      name: "Research Specialist",
      team_id: "team_1",
      team_role: "specialist",
      pending_approvals: 0,
      status: "idle",
    });
    const exe = makeAgentDetail({
      id: "agt_exe",
      name: "Execution Specialist",
      team_id: "team_1",
      team_role: "specialist",
      pending_approvals: 0,
      status: "idle",
    });

    vi.spyOn(agentsApi, "fetchList").mockResolvedValue({ agents: [], teams: [] });
    vi.spyOn(agentsApi, "fetchRunners").mockResolvedValue(RUNNERS);
    vi.spyOn(agentsApi, "fetchTemplates").mockResolvedValue(TEMPLATES);
    const teamSpy = vi.spyOn(agentsApi, "createTeam").mockResolvedValue({
      team,
      agents: [hub, res, exe],
      hub_session: makeSession({ id: "ses_hub", agent_id: "agt_hub", state: "idle" }),
    });

    render(<AgentsView />);

    const teamCard = await screen.findByTestId("starter-template-starter-team-3");
    fireEvent.click(teamCard);

    await screen.findByTestId("starter-team-preview");
    fireEvent.click(screen.getByTestId("create-modal-submit-btn"));

    await waitFor(() => {
      expect(teamSpy).toHaveBeenCalledTimes(1);
    });

    await screen.findByTestId("roster-team-team_1");
    expect(screen.getByTestId("roster-agent-agt_hub")).toBeTruthy();
    expect(screen.getByTestId("roster-agent-agt_res")).toBeTruthy();
  });

  it("enforces the mandatory 500 ms anti-misclick delay on ApprovalRequestCard", async () => {
    vi.useFakeTimers();
    const onResolve = vi.fn().mockResolvedValue(undefined);
    const approval = makeApproval();

    render(<ApprovalRequestCard approval={approval} onResolve={onResolve} />);

    const card = screen.getByTestId("approval-card-apr_1");
    const allowOnce = screen.getByTestId("approval-allow-once-apr_1") as HTMLButtonElement;
    const alwaysAllow = screen.getByTestId("approval-always-allow-apr_1") as HTMLButtonElement;
    const deny = screen.getByTestId("approval-deny-apr_1") as HTMLButtonElement;

    // Immediately at t = 0 ms: locked against accidental clicks.
    expect(card.getAttribute("data-armed")).toBe("false");
    expect(allowOnce.disabled).toBe(true);
    expect(alwaysAllow.disabled).toBe(true);
    expect(deny.disabled).toBe(true);

    // At t = 400 ms: still locked.
    act(() => {
      vi.advanceTimersByTime(400);
    });
    expect(allowOnce.disabled).toBe(true);

    // At t = 500 ms: armed and interactive.
    act(() => {
      vi.advanceTimersByTime(APPROVAL_ARM_DELAY_MS - 400);
    });
    expect(card.getAttribute("data-armed")).toBe("true");
    expect(allowOnce.disabled).toBe(false);
    expect(alwaysAllow.disabled).toBe(false);
    expect(deny.disabled).toBe(false);

    fireEvent.click(allowOnce);
    expect(onResolve).toHaveBeenCalledWith("apr_1", "allow_once", undefined);
  });

  it("renders Tier 1 chat, tool rollup, error resume, and toggles Tier 2 Activity Drawer via button & Ctrl+Shift+I", async () => {
    const detail = makeAgentDetail();
    const errorEvent: AgentEvent = {
      session_id: "ses_1",
      seq: 8,
      kind: "session_error",
      payload: {
        code: "rate_limit",
        retry_status: "exhausted",
        message: "Provider rate limit reached after 3 attempts.",
        recoverable: true,
      },
      created_at: "2026-12-10T09:56:00Z",
    };

    vi.spyOn(agentsApi, "fetchList").mockResolvedValue({
      agents: [makeSummary(detail)],
      teams: [],
    });
    vi.spyOn(agentsApi, "fetchRunners").mockResolvedValue(RUNNERS);
    vi.spyOn(agentsApi, "fetchTemplates").mockResolvedValue(TEMPLATES);
    vi.spyOn(agentsApi, "fetchDetail").mockResolvedValue(detail);
    vi.spyOn(agentsApi, "fetchSessions").mockResolvedValue([makeSession()]);
    vi.spyOn(agentsApi, "fetchSession").mockResolvedValue({
      session: makeSession({ state: "running" }),
      events: [...SAMPLE_EVENTS, errorEvent],
      pending_approvals: [],
      artifacts: SAMPLE_ARTIFACTS,
    });
    const controlSpy = vi.spyOn(agentsApi, "controlSession").mockResolvedValue({
      session: makeSession({ state: "running" }),
    });

    render(<AgentsView />);

    await screen.findByTestId("agent-chat-pane");
    expect(screen.getByTestId("chat-tool-rollup").textContent).toContain("Completed 2 tool steps");
    expect(screen.getByTestId("session-error-card").textContent).toContain("rate_limit");

    // 1-click Resume from exhausted error card.
    fireEvent.click(screen.getByTestId("session-error-resume-btn"));
    await waitFor(() => {
      expect(controlSpy).toHaveBeenCalledWith("ses_1", { action: "resume", text: undefined });
    });

    // Toggle Tier 2 Activity Drawer via header button.
    expect(screen.queryByTestId("activity-drawer")).toBeNull();
    fireEvent.click(screen.getByTestId("chat-activity-toggle-btn"));
    expect(screen.getByTestId("activity-drawer")).toBeTruthy();
    expect(screen.getByTestId("activity-trace-tab")).toBeTruthy();

    // Submit mid-run steer from Trace tab.
    fireEvent.change(screen.getByTestId("trace-steer-input"), {
      target: { value: "Focus only on critical regressions." },
    });
    fireEvent.click(screen.getByTestId("trace-steer-btn"));
    await waitFor(() => {
      expect(controlSpy).toHaveBeenCalledWith("ses_1", {
        action: "steer",
        text: "Focus only on critical regressions.",
      });
    });

    // Switch drawer tabs: Files & Environment.
    fireEvent.click(screen.getByTestId("activity-tab-files"));
    expect(screen.getByTestId("activity-files-tab").textContent).toContain("spec.md");
    expect(screen.getByTestId("activity-files-tab").textContent).toContain("release-notes.md");

    fireEvent.click(screen.getByTestId("activity-tab-environment"));
    expect(screen.getByTestId("activity-environment-tab").textContent).toContain("/workspace/agt_1");

    // Keyboard shortcut Ctrl+Shift+I closes drawer, then re-opens it.
    fireEvent.keyDown(window, { key: "I", ctrlKey: true, shiftKey: true });
    expect(screen.queryByTestId("activity-drawer")).toBeNull();
    fireEvent.keyDown(window, { key: "I", ctrlKey: true, shiftKey: true });
    expect(screen.getByTestId("activity-drawer")).toBeTruthy();
  });

  it("renders Tier 3 Operational Overview KPI triad, open-canvas SVG chart, and honest empty state", async () => {
    const detail = makeAgentDetail();
    vi.spyOn(agentsApi, "fetchList").mockResolvedValue({
      agents: [makeSummary(detail)],
      teams: [],
    });
    vi.spyOn(agentsApi, "fetchRunners").mockResolvedValue(RUNNERS);
    vi.spyOn(agentsApi, "fetchTemplates").mockResolvedValue(TEMPLATES);
    vi.spyOn(agentsApi, "fetchDetail").mockResolvedValue(detail);
    vi.spyOn(agentsApi, "fetchSessions").mockResolvedValue([makeSession()]);
    vi.spyOn(agentsApi, "fetchSession").mockResolvedValue({
      session: makeSession(),
      events: [],
      pending_approvals: [],
      artifacts: [],
    });
    vi.spyOn(agentsApi, "fetchOverview").mockResolvedValue(SAMPLE_OVERVIEW);

    render(<AgentsView />);
    await screen.findByTestId("agent-chat-pane");

    fireEvent.click(screen.getByTestId("roster-overview-btn"));
    await screen.findByTestId("ops-overview-view");

    await waitFor(() => {
      expect(screen.getByTestId("kpi-sessions-value").textContent).toBe("12");
    });
    expect(screen.getByTestId("kpi-error-rate-value").textContent).toBe("8.3%");
    expect(screen.getByTestId("kpi-spend-value").textContent).toContain("$1.45");
    expect(screen.getByTestId("overview-sessions-svg")).toBeTruthy();
    expect(screen.getByTestId("overview-capabilities-grid").textContent).toContain(
      "Docker daemon not running",
    );

    // Honest empty state check: null error_rate renders "—" and 0 sessions renders empty chart note.
    cleanup();
    const zeroOverview: OverviewMetrics = {
      ...SAMPLE_OVERVIEW,
      sessions_total: 0,
      active_sessions: 0,
      error_rate: null,
      terminal_errors: 0,
      total_runs: 0,
      spend_usd: 0,
      active_seconds: 0,
      daily_series: [{ date: "2026-12-10", sessions: 0, errors: 0, spend_usd: 0 }],
    };
    render(
      <OpsOverviewView
        overview={zeroOverview}
        loading={false}
        onRefreshWindow={vi.fn().mockResolvedValue(undefined)}
        onOpenCreate={vi.fn()}
      />,
    );
    expect(screen.getByTestId("kpi-sessions-value").textContent).toBe("0");
    expect(screen.getByTestId("kpi-error-rate-value").textContent).toBe("—");
    expect(screen.getByTestId("overview-chart-empty")).toBeTruthy();
  });

  it("opens Tier 3 Versioned Inspector, diffs v1 against v2, rolls back to v1, and displays Event log", async () => {
    const detail = makeAgentDetail();
    const rolledBack = makeAgentDetail({
      current_version: 3,
      instructions: "Inspect diffs carefully.",
      versions: [
        ...detail.versions,
        {
          version: 3,
          instructions: "Inspect diffs carefully.",
          runner_id: "brain:default",
          model_override: null,
          environment: DEFAULT_ENV,
          tool_policy: "ask",
          tool_overrides: {},
          skills: [],
          change_note: "Rollback to v1",
          created_at: "2026-12-10T10:05:00Z",
        },
      ],
    });

    vi.spyOn(agentsApi, "fetchList").mockResolvedValue({
      agents: [makeSummary(detail)],
      teams: [],
    });
    vi.spyOn(agentsApi, "fetchRunners").mockResolvedValue(RUNNERS);
    vi.spyOn(agentsApi, "fetchTemplates").mockResolvedValue(TEMPLATES);
    vi.spyOn(agentsApi, "fetchDetail").mockResolvedValue(detail);
    vi.spyOn(agentsApi, "fetchSessions").mockResolvedValue([makeSession()]);
    vi.spyOn(agentsApi, "fetchSession").mockResolvedValue({
      session: makeSession(),
      events: SAMPLE_EVENTS,
      pending_approvals: [],
      artifacts: [],
    });
    vi.spyOn(agentsApi, "fetchOverview").mockResolvedValue(SAMPLE_OVERVIEW);
    const rollbackSpy = vi.spyOn(agentsApi, "rollbackAgent").mockResolvedValue(rolledBack);

    render(<AgentsView />);
    await screen.findByTestId("agent-chat-pane");

    fireEvent.click(screen.getByTestId("chat-inspect-btn"));
    await screen.findByTestId("agent-spec-inspector");

    // Select v1 via BrandedSelect trigger -> click v1 option.
    const versionTrigger = screen.getByTestId("inspector-version-select");
    fireEvent.click(versionTrigger);
    const v1Option = await screen.findByRole("option", { name: /v1/i });
    fireEvent.click(v1Option);

    // Inline diff and Rollback button appear.
    expect(screen.getByTestId("inspector-version-diff")).toBeTruthy();
    const rollbackBtn = screen.getByTestId("inspector-rollback-btn");
    fireEvent.click(rollbackBtn);

    await waitFor(() => {
      expect(rollbackSpy).toHaveBeenCalledWith("agt_1", 1);
    });

    // Switch to Replayable Event Log (seq) forensics tab.
    fireEvent.click(screen.getByTestId("inspector-tab-events"));
    expect(screen.getByTestId("inspector-event-log")).toBeTruthy();
    expect(screen.getByTestId("event-log-row-1")).toBeTruthy();
    expect(screen.getByTestId("event-log-row-7")).toBeTruthy();
  });

  it("persists composer drafts in localStorage and executes /slash quick-commands", async () => {
    const detail = makeAgentDetail({ pending_approvals: 0 });
    vi.spyOn(agentsApi, "fetchList").mockResolvedValue({
      agents: [makeSummary(detail)],
      teams: [],
    });
    vi.spyOn(agentsApi, "fetchRunners").mockResolvedValue(RUNNERS);
    vi.spyOn(agentsApi, "fetchTemplates").mockResolvedValue(TEMPLATES);
    vi.spyOn(agentsApi, "fetchDetail").mockResolvedValue(detail);
    vi.spyOn(agentsApi, "fetchSessions").mockResolvedValue([makeSession({ state: "running" })]);
    vi.spyOn(agentsApi, "fetchSession").mockResolvedValue({
      session: makeSession({ state: "running" }),
      events: [],
      pending_approvals: [],
      artifacts: SAMPLE_ARTIFACTS,
    });
    const controlSpy = vi.spyOn(agentsApi, "controlSession").mockResolvedValue({
      session: makeSession({ state: "rescheduled" }),
    });

    const { unmount } = render(<AgentsView />);
    const composer = (await screen.findByTestId("agent-composer-input")) as HTMLTextAreaElement;

    fireEvent.change(composer, { target: { value: "Unsent draft note" } });
    expect(window.localStorage.getItem("dodaios.agents.draft.ses_1")).toBe("Unsent draft note");

    // Remount restores durable draft.
    unmount();
    render(<AgentsView />);
    const restored = (await screen.findByTestId("agent-composer-input")) as HTMLTextAreaElement;
    expect(restored.value).toBe("Unsent draft note");

    // Slash popover appears and executes /pause.
    fireEvent.change(restored, { target: { value: "/p" } });
    expect(screen.getByTestId("composer-slash-popover")).toBeTruthy();
    fireEvent.keyDown(restored, { key: "Enter" });

    await waitFor(() => {
      expect(controlSpy).toHaveBeenCalledWith("ses_1", { action: "pause", text: undefined });
    });
  });
});
