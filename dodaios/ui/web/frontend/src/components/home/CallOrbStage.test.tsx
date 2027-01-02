/**
 * Opt-in orb-only call view: default keeps the docked CallWindow with its
 * transcript. When orb-only is turned on, a running call portals the active
 * look over a dark screen with sr-only status and Escape hang-up, while
 * failed calls still show the interactive error card.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { CallWindow } from "@/components/home/CallWindow";
import { useCallView } from "@/store/callView";
import { useEventStore } from "@/store/events";
import { useHomeStore } from "@/store/home";

describe("orb-only call view", () => {
  let stopped = 0;

  beforeEach(() => {
    stopped = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: RequestInfo | URL) => {
        if (String(url).includes("/api/voice/hangup")) stopped += 1;
        return new Response(JSON.stringify({ stopped: true, muted: false }));
      }),
    );
    useCallView.setState({ orbOnly: false });
    useEventStore.setState({
      voiceState: "speaking",
      assistantName: "Dodaios",
      transcription: "",
      transcriptionFinal: true,
    });
    useHomeStore.setState({
      transcript: [
        { id: "u1", who: "user", text: "What is the weather like today?", ts: 1 },
        { id: "a1", who: "assistant", text: "Cool and clear.", ts: 2 },
      ] as never,
      liveReply: "",
      callPending: false,
      callProblem: null,
      callNotice: null,
      callStartedMs: null,
      ringing: null,
    });
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    useCallView.setState({ orbOnly: false });
  });

  it("keeps the docked call window with transcript by default", () => {
    render(<CallWindow />);
    expect(screen.queryByTestId("call-orb-stage")).toBeNull();
    expect(screen.getByTestId("call-transcript")).toBeTruthy();
  });

  it("portals the look alone over the whole window when orb-only is enabled", () => {
    useCallView.setState({ orbOnly: true });
    render(<CallWindow />);
    const stage = screen.getByTestId("call-orb-stage");
    expect(stage.parentElement).toBe(document.body);
    expect(stage.querySelector("[data-testid='voice-glow']")).toBeTruthy();
    expect(screen.queryByTestId("call-transcript")).toBeNull();
    expect(stage.textContent).not.toContain("Cool and clear");
    expect(stage.textContent).not.toContain("weather");
    const status = screen.getByTestId("call-status");
    expect(status.textContent).toContain("Speaking");
    expect(status.className).toContain("sr-only");
  });

  it("hangs up on Escape in orb-only mode", async () => {
    useCallView.setState({ orbOnly: true });
    render(<CallWindow />);
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(stopped).toBe(1));
  });

  it("still shows the error card when a call fails", () => {
    useCallView.setState({ orbOnly: true });
    useEventStore.setState({ voiceState: "idle" });
    useHomeStore.setState({
      callProblem: { message: "Provider unreachable", at: Date.now() },
    });
    render(<CallWindow />);
    expect(screen.queryByTestId("call-orb-stage")).toBeNull();
    expect(screen.getByTestId("call-problem").textContent).toContain("Provider unreachable");
  });
});
