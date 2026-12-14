import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { CallWindow, formatCallElapsed, selectFocusedTurn } from "@/components/home/CallWindow";
import { clearApiKeysTabRequest, requestedApiKeysTab } from "@/lib/apiKeysTab";
import { EMPTY_VOICE_CALL_ACTIVITY } from "@/lib/voiceCallActivity";
import { useEventStore } from "@/store/events";
import { useHomeStore } from "@/store/home";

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
    useHomeStore.setState({
      transcript: [],
      callActivity: EMPTY_VOICE_CALL_ACTIVITY,
      liveReply: "",
      callPending: false,
      callProblem: null,
      callNotice: null,
      callStartedMs: null,
      ringing: null,
    });
    clearApiKeysTabRequest();
  });

  afterEach(() => {
    clearApiKeysTabRequest();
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
    expect(within(call).getByTestId("call-status").className).not.toContain("sr-only");
    expect(within(call).getByTestId("call-status").textContent).toContain("Connecting");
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

  it("focuses on the active speaker and switches cleanly between user and assistant", () => {
    // Assistant replied with two paragraphs after the user spoke: only the
    // assistant's current turn shows (ignoring tool steps and earlier user turn).
    useEventStore.setState({ voiceState: "speaking", transcription: "", transcriptionFinal: true });
    useHomeStore.setState({
      transcript: [
        { id: "u1", who: "user", text: "What is on today?", ts: 1 },
        { id: "s1", who: "steps", text: "", ts: 2, steps: [], live: false, durationMs: 900 },
        { id: "a1", who: "assistant", text: "One meeting at ten.", ts: 3 },
        { id: "a2", who: "assistant", text: "Nothing else this afternoon.", ts: 4 },
      ] as never,
      liveReply: "",
    });
    const { rerender } = render(<CallWindow />);
    const call = screen.getByTestId("call-window");
    expect(call.getAttribute("data-speaker")).toBe("assistant");
    expect(within(call).getByTestId("call-speaker-name").textContent).toBe("Dodaios");
    const words = screen.getByTestId("call-transcript");
    expect(words.textContent).toContain("One meeting at ten.");
    expect(words.textContent).toContain("Nothing else this afternoon.");
    expect(words.textContent).not.toContain("What is on today?");
    expect(screen.queryByTestId("call-waiting")).toBeNull();

    // The moment the user starts talking, the header and body switch to You.
    act(() => {
      useEventStore.setState({ voiceState: "listening", transcription: "and tomorrow", transcriptionFinal: false });
    });
    rerender(<CallWindow />);
    expect(screen.getByTestId("call-window").getAttribute("data-speaker")).toBe("user");
    expect(screen.getByTestId("call-speaker-name").textContent).toBe("You");
    expect(screen.getByTestId("transcript-live").textContent).toContain("and tomorrow");
    expect(screen.getByTestId("call-transcript").textContent).not.toContain("One meeting at ten.");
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

  it("marks only the latest assistant line playback-eligible in selectFocusedTurn", () => {
    const turn = selectFocusedTurn({
      lines: [
        { id: "u1", who: "user", text: "hi", ts: 1 },
        { id: "a1", who: "assistant", text: "First.", ts: 2 },
        { id: "a2", who: "assistant", text: "Second.", ts: 3 },
      ],
      liveLine: "",
      liveAnswer: "",
      active: true,
    });
    expect(turn.speaker).toBe("assistant");
    expect(turn.items.map((x) => [x.id, x.playbackEligible])).toEqual([
      ["a1", false],
      ["a2", true],
    ]);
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

  it("shows visible phase transitions from real events: listening -> thinking -> searching -> running command -> succeeded", () => {
    useEventStore.setState({ voiceState: "listening", assistantName: "Dodaios" });
    useHomeStore.setState({
      transcript: [{ id: "u1", who: "user", text: "Check the failing tests and fix them.", ts: 100 }],
    });
    const { rerender } = render(<CallWindow />);

    // Listening: visible status pill, no fake activity bar yet
    expect(screen.getByTestId("call-status").textContent).toContain("Listening");
    expect(screen.getByTestId("call-status").className).not.toContain("sr-only");
    expect(screen.queryByTestId("call-activity")).toBeNull();

    // Real BrainTurnStarted -> Thinking visible in header + activity strip
    act(() => {
      useHomeStore.getState().ingest("BrainTurnStarted", { provider: "openai", model: "gpt" }, 1000);
    });
    rerender(<CallWindow />);
    expect(screen.getByTestId("call-window").getAttribute("data-activity-phase")).toBe("thinking");
    expect(screen.getByTestId("call-status").textContent).toContain("Thinking");
    expect(screen.getByTestId("call-activity-summary").textContent).toContain("Thinking");

    // Real search tool -> Searching visible with query
    act(() => {
      useHomeStore.getState().ingest(
        "ActionProposed",
        { call_id: "s-1", tool_name: "search_web", args: { query: "Dodaios voice UI" } },
        1500,
      );
    });
    rerender(<CallWindow />);
    expect(screen.getByTestId("call-window").getAttribute("data-activity-phase")).toBe("searching");
    expect(screen.getByTestId("call-status").textContent).toContain("Searching");
    expect(screen.getByTestId("call-activity-preview").textContent).toContain("Dodaios voice UI");

    // Real command execution -> Running command visible with redacted script
    act(() => {
      useHomeStore.getState().ingest(
        "ActionProposed",
        {
          call_id: "cmd-1",
          tool_name: "run_shell",
          args: { command: "python scripts/ci/run_gates.py", cwd: "C:/repo" },
          impact: { level: "read", commands: "python" },
        },
        2000,
      );
    });
    rerender(<CallWindow />);
    expect(screen.getByTestId("call-window").getAttribute("data-activity-phase")).toBe("running_command");
    expect(screen.getByTestId("call-status").textContent).toContain("Running command");
    expect(screen.getByTestId("call-activity-preview").textContent).toContain("python scripts/ci/run_gates.py");

    // Both settle cleanly -> expandable detail view shows exact executed commands & outcomes
    act(() => {
      useHomeStore.getState().ingest(
        "ActionExecuted",
        { call_id: "s-1", tool_name: "search_web", success: true, duration_ms: 420 },
        2200,
      );
      useHomeStore.getState().ingest(
        "ActionExecuted",
        {
          call_id: "cmd-1",
          tool_name: "run_shell",
          success: true,
          duration_ms: 1450,
          output_preview: "All 12 gates passed",
        },
        3450,
      );
      useHomeStore.getState().ingest("BrainTurnCompleted", {}, 3500);
    });
    rerender(<CallWindow />);
    expect(screen.getByTestId("call-window").getAttribute("data-activity-phase")).toBe("listening");

    const toggle = screen.getByTestId("call-activity-toggle");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByTestId("call-window").getAttribute("data-activity-expanded")).toBe("true");

    const details = screen.getByTestId("call-activity-details");
    expect(within(details).getByTestId("call-activity-command").textContent).toContain(
      "python scripts/ci/run_gates.py",
    );
    expect(within(details).getByTestId("call-activity-redacted-badge")).toBeTruthy();
    expect(within(details).getAllByTestId("call-activity-item")).toHaveLength(2);
    // Call controls & transcript remain present and usable while expanded
    expect(screen.getByTestId("call-transcript")).toBeTruthy();
    expect(screen.getByTestId("call-hang-up")).toBeTruthy();
    expect(screen.getByTestId("call-mute")).toBeTruthy();
  });

  it("renders failed and cancelled actions distinctly and never leaks secrets or hidden reasoning", () => {
    const secret = "sk-proj-" + "AbCdEf0123456789ghijKLmnopQRstuv";
    const hiddenReasoning = "SECRET_INTERNAL_MONOLOGUE_XYZ";
    const rationale = "PRIVATE_TOOL_RATIONALE_ABC";

    useEventStore.setState({ voiceState: "listening", assistantName: "Dodaios" });
    act(() => {
      const ingest = useHomeStore.getState().ingest;
      ingest("ReasoningSummaryUpdated", { response_id: "r1", text: hiddenReasoning, done: false }, 1000);
      ingest(
        "ActionProposed",
        {
          call_id: "c-fail",
          tool_name: "run_shell",
          args: { command: `OPENAI_API_KEY=${secret} python scripts/deploy.py`, token: "raw-token-value" },
          rationale,
        },
        1100,
      );
      ingest(
        "ActionExecuted",
        {
          call_id: "c-fail",
          tool_name: "run_shell",
          success: false,
          duration_ms: 600,
          error: `auth failed for Bearer ${secret}`,
        },
        1700,
      );
      ingest(
        "ActionProposed",
        { call_id: "c-cancel", tool_name: "run_shell", args: { command: "pytest tests/slow" } },
        2000,
      );
      ingest(
        "ActionDenied",
        { call_id: "c-cancel", tool_name: "run_shell", reason: "cancelled: user_cancelled" },
        2300,
      );
      ingest("BrainTurnCompleted", {}, 2400);
    });

    render(<CallWindow />);
    expect(screen.getByTestId("call-activity-failed-badge").textContent).toContain("1 failed");
    expect(screen.getByTestId("call-activity-cancelled-badge").textContent).toContain("1 cancelled");

    fireEvent.click(screen.getByTestId("call-activity-toggle"));
    const callText = screen.getByTestId("call-window").textContent ?? "";
    expect(callText).not.toContain(secret);
    expect(callText).not.toContain("raw-token-value");
    expect(callText).not.toContain(hiddenReasoning);
    expect(callText).not.toContain(rationale);
    expect(callText).toContain("<redacted:");

    const items = screen.getAllByTestId("call-activity-item");
    expect(items.map((el) => el.getAttribute("data-action-status"))).toEqual(["cancelled", "failed"]);
  });

  it("does not imply searching or command execution from assistant narration alone", () => {
    useEventStore.setState({ voiceState: "speaking", assistantName: "Dodaios" });
    act(() => {
      useHomeStore.getState().ingest(
        "SpeechSpoken",
        { text: "I am searching the codebase and running git status right now.", spoken_kind: "reply" },
        1000,
      );
    });

    render(<CallWindow />);
    expect(screen.getByTestId("call-window").getAttribute("data-activity-phase")).toBe("speaking");
    expect(screen.getByTestId("call-status").textContent).toContain("Speaking");
    expect(screen.queryByTestId("call-activity")).toBeNull();
  });

  it("keeps microphone-off state visible alongside a running command", async () => {
    useEventStore.setState({ voiceState: "listening", assistantName: "Dodaios" });
    act(() => {
      useHomeStore.getState().ingest(
        "ActionProposed",
        { call_id: "c-run", tool_name: "run_shell", args: { command: "git status" } },
        1000,
      );
    });
    render(<CallWindow />);
    fireEvent.click(screen.getByTestId("call-mute"));
    await waitFor(() => expect(screen.getByTestId("call-mute").getAttribute("aria-pressed")).toBe("true"));
    expect(screen.getByTestId("call-status").textContent).toContain("Running command");
    expect(screen.getByTestId("call-muted-pill").textContent).toContain("Microphone off");
  });
});
