import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ToolBlock, TurnBlock, TurnItem, TurnStatus } from "@/components/agentchat/reduce";
import { draftBlockFrom } from "@/components/agentchat/reduceDraft";
import { AgentChatStoreProvider } from "@/components/agentchat/AgentChatStoreContext";
import { createAgentChatStore } from "@/store/agentChat";
import * as clipboard from "@/lib/clipboard";
import * as draftApi from "@/lib/agentChatDraftApi";
import { stopReadAloud } from "@/lib/readAloud";
import { ThreadTurn } from "./ThreadTimeline";

const tool = (id: string, command: string, over: Partial<ToolBlock> = {}): ToolBlock => ({
  kind: "tool", callId: id, name: "Bash", input: { command }, output: "ok", isError: false,
  durationMs: 300, approval: null, startedMs: 1, ...over,
});
const thought = (id: string, text: string, live = false): TurnBlock => ({ kind: "reasoning", id, text, durationMs: live ? null : 4200, live, startedMs: 1 });

function turn(blocks: TurnBlock[], status: TurnStatus = "done"): TurnItem {
  return {
    type: "turn", id: "t1", provider: "claude-api", model: "", effort: "", runner: "", status, blocks,
    startedMs: Date.now(), durationMs: status === "running" ? null : 5000, usage: null, liveUsage: null, costUsd: null, error: null,
  };
}

afterEach(() => {
  stopReadAloud();
  cleanup();
  vi.restoreAllMocks();
});

describe("standalone drafts in IDE threads", () => {
  const post = draftBlockFrom({
    draft_id: "post", kind: "social",
    preview: {
      class: "social", irreversible: true, draft: { is_draft: true, max_chars: 10 },
      fields: [
        { key: "title", kind: "text", value: "Sample title", editable: true },
        { key: "text", kind: "multiline", value: "Original", editable: true },
      ],
    },
  }, 1)!;

  it("keeps historical posts editable and copies each field without addressing the front page", async () => {
    const resolve = vi.spyOn(draftApi, "resolveAgentChatDraft").mockRejectedValue(new Error("Wrong session"));
    const copy = vi.spyOn(clipboard, "robustCopy").mockResolvedValue(true);
    const store = createAgentChatStore("jarvis");
    store.setState({ activeSessionId: "unrelated" });
    render(<AgentChatStoreProvider store={store}>
      <ThreadTurn turn={turn([post])} />
    </AgentChatStoreProvider>);
    expect(screen.queryByText(/without an answer/i)).toBeNull();
    expect(screen.queryByTestId("draft-send")).toBeNull();
    expect(screen.queryByTestId("draft-discard")).toBeNull();
    fireEvent.change(screen.getByTestId("draft-field-title"), { target: { value: "New title" } });
    const body = screen.getByTestId("draft-field-text");
    fireEvent.change(body, { target: { value: "Edited line\nSecond line" } });
    fireEvent.keyDown(body, { key: "Enter", ctrlKey: true });
    fireEvent.keyDown(body, { key: "Enter", metaKey: true });
    fireEvent.keyDown(window, { key: "Escape" });
    fireEvent.click(screen.getByRole("button", { name: "Copy title" }));
    await screen.findByText("Copied");
    expect(copy).toHaveBeenLastCalledWith("New title");
    fireEvent.click(screen.getByRole("button", { name: "Copy text" }));
    await screen.findByText("Copied");
    expect(copy).toHaveBeenLastCalledWith("Edited line\nSecond line");
    expect(resolve).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId("draft-reset"));
    expect((body as HTMLTextAreaElement).value).toBe("Original");
  });

  it("counts a draft as an answer with folded work and in side chat, keeping real empty turns visible", () => {
    const { rerender } = render(<ThreadTurn turn={turn([tool("c1", "ls"), post])} />);
    expect(screen.getByTestId("thread-worked-for")).toBeTruthy();
    expect(screen.queryByText(/without an answer/i)).toBeNull();
    rerender(<ThreadTurn tone="chat" turn={turn([post])} />);
    expect(screen.queryByText(/without an answer/i)).toBeNull();
    expect(screen.getByRole("button", { name: "Copy text" })).toBeTruthy();
    rerender(<ThreadTurn turn={turn([])} />);
    expect(screen.getByText(/without an answer/i)).toBeTruthy();
  });
});

/** The thread turn as an agent chat draws it: questions and approvals answered in place. */
describe("a thread turn in an agent chat", () => {
  it("shows a first-turn rejection even when the runner produced no output", () => {
    const reason = "The selected model is not supported on this account.";
    render(<ThreadTurn turn={{ ...turn([], "error"), error: reason }} />);
    expect(screen.getByRole("alert").textContent).toBe(reason);
    expect(screen.getByTestId("thread-turn-closing").textContent).toMatch(/failed/i);
    expect(screen.queryByTestId("thread-working")).toBeNull();
  });

  it("reads a streaming turn like a thread and folds it once it answered", () => {
    const blocks = [thought("r1", "**Checking the inbox**\n\nThree new mails."), tool("c1", "gh pr list"), tool("c2", "gh pr view 3", { output: null, durationMs: null })];
    const { rerender } = render(<ThreadTurn turn={turn(blocks, "running")} prompts="inline" />);
    // The thought reads as one short sentence; the running stretch after it stays closed.
    expect(screen.getByTestId("thread-thought-sentence").textContent).toBe("Three new mails.");
    const line = screen.getByRole("button", { name: /steps so far/ });
    expect(line.getAttribute("aria-expanded")).toBe("false");
    expect(line.textContent).toContain("Ran 2 commands");
    expect(screen.getByTestId("thread-working").textContent).toMatch(/^Working for /);
    const done = [...blocks.slice(0, 2), { ...blocks[2], output: "ok", durationMs: 200 } as ToolBlock, { kind: "text" as const, id: "a", text: "Two PRs wait for review." }];
    rerender(<ThreadTurn turn={turn(done)} prompts="inline" receipt="1.2k tokens" />);
    // Finished: only the answer and the "Worked for" line stay; one tap brings the work back.
    expect(screen.getByText("Two PRs wait for review.")).toBeTruthy();
    expect(screen.queryByTestId("thread-thought-sentence")).toBeNull();
    expect(screen.getByTestId("thread-worked-for").textContent).toContain("Worked for 5.0s");
    expect(screen.getByTestId("thread-turn-closing").textContent).toContain("1.2k tokens");
    fireEvent.click(screen.getByTestId("thread-worked-for"));
    expect(screen.getByTestId("thread-thought-sentence").textContent).toBe("Three new mails.");
  });

  it("never draws a thought the model did not put into words", () => {
    render(<ThreadTurn turn={turn([thought("r1", ""), tool("c1", "ls"), { kind: "text", id: "a", text: "Done." }])} prompts="inline" />);
    fireEvent.click(screen.getByTestId("thread-worked-for"));
    expect(screen.queryByTestId("thread-thought-sentence")).toBeNull();
    expect(screen.queryByText("Thinking")).toBeNull();
  });

  it("answers an approval in place and keeps it out of the fold", async () => {
    const onDecide = vi.fn();
    const asking = tool("c2", "git push", { output: null, durationMs: null, approval: { approvalId: "ap1", summary: "Push to origin?", decision: null } });
    render(<ThreadTurn turn={turn([tool("c1", "git status"), asking, thought("r1", "Waiting on the push.")])} prompts="inline" onDecide={onDecide} />);
    // The turn ended while it waited: the work folds, the approval stays in view.
    expect(screen.getByTestId("thread-worked-for")).toBeTruthy();
    expect(screen.getByText("Push to origin?")).toBeTruthy();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Allow once" })); });
    expect(onDecide).toHaveBeenCalledWith("ap1", "allow");
  });

  it("says a thread waits for its composer when prompts are answered there", () => {
    const asking = tool("c1", "git push", { output: null, durationMs: null, approval: { approvalId: "ap1", summary: "Push to origin?", decision: null } });
    render(<ThreadTurn turn={turn([asking], "running")} />);
    expect(screen.getByText("Waiting for approval — Push to origin?")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Allow once" })).toBeNull();
  });

  it("folds memory receipts with the work, above the answer", () => {
    const extras = [{ key: "m1", node: <span>MEMORY-STEP</span> }];
    render(<ThreadTurn turn={turn([{ kind: "text", id: "a", text: "Noted." }])} prompts="inline" extras={extras} />);
    expect(screen.queryByText("MEMORY-STEP")).toBeNull();
    fireEvent.click(screen.getByTestId("thread-worked-for"));
    const html = document.body.innerHTML;
    expect(html.indexOf("MEMORY-STEP")).toBeGreaterThan(-1);
    expect(html.indexOf("MEMORY-STEP")).toBeLessThan(html.indexOf("Noted."));
  });

  it("reports a sub-agent without offering to open it where no conversation opens", () => {
    const task = tool("c1", "", { name: "Task", input: { description: "Scan the repo", prompt: "Scan" }, output: null, durationMs: null });
    render(<ThreadTurn turn={turn([task], "running")} prompts="inline" />);
    fireEvent.click(screen.getByTestId("thread-subagent-run-toggle"));
    expect(screen.getByTestId("thread-subagent-row").tagName).toBe("DIV");
    expect(screen.queryByRole("button", { name: /Open sub-agent/ })).toBeNull();
  });

  it("reads aloud only the final visible answer, never reasoning, folded narration, or tool media", async () => {
    const sent: string[] = [];
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
      const body = JSON.parse(String(init?.body ?? "{}")) as { text?: string };
      if (body.text) sent.push(body.text);
      return new Response(new Blob(["audio"], { type: "audio/mpeg" }), { status: 200 });
    });
    const origCreateObjectURL = URL.createObjectURL;
    const origRevokeObjectURL = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => "blob:mock-audio");
    URL.revokeObjectURL = vi.fn();
    const origAudio = globalThis.Audio;
    globalThis.Audio = class MockAudio {
      onended: (() => void) | null = null;
      onerror: (() => void) | null = null;
      play() {
        queueMicrotask(() => this.onended?.());
        return Promise.resolve();
      }
      pause() { /* noop */ }
    } as unknown as typeof Audio;
    try {
      const subagent: ToolBlock = {
        ...tool("sub1", ""),
        name: "Agent",
        input: { description: "Inspect parser" },
        subagent: {
          description: "Inspect parser", agentType: "Explore", model: "", prompt: "Check",
          background: false, threadId: "", status: "done", summary: "Found it.",
          activity: "", lastTool: "", tokens: null, toolUses: null,
          durationMs: 200, startedMs: 1, finishedMs: 201, blocks: [],
        },
      };
      render(<ThreadTurn turn={turn([
        thought("r1", "Internal reasoning step one."),
        { kind: "text", id: "pre1", text: "Checking CodeQL alerts now." },
        tool("c1", "gh api alerts"),
        { kind: "text", id: "media-1", text: "![image](/api/media/shot.png)" },
        thought("r2", "Internal reasoning step two."),
        { kind: "text", id: "pre2", text: "Spawning a sub-agent to inspect the parser." },
        subagent,
        { kind: "text", id: "c3", text: "Wrapping up the verification.", phase: "commentary" },
        thought("r3", "Everything looks consistent."),
        { kind: "text", id: "final", text: "<think>Private scratchpad.</think>\nAll checks are green and ready." },
      ])} prompts="inline" />);
      await act(async () => {
        fireEvent.click(screen.getByTestId("thread-read-aloud"));
      });
      expect(sent).toEqual(["All checks are green and ready."]);
    } finally {
      fetchSpy.mockRestore();
      URL.createObjectURL = origCreateObjectURL;
      URL.revokeObjectURL = origRevokeObjectURL;
      globalThis.Audio = origAudio;
    }
  });

  it("reads aloud only the answer in chat tone, never reasoning blocks", async () => {
    const sent: string[] = [];
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
      const body = JSON.parse(String(init?.body ?? "{}")) as { text?: string };
      if (body.text) sent.push(body.text);
      return new Response(new Blob(["audio"], { type: "audio/mpeg" }), { status: 200 });
    });
    const origCreateObjectURL = URL.createObjectURL;
    const origRevokeObjectURL = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => "blob:mock-audio");
    URL.revokeObjectURL = vi.fn();
    const origAudio = globalThis.Audio;
    globalThis.Audio = class MockAudio {
      onended: (() => void) | null = null;
      onerror: (() => void) | null = null;
      play() {
        queueMicrotask(() => this.onended?.());
        return Promise.resolve();
      }
      pause() { /* noop */ }
    } as unknown as typeof Audio;
    try {
      render(<ThreadTurn tone="chat" turn={turn([
        thought("r1", "Weighing three alternatives carefully."),
        { kind: "text", id: "final", text: "Use the first option." },
      ])} prompts="inline" />);
      await act(async () => {
        fireEvent.click(screen.getByTestId("thread-read-aloud"));
      });
      expect(sent).toEqual(["Use the first option."]);
    } finally {
      fetchSpy.mockRestore();
      URL.createObjectURL = origCreateObjectURL;
      URL.revokeObjectURL = origRevokeObjectURL;
      globalThis.Audio = origAudio;
    }
  });
  it("shows a safe provider error beside the speaker and retries the same answer", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response("private", { status: 502, headers: { "X-Voice-Status": "429" } }))
      .mockResolvedValueOnce(new Response("private", { status: 502, headers: { "X-Voice-Status": "401" } }));
    render(<ThreadTurn turn={turn([{ kind: "text", id: "final", text: "Ready." }])} />);
    const button = screen.getByTestId("thread-read-aloud");
    await act(async () => { fireEvent.click(button); });
    expect(screen.getByRole("alert").textContent).toMatch(/limit.*try again/i);
    await act(async () => { fireEvent.click(button); });
    expect(screen.getByRole("alert").textContent).toMatch(/API key.*Settings/i);
    expect(button.title).not.toContain("private");
    expect(fetchSpy).toHaveBeenCalledTimes(2);
  });

  it("explains a code-only answer without sending it to the voice provider", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    render(<ThreadTurn turn={turn([{ kind: "text", id: "final", text: "~~~js\nfoo()\n~~~" }])} />);
    await act(async () => { fireEvent.click(screen.getByTestId("thread-read-aloud")); });
    expect(screen.getByRole("alert").textContent).toMatch(/no readable text/i);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("offers a fork action beside copy and read aloud on a finished turn when enabled", async () => {
    const onFork = vi.fn().mockResolvedValue(undefined);
    const { rerender } = render(
      <ThreadTurn turn={turn([{ kind: "text", id: "a", text: "All done." }])} onFork={onFork} />,
    );
    const button = screen.getByTestId("thread-fork-turn") as HTMLButtonElement;
    expect(button.getAttribute("aria-label")).toBe("Fork chat");
    expect(button.disabled).toBe(false);
    await act(async () => { fireEvent.click(button); });
    expect(onFork).toHaveBeenCalledWith("t1");

    // Disabled while busy, absent while running or when no fork handler is passed.
    rerender(<ThreadTurn turn={turn([{ kind: "text", id: "a", text: "All done." }])} onFork={onFork} forkDisabled />);
    expect((screen.getByTestId("thread-fork-turn") as HTMLButtonElement).disabled).toBe(true);

    rerender(<ThreadTurn turn={turn([{ kind: "text", id: "a", text: "Working..." }], "running")} onFork={onFork} />);
    expect(screen.queryByTestId("thread-fork-turn")).toBeNull();

    rerender(<ThreadTurn turn={turn([{ kind: "text", id: "a", text: "All done." }])} />);
    expect(screen.queryByTestId("thread-fork-turn")).toBeNull();
  });

  it("pauses and resumes in place on repeated clicks and keeps playing across unmount/remount", async () => {
    const created: { playCalls: number; pauseCalls: number; onended: (() => void) | null }[] = [];
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(new Blob(["audio"], { type: "audio/wav" }), { status: 200 }));
    const origCreateObjectURL = URL.createObjectURL;
    const origRevokeObjectURL = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => "blob:mock-pause-audio");
    URL.revokeObjectURL = vi.fn();
    const origAudio = globalThis.Audio;
    globalThis.Audio = class ControlledAudio {
      playCalls = 0;
      pauseCalls = 0;
      onended: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor() { created.push(this); }
      play() { this.playCalls += 1; return Promise.resolve(); }
      pause() { this.pauseCalls += 1; }
    } as unknown as typeof Audio;
    const item = turn([{ kind: "text", id: "final", text: "Resumable spoken answer." }]);
    try {
      const { unmount } = render(<ThreadTurn turn={item} prompts="inline" />);
      const button = () => screen.getByTestId("thread-read-aloud");
      expect(button().getAttribute("data-phase")).toBe("idle");

      // Start reading aloud.
      await act(async () => {
        fireEvent.click(button());
        await new Promise((r) => setTimeout(r, 0));
      });
      expect(button().getAttribute("data-phase")).toBe("playing");
      expect(button().getAttribute("aria-label")).toBe("Pause reading");
      expect(created).toHaveLength(1);
      expect(created[0].playCalls).toBe(1);
      expect(fetchSpy).toHaveBeenCalledTimes(1);

      // Pause on second click.
      await act(async () => { fireEvent.click(button()); });
      expect(button().getAttribute("data-phase")).toBe("paused");
      expect(button().getAttribute("aria-label")).toBe("Resume reading");
      expect(created[0].pauseCalls).toBe(1);

      // Resume on third click — same Audio instance, no second TTS fetch.
      await act(async () => { fireEvent.click(button()); });
      expect(button().getAttribute("data-phase")).toBe("playing");
      expect(created).toHaveLength(1);
      expect(created[0].playCalls).toBe(2);
      expect(fetchSpy).toHaveBeenCalledTimes(1);

      // Unmounting while playing (leaving the chat) keeps playback running; remounting stays in sync.
      unmount();
      expect(created[0].pauseCalls).toBe(1);
      render(<ThreadTurn turn={item} prompts="inline" />);
      expect(button().getAttribute("data-phase")).toBe("playing");
      expect(created[0].playCalls).toBe(2);

      // Finish naturally -> returns to idle.
      await act(async () => {
        created[0].onended?.();
        await new Promise((r) => setTimeout(r, 0));
      });
      expect(button().getAttribute("data-phase")).toBe("idle");
    } finally {
      stopReadAloud();
      fetchSpy.mockRestore();
      URL.createObjectURL = origCreateObjectURL;
      URL.revokeObjectURL = origRevokeObjectURL;
      globalThis.Audio = origAudio;
    }
  });
});
