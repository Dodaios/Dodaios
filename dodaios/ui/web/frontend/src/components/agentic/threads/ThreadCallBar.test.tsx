import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { EMPTY_TIMELINE, reduceEvent } from "@/components/agentchat/reduce";
import type { WorkspacePaneRow } from "@/lib/agenticIdeApi";
import type { VoiceCall } from "@/lib/cliVoiceApi";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { resetWorkspacePanesPoll, useWorkspacePanesStore } from "@/store/workspacePanes";

const calls = vi.hoisted(() => ({ end: vi.fn(), press: vi.fn(), start: vi.fn() }));
vi.mock("@/lib/cliVoiceApi", async (original) => ({
  ...(await original<typeof import("@/lib/cliVoiceApi")>()),
  endThreadVoice: calls.end, pressThreadVoice: calls.press, startThreadVoice: calls.start,
}));
vi.mock("../VoiceOrb", () => ({ VoiceOrb: ({ state }: { state: string }) => <i data-testid="orb">{state}</i> }));

import { ThreadCallBar, useThreadCall } from "./ThreadCallBar";
import { useThreadChatStore } from "./threadModel";

const LISTENING: VoiceCall = { phase: "listening", heard: "", can_mute: true, can_send: false };
const PANE = {
  workspace_id: "w1", name: "T1", history_id: "h1", thread_id: "s1", agent: "codex", display_name: "Codex", status: "live", voice_call: LISTENING,
} as WorkspacePaneRow;
const load = vi.fn(async () => {});
const bar = (call: Partial<VoiceCall>) => render(<ThreadCallBar call={{ ...LISTENING, ...call }} pane={PANE} />);

beforeEach(() => {
  resetWorkspacePanesPoll();
  for (const call of Object.values(calls)) call.mockReset().mockResolvedValue(undefined);
  load.mockClear();
  useWorkspacePanesStore.setState({ panes: [PANE], activeId: null, loaded: true, load });
  useIdeThreadsStore.setState({ pane: null });
  useThreadChatStore.setState({ activeSessionId: "s1", timeline: EMPTY_TIMELINE });
});
afterEach(cleanup);

describe("ThreadCallBar", () => {
  it.each([
    ["listening", "Codex is listening. Just talk.", "listening"],
    ["speaking", "Codex is speaking…", "speaking"],
    ["working", "Codex is working…", "thinking"],
    ["asking", "Codex needs your approval in the terminal.", "paused"],
  ] as const)("says that the agent is %s", (phase, words, orb) => {
    bar({ phase });
    expect(screen.getByRole("status").textContent).toBe(words);
    expect(screen.getByTestId("orb").textContent).toBe(orb);
  });

  it("mutes the microphone and hangs up", async () => {
    bar({});
    fireEvent.click(screen.getByTestId("thread-call-mute"));
    expect(calls.press).toHaveBeenCalledWith("s1", "mute");
    expect(screen.queryByTestId("thread-call-talk")).toBeNull();
    fireEvent.click(screen.getByTestId("thread-call-end"));
    expect(calls.end).toHaveBeenCalledWith("s1");
    await waitFor(() => expect(load).toHaveBeenCalledTimes(1));
  });

  it("shows dictated words, sends them, and records again with the same button", () => {
    const dictation = { can_mute: false, can_send: true, heard: "Clean up the login page" };
    const { rerender } = bar(dictation);
    expect(screen.getByRole("status").textContent).toBe("Clean up the login page");
    const button = screen.getByTestId("thread-call-talk");
    fireEvent.click(button);
    expect(calls.press).toHaveBeenCalledWith("s1", "send");
    const idle = { ...LISTENING, can_mute: false };
    rerender(<ThreadCallBar call={{ ...idle, phase: "working" }} pane={PANE} />);
    fireEvent.click(button);
    expect(calls.start).not.toHaveBeenCalled();
    rerender(<ThreadCallBar call={{ ...idle, phase: "off" }} pane={PANE} />);
    expect(screen.getByTestId("thread-call-talk")).toBe(button);
    fireEvent.click(button);
    expect(calls.start).toHaveBeenCalledWith("s1");
  });

  it("opens the agent's terminal for what is answered there", () => {
    bar({ phase: "asking" });
    fireEvent.click(screen.getByTestId("thread-call-terminal"));
    expect(useIdeThreadsStore.getState().pane).toEqual({ workspaceId: "w1", name: "T1", historyId: "h1" });
  });

  it("follows the socket before the terminal list, and ends with it", () => {
    const { result } = renderHook(() => useThreadCall("s1"));
    expect(result.current?.call.phase).toBe("listening");
    const told = (payload: object) => act(() => useThreadChatStore.setState((state) => ({
      timeline: reduceEvent(state.timeline, { seq: 0, ts_ms: 1, kind: "voice_call", payload: { ...payload } }),
    })));
    told({ ...LISTENING, phase: "speaking" });
    expect(result.current?.call.phase).toBe("speaking");
    // Said again for a window that reconnected: nothing to draw anew.
    const before = useThreadChatStore.getState().timeline;
    told({ ...LISTENING, phase: "speaking" });
    expect(useThreadChatStore.getState().timeline).toBe(before);
    told({});
    expect(result.current).toBeNull();
  });
});
