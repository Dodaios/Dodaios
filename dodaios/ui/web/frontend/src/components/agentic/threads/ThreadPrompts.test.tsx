import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AgentChatApiError, type AgentChatCatalog, type AgentChatEvent, type AgentChatSession } from "@/lib/agentChatApi";
import type { IdeProject } from "@/lib/agenticIdeApi";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeThreadsStore } from "@/store/ideThreads";

import { useEventStore } from "@/store/events";

vi.mock("@/hooks/useWebSocket", async (original) => ({
  ...await original<typeof import("@/hooks/useWebSocket")>(),
  getWSClient: () => ({ send: () => true }),
}));

const api = vi.hoisted(() => ({
  fetchAgentChatCatalog: vi.fn(),
  fetchAgentConnections: vi.fn(),
  fetchProviderHealth: vi.fn(),
  fetchAgentChatSessions: vi.fn(),
  answerAgentChatQuestion: vi.fn(),
  submitAgentChatQuestion: vi.fn(),
  touchAgentChatQuestion: vi.fn(),
  resolveAgentChatPlan: vi.fn(),
  resolveAgentChatApproval: vi.fn(),
  patchAgentChatSession: vi.fn(),
}));
vi.mock("@/lib/agentChatApi", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/agentChatApi")>()), ...api }));
vi.mock("@/lib/gitApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/gitApi")>()),
  inspectGit: vi.fn().mockResolvedValue({ is_repo: false, branches: [], changes: [], remotes: [] }),
  prepareGit: vi.fn(),
}));
vi.mock("@/lib/chatLibraryApi", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/chatLibraryApi")>()),
  fetchProjectLaunchers: vi.fn().mockResolvedValue({ file_manager: true, editors: [], remote_url: null, remote_label: null }),
}));

import { usePlanDrafts } from "@/components/agentchat/planReview/planDraft";
import { ThreadView } from "./ThreadView";
import { useThreadChatStore } from "./threadModel";

class FakeSocket {
  onopen: (() => void) | null = null;
  onmessage: ((msg: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(readonly url: string) {}
  close() { /* frames are driven by hand */ }
}

const CATALOG: AgentChatCatalog = {
  default_cwd: "/home",
  shell: "bash",
  selection: null,
  plan_review: true,
  providers: [{
    id: "openai-codex", label: "OpenAI Codex", family: "openai", runner: "codex-cli", agent: "codex",
    models_source: "curated", curated_models: [], default_model: "",
    keyless: false, native_resume: true, effort_levels: ["high"], default_effort: "high",
    permission_modes: [{ id: "auto", label: "Auto", description: "" }, { id: "plan", label: "Plan", description: "" },
      { id: "full-access", label: "Full access", description: "" }],
    default_permission_mode: "auto", cli_installed: true, typeahead: [],
  }],
} as AgentChatCatalog;

const project = { id: "p1", path: "/repo", name: "App", color: null, pinned: false, archived: false, scratch: false,
  created_at: 0, last_opened_at: 0, exists: true, chats: 0, workspaces: [] } as IdeProject;

function sessionRow(extra: Partial<AgentChatSession> = {}): AgentChatSession {
  return { session_id: "s1", title: "add a database", provider: "openai-codex", model: "", effort: "high", cwd: "/repo",
    permission_mode: "plan", surface: "agent", vendor_session: null, created_ms: 1, updated_ms: 2, message_count: 1, preview: "", ...extra };
}

let seq = 0;
function feed(events: [string, Record<string, unknown>][]): void {
  const store = useThreadChatStore.getState();
  act(() => {
    for (const [kind, payload] of events) {
      seq += 1;
      store.ingest({ seq, ts_ms: 1000 + seq, kind, payload } as AgentChatEvent);
    }
  });
}

async function openThread(): Promise<void> {
  useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
  api.fetchAgentChatSessions.mockResolvedValue([sessionRow()]);
  render(<ThreadView onScreen />);
  await waitFor(() => expect(useThreadChatStore.getState().activeSessionId).toBe("s1"));
  feed([
    ["user_message", { text: "add a database" }],
    ["turn_started", { turn_id: "t1", provider: "openai-codex", model: "", effort: "high", runner: "codex-cli" }],
  ]);
}

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal("WebSocket", FakeSocket);
  api.fetchAgentChatCatalog.mockReset().mockResolvedValue(CATALOG);
  api.fetchAgentConnections.mockReset().mockResolvedValue([]);
  api.fetchProviderHealth.mockReset().mockResolvedValue([]);
  api.fetchAgentChatSessions.mockReset().mockResolvedValue([]);
  api.answerAgentChatQuestion.mockReset().mockResolvedValue(undefined);
  api.submitAgentChatQuestion.mockReset().mockResolvedValue(undefined);
  api.touchAgentChatQuestion.mockReset().mockResolvedValue(undefined);
  api.resolveAgentChatPlan.mockReset().mockResolvedValue(undefined);
  api.resolveAgentChatApproval.mockReset().mockResolvedValue(undefined);
  api.patchAgentChatSession.mockReset().mockImplementation(async (_sid: string, body: Partial<AgentChatSession>) => sessionRow(body));
  useIdeProjectsStore.setState({ projects: [project], activeWorkspaceId: null });
  useIdeThreadsStore.setState({ layout: "threads", selection: { projectId: "p1", sessionId: null }, projectOf: {}, seen: {}, archived: {}, focusNonce: 0 });
  useThreadChatStore.getState().newChat();
  usePlanDrafts.setState({ drafts: {} });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("a coding agent's questions and plans in a thread", () => {
  it("asks an end-of-turn question on the composer's card and keeps the reply readable", async () => {
    await openThread();
    feed([
      ["assistant_text", { turn_id: "t1", message_id: "m1", text: "I need one decision.\n\n```jarvis-ask\n{\"questions\": []}\n```" }],
      ["turn_finished", { turn_id: "t1", status: "done", duration_ms: 1000 }],
      ["question_required", {
        turn_id: "t1", question_id: "q1", deferred: true,
        questions: [{ question: "Which database?", options: [{ label: "SQLite" }, { label: "Postgres" }] }],
      }],
    ]);
    expect(screen.getByText("I need one decision.")).toBeTruthy();
    expect(screen.queryByText(/jarvis-ask/)).toBeNull();
    expect(screen.getByTestId("thread-question").textContent).toContain("Which database?");
    await act(async () => { fireEvent.click(screen.getByText("Postgres")); });
    expect(api.answerAgentChatQuestion).not.toHaveBeenCalled();
    expect(api.submitAgentChatQuestion).not.toHaveBeenCalled();
    await act(async () => { fireEvent.click(screen.getByTestId("thread-question-continue")); });
    expect(api.answerAgentChatQuestion).toHaveBeenCalledWith("s1", "q1", 0, { optionIndex: 1 });
  });

  it("answers the newest card when a restart left an older one open in the turn", async () => {
    // 2026-11-13: each app restart carried the turn on and the CLI asked again
    // on a new card; the composer answered the first, dead one.
    await openThread();
    const asked = { questions: [{ question: "Reload the Dev app?", options: [{ label: "Yes" }, { label: "Wait" }] }] };
    feed([
      ["turn_started", { turn_id: "t1" }],
      ["question_required", { turn_id: "t1", question_id: "q-old", ...asked }],
      ["question_required", { turn_id: "t1", question_id: "q-new", ...asked }],
    ]);
    expect(screen.getByTestId("thread-question").textContent).toContain("Reload the Dev app?");
    await act(async () => { fireEvent.click(screen.getByText("Yes")); });
    expect(api.answerAgentChatQuestion).not.toHaveBeenCalled();
    expect(api.submitAgentChatQuestion).not.toHaveBeenCalled();
    await act(async () => { fireEvent.click(screen.getByTestId("thread-question-continue")); });
    expect(api.answerAgentChatQuestion).toHaveBeenCalledWith("s1", "q-new", 0, { optionIndex: 0 });
  });

  it("lets the person step back in a multi-question series and change an earlier pick before submitting", async () => {
    await openThread();
    feed([
      ["turn_finished", { turn_id: "t1", status: "done", duration_ms: 1000 }],
      ["question_required", {
        turn_id: "t1",
        question_id: "q-multi",
        deferred: true,
        questions: [
          { question: "Which database?", options: [{ label: "SQLite" }, { label: "Postgres" }] },
          { question: "Which language?", options: [{ label: "English" }, { label: "German" }] },
        ],
      }],
    ]);
    expect(screen.getByTestId("thread-question").textContent).toContain("Which database?");
    expect(screen.queryByTestId("thread-question-back")).toBeNull();

    // Pick SQLite by mistake on question 1: advances locally to question 2 without sending yet.
    fireEvent.click(screen.getByText("SQLite"));
    expect(api.answerAgentChatQuestion).not.toHaveBeenCalled();
    expect(api.submitAgentChatQuestion).not.toHaveBeenCalled();
    expect(screen.getByTestId("thread-question").textContent).toContain("Which language?");
    expect(screen.getByTestId("thread-question-back")).toBeTruthy();

    // Go back to question 1: SQLite is highlighted, and Next is available.
    fireEvent.click(screen.getByTestId("thread-question-back"));
    expect(screen.getByTestId("thread-question").textContent).toContain("Which database?");
    expect(screen.getByText("SQLite").closest("button")?.getAttribute("data-selected")).toBe("true");
    expect(screen.getByTestId("thread-question-next")).toBeTruthy();

    // Change the pick to Postgres: advances to question 2, then confirm both together after picking German.
    fireEvent.click(screen.getByText("Postgres"));
    expect(screen.getByTestId("thread-question").textContent).toContain("Which language?");
    await act(async () => { fireEvent.click(screen.getByText("German")); });
    expect(api.answerAgentChatQuestion).not.toHaveBeenCalled();
    expect(api.submitAgentChatQuestion).not.toHaveBeenCalled();
    await act(async () => { fireEvent.click(screen.getByTestId("thread-question-continue")); });
    expect(api.submitAgentChatQuestion).toHaveBeenCalledWith("s1", "q-multi", [
      { option_index: 1 },
      { option_index: 1 },
    ]);
    expect(api.answerAgentChatQuestion).not.toHaveBeenCalled();
  });

  it("keeps a typed custom answer when stepping back and lets Next return forward", async () => {
    await openThread();
    feed([
      ["turn_finished", { turn_id: "t1", status: "done", duration_ms: 1000 }],
      ["question_required", {
        turn_id: "t1",
        question_id: "q-custom",
        deferred: true,
        questions: [
          { question: "Which database?", options: [{ label: "SQLite" }, { label: "Postgres" }] },
          { question: "Which language?", options: [{ label: "English" }, { label: "German" }] },
        ],
      }],
    ]);
    const input = screen.getByPlaceholderText("Or type your own answer") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "DuckDB" } });
    fireEvent.submit(input.closest("form")!);
    expect(screen.getByTestId("thread-question").textContent).toContain("Which language?");

    // Step back: the previously typed answer is pre-filled in the input.
    fireEvent.click(screen.getByTestId("thread-question-back"));
    expect((screen.getByPlaceholderText("Or type your own answer") as HTMLInputElement).value).toBe("DuckDB");

    // Step forward again with Next without re-submitting question 1, then answer question 2.
    fireEvent.click(screen.getByTestId("thread-question-next"));
    expect(screen.getByTestId("thread-question").textContent).toContain("Which language?");
    await act(async () => { fireEvent.click(screen.getByText("English")); });
    expect(api.answerAgentChatQuestion).not.toHaveBeenCalled();
    expect(api.submitAgentChatQuestion).not.toHaveBeenCalled();
    await act(async () => { fireEvent.click(screen.getByTestId("thread-question-continue")); });
    expect(api.submitAgentChatQuestion).toHaveBeenCalledWith("s1", "q-custom", [
      { text: "DuckDB" },
      { option_index: 0 },
    ]);
  });

  it("jumps from six back to one, keeps unfinished text and sends only the corrected choices", async () => {
    await openThread();
    feed([["question_required", { turn_id: "t1", question_id: "six", questions: Array.from({ length: 6 }, (_, i) => ({
      question: "Step " + (i + 1), options: [{ label: "Blue" }, { label: "Green" }],
    })) }]]);
    const card = within(screen.getByTestId("thread-question"));
    for (let i = 1; i < 6; i++) fireEvent.click(card.getByText("Blue"));
    fireEvent.change(card.getByRole("textbox"), { target: { value: "Not finished" } });
    for (let i = 5; i >= 1; i--) {
      fireEvent.click(card.getByTestId("thread-question-back"));
      expect(card.getByText("Step " + i)).toBeTruthy();
    }
    fireEvent.click(card.getByText("Green"));
    fireEvent.click(card.getByRole("combobox"));
    fireEvent.click(await screen.findByRole("option", { name: "6. Step 6" }));
    expect(card.getByRole("textbox")).toHaveProperty("value", "Not finished");
    fireEvent.click(card.getByRole("combobox"));
    fireEvent.click(await screen.findByRole("option", { name: "1. Step 1" }));
    expect(card.getByText("Green").closest("button")?.getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(card.getByRole("combobox"));
    fireEvent.click(await screen.findByRole("option", { name: "6. Step 6" }));
    expect(api.submitAgentChatQuestion).not.toHaveBeenCalled();
    await act(async () => { fireEvent.click(card.getByText("Send")); });
    expect(api.submitAgentChatQuestion).toHaveBeenCalledTimes(1);
    expect(api.submitAgentChatQuestion).toHaveBeenCalledWith("s1", "six", [
      { option_index: 1 }, ...Array(4).fill({ option_index: 0 }), { text: "Not finished" },
    ]);
  });

  it("dictates into the question alone, rolls back cancel and retains multiple picks", async () => {
    await openThread();
    feed([["question_required", { turn_id: "t1", question_id: "voice", questions: [
      { question: "Which targets?", kind: "multi", options: [{ label: "Desktop" }, { label: "Web" }] },
      { question: "Next?", kind: "text" },
    ] }]]);
    const card = within(screen.getByTestId("thread-question"));
    fireEvent.click(card.getByText("Desktop"));
    fireEvent.click(card.getByText("Web"));
    const field = card.getByRole("textbox");
    fireEvent.change(field, { target: { value: "Also" } });
    fireEvent.click(card.getByTestId("dictation-button"));
    act(() => useEventStore.getState().updateDictationLive("", "phone"));
    expect(field).toHaveProperty("value", "Also phone");
    expect(card.getByTestId("thread-question-next")).toHaveProperty("disabled", true);
    fireEvent.click(card.getByTestId("dictation-cancel"));
    expect(field).toHaveProperty("value", "Also");
    fireEvent.click(card.getByTestId("dictation-button"));
    fireEvent.click(card.getByTestId("dictation-stop"));
    act(() => useEventStore.getState().finishDictation("tablet", "text"));
    expect(field).toHaveProperty("value", "Also tablet");
    expect(screen.getAllByDisplayValue(/tablet/)).toHaveLength(1);
    fireEvent.click(card.getByTestId("thread-question-continue"));
    fireEvent.click(card.getByText("Skip"));
    await act(async () => { fireEvent.click(card.getByText("Send")); });
    expect(api.submitAgentChatQuestion).toHaveBeenCalledWith("s1", "voice", [
      { option_indices: [0, 1], text: "Also tablet" }, { skip: true },
    ]);
  });

  it("keeps a failed answer editable and retries only after confirmation", async () => {
    await openThread();
    feed([["question_required", { turn_id: "t1", question_id: "retry", questions: [
      { question: "Which version?", kind: "text" },
    ] }]]);
    const card = within(screen.getByTestId("thread-question"));
    api.answerAgentChatQuestion.mockRejectedValueOnce(new Error("Offline"));
    fireEvent.change(card.getByRole("textbox"), { target: { value: "First" } });
    await act(async () => { fireEvent.click(card.getByText("Send")); });
    expect(card.getByRole("alert").textContent).toBe("Offline");
    expect(card.getByRole("textbox")).toHaveProperty("value", "First");
    fireEvent.change(card.getByRole("textbox"), { target: { value: "Corrected" } });
    expect(api.answerAgentChatQuestion).toHaveBeenCalledTimes(1);
    await act(async () => { fireEvent.click(card.getByText("Send")); });
    expect(api.answerAgentChatQuestion).toHaveBeenLastCalledWith("s1", "retry", 0, { text: "Corrected" });
  });

  it("offers to build a finished plan in the agent's build mode", async () => {
    await openThread();
    feed([
      ["assistant_text", { turn_id: "t1", message_id: "m1", text: "1. Add the table\n2. Wire the route" }],
      ["turn_finished", { turn_id: "t1", status: "done", duration_ms: 1000 }],
      ["plan_ready", { turn_id: "t1", build_mode: "auto" }],
    ]);
    const card = await screen.findByTestId("thread-plan");
    expect(card.textContent).toContain("switches access to Auto");
    await act(async () => { fireEvent.click(screen.getByTestId("thread-plan-build")); });
    expect(api.resolveAgentChatPlan).toHaveBeenCalledWith("s1", "t1", "build", "auto");
    feed([["plan_resolved", { turn_id: "t1", decision: "build" }]]);
    expect(screen.queryByTestId("thread-plan")).toBeNull();
  });

  it("names the mode the permission pill shows now, not the one from when the plan was finished", async () => {
    await openThread();
    feed([
      ["assistant_text", { turn_id: "t1", message_id: "m1", text: "1. Add the table" }],
      ["turn_finished", { turn_id: "t1", status: "done", duration_ms: 1000 }],
      ["plan_ready", { turn_id: "t1", build_mode: "auto" }],
      // The person moves the pill after the card opened; Plan stays on.
      ["session_updated", { build_mode: "full-access" }],
    ]);
    const card = await screen.findByTestId("thread-plan");
    expect(card.textContent).toContain("switches access to Full access");
    // What the button says is what runs: the server gets the pill's mode.
    await act(async () => { fireEvent.click(screen.getByTestId("thread-plan-build")); });
    expect(api.resolveAgentChatPlan).toHaveBeenCalledWith("s1", "t1", "build", "full-access");
  });

  it("names the ladder's ask rung, never its default, for a thread that recorded no mode", async () => {
    // A forked thread in Plan had no build mode: the pill showed another
    // thread's mode while the server built in "Full access".
    api.fetchAgentChatCatalog.mockResolvedValue({
      ...CATALOG,
      providers: [{ ...CATALOG.providers[0], default_permission_mode: "full-access" }],
    });
    await openThread();
    feed([
      ["assistant_text", { turn_id: "t1", message_id: "m1", text: "1. Add the table" }],
      ["turn_finished", { turn_id: "t1", status: "done", duration_ms: 1000 }],
      ["plan_ready", { turn_id: "t1", build_mode: "auto" }],
      // The thread as the server has it: in Plan, no build mode recorded.
      ["session_updated", { permission_mode: "plan", build_mode: "" }],
    ]);
    const card = await screen.findByTestId("thread-plan");
    expect(card.textContent).toContain("switches access to Auto");
    await act(async () => { fireEvent.click(screen.getByTestId("thread-plan-build")); });
    expect(api.resolveAgentChatPlan).toHaveBeenCalledWith("s1", "t1", "build", "auto");
  });

  it("tells the thread the mode picked on the pill while Plan Mode is on", async () => {
    // The pick used to stay in the composer; the approved plan then went on in the default mode.
    await openThread();
    // The thread's own state, as its socket reports it: in Plan, returning to Auto.
    feed([["session_updated", { permission_mode: "plan", build_mode: "auto" }]]);
    expect(screen.getByTestId("thread-access-picker").textContent).toContain("Auto");
    fireEvent.click(screen.getByTestId("thread-access-picker"));
    const row = screen.getAllByRole("option").find((option) => option.getAttribute("data-value") === "full-access");
    await act(async () => { fireEvent.click(row!); });
    await waitFor(() => expect(api.patchAgentChatSession).toHaveBeenCalledWith("s1", { build_mode: "full-access" }));
    expect(screen.getByTestId("thread-access-picker").textContent).toContain("Full access");
    expect(useThreadChatStore.getState().draft).toMatchObject({ permissionMode: "plan", buildMode: "full-access" });
  });

  it("shows Claude's plan on its approval card, without an always-allow", async () => {
    await openThread();
    feed([
      ["approval_required", {
        turn_id: "t1", approval_id: "a1", call_id: "c1", name: "ExitPlanMode",
        input: { plan: "## Steps\n\n1. Add the table" }, summary: "Plan ready — approve to start building",
      }],
    ]);
    const card = screen.getByTestId("thread-approval");
    expect(card.textContent).toContain("Plan ready");
    expect(screen.getByTestId("thread-approval-plan").textContent).toContain("Add the table");
    expect(screen.queryByText("Always allow")).toBeNull();
    await act(async () => { fireEvent.click(screen.getByTestId("thread-approve")); });
    expect(api.resolveAgentChatApproval).toHaveBeenCalledWith("s1", "a1", "allow");
  });

  it("builds Claude's plan as the person left it in the review window", async () => {
    await openThread();
    feed([
      ["approval_required", {
        turn_id: "t1", approval_id: "a1", call_id: "c1", name: "ExitPlanMode",
        input: { plan: "## Steps\n\n1. Add the table" }, summary: "Plan ready",
      }],
    ]);
    const card = screen.getByTestId("thread-approval");
    expect(card.querySelector("[data-testid=plan-review-open]")).toBeTruthy();
    expect(screen.queryByTestId("plan-draft-marks")).toBeNull();
    // What the review window writes: an edited text and a comment on a passage.
    act(() => {
      usePlanDrafts.getState().patch("a1", {
        plan: "## Steps\n\n1. Add the users table",
        comments: [{ id: "c", quote: "Add the", at: 7, text: "Only this one." }],
      });
    });
    expect(screen.getByTestId("thread-approval-plan").textContent).toContain("Add the users table");
    expect(screen.getByTestId("plan-draft-marks").textContent).toContain("Edited");
    await act(async () => { fireEvent.click(screen.getByTestId("thread-approve")); });
    expect(api.resolveAgentChatApproval).toHaveBeenCalledWith("s1", "a1", "allow", undefined, undefined, undefined, {
      plan: "## Steps\n\n1. Add the users table",
      comments: [{ quote: "Add the", text: "Only this one." }],
    });
  });

  it("sends Claude's plan back with the comments, and a typed note alone as the plain reason", async () => {
    await openThread();
    feed([
      ["approval_required", {
        turn_id: "t1", approval_id: "a1", call_id: "c1", name: "ExitPlanMode",
        input: { plan: "1. Add the table" }, summary: "Plan ready",
      }],
    ]);
    fireEvent.change(screen.getByTestId("thread-approval-feedback"), { target: { value: "Smaller steps." } });
    act(() => {
      usePlanDrafts.getState().patch("a1", { comments: [{ id: "c", quote: "the table", at: 7, text: "Which?" }] });
    });
    await act(async () => { fireEvent.click(screen.getByText("Keep planning")); });
    expect(api.resolveAgentChatApproval).toHaveBeenCalledWith("s1", "a1", "deny", undefined, undefined, undefined, {
      comments: [{ quote: "the table", text: "Which?" }], note: "Smaller steps.",
    });
  });

  it("keeps a typed reason on Claude's plan a plain reason when nothing else was reviewed", async () => {
    await openThread();
    feed([
      ["approval_required", {
        turn_id: "t1", approval_id: "a1", call_id: "c1", name: "ExitPlanMode",
        input: { plan: "1. Add the table" }, summary: "Plan ready",
      }],
    ]);
    fireEvent.change(screen.getByTestId("thread-approval-feedback"), { target: { value: "Smaller steps." } });
    await act(async () => { fireEvent.click(screen.getByText("Keep planning")); });
    expect(api.resolveAgentChatApproval).toHaveBeenCalledWith("s1", "a1", "deny", undefined, "Smaller steps.");
  });

  it("sends another agent's plan back with the person's comments", async () => {
    await openThread();
    feed([
      ["assistant_text", { turn_id: "t1", message_id: "m1", text: "1. Add the table\n2. Wire the route" }],
      ["turn_finished", { turn_id: "t1", status: "done", duration_ms: 1000 }],
      ["plan_ready", { turn_id: "t1", build_mode: "auto" }],
    ]);
    const card = screen.getByTestId("thread-plan");
    expect(card.querySelector("[data-testid=plan-review-open]")).toBeTruthy();
    act(() => {
      usePlanDrafts.getState().patch("plan:t1", { comments: [{ id: "c", quote: "Wire the route", at: 20, text: "Which one?" }] });
    });
    expect(screen.getByTestId("plan-draft-marks").textContent).toContain("1 comment");
    await act(async () => { fireEvent.click(screen.getByText("Keep planning")); });
    expect(api.resolveAgentChatPlan).toHaveBeenCalledWith("s1", "t1", "keep", undefined, {
      comments: [{ quote: "Wire the route", text: "Which one?" }],
    });
  });
});

describe("a thread's approval card", () => {
  function ask(approvalId: string, callId: string, command: string): [string, Record<string, unknown>] {
    return ["approval_required", { turn_id: "t1", approval_id: approvalId, call_id: callId, name: "Bash", input: { command }, summary: command }];
  }

  it("sends what the person typed along with a decline", async () => {
    await openThread();
    feed([ask("a1", "c1", "rm -rf build")]);
    fireEvent.change(screen.getByTestId("thread-approval-feedback"), { target: { value: "use git clean instead" } });
    await act(async () => { fireEvent.click(screen.getByText("Decline")); });
    expect(api.resolveAgentChatApproval).toHaveBeenCalledWith("s1", "a1", "deny", undefined, "use git clean instead");
  });

  it("closes as soon as the backend took the answer, and stays closed for one click", async () => {
    await openThread();
    feed([ask("a1", "c1", "ls")]);
    let finish: () => void = () => undefined;
    api.resolveAgentChatApproval.mockImplementation(() => new Promise<void>((resolve) => { finish = resolve; }));
    fireEvent.click(screen.getByTestId("thread-approve"));
    // On its way: every button holds still, so a second click cannot answer twice.
    for (const button of screen.getByTestId("thread-approval").querySelectorAll("button")) {
      expect((button as HTMLButtonElement).disabled).toBe(true);
    }
    fireEvent.click(screen.getByTestId("thread-approve"));
    await act(async () => { finish(); });
    expect(api.resolveAgentChatApproval).toHaveBeenCalledTimes(1);
    // Gone before the socket's approval_resolved arrived.
    expect(screen.queryByTestId("thread-approval")).toBeNull();
  });

  it("drops a card the backend says expired and shows the live one behind it", async () => {
    await openThread();
    // 2026-10-06: the card from before a restart sat on top of the live one.
    feed([ask("old", "c1", "ls"), ask("live", "c2", "git log")]);
    expect(screen.getByTestId("thread-approval-count").textContent).toBe("1 of 2");
    api.resolveAgentChatApproval.mockRejectedValueOnce(new AgentChatApiError("expired", 410));
    await act(async () => { fireEvent.click(screen.getByTestId("thread-approve")); });
    const card = screen.getByTestId("thread-approval");
    expect(card.textContent).toContain("git log");
    expect(card.querySelector("[role=alert]")).toBeNull();
    expect(screen.queryByTestId("thread-approval-count")).toBeNull();
    await act(async () => { fireEvent.click(screen.getByTestId("thread-approve")); });
    expect(api.resolveAgentChatApproval).toHaveBeenLastCalledWith("s1", "live", "allow");
  });

  it("keeps the card and says why when the answer did not go through", async () => {
    await openThread();
    feed([ask("a1", "c1", "ls")]);
    api.resolveAgentChatApproval.mockRejectedValueOnce(new AgentChatApiError("server error", 500));
    await act(async () => { fireEvent.click(screen.getByTestId("thread-approve")); });
    const card = screen.getByTestId("thread-approval");
    expect(card.querySelector("[role=alert]")?.textContent).toBe("server error");
    expect((screen.getByTestId("thread-approve") as HTMLButtonElement).disabled).toBe(false);
  });

  it("renders cloud setup detail and hides Always allow when allow_always is false", async () => {
    await openThread();
    feed([[
      "approval_required",
      {
        turn_id: "t1",
        approval_id: "cloud-1",
        call_id: "cloud-env-1",
        name: "CloudEnvironmentSetup",
        input: {
          provider: "Codex Cloud",
          repository: "Dodaios/Dodaios",
          detail: "Repository: Dodaios/Dodaios\nBranch: main",
          allow_always: false,
        },
        summary: "Create and configure a new Codex Cloud environment for Dodaios/Dodaios?",
      },
    ]]);
    const card = screen.getByTestId("thread-approval");
    expect(card.textContent).toContain("Repository: Dodaios/Dodaios");
    expect(screen.queryByText("Always allow")).toBeNull();
    await act(async () => { fireEvent.click(screen.getByTestId("thread-approve")); });
    expect(api.resolveAgentChatApproval).toHaveBeenCalledWith("s1", "cloud-1", "allow");
  });
});
