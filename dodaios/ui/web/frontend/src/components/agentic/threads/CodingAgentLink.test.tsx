import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ChatMarkdown } from "@/components/agentchat/ChatMarkdown";
import { chatUrlTransform, threadRefFromChatHref, threadRefFromMarkdownUrl } from "@/components/agentchat/chatLinks";
import { useStatusLightStore } from "@/components/layout/statusLightStore";
import type { AgentChatSession } from "@/lib/agentChatApi";
import { useEventStore } from "@/store/events";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { resetThreadLinksForTests, resolveCodingThreadChipStatus } from "./CodingAgentLink";
import { copyThreadCode, shownThreadCode } from "./threadCode";
import { useThreadChatStore } from "./threadModel";

const ID = "3f9a2c41d0aa4b7e9c1f2a3b4c5d6e7f";

function answerWith(info: Record<string, unknown>) {
  const fetchMock = vi.fn(async (_url: string) => ({ ok: true, json: async () => info }));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function threadSession(overrides: Partial<AgentChatSession> = {}): AgentChatSession {
  return {
    session_id: ID,
    code: "3f9a2c",
    title: "Login page",
    provider: "claude",
    model: "opus",
    effort: "medium",
    cwd: "/repo",
    permission_mode: "auto",
    vendor_session: null,
    created_ms: 1_000,
    updated_ms: 2_000,
    message_count: 2,
    preview: "",
    running: false,
    ...overrides,
  };
}

beforeEach(() => {
  resetThreadLinksForTests();
  useThreadChatStore.setState({ sessions: [], activeSession: null });
  useStatusLightStore.setState({ light: null, error: false });
  useEventStore.setState({ activeSection: "chats" });
});
afterEach(() => {
  cleanup();
  useThreadChatStore.setState({ sessions: [], activeSession: null });
  useStatusLightStore.setState({ light: null, error: false });
  vi.unstubAllGlobals();
});

describe("a coding agent linked in a chat answer", () => {
  it("reads a thread link and nothing else as one", () => {
    expect(threadRefFromMarkdownUrl(`thread:${ID}`)).toBe(ID);
    expect(threadRefFromMarkdownUrl("thread:#3F9A2C")).toBe("3f9a2c");
    expect(threadRefFromMarkdownUrl("thread:abc")).toBeNull();
    expect(threadRefFromMarkdownUrl("thread:../../etc")).toBeNull();
    expect(threadRefFromMarkdownUrl("https://example.test/thread:3f9a2c")).toBeNull();
    expect(threadRefFromChatHref(chatUrlTransform(`thread:${ID}`))).toBe(ID);
    expect(threadRefFromChatHref("#jarvis-local=x")).toBeNull();
  });

  it("keeps the answer's words inside its sentence, with the coding agent's logo behind them", async () => {
    const fetchMock = answerWith({ found: true, session_id: ID, code: "3f9a2c", title: "Login page", agent: "claude", agent_label: "Claude Code" });
    render(<ChatMarkdown text={`A [Claude Code agent](thread:${ID}) is on it.`} />);
    await waitFor(() => expect(screen.getByTestId("coding-agent-link").getAttribute("title")).toContain("Login page"));
    expect(fetchMock).toHaveBeenCalledWith(`/api/agent-chat/thread-links/${ID}`);
    const chip = screen.getByTestId("coding-agent-link");
    const logo = chip.querySelector("[data-agent='claude'], img, svg, [role='img']");
    expect(logo).toBeTruthy();
    // The words first, logo behind them; the thread's title is in the hover hint.
    expect(chip.firstElementChild?.textContent).toBe("Claude Code agent");
    expect(chip.getAttribute("title")).toContain("Claude Code");
    expect(chip.lastElementChild).not.toBe(chip.firstElementChild);
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("applies no left outer margin so wrapped chips align flush with the surrounding text edge", async () => {
    answerWith({
      found: true,
      session_id: ID,
      code: "3f9a2c",
      title: "Survive App Restarts For Dodaios Lead Turns",
      agent: "antigravity",
      agent_label: "Antigravity",
      state: "idle",
    });
    render(<ChatMarkdown text={`Across app restarts,\n[Survive App Restarts For Dodaios Lead Turns](thread:${ID}) reports success.`} />);
    await waitFor(() => expect(screen.getByTestId("coding-agent-link-status").getAttribute("data-status")).toBe("idle"));

    const chip = screen.getByTestId("coding-agent-link");
    const classes = chip.className.split(/\s+/);
    expect(classes.some((c) => /^m[xl]-/.test(c))).toBe(false);
    expect(classes).toContain("inline-flex");
    expect(classes).toContain("px-1.5");
    expect(chip.querySelector("[data-testid='coding-agent-link-status']")).toBeTruthy();
  });

  it("says in which access mode the agent runs", async () => {
    answerWith({ found: true, session_id: ID, code: "3f9a2c", title: "Login page", agent: "codex", agent_label: "Codex", access: "Auto" });
    render(<ChatMarkdown text={`[Login page](thread:${ID})`} />);
    await waitFor(() => expect(screen.getByTestId("coding-agent-link").getAttribute("title")).toMatch(/: Auto$/));
  });

  it("opens the thread in the Agentic IDE on a click", async () => {
    answerWith({ found: true, session_id: ID, code: "3f9a2c", title: "Login page", agent: "codex", agent_label: "Codex" });
    render(<ChatMarkdown text={`[Login page](thread:${ID})`} />);
    await waitFor(() => expect(screen.getByTestId("coding-agent-link").getAttribute("title")).toContain("Codex"));
    fireEvent.click(screen.getByTestId("coding-agent-link"));
    expect(useIdeThreadsStore.getState().layout).toBe("threads");
    expect(useIdeThreadsStore.getState().selection.sessionId).toBe(ID);
    expect(useEventStore.getState().activeSection).toBe("agentic-ide");
  });

  it("opens a thread linked by its code once the code is resolved", async () => {
    answerWith({ found: true, session_id: ID, code: "3f9a2c", title: "Login page", agent: "claude", agent_label: "Claude Code" });
    render(<ChatMarkdown text="[Login page](thread:3f9a2c)" />);
    fireEvent.click(screen.getByTestId("coding-agent-link"));
    await waitFor(() => expect(useIdeThreadsStore.getState().selection.sessionId).toBe(ID));
    expect(useEventStore.getState().activeSection).toBe("agentic-ide");
  });

  it("leaves plain words when the thread no longer exists", async () => {
    answerWith({ found: false, ref: ID });
    render(<ChatMarkdown text={`[Old thread](thread:${ID})`} />);
    await waitFor(() => expect(screen.getByTestId("coding-agent-link-gone").textContent).toBe("Old thread"));
    expect(screen.queryByTestId("coding-agent-link")).toBeNull();
  });

  it("shows the thread's title where the words are only its address", async () => {
    answerWith({ found: true, session_id: ID, code: "3f9a2c", title: "Login page", agent: "claude", agent_label: "Claude Code" });
    render(<ChatMarkdown text={`See [${ID}](thread:${ID}).`} />);
    await waitFor(() => expect(screen.getByTestId("coding-agent-link").textContent).toBe("Login page"));
  });

  it("keeps the words as plain text when the thread is gone", async () => {
    answerWith({ found: false });
    render(<ChatMarkdown text={`A [Codex agent](thread:${ID}) had it.`} />);
    await waitFor(() => expect(screen.getByTestId("coding-agent-link-gone").textContent).toBe("Codex agent"));
  });

  it("asks once for a thread several links name", async () => {
    const fetchMock = answerWith({ found: true, session_id: ID, title: "Login page", agent: "claude", agent_label: "Claude Code" });
    render(<ChatMarkdown text={`[#3f9a2c](thread:${ID}) and again [thread:${ID}](thread:${ID})`} />);
    await waitFor(() => expect(screen.getAllByTestId("coding-agent-link")[1].textContent).toContain("Login page"));
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("shows live status indicators for starting, busy, idle, needs_input, and needs_attention without extra polling", async () => {
    const fetchMock = answerWith({ found: true, session_id: ID, code: "3f9a2c", title: "Login page", agent: "claude", agent_label: "Claude Code" });
    useThreadChatStore.setState({
      sessions: [threadSession({ running: true, message_count: 0 })],
    });

    render(<ChatMarkdown text={`See [Login page](thread:${ID}).`} />);
    await waitFor(() => expect(screen.getByTestId("coding-agent-link").getAttribute("title")).toContain("Claude Code"));

    // 1. starting (animated pulsing beacon)
    let dot = screen.getByTestId("coding-agent-link-status");
    expect(dot.getAttribute("data-status")).toBe("starting");
    expect(dot.innerHTML).toContain("animate-ping");
    expect(dot.innerHTML).toContain("bg-accent");
    expect(screen.getByTestId("coding-agent-link").getAttribute("data-thread-status")).toBe("starting");

    // 2. busy (animated pulsing beacon)
    act(() => {
      useThreadChatStore.setState({
        sessions: [threadSession({ running: true, message_count: 3 })],
      });
    });
    dot = screen.getByTestId("coding-agent-link-status");
    expect(dot.getAttribute("data-status")).toBe("busy");
    expect(dot.innerHTML).toContain("animate-ping");
    expect(dot.innerHTML).toContain("bg-accent");

    // 3. needs_input (amber/yellow warning dot)
    act(() => {
      useThreadChatStore.setState({
        sessions: [threadSession({ running: true, pending_questions: ["q-1"] })],
      });
    });
    dot = screen.getByTestId("coding-agent-link-status");
    expect(dot.getAttribute("data-status")).toBe("needs_input");
    expect(dot.className).toContain("bg-warning");

    // 4. idle (green success dot)
    act(() => {
      useThreadChatStore.setState({
        sessions: [threadSession({ running: false, outcome: "done" })],
      });
    });
    dot = screen.getByTestId("coding-agent-link-status");
    expect(dot.getAttribute("data-status")).toBe("idle");
    expect(dot.className).toContain("bg-success");

    // 5. needs_attention (red destructive dot on error or cancelled/stopped)
    act(() => {
      useThreadChatStore.setState({
        sessions: [threadSession({ running: false, outcome: "error" })],
      });
    });
    dot = screen.getByTestId("coding-agent-link-status");
    expect(dot.getAttribute("data-status")).toBe("needs_attention");
    expect(dot.className).toContain("bg-destructive");

    act(() => {
      useThreadChatStore.setState({
        sessions: [threadSession({ running: false, outcome: "cancelled" })],
      });
    });
    dot = screen.getByTestId("coding-agent-link-status");
    expect(dot.getAttribute("data-status")).toBe("needs_attention");
    expect(dot.className).toContain("bg-destructive");

    // All live transitions came from the existing store with zero extra fetches.
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("matches live store updates by short thread code and falls back to statusLight / link info", async () => {
    answerWith({
      found: true,
      session_id: ID,
      code: "3f9a2c",
      title: "Login page",
      agent: "codex",
      agent_label: "Codex",
      state: "busy",
    });
    render(<ChatMarkdown text="[Login page](thread:3f9a2c)" />);
    await waitFor(() => expect(screen.getByTestId("coding-agent-link-status").getAttribute("data-status")).toBe("busy"));

    // Status light push takes over when thread is not in the sessions list yet.
    act(() => {
      useStatusLightStore.setState({
        light: {
          counts: { running: 0, needs_you: 1 },
          running: [],
          needs_you: [{ kind: "thread", id: `thread:${ID}`, title: "Login page", state: "needs_input", link: { session_id: ID } }],
          trouble: [],
          findings: [],
          tone: "warn",
        },
        error: false,
      });
    });
    expect(screen.getByTestId("coding-agent-link-status").getAttribute("data-status")).toBe("needs_input");

    // Pure resolver sanity checks for pending approvals and failed needs.
    expect(
      resolveCodingThreadChipStatus({
        session: threadSession({ running: true, pending_approvals: ["a-1"] }),
      }),
    ).toBe("needs_input");
    expect(
      resolveCodingThreadChipStatus({
        session: threadSession({ running: false, needs: "failed" }),
      }),
    ).toBe("needs_attention");
    expect(
      resolveCodingThreadChipStatus({
        session: threadSession({ running: true, message_count: 1, title_pending: true }),
      }),
    ).toBe("starting");
    expect(
      resolveCodingThreadChipStatus({
        session: threadSession({ running: true, message_count: 12, title_pending: true }),
      }),
    ).toBe("busy");
  });
});

describe("a thread's code", () => {
  it("is shown with its hash, and not at all while the row has none", () => {
    expect(shownThreadCode({ code: "3f9a2c" })).toBe("#3f9a2c");
    expect(shownThreadCode({})).toBe("");
    expect(shownThreadCode(null)).toBe("");
  });

  it("is copied with a word on what it is for", async () => {
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
    const pushToast = vi.fn();
    useEventStore.setState({ pushToast });
    await copyThreadCode("#3f9a2c");
    expect(writeText).toHaveBeenCalledWith("#3f9a2c");
    expect(pushToast).toHaveBeenCalledTimes(1);
    expect(String(pushToast.mock.calls[0][1])).toContain("#3f9a2c");
  });
});
