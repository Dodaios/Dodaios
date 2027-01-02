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
    // Once the host has armed capture, a slow connection can be cancelled.
    expect((within(call).getByTestId("call-hang-up") as HTMLButtonElement).disabled).toBe(false);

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

  it("keeps the host's microphone state when a second quick click fails", async () => {
    const answers: ((response: Response) => void)[] = [];
    vi.stubGlobal("fetch", vi.fn((url: RequestInfo | URL, init?: RequestInit) =>
      String(url) === "/api/voice/mic-mute" && init?.method === "POST"
        ? new Promise<Response>((resolve) => { answers.push(resolve); })
        : Promise.resolve(new Response(JSON.stringify({ muted: false })))));
    useEventStore.setState({ voiceState: "listening" });
    render(<CallWindow />);
    const mute = screen.getByTestId("call-mute");
    fireEvent.click(mute);
    fireEvent.click(mute);
    // The second flip waits for the first answer.
    await waitFor(() => expect(answers).toHaveLength(1));
    answers[0](new Response(JSON.stringify({ muted: true })));
    await waitFor(() => expect(answers).toHaveLength(2));
    answers[1](new Response("", { status: 500 }));
    await waitFor(() => expect(mute.getAttribute("aria-pressed")).toBe("true"));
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

  it("shows what a running turn is doing on one line that changes in place", () => {
    const question: TranscriptLine = { id: "u1", who: "user", text: "Which agents are running?", ts: 1000 };
    const turn = (rows: ThinkingStep[]) => act(() => {
      useHomeStore.setState({ transcript: [question, steps("s1", 1100, rows, true)] });
    });
    const running = (id: string, command: string, startedTs: number) =>
      step(id, { detail: "run_shell", args: { command }, status: "active", startedTs, durationMs: undefined });
    const done = (id: string, command: string, startedTs: number) =>
      step(id, { detail: "run_shell", args: { command }, startedTs });

    useEventStore.setState({ voiceState: "thinking" });
    useHomeStore.setState({ transcript: [question] });
    const { rerender } = render(<CallWindow />);

    // The first command runs: one line, and it says so itself.
    turn([running("t1", "agents list", 1200)]);
    rerender(<CallWindow />);
    expect(screen.getAllByTestId("call-step")).toHaveLength(1);
    expect(screen.getByTestId("call-step").dataset.status).toBe("active");
    expect(screen.getByTestId("call-step").textContent).toContain("agents list");
    expect(screen.queryByTestId("call-thinking")).toBeNull();

    // Between two steps the line is the thinking. The finished step does not stay beside it.
    turn([done("t1", "agents list", 1200)]);
    rerender(<CallWindow />);
    expect(screen.queryByTestId("call-step")).toBeNull();
    expect(screen.getByTestId("call-thinking").textContent).toContain("Thinking");

    // Five commands later there is still one line: the one that runs now.
    turn([
      done("t1", "agents list", 1200), done("t2", "agents stop build", 1400), done("t3", "agents start build", 1600),
      done("t4", "git status", 1800), running("t5", "npm test", 2000),
    ]);
    rerender(<CallWindow />);
    expect(screen.getAllByTestId("call-step")).toHaveLength(1);
    expect(screen.getByTestId("call-step").textContent).toContain("npm test");
    expect(screen.queryByTestId("call-thinking")).toBeNull();
    expect(screen.queryByTestId("call-activity-toggle")).toBeNull();
    expect(screen.getByTestId("call-activity").children).toHaveLength(1);

    // The assistant says something while the turn is still open: the line is the step just finished.
    act(() => useEventStore.setState({ voiceState: "speaking" }));
    turn([done("t1", "agents list", 1200), step("t2", { detail: "wiki-recall", status: "error", error: "No such page", startedTs: 1400 })]);
    rerender(<CallWindow />);
    expect(screen.getAllByTestId("call-step")).toHaveLength(1);
    expect(screen.getByTestId("call-step").dataset.status).toBe("error");
    expect(screen.getByTestId("call-step").textContent).toContain("Failed");
  });

  it("says the assistant is thinking before a turn has a step to show", () => {
    useEventStore.setState({ voiceState: "thinking" });
    useHomeStore.setState({ transcript: [{ id: "u", ts: 1, who: "user", text: "How many?" }] });
    render(<CallWindow />);
    expect(screen.getByTestId("call-thinking")).toBeTruthy();
    expect(screen.queryByTestId("call-step")).toBeNull();
  });

  it("leaves one line for finished work: the step itself, or a summary that opens on a click", () => {
    useEventStore.setState({ voiceState: "listening" });
    const rows = [1, 2, 3, 4].map((n) => step(`t${n}`, { detail: "search_web", args: { query: `query ${n}` }, startedTs: 1000 + n * 500, durationMs: 400 }));
    const finished = (count: number) => act(() => {
      useHomeStore.setState({
        transcript: [
          { id: "u1", who: "user", text: "Look it up.", ts: 900 },
          steps("s1", 1000, rows.slice(0, count)),
          { id: "a1", who: "assistant", text: "Here is what I found.", ts: 4000 },
        ],
      });
    });
    const { rerender } = render(<CallWindow />);

    // One step is its own line.
    finished(1);
    rerender(<CallWindow />);
    expect(screen.getAllByTestId("call-step")).toHaveLength(1);
    expect(screen.getByTestId("call-step").dataset.status).toBe("done");
    expect(screen.queryByTestId("call-activity-toggle")).toBeNull();

    // Several steps are one line that counts them.
    finished(2);
    rerender(<CallWindow />);
    expect(screen.queryByTestId("call-step")).toBeNull();
    expect(screen.getByTestId("call-activity-toggle").textContent).toContain("2 steps");

    finished(4);
    rerender(<CallWindow />);
    expect(screen.queryByTestId("call-step")).toBeNull();
    expect(screen.getByTestId("call-activity").children).toHaveLength(1);
    const toggle = screen.getByTestId("call-activity-toggle");
    expect(toggle.textContent).toContain("4 steps");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    // Whoever wants to read them opens the line.
    fireEvent.click(toggle);
    expect(screen.getAllByTestId("call-step")).toHaveLength(4);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    fireEvent.click(toggle);
    expect(screen.queryByTestId("call-step")).toBeNull();
  });

  it("draws the call's state on the rim: a meter of the voice, a running light, a breath, a red line", async () => {
    const frames: FrameRequestCallback[] = [];
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => frames.push(callback));
    vi.stubGlobal("cancelAnimationFrame", () => undefined);
    let now = performance.now();
    /** Run animation frames; `level` is what the microphone hears meanwhile. */
    const run = (count: number, level?: number) => act(() => {
      for (let i = 0; i < count; i++) {
        now += 16;
        if (level !== undefined) setVoiceInputLevel(level, "native", now);
        for (const callback of frames.splice(0)) callback(now);
      }
    });
    /** How much of each half of the rim the meter lights, in percent of the rim. */
    const reach = () => Number((rim.querySelector('[data-rim="meter"]')?.getAttribute("stroke-dasharray") ?? "0").split(" ")[0]);
    const shown = (name: string) => Number(rim.querySelector(`[data-rim="${name}"]`)?.getAttribute("opacity") ?? "0");

    useEventStore.setState({ voiceState: "listening" });
    const { rerender } = render(<CallWindow />);
    const rim = screen.getByTestId("call-rim");
    expect(rim.dataset.mode).toBe("listening");
    // The rim is a closed path round the card, starting in the middle of the top edge.
    expect(rim.querySelector('[data-rim="base"]')?.getAttribute("d")).toMatch(/^M 300 /);

    // Listening and hearing nothing: the faint line of an open microphone, no meter.
    run(40, 0);
    expect(rim.dataset.mic).toBe("quiet");
    expect(shown("base")).toBeGreaterThan(0.1);
    expect(shown("meter")).toBe(0);

    // How far the light reaches is how loud the voice is.
    run(40, 0.3);
    expect(rim.dataset.mic).toBe("speaking");
    const quiet = reach();
    run(40, 0.55);
    const normal = reach();
    run(40, 0.9);
    const loud = reach();
    expect(quiet).toBeGreaterThan(5);
    expect(normal).toBeGreaterThan(quiet + 8);
    expect(loud).toBeGreaterThan(normal + 8);
    expect(loud).toBeLessThanOrEqual(50);
    expect(shown("meter")).toBeGreaterThan(0.9);

    // Silence: the meter sinks back to nothing.
    run(140, 0);
    expect(rim.dataset.mic).toBe("quiet");
    expect(reach()).toBeLessThan(0.5);
    expect(shown("meter")).toBe(0);

    // Thinking: a light runs round the card, and keeps moving.
    act(() => useEventStore.setState({ voiceState: "thinking" }));
    rerender(<CallWindow />);
    expect(rim.dataset.mode).toBe("thinking");
    run(40);
    expect(rim.dataset.mic).toBeUndefined();
    expect(shown("comet")).toBeGreaterThan(0.9);
    const head = rim.querySelector('[data-rim="comet"] path[data-head="true"]');
    const before = head?.getAttribute("stroke-dashoffset");
    run(10);
    expect(head?.getAttribute("stroke-dashoffset")).not.toBe(before);

    // Answering: the light goes, the whole rim breathes.
    act(() => useEventStore.setState({ voiceState: "speaking" }));
    rerender(<CallWindow />);
    expect(rim.dataset.mode).toBe("speaking");
    run(80);
    expect(shown("comet")).toBe(0);
    expect(shown("pulse")).toBeGreaterThan(0.2);

    // A muted microphone hears nobody: a still line in the fault colour, no meter.
    act(() => useEventStore.setState({ voiceState: "listening" }));
    rerender(<CallWindow />);
    fireEvent.click(screen.getByTestId("call-mute"));
    await waitFor(() => expect(screen.getByTestId("call-mute").getAttribute("aria-pressed")).toBe("true"));
    expect(rim.dataset.mode).toBe("muted");
    run(120, 0.9);
    expect(rim.dataset.mic).toBeUndefined();
    expect(shown("meter")).toBe(0);
    expect(shown("pulse")).toBe(0);
    expect(shown("base")).toBeGreaterThan(0.4);
    // A rim that stands still asks for no more frames.
    expect(frames).toHaveLength(0);

    // Back on, and the meter is back: the switch is shared by every test here.
    fireEvent.click(screen.getByTestId("call-mute"));
    await waitFor(() => expect(screen.getByTestId("call-mute").getAttribute("aria-pressed")).toBe("false"));
    expect(rim.dataset.mode).toBe("listening");
    run(40, 0.6);
    expect(rim.dataset.mic).toBe("speaking");
  });

  it("runs the rim's light in grey while the call connects, and puts it out when the call is over", () => {
    const frames: FrameRequestCallback[] = [];
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => frames.push(callback));
    vi.stubGlobal("cancelAnimationFrame", () => undefined);
    let now = performance.now();
    const run = (count: number) => act(() => {
      for (let i = 0; i < count; i++) {
        now += 16;
        for (const callback of frames.splice(0)) callback(now);
      }
    });
    useEventStore.setState({ voiceState: "connecting" });
    const { rerender } = render(<CallWindow />);
    const rim = screen.getByTestId("call-rim");
    expect(rim.dataset.mode).toBe("connecting");
    run(40);
    expect(Number(rim.querySelector('[data-rim="comet"]')?.getAttribute("opacity"))).toBeGreaterThan(0.9);

    act(() => useEventStore.setState({ voiceState: "idle" }));
    rerender(<CallWindow />);
    expect(screen.getByTestId("call-window").dataset.state).toBe("ended");
    expect(rim.dataset.mode).toBe("off");
    run(200);
    expect(Number(rim.querySelector('[data-rim="comet"]')?.getAttribute("opacity"))).toBe(0);
    expect(frames).toHaveLength(0);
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
