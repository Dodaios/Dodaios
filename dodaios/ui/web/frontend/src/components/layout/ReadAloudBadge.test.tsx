import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ReadAloudBadge } from "./ReadAloudBadge";
import { readAloudPhase, stopReadAloud, toggleReadAloud } from "@/lib/readAloud";
import { useEventStore } from "@/store/events";
import { useIdeThreadsStore } from "@/store/ideThreads";

interface MockAudioInstance {
  playCalls: number;
  pauseCalls: number;
  onended: (() => void) | null;
  onerror: (() => void) | null;
}

describe("ReadAloudBadge", () => {
  let audios: MockAudioInstance[] = [];
  let fetchSpy: ReturnType<typeof vi.spyOn> | undefined;
  let origAudio: typeof Audio | undefined;
  let origCreate: typeof URL.createObjectURL | undefined;
  let origRevoke: typeof URL.revokeObjectURL | undefined;

  const flush = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

  function installAudioHarness(onFetch?: () => Promise<Response>) {
    audios = [];
    origAudio = globalThis.Audio;
    origCreate = URL.createObjectURL;
    origRevoke = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => "blob:badge-audio");
    URL.revokeObjectURL = vi.fn();
    globalThis.Audio = class MockAudio implements MockAudioInstance {
      playCalls = 0;
      pauseCalls = 0;
      onended: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor() { audios.push(this); }
      play() { this.playCalls += 1; return Promise.resolve(); }
      pause() { this.pauseCalls += 1; }
    } as unknown as typeof Audio;
    fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      if (String(input).includes("/api/tts/read-aloud")) {
        if (onFetch) return onFetch();
        return new Response(new Blob(["wav"], { type: "audio/wav" }), { status: 200 });
      }
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    });
  }

  beforeEach(() => {
    stopReadAloud();
    useEventStore.setState({ activeSection: "chats" });
    useIdeThreadsStore.setState({ layout: "grid", selection: { projectId: "", sessionId: null } });
  });

  afterEach(() => {
    act(() => { stopReadAloud(); });
    cleanup();
    fetchSpy?.mockRestore();
    if (origAudio) globalThis.Audio = origAudio;
    if (origCreate) URL.createObjectURL = origCreate;
    if (origRevoke) URL.revokeObjectURL = origRevoke;
  });

  it("stays hidden when nothing is being read aloud", () => {
    render(<ReadAloudBadge />);
    expect(screen.queryByTestId("read-aloud-badge")).toBeNull();
  });

  it("controls pause, resume, and stop from the top bar while reading aloud", async () => {
    installAudioHarness();
    render(<ReadAloudBadge />);

    await act(async () => {
      void toggleReadAloud("turn-1", "Spoken output from another chat.");
      await flush();
    });

    const badge = screen.getByTestId("read-aloud-badge");
    expect(badge.getAttribute("data-phase")).toBe("playing");
    expect(screen.queryByTestId("read-aloud-badge-open")).toBeNull();

    // Pause from top bar.
    await act(async () => {
      fireEvent.click(screen.getByTestId("read-aloud-badge-toggle"));
    });
    expect(screen.getByTestId("read-aloud-badge").getAttribute("data-phase")).toBe("paused");
    expect(audios[0].pauseCalls).toBe(1);
    expect(readAloudPhase("turn-1")).toBe("paused");

    // Resume from top bar.
    await act(async () => {
      fireEvent.click(screen.getByTestId("read-aloud-badge-toggle"));
    });
    expect(screen.getByTestId("read-aloud-badge").getAttribute("data-phase")).toBe("playing");
    expect(audios[0].playCalls).toBe(2);

    // Stop from top bar dismisses the badge.
    await act(async () => {
      fireEvent.click(screen.getByTestId("read-aloud-badge-stop"));
    });
    expect(screen.queryByTestId("read-aloud-badge")).toBeNull();
    expect(readAloudPhase("turn-1")).toBeNull();
  });

  it("cancels while loading when stop is clicked", async () => {
    let resolveAudio!: (res: Response) => void;
    installAudioHarness(() => new Promise<Response>((resolve) => { resolveAudio = resolve; }));
    render(<ReadAloudBadge />);

    await act(async () => {
      void toggleReadAloud("turn-load", "Still synthesising.");
      await flush();
    });

    expect(screen.getByTestId("read-aloud-badge").getAttribute("data-phase")).toBe("loading");
    expect(screen.queryByTestId("read-aloud-badge-toggle")).toBeNull();

    await act(async () => {
      fireEvent.click(screen.getByTestId("read-aloud-badge-stop"));
      resolveAudio(new Response(new Blob(["wav"]), { status: 200 }));
      await flush();
    });
    expect(screen.queryByTestId("read-aloud-badge")).toBeNull();
    expect(readAloudPhase("turn-load")).toBeNull();
  });

  it("jumps back to the speaking coding thread when clicked", async () => {
    installAudioHarness();
    render(<ReadAloudBadge />);

    await act(async () => {
      void toggleReadAloud("turn-2", "Answer from thread 42.", { sessionId: "session-42" });
      await flush();
    });

    const openBtn = screen.getByTestId("read-aloud-badge-open");
    await act(async () => {
      fireEvent.click(openBtn);
    });

    expect(useEventStore.getState().activeSection).toBe("agentic-ide");
    expect(useIdeThreadsStore.getState().layout).toBe("threads");
    expect(useIdeThreadsStore.getState().selection?.sessionId).toBe("session-42");
  });
});
