import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AgentChatCatalog, AgentChatSession } from "@/lib/agentChatApi";
import { AgentChatApiError } from "@/lib/agentChatApi";
import type { WorkspacePaneRow } from "@/lib/agenticIdeApi";
import type { CliVoice } from "@/lib/cliVoiceApi";
import { useEventStore } from "@/store/events";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { resetWorkspacePanesPoll, useWorkspacePanesStore } from "@/store/workspacePanes";

const calls = vi.hoisted(() => ({ create: vi.fn(), start: vi.fn() }));
vi.mock("@/lib/agentChatApi", async (original) => ({
  ...(await original<typeof import("@/lib/agentChatApi")>()), createAgentChatSession: calls.create,
}));
vi.mock("@/lib/cliVoiceApi", async (original) => ({
  ...(await original<typeof import("@/lib/cliVoiceApi")>()), startThreadVoice: calls.start,
}));

import { ThreadVoiceButton } from "./ThreadVoiceButton";
import { useThreadChatStore } from "./threadModel";

const PANE = { workspaceId: "w1", name: "T1", historyId: "h1" };

function catalog(cliVoice: CliVoice | null): AgentChatCatalog {
  return {
    default_cwd: "/home", shell: "bash", selection: null,
    providers: [{
      id: "openai-codex", label: "OpenAI Codex", family: "openai", runner: "codex-cli", agent: "codex",
      models_source: "curated", curated_models: [], default_model: "", keyless: false, native_resume: true, cli_voice: cliVoice,
      effort_levels: [], default_effort: "", permission_modes: [], default_permission_mode: "", cli_installed: true, cli_authenticated: true, typeahead: [],
    }],
  } as unknown as AgentChatCatalog;
}

const TALK: CliVoice = { mode: "conversation", can_stop: true, min_version: "" };
const openSession = vi.fn((id: string) => useThreadChatStore.setState({ activeSessionId: id }));
const load = vi.fn(async () => {});

function show(cliVoice: CliVoice | null, sessionId: string | null, prepareDraft = vi.fn(async () => "/repo/.worktrees/a" as string | null)) {
  const draft = { ...useThreadChatStore.getState().draft, provider: "openai-codex", model: "", computerId: "", cwd: "/repo" };
  useThreadChatStore.setState({ catalog: catalog(cliVoice), connections: [], draft, activeSessionId: sessionId, openSession });
  render(<ThreadVoiceButton prepareDraft={prepareDraft} />);
  return prepareDraft;
}

beforeEach(() => {
  resetWorkspacePanesPoll();
  calls.create.mockReset().mockResolvedValue({ session_id: "new" } as AgentChatSession);
  calls.start.mockReset().mockResolvedValue(PANE);
  openSession.mockClear();
  useWorkspacePanesStore.setState({ panes: [], activeId: null, loaded: true, load });
  useIdeThreadsStore.setState({ pane: null });
  useEventStore.setState({ toasts: [] });
});
afterEach(cleanup);

describe("ThreadVoiceButton", () => {
  it("is not there for an agent without a voice mode of its own", () => {
    show(null, "s1");
    expect(screen.queryByTestId("thread-cli-voice")).toBeNull();
  });

  it("opens the thread's conversation in the agent's own terminal", async () => {
    show(TALK, "s1");
    const button = screen.getByTestId("thread-cli-voice");
    expect(button.getAttribute("aria-label")).toBe("Talk to Codex (its own voice mode)");
    fireEvent.click(button);
    await waitFor(() => expect(useIdeThreadsStore.getState().pane).toEqual(PANE));
    expect(calls.start).toHaveBeenCalledWith("s1");
    expect(calls.create).not.toHaveBeenCalled();
  });

  it("creates the thread first when none was started yet, in the folder it would start in", async () => {
    const prepare = show(TALK, null);
    fireEvent.click(screen.getByTestId("thread-cli-voice"));
    await waitFor(() => expect(calls.start).toHaveBeenCalledWith("new"));
    expect(prepare).toHaveBeenCalledTimes(1);
    expect(calls.create).toHaveBeenCalledWith(expect.objectContaining({ provider: "openai-codex", cwd: "/repo/.worktrees/a", surface: "agent" }));
  });

  it("says in the person's language why it cannot start", async () => {
    calls.start.mockRejectedValue(new AgentChatApiError("server words", 409, "signed_out"));
    show(TALK, "s1");
    fireEvent.click(screen.getByTestId("thread-cli-voice"));
    await waitFor(() => expect(useEventStore.getState().toasts).toHaveLength(1));
    expect(JSON.stringify(useEventStore.getState().toasts)).toContain("needs its subscription, not an API key");
    expect(useIdeThreadsStore.getState().pane).toBeNull();
  });

  it("shows that voice is on when the thread's terminal is open elsewhere", () => {
    show(TALK, "s1");
    act(() => useWorkspacePanesStore.setState({ panes: [{ history_id: "h1", thread_id: "s1", status: "live" } as WorkspacePaneRow] }));
    expect(screen.getByTestId("thread-cli-voice").getAttribute("aria-pressed")).toBe("true");
  });
});
