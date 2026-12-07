import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AgentChatSession } from "@/lib/agentChatApi";
import { executeThreadHandover } from "./threadHandoverAction";
import { useThreadChatStore } from "./threadModel";

const handoverApi = vi.hoisted(() => ({
  handoverAgentChatSession: vi.fn(),
}));
vi.mock("@/lib/threadSessionsApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/threadSessionsApi")>()),
  ...handoverApi,
}));

const CLOUD_SESSION: AgentChatSession = {
  session_id: "s-cloud",
  title: "Cloud work",
  provider: "claude-api",
  model: "claude-fable-5-2",
  effort: "high",
  cwd: "/repo",
  permission_mode: "default",
  surface: "agent",
  vendor_session: "session_01abc",
  computer_id: "cloud",
  cloud_repo: "octo/app",
  cloud_branch: "main",
  created_ms: 1,
  updated_ms: 2,
  message_count: 2,
  preview: "",
  running: false,
};

beforeEach(() => {
  handoverApi.handoverAgentChatSession.mockReset();
  useThreadChatStore.setState({
    activeSessionId: CLOUD_SESSION.session_id,
    activeSession: CLOUD_SESSION,
    draft: {
      provider: "claude-api",
      model: "claude-fable-5-2",
      effort: "high",
      permissionMode: "default",
      buildMode: "",
      cwd: "/repo",
      computerId: "cloud",
      cloudRepo: "octo/app",
      cloudBranch: "main",
    },
    loadSessions: vi.fn(async () => undefined),
  } as never);
});

describe("executeThreadHandover", () => {
  it("moves the composer off a provider cloud the new agent cannot run in", async () => {
    // The backend moved the thread to this computer: Antigravity has no cloud.
    handoverApi.handoverAgentChatSession.mockResolvedValue({
      ...CLOUD_SESSION,
      provider: "antigravity",
      model: "gemini-4-neon",
      vendor_session: "",
      computer_id: "",
      cloud_repo: "octo/app",
      cloud_branch: "main",
    });

    await executeThreadHandover({
      chat: useThreadChatStore,
      sessionId: CLOUD_SESSION.session_id,
      projectId: "p1",
      input: { provider: "antigravity", model: "gemini-4-neon", mode: "in_place" },
    });

    const { draft, activeSession } = useThreadChatStore.getState();
    expect(activeSession?.computer_id).toBe("");
    expect(draft.provider).toBe("antigravity");
    expect(draft.computerId).toBe("");
  });

  it("keeps the composer in the cloud when the new agent has its own", async () => {
    handoverApi.handoverAgentChatSession.mockResolvedValue({
      ...CLOUD_SESSION,
      provider: "openai-codex",
      model: "",
      vendor_session: "",
      computer_id: "cloud",
    });

    await executeThreadHandover({
      chat: useThreadChatStore,
      sessionId: CLOUD_SESSION.session_id,
      projectId: "p1",
      input: { provider: "openai-codex", mode: "in_place" },
    });

    const { draft } = useThreadChatStore.getState();
    expect(draft.provider).toBe("openai-codex");
    expect(draft.computerId).toBe("cloud");
    expect(draft.cloudRepo).toBe("octo/app");
  });
});
