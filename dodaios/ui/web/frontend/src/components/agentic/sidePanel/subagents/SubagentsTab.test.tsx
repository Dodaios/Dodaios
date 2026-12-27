import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { EMPTY_TIMELINE, reduceEvents, type ToolBlock } from "@/components/agentchat/reduce";
import { mergeDiscovered, type DiscoveredAgent, type SubagentEntry } from "@/components/agentic/threads/subagents";
import { useThreadChatStore } from "@/components/agentic/threads/threadModel";
import type { AgentChatEvent } from "@/lib/agentChatApi";
import type { AgentChatProvider, SubagentCapability } from "@/lib/agentChatCatalogTypes";
import { useThreadSubagentsStore, type SubagentThreadContext } from "@/store/threadSubagents";
import { SubagentsTab } from "./SubagentsTab";

function makeEntry(overrides: Partial<SubagentEntry> & { id: string; title: string }): SubagentEntry {
  const { id, title, ...rest } = overrides;
  const block: ToolBlock = {
    kind: "tool",
    callId: id,
    name: "Agent",
    input: { description: title, prompt: rest.prompt ?? `Task for ${title}` },
    output: null,
    isError: rest.status === "failed",
    durationMs: rest.durationMs ?? null,
    approval: null,
    startedMs: rest.startedMs ?? 1000,
    subagent: {
      description: title,
      agentType: rest.agentType ?? "Explore",
      model: rest.model ?? "Haiku 5.5",
      prompt: rest.prompt ?? `Task for ${title}`,
      background: rest.background ?? true,
      threadId: id,
      taskId: rest.taskId ?? id,
      group: rest.group ?? "",
      isolation: rest.isolation ?? "",
      status: rest.status ?? "done",
      summary: rest.summary ?? `Completed ${title}`,
      activity: rest.activity ?? "",
      lastTool: rest.lastTool ?? "",
      tokens: rest.tokens ?? 1200,
      toolUses: rest.toolUses ?? 3,
      durationMs: rest.durationMs ?? 2400,
      startedMs: rest.startedMs ?? 1000,
      finishedMs: rest.finishedMs ?? 3400,
      blocks: rest.blocks ?? [],
    },
  };
  return {
    id,
    turnId: "turn-1",
    depth: 0,
    parentId: null,
    title,
    agentType: "Explore",
    group: "",
    isolation: "",
    taskId: id,
    model: "Haiku 5.5",
    prompt: `Task for ${title}`,
    status: "done",
    summary: `Completed ${title}`,
    activity: "",
    lastTool: "",
    tokens: 1200,
    toolUses: 3,
    durationMs: 2400,
    startedMs: 1000,
    finishedMs: 3400,
    background: true,
    waiting: false,
    blocks: [],
    streamed: false,
    block,
    ...rest,
  };
}

const CLAUDE_CAP: SubagentCapability = {
  runner: "claude-cli",
  supported: true,
  mode: "stream_and_disk",
  live_steps: true,
  disk_discovery: true,
  workflows: ["subagents", "ultracode_workflows", "agent_teams"],
  max_depth: 4,
  limits: "Headless stream-json runs teammates as local agents.",
};

const DSH_CAP: SubagentCapability = {
  runner: "dsh-cli",
  supported: false,
  mode: "none",
  live_steps: false,
  disk_discovery: false,
  workflows: [],
  max_depth: null,
  reason: "dsh --profile headless outputs plain final text with no structured tool stream.",
  limits: "dsh --profile headless outputs plain final text with no structured tool stream.",
};

const SAMPLE_PROVIDERS: AgentChatProvider[] = [
  {
    id: "claude-code",
    label: "Claude Code",
    family: "anthropic",
    runner: "claude-cli",
    agent: "claude",
    models_source: "curated",
    curated_models: [],
    default_model: "",
    keyless: false,
    native_resume: true,
    effort_levels: [],
    default_effort: "",
    permission_modes: [],
    default_permission_mode: "ask",
    cli_installed: true,
    subagent_discovery: true,
    subagent_capability: CLAUDE_CAP,
  },
  {
    id: "deepseek-harness",
    label: "DeepSeek Harness",
    family: "deepseek",
    runner: "dsh-cli",
    agent: "deepseek-harness",
    models_source: "curated",
    curated_models: [],
    default_model: "",
    keyless: false,
    native_resume: false,
    effort_levels: [],
    default_effort: "",
    permission_modes: [],
    default_permission_mode: "ask",
    cli_installed: true,
    subagent_discovery: false,
    subagent_capability: DSH_CAP,
  },
];

beforeEach(() => {
  useThreadSubagentsStore.setState({ sessionId: null, rows: [], entries: [], context: null, open: null });
  useThreadChatStore.setState({
    catalog: {
      providers: SAMPLE_PROVIDERS,
      default_cwd: "/workspace",
      shell: "bash",
    } as never,
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("SubagentsTab", () => {
  it("shows empty state when no coding thread is selected and opens CLI matrix drawer", () => {
    render(<SubagentsTab />);
    expect(screen.getByTestId("ide-side-panel-subagents").textContent).toContain("Open a coding thread");
    fireEvent.click(screen.getByTestId("subagents-cli-matrix-button"));
    expect(screen.getByTestId("subagents-cli-matrix")).toBeTruthy();
    expect(screen.getByTestId("subagents-cli-row-claude-cli").textContent).toContain("Ultra Code workflows");
    expect(screen.getByTestId("subagents-cli-row-dsh-cli").textContent).toContain("dsh --profile headless");
  });

  it("shows honest unsupported limit banner for headless plain-text CLIs", () => {
    const context: SubagentThreadContext = {
      sessionId: "sess-dsh",
      title: "DeepSeek Audit",
      provider: "deepseek-harness",
      providerLabel: "DeepSeek Harness",
      agentKey: "deepseek-harness",
      runner: "dsh-cli",
      model: "",
      running: false,
      capability: DSH_CAP,
    };
    useThreadSubagentsStore.getState().publishSnapshot(context, []);
    render(<SubagentsTab />);
    expect(screen.getByTestId("subagents-unsupported-banner").textContent).toContain(
      "dsh --profile headless outputs plain final text",
    );
  });

  it("groups, paginates, searches, and filters large 48-agent Ultra Code workflows", () => {
    const entries: SubagentEntry[] = [];
    for (let i = 1; i <= 48; i += 1) {
      entries.push(
        makeEntry({
          id: `wf-${i}`,
          title: `Inspect module ${i}`,
          group: i <= 44 ? "Phase 1: Discovery" : "Phase 2: Fixes",
          status: i === 46 ? "failed" : i >= 45 ? "running" : "done",
          activity: i >= 45 ? `Editing file ${i}` : "",
        }),
      );
    }
    useThreadSubagentsStore.getState().publishSnapshot(
      {
        sessionId: "sess-ultra",
        title: "Ultra Code Refactor",
        provider: "claude-code",
        providerLabel: "Claude Code",
        agentKey: "claude",
        runner: "claude-cli",
        model: "claude-opus-5-5",
        running: true,
        capability: CLAUDE_CAP,
      },
      entries,
    );

    render(<SubagentsTab />);
    // Phase 1 has 44 items -> capped at 40 initially with Show 4 more button; Phase 2 has 4 -> 44 rows rendered.
    expect(screen.getAllByTestId("subagents-tab-row")).toHaveLength(44);
    expect(screen.getByTestId("subagents-show-more").textContent).toContain("4");
    fireEvent.click(screen.getByTestId("subagents-show-more"));
    expect(screen.getAllByTestId("subagents-tab-row")).toHaveLength(48);

    // Filter to failed only
    fireEvent.click(screen.getByTestId("subagents-filter-failed"));
    expect(screen.getAllByTestId("subagents-tab-row")).toHaveLength(1);
    expect(screen.getByTestId("subagents-tab-row").textContent).toContain("Inspect module 46");

    // Reset filter and search by module number
    fireEvent.click(screen.getByTestId("subagents-filter-all"));
    fireEvent.change(screen.getByTestId("subagents-search-input"), { target: { value: "module 47" } });
    expect(screen.getAllByTestId("subagents-tab-row")).toHaveLength(1);
    expect(screen.getByTestId("subagents-tab-row").textContent).toContain("Inspect module 47");
  });

  it("opens inline detail inspector for a /swarm worker and supports opening in main thread", () => {
    const worker = makeEntry({
      id: "swarm-1",
      title: "auditor-1",
      agentType: "swarm",
      group: "Auth Swarm",
      isolation: "share",
      model: "gemini-4-neon",
      prompt: "Audit JWT refresh rotation",
      summary: "Found missing nonce check in token refresh.",
      blocks: [
        {
          kind: "tool",
          callId: "tc-1",
          name: "view_file",
          input: { path: "auth/jwt.py" },
          output: "def refresh_token(): ...",
          isError: false,
          durationMs: 120,
          approval: null,
          startedMs: 1100,
        },
      ],
      streamed: true,
    });
    useThreadSubagentsStore.getState().publishSnapshot(
      {
        sessionId: "sess-swarm",
        title: "/swarm Auth Hardening",
        provider: "antigravity",
        providerLabel: "Antigravity",
        agentKey: "antigravity",
        runner: "agy-cli",
        model: "gemini-4-neon",
        running: false,
        capability: {
          runner: "agy-cli",
          supported: true,
          mode: "stream_and_disk",
          live_steps: true,
          disk_discovery: false,
          workflows: ["subagents", "batch_subagents", "swarm"],
          max_depth: 4,
        },
      },
      [worker],
    );

    render(<SubagentsTab />);
    fireEvent.click(screen.getByTestId("subagents-tab-row"));
    const detail = screen.getByTestId("subagent-detail-view");
    expect(detail.textContent).toContain("Audit JWT refresh rotation");
    expect(detail.textContent).toContain("view_file");
    expect(detail.textContent).toContain("Found missing nonce check");

    fireEvent.click(screen.getByTestId("subagent-open-in-thread"));
    expect(useThreadSubagentsStore.getState().open).toEqual({ sessionId: "sess-swarm", id: "swarm-1" });

    fireEvent.click(screen.getByTestId("subagent-detail-back"));
    expect(screen.queryByTestId("subagent-detail-view")).toBeNull();
  });

  it("deduplicates disk-discovered Claude subagents against streamed taskId entries", () => {
    const events: AgentChatEvent[] = [
      { seq: 1, ts_ms: 1000, kind: "turn_started", payload: { turn_id: "t1" } } as AgentChatEvent,
      {
        seq: 2,
        ts_ms: 1100,
        kind: "subagent_started",
        payload: {
          turn_id: "t1",
          agent_id: "toolu_1",
          task_id: "a101",
          description: "Audit routes",
          agent_type: "Explore",
          background: true,
        },
      } as AgentChatEvent,
    ];
    const timeline = reduceEvents(EMPTY_TIMELINE, events);
    const discovered: DiscoveredAgent[] = [
      {
        thread_id: "a101",
        parent_thread_id: "sess-1",
        nickname: "Audit routes",
        role: "Explore",
        path: "",
        model: "claude-haiku-5-5",
        runner: "claude-cli",
        started_ms: 1100,
        updated_ms: 3100,
        status: "done",
        summary: "All routes clean.",
        events: [],
        group: "Phase 1",
        tokens: 2400,
        tool_uses: 5,
      },
    ];
    const merged = mergeDiscovered(timeline.items, discovered, "sess-1");
    const turn = merged[0];
    expect(turn.type).toBe("turn");
    if (turn.type === "turn") {
      expect(turn.blocks).toHaveLength(1);
      const first = turn.blocks[0];
      expect(first.kind).toBe("tool");
      if (first.kind === "tool") {
        expect(first.subagent?.group).toBe("Phase 1");
        expect(first.subagent?.tokens).toBe(2400);
        expect(first.subagent?.status).toBe("done");
      }
    }
  });
});
