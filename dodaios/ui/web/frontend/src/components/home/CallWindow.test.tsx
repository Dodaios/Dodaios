import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { CallWindow, formatCallElapsed } from "@/components/home/CallWindow";
import { clearApiKeysTabRequest, requestedApiKeysTab } from "@/lib/apiKeysTab";
import type { TranscriptLine } from "@/lib/homeTranscript";
import type { ThinkingStep } from "@/lib/thinkingSteps";
import { clearVoiceInputLevel, setVoiceInputLevel } from "@/lib/voiceInputLevel";
import { useEventStore } from "@/store/events";
import { useHomeStore } from "@/store/home";

function step(id: string, patch: Partial<ThinkingStep>): ThinkingStep {
  return { id, kind: "tool", labelKey: "thinking.step_tool", status: "done", startedTs: 0, durationMs: 100, ...patch };
}

function steps(id: string, ts: number, rows: ThinkingStep[], live = false): TranscriptLine {
  return { id, who: "steps", text: "", ts, steps: rows, live, startedTs: ts, lastTs: ts, ...(live ? {} : { durationMs: 900 }) };
}

describe("CallWindow (docked voice call card)", () => {
  let micMuted = false;
  let speakerMuted = false;
  let speakerRev = 0;

  beforeEach(() => {
    micMuted = false;
    speakerMuted = false;
    speakerRev = 0;
    vi.stubGlobal("fetch", vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
      const path = String(url);
      if (path === "/api/voice/mic-mute") {
        if (init?.method === "POST") micMuted = !micMuted;
        return new Response(JSON.stringify({ muted: micMuted }));
      }
      if (path === "/api/settings/speaker-mute") {
        if (init?.method === "POST") {
          speakerMuted = !speakerMuted;
          speakerRev += 1;
        }
        return new Response(JSON.stringify({ muted: speakerMuted, volume: 0.8, revision: speakerRev }));
      }
      return new Response(JSON.stringify({ stopped: true }));
    }));
    useEventStore.setState({ voiceState: "idle", assistantName: "Dodaios", transcription: "", transcriptionFinal: true });
    useHomeStore.setState({ transcript: [], liveReply: "", callPending: false, callProblem: null, callNotice: null, callStartedMs: null, ringing: null });
    clearApiKeysTabRequest();
    clearVoiceInputLevel();
  });

  afterEach(() => {
    clearApiKeysTabRequest();
    clearVoiceInputLevel();
    cleanup();
    vi.unstubAllGlobals();
  });

  it("shows the native call speaker and advances an estimated word boundary in place", () => {
    useEventStore.setState({ voiceState: "speaking", transcription: "", assistantName: "Dodaios" });
    const caption = { id: "live:call:a0", ts: 1, who: "assistant" as const, text: "Seven plus five", estimatedSpokenChars: 0 };
    useHomeStore.setState({ transcript: [caption], liveReply: "", callProblem: null });
    const { container } = render(<CallWindow />);
    expect(screen.getByTestId("call-speaker-name").textContent).toBe("Dodaios");
    expect(screen.getByTestId("unspoken-part").textContent).toBe(caption.text);
    expect(container.querySelector("[data-spoken-caret='true']")).toBeTruthy();
    act(() => useHomeStore.setState({ transcript: [{ ...caption, estimatedSpokenChars: 5 }] }));
    expect(screen.getByTestId("spoken-part").textContent).toBe("Seven");
    expect(screen.getByTestId("unspoken-part").textContent).toBe(" plus five");
    expect(container.querySelector("[data-spoken-caret='true']")).toBeTruthy();
    act(() => useHomeStore.setState({ transcript: [{ ...caption, estimatedSpokenChars: caption.text.length }] }));
    expect(screen.getByTestId("spoken-part").textContent).toBe("Seven plus five");
    expect(screen.getByTestId("unspoken-part").textContent).toBe("");
    expect(container.querySelector("[data-spoken-caret='true']")).toBeNull();
  });

  it("renders long multi-line user transcripts completely without single-line truncation", () => {
    useEventStore.setState({ voiceState: "listening", transcription: "", transcriptionFinal: true });
    const longParagraph = Array.from({ length: 65 }, (_, i) => `Word${i + 1}`).join(" ");
    useHomeStore.setState({
      transcript: [{ id: "live:call:u0", ts: 1, who: "user", text: longParagraph }],
      liveReply: "",
      callProblem: null,
    });
    render(<CallWindow />);
    const line = screen.getByTestId("transcript-line");
    expect(line.textContent).toContain("Word1 ");
    expect(line.textContent).toContain(" Word65");
    expect(line.className).toContain("whitespace-pre-wrap");
    expect(line.className).not.toContain("truncate");
    expect(line.className).not.toContain("line-clamp-1");
  });

  it("shows the assistant thinking while the question is still attributed to the user", () => {
    useEventStore.setState({ voiceState: "thinking" });
    useHomeStore.setState({ transcript: [{ id: "u", ts: 1, who: "user", text: "How many?" }] });
    render(<CallWindow />);
    expect(screen.getByTestId("call-speaker-name").textContent).toBe("Dodaios");
    expect(screen.getByTestId("transcript-line").textContent).toContain("You:");
    expect(screen.getByTestId("call-window").dataset.state).toBe("thinking");
  });

  it("shows nothing without a call", () => {
    render(<CallWindow />);
    expect(screen.queryByTestId("call-window")).toBeNull();
  });

  it("opens cleanly with header controls and no background glow while connecting, then reveals the timer once connected", () => {
    useEventStore.setState({ voiceState: "connecting" });
    const { rerender } = render(<CallWindow />);
    const call = screen.getByTestId("call-window");
    expect(within(call).getByTestId("call-speaker-name").textContent).toBe("Dodaios");
    expect(within(call).queryByTestId("call-timer")).toBeNull();
    expect(within(call).getByTestId("call-status").className).toContain("sr-only");
    expect(within(call).queryByTestId("call-aurora")).toBeNull();
    expect(within(call).queryByTestId("voice-glow")).toBeNull();
    expect(within(call).getByTestId("call-waiting")).toBeTruthy();
    expect(within(call).queryByTestId("call-transcript")).toBeNull();
    for (const id of ["call-settings", "call-mute", "call-speaker", "call-hang-up"]) {
      expect(within(call).getByTestId(id)).toBeTruthy();
    }
    // A call that is still connecting cannot be hung up twice.
    expect((within(call).getByTestId("call-hang-up") as HTMLButtonElement).disabled).toBe(true);

    // Once connected, the elapsed timer appears cleanly beside the speaker name.
    act(() => {
      useEventStore.setState({ voiceState: "listening" });
    });
    rerender(<CallWindow />);
    expect(within(call).getByTestId("call-timer").textContent).toBe("0:00");
    expect((within(call).getByTestId("call-hang-up") as HTMLButtonElement).disabled).toBe(false);
  });

  it("says what the call is doing", () => {
    useEventStore.setState({ voiceState: "listening" });
    const { rerender } = render(<CallWindow />);
    expect(screen.getByTestId("call-status").textContent).toContain("Listening");
    useEventStore.setState({ voiceState: "speaking" });
    rerender(<CallWindow />);
    expect(screen.getByTestId("call-status").textContent).toContain("Speaking");
    expect(screen.getByTestId("call-window").getAttribute("data-state")).toBe("speaking");
  });

  it("keeps the whole conversation in the card while the header follows who is speaking", () => {
    useEventStore.setState({ voiceState: "speaking", transcription: "", transcriptionFinal: true });
    useHomeStore.setState({
      transcript: [
        { id: "u1", who: "user", text: "What is on today?", ts: 1 },
        steps("s1", 2, []),
        { id: "a1", who: "assistant", text: "One meeting at ten.", ts: 3 },
        { id: "a2", who: "assistant", text: "Nothing else this afternoon.", ts: 4 },
      ],
      liveReply: "",
    });
    const { rerender } = render(<CallWindow />);
    const call = screen.getByTestId("call-window");
    expect(call.getAttribute("data-speaker")).toBe("assistant");
    expect(within(call).getByTestId("call-speaker-name").textContent).toBe("Dodaios");
    const words = screen.getByTestId("call-transcript");
    // The question stays where it was asked, above the answer.
    expect(words.textContent).toContain("What is on today?");
    expect(words.textContent).toContain("One meeting at ten.");
    expect(words.textContent).toContain("Nothing else this afternoon.");
    expect(screen.queryByTestId("call-waiting")).toBeNull();
    // A turn that did nothing worth a row leaves no row.
    expect(screen.queryByTestId("call-activity")).toBeNull();
    // A speaker is named once per turn, on the first line.
    const lines = screen.getAllByTestId("transcript-line");
    expect(lines.map((line) => line.dataset.lead ?? "")).toEqual(["true", "true", ""]);

    // The moment the user starts talking, the header switches and the words join the same conversation.
    act(() => {
      useEventStore.setState({ voiceState: "listening", transcription: "and tomorrow", transcriptionFinal: false });
    });
    rerender(<CallWindow />);
    expect(screen.getByTestId("call-window").getAttribute("data-speaker")).toBe("user");
    expect(screen.getByTestId("call-speaker-name").textContent).toBe("You");
    expect(screen.getByTestId("transcript-live").textContent).toContain("and tomorrow");
    expect(screen.getByTestId("call-transcript").textContent).toContain("One meeting at ten.");
  });

  it("shows this call only: what was said or typed before it stays in the chat above", () => {
    const before: TranscriptLine[] = [
      { id: "old-u", who: "user", text: "An earlier typed question", ts: 1_000 },
      { id: "old-a", who: "assistant", text: "An earlier answer", ts: 2_000 },
    ];
    // Asked for, not connected yet: nothing was said in this call.
    useHomeStore.setState({ transcript: before, callPending: true });
    const { rerender } = render(<CallWindow />);
    expect(screen.getByTestId("call-waiting")).toBeTruthy();
    expect(screen.queryByTestId("call-transcript")).toBeNull();

    act(() => {
      useEventStore.setState({ voiceState: "listening" });
      useHomeStore.setState({
        callPending: false,
        callStartedMs: 10_000,
        transcript: [...before, { id: "u1", who: "user", text: "Said in the call", ts: 11_000 }],
      });
    });
    rerender(<CallWindow />);
    const words = screen.getByTestId("call-transcript").textContent ?? "";
    expect(words).toContain("Said in the call");
    expect(words).not.toContain("An earlier");
  });

  it("shows what the assistant is doing while a turn runs: the tool call, its outcome, the thinking", () => {
    useEventStore.setState({ voiceState: "thinking" });
    useHomeStore.setState({
      transcript: [
        { id: "u1", who: "user", text: "Which agents are running?", ts: 1000 },
        steps("s1", 1100, [
          step("b", { kind: "brain", labelKey: "thinking.step_brain", status: "active", startedTs: 1100, durationMs: undefined }),
          step("t1", { detail: "run_shell", args: { command: "agents list" }, status: "active", startedTs: 1200, durationMs: undefined }),
        ], true),
      ],
    });
    const { rerender } = render(<CallWindow />);
    const rows = screen.getAllByTestId("call-step");
    expect(rows).toHaveLength(1);
    expect(rows[0].dataset.status).toBe("active");
    expect(rows[0].textContent).toContain("agents list");
    // A running step says so itself; a second "Thinking" would say it twice.
    expect(screen.queryByTestId("call-thinking")).toBeNull();

    act(() => {
      useHomeStore.setState({
        transcript: [
          { id: "u1", who: "user", text: "Which agents are running?", ts: 1000 },
          steps("s1", 1100, [
            step("t1", { detail: "run_shell", args: { command: "agents list" }, startedTs: 1200 }),
            step("t2", { detail: "wiki-recall", status: "error", error: "No such page", startedTs: 1400 }),
          ], true),
        ],
      });
    });
    rerender(<CallWindow />);
    expect(screen.getAllByTestId("call-step").map((row) => row.dataset.status)).toEqual(["done", "error"]);
    expect(screen.getAllByTestId("call-step")[1].textContent).toContain("Failed");
    // Between two steps the assistant is thinking again.
    expect(screen.getByTestId("call-thinking").textContent).toContain("Thinking");
  });

  it("says the assistant is thinking before a turn has a step to show", () => {
    useEventStore.setState({ voiceState: "thinking" });
    useHomeStore.setState({ transcript: [{ id: "u", ts: 1, who: "user", text: "How many?" }] });
    render(<CallWindow />);
    expect(screen.getByTestId("call-thinking")).toBeTruthy();
    expect(screen.queryByTestId("call-step")).toBeNull();
  });

  it("folds a finished turn's many steps into one line that opens on a click", () => {
    useEventStore.setState({ voiceState: "listening" });
    const rows = [1, 2, 3, 4].map((n) => step(`t${n}`, { detail: "search_web", args: { query: `query ${n}` }, startedTs: 1000 + n * 500, durationMs: 400 }));
    useHomeStore.setState({
      transcript: [
        { id: "u1", who: "user", text: "Look it up.", ts: 900 },
        steps("s1", 1000, rows),
        { id: "a1", who: "assistant", text: "Here is what I found.", ts: 4000 },
      ],
    });
    render(<CallWindow />);
    expect(screen.queryByTestId("call-step")).toBeNull();
    const toggle = screen.getByTestId("call-activity-toggle");
    expect(toggle.textContent).toContain("4 steps");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(toggle);
    expect(screen.getAllByTestId("call-step")).toHaveLength(4);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    fireEvent.click(toggle);
    expect(screen.queryByTestId("call-step")).toBeNull();
  });

  it("keeps the newest steps of a running turn in view and folds the earlier ones", () => {
    useEventStore.setState({ voiceState: "thinking" });
    const rows = [1, 2, 3, 4, 5].map((n) => step(`t${n}`, {
      detail: "search_web", args: { query: `query ${n}` }, startedTs: 1000 + n * 500,
      ...(n === 5 ? { status: "active" as const, durationMs: undefined } : {}),
    }));
    useHomeStore.setState({
      transcript: [{ id: "u1", who: "user", text: "Look it up.", ts: 900 }, steps("s1", 1000, rows, true)],
    });
    render(<CallWindow />);
    expect(screen.getAllByTestId("call-step").map((row) => row.textContent)).toEqual([
      expect.stringContaining("query 3"), expect.stringContaining("query 4"), expect.stringContaining("query 5"),
    ]);
    expect(screen.getByTestId("call-activity-toggle").textContent).toContain("2 earlier steps");
    fireEvent.click(screen.getByTestId("call-activity-toggle"));
    expect(screen.getAllByTestId("call-step")).toHaveLength(5);
  });

  it("lights the rim with the microphone while the call listens, and not while it is muted or answering", async () => {
    const frames: FrameRequestCallback[] = [];
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => frames.push(callback));
    vi.stubGlobal("cancelAnimationFrame", () => undefined);
    let now = performance.now();
    const frame = () => {
      now += 16;
      const due = frames.splice(0);
      for (const callback of due) callback(now);
    };
    useEventStore.setState({ voiceState: "listening" });
    const { rerender } = render(<CallWindow />);
    const rim = screen.getByTestId("call-level");
    // Listening and hearing nothing: the faint line of an open microphone.
    expect(rim.dataset.mic).toBe("quiet");
    act(() => {
      for (let i = 0; i < 12; i++) {
        setVoiceInputLevel(0.7, "native", now + 16);
        frame();
      }
    });
    expect(rim.dataset.mic).toBe("speaking");
    const loud = Number(rim.style.getPropertyValue("--call-level"));
    expect(loud).toBeGreaterThan(0.5);
    // A quieter voice draws a lower level.
    act(() => {
      for (let i = 0; i < 60; i++) {
        setVoiceInputLevel(0.12, "native", now + 16);
        frame();
      }
    });
    expect(rim.dataset.mic).toBe("speaking");
    const soft = Number(rim.style.getPropertyValue("--call-level"));
    expect(soft).toBeGreaterThan(0);
    expect(soft).toBeLessThan(loud);
    // Silence: the line stays, the level goes.
    act(() => {
      for (let i = 0; i < 120; i++) {
        setVoiceInputLevel(0, "native", now + 16);
        frame();
      }
    });
    expect(rim.dataset.mic).toBe("quiet");
    expect(Number(rim.style.getPropertyValue("--call-level"))).toBe(0);

    // The assistant answers: the rim is not about the person now.
    act(() => useEventStore.setState({ voiceState: "speaking" }));
    rerender(<CallWindow />);
    expect(rim.dataset.mic).toBeUndefined();
    act(() => useEventStore.setState({ voiceState: "listening" }));
    rerender(<CallWindow />);
    expect(rim.dataset.mic).toBe("quiet");
    // A muted microphone hears nobody.
    fireEvent.click(screen.getByTestId("call-mute"));
    await waitFor(() => expect(screen.getByTestId("call-mute").getAttribute("aria-pressed")).toBe("true"));
    expect(rim.dataset.mic).toBeUndefined();
    // Back on, and the rim is back: the switch is shared by every test here.
    fireEvent.click(screen.getByTestId("call-mute"));
    await waitFor(() => expect(screen.getByTestId("call-mute").getAttribute("aria-pressed")).toBe("false"));
    expect(rim.dataset.mic).toBe("quiet");
  });

  it("says in its own words when the chosen provider refused and the call went on another way", () => {
    useEventStore.setState({ voiceState: "listening" });
    useHomeStore.setState({ callNotice: { message: "No plan. I am continuing this call with the classic voice path." } });
    render(<CallWindow />);
    expect(screen.getByTestId("call-notice").textContent).toContain("classic voice path");
    expect(screen.getByTestId("call-status").textContent).toContain("Listening");
  });

  it("opens the voice list behind the settings button and picks a voice through the backend", async () => {
    let picked = "";
    vi.stubGlobal("fetch", vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
      const path = String(url);
      if (path === "/api/voice/mic-mute") return new Response(JSON.stringify({ muted: false }));
      if (path === "/api/settings/speaker-mute") return new Response(JSON.stringify({ muted: false, volume: 0.8, revision: 1 }));
      if (path === "/api/voice/voices" && init?.method === "PUT") {
        picked = (JSON.parse(String(init.body)) as { voice: string }).voice;
        return new Response(JSON.stringify({ ok: true, applies: "now" }));
      }
      if (path === "/api/voice/voices") {
        return new Response(JSON.stringify({
          path: "tts", provider: "gemini-flash-tts", applies: "now", current: "Kore", default: "Kore",
          voices: [{ id: "Kore", label: "Kore" }, { id: "Puck", label: "Puck" }],
        }));
      }
      return new Response(JSON.stringify({}));
    }));
    useEventStore.setState({ voiceState: "listening" });
    render(<CallWindow />);
    fireEvent.click(screen.getByTestId("call-settings"));
    await waitFor(() => expect(screen.getAllByTestId("call-voice-option")).toHaveLength(2));
    const options = screen.getAllByTestId("call-voice-option");
    expect(options[0].getAttribute("aria-selected")).toBe("true");
    fireEvent.click(options[1]);
    await waitFor(() => expect(picked).toBe("Puck"));
    await waitFor(() => expect(screen.getAllByTestId("call-voice-option")[1].getAttribute("aria-selected")).toBe("true"));
    fireEvent.click(screen.getByTestId("call-voice-done"));
    expect(screen.queryByTestId("call-voice-picker")).toBeNull();
    expect(screen.getByTestId("call-waiting")).toBeTruthy();
  });

  it("says so when the engine has no voice to choose", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: RequestInfo | URL) => {
      const path = String(url);
      if (path === "/api/voice/voices") {
        return new Response(JSON.stringify({ path: "realtime", provider: "x", voices: [], current: "", default: "", applies: "now" }));
      }
      if (path === "/api/settings/speaker-mute") {
        return new Response(JSON.stringify({ muted: false, volume: 0.8, revision: 1 }));
      }
      return new Response(JSON.stringify({ muted: false }));
    }));
    useEventStore.setState({ voiceState: "listening" });
    render(<CallWindow />);
    fireEvent.click(screen.getByTestId("call-settings"));
    await waitFor(() => expect(screen.getByTestId("call-voice-none")).toBeTruthy());
    fireEvent.click(screen.getByTestId("call-voice-all-settings"));
    expect(useEventStore.getState().activeSection).toBe("apikeys");
    expect(requestedApiKeysTab()).toBe("voice");
  });

  it("turns the microphone off and on through the backend", async () => {
    useEventStore.setState({ voiceState: "listening" });
    render(<CallWindow />);
    fireEvent.click(screen.getByTestId("call-mute"));
    await waitFor(() => expect(screen.getByTestId("call-mute").getAttribute("aria-pressed")).toBe("true"));
    expect(screen.getByTestId("call-status").textContent).toContain("Microphone off");
    fireEvent.click(screen.getByTestId("call-mute"));
    await waitFor(() => expect(screen.getByTestId("call-mute").getAttribute("aria-pressed")).toBe("false"));
  });

  it("turns the speaker off and on through the backend", async () => {
    useEventStore.setState({ voiceState: "listening" });
    render(<CallWindow />);
    fireEvent.click(screen.getByTestId("call-speaker"));
    await waitFor(() => expect(screen.getByTestId("call-speaker").getAttribute("aria-pressed")).toBe("true"));
    fireEvent.click(screen.getByTestId("call-speaker"));
    await waitFor(() => expect(screen.getByTestId("call-speaker").getAttribute("aria-pressed")).toBe("false"));
  });

  it("opens at the click, before the host has answered", () => {
    useHomeStore.setState({ callPending: true });
    render(<CallWindow />);
    const call = screen.getByTestId("call-window");
    expect(call.getAttribute("data-state")).toBe("connecting");
    expect(screen.getByTestId("call-status").textContent).toContain("Connecting…");
    expect((screen.getByTestId("call-mute") as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByTestId("call-speaker") as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByTestId("call-hang-up") as HTMLButtonElement).disabled).toBe(true);
  });

  it("stays and says why when a call ends on its own, until it is closed", () => {
    useEventStore.setState({ voiceState: "error" });
    useHomeStore.setState({ callProblem: { message: "The selected account is not offered subscription voice.", at: Date.now() } });
    const { rerender } = render(<CallWindow />);
    const call = screen.getByTestId("call-window");
    expect(call.getAttribute("data-state")).toBe("failed");
    expect(within(call).getByRole("alert").textContent).toContain("This call did not work");
    expect(screen.getByTestId("call-problem").textContent).toBe("The selected account is not offered subscription voice.");
    expect(screen.queryByTestId("call-hang-up")).toBeNull();
    fireEvent.click(screen.getByTestId("call-settings"));
    expect(useEventStore.getState().activeSection).toBe("apikeys");
    expect(requestedApiKeysTab()).toBe("voice");
    useEventStore.setState({ voiceState: "idle" });
    rerender(<CallWindow />);
    expect(screen.getByTestId("call-window")).toBeTruthy();
    fireEvent.click(screen.getByTestId("call-close"));
    expect(useHomeStore.getState().callProblem).toBeNull();
    rerender(<CallWindow />);
    expect(screen.queryByTestId("call-window")).toBeNull();
  });

  it("says so when a call failed and nobody named the reason", () => {
    useHomeStore.setState({ callProblem: { message: "", at: Date.now() } });
    render(<CallWindow />);
    expect(screen.getByTestId("call-problem").textContent).toContain("No reason was reported");
  });

  it("shows the running call, not an old problem, once a new call is up", () => {
    useEventStore.setState({ voiceState: "listening" });
    useHomeStore.setState({ callProblem: { message: "old", at: Date.now() } });
    render(<CallWindow />);
    expect(screen.getByTestId("call-window").getAttribute("data-state")).toBe("listening");
    expect(screen.queryByTestId("call-problem")).toBeNull();
  });

  it("stays for a moment after the call ends, so a late reason lands in the same window", () => {
    vi.useFakeTimers();
    try {
      useEventStore.setState({ voiceState: "listening" });
      const { rerender } = render(<CallWindow />);
      const call = screen.getByTestId("call-window");
      useEventStore.setState({ voiceState: "idle" });
      rerender(<CallWindow />);
      expect(screen.getByTestId("call-window")).toBe(call);
      expect(call.getAttribute("data-state")).toBe("ended");
      expect(screen.getByTestId("call-status").textContent).toContain("Call ended");
      act(() => useHomeStore.getState().setCallProblem({ message: "refused" }));
      rerender(<CallWindow />);
      expect(screen.getByTestId("call-window")).toBe(call);
      expect(call.getAttribute("data-state")).toBe("failed");
    } finally {
      vi.useRealTimers();
    }
  });

  it("closes by itself after an ordinary hang-up", () => {
    vi.useFakeTimers();
    try {
      useEventStore.setState({ voiceState: "speaking" });
      const { rerender } = render(<CallWindow />);
      useEventStore.setState({ voiceState: "idle" });
      rerender(<CallWindow />);
      expect(screen.getByTestId("call-window").getAttribute("data-state")).toBe("ended");
      act(() => { vi.advanceTimersByTime(1000); });
      expect(screen.queryByTestId("call-window")).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("lets the note of a failed call go by itself after two minutes", () => {
    vi.useFakeTimers();
    try {
      act(() => useHomeStore.getState().setCallProblem({ message: "refused" }));
      render(<CallWindow />);
      expect(screen.getByTestId("call-window").getAttribute("data-state")).toBe("failed");
      act(() => { vi.advanceTimersByTime(119_000); });
      expect(screen.getByTestId("call-window")).toBeTruthy();
      act(() => { vi.advanceTimersByTime(2_000); });
      expect(useHomeStore.getState().callProblem).toBeNull();
      expect(screen.queryByTestId("call-window")).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("hangs up with the End button", async () => {
    useEventStore.setState({ voiceState: "listening" });
    render(<CallWindow />);
    fireEvent.click(screen.getByTestId("call-hang-up"));
    await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes("/api/voice/hangup"))).toBe(true));
  });

  it("formats elapsed call times as M:SS", () => {
    expect(formatCallElapsed(-3)).toBe("0:00");
    expect(formatCallElapsed(35.8)).toBe("0:35");
    expect(formatCallElapsed(65)).toBe("1:05");
    expect(formatCallElapsed(2478)).toBe("41:18");
  });

  it("highlights live AssistantTextDelta replies word-by-word across desktop and TTS engines", () => {
    useEventStore.setState({ voiceState: "speaking" });
    useHomeStore.getState().ingest(
      "AssistantTextDelta",
      {
        channel: "realtime",
        text: "Every voice provider highlights cleanly.",
        estimated_spoken_chars: 11,
        line_id: "rt:s1:t1",
      },
      100,
    );
    const { container } = render(<CallWindow />);
    expect(screen.getByTestId("spoken-part").textContent).toBe("Every voice");
    expect(screen.getByTestId("unspoken-part").textContent).toBe(" provider highlights cleanly.");
    expect(container.querySelector("[data-spoken-caret='true']")).not.toBeNull();
  });
});
