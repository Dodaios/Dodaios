import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { EMPTY_TIMELINE, reduceEvent } from "@/components/agentchat/reduce";
import type { WorkspacePaneRow } from "@/lib/agenticIdeApi";
import type { VoiceCall } from "@/lib/cliVoiceApi";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { resetWorkspacePanesPoll, useWorkspacePanesStore } from "@/store/workspacePanes";

const calls = vi.hoisted(() => ({ end: vi.fn(), press: vi.fn(), say: vi.fn(), start: vi.fn() }));
vi.mock("@/lib/cliVoiceApi", async (original) => ({
  ...(await original<typeof import("@/lib/cliVoiceApi")>()),
  endThreadVoice: calls.end, pressThreadVoice: calls.press, sayInThreadVoice: calls.say, startThreadVoice: calls.start,
}));
vi.mock("./call/CallIndicators", () => ({ CallLight: () => null, CallBars: ({ connecting }: { connecting: boolean }) => <i data-testid="bars">{String(connecting)}</i> }));

import { ThreadCallBar, useThreadCall } from "./ThreadCallBar";
import { threadDrafts } from "./threadDraftText";
import { useThreadChatStore } from "./threadModel";

const LISTENING: VoiceCall = { phase: "listening", heard: "", level: 0, can_mute: true, can_send: false };
const PANE = {
  workspace_id: "w1", name: "T1", history_id: "h1", thread_id: "s1", agent: "codex", display_name: "Codex", status: "live", voice_call: LISTENING,
} as WorkspacePaneRow;
const load = vi.fn(async () => {});
const element = (call: Partial<VoiceCall>, pane: WorkspacePaneRow | undefined = PANE) =>
  <ThreadCallBar call={{ ...LISTENING, ...call }} agent="Codex" pane={pane} threadId="s1" title="Login page" draftKey="s1" />;
const bar = (call: Partial<VoiceCall>) => render(element(call));
let seq = 0;
const hear = (kind: string, payload: object) => act(() => useThreadChatStore.setState((state) => ({
  timeline: reduceEvent(state.timeline, { seq: ++seq, ts_ms: 1000 + seq, kind, payload: { ...payload } }),
})));

beforeEach(() => {
  resetWorkspacePanesPoll();
  threadDrafts.clear();
  for (const call of Object.values(calls)) call.mockReset().mockResolvedValue(undefined);
  load.mockClear();
  useWorkspacePanesStore.setState({ panes: [PANE], activeId: null, loaded: true, load });
  useIdeThreadsStore.setState({ pane: null });
  useThreadChatStore.setState({ activeSessionId: "s1", timeline: EMPTY_TIMELINE });
});
afterEach(cleanup);

describe("ThreadCallBar", () => {
  it.each([
    ["listening", "Listening…"],
    ["speaking", "Codex is speaking…"],
    ["working", "Codex is working…"],
    ["asking", "Codex needs your approval in the terminal."],
  ] as const)("says that the agent is %s", (phase, words) => {
    bar({ phase });
    expect(screen.getByRole("status").textContent).toBe(words);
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

  it("connects at the click and can be cancelled once there is a terminal", () => {
    const { rerender } = render(element({ phase: "starting" }, null as never));
    const button = screen.getByTestId("thread-call-end");
    expect(button.textContent).toContain("Cancel");
    expect(screen.getByTestId("bars").textContent).toBe("true");
    fireEvent.click(button);
    expect(calls.end).not.toHaveBeenCalled();
    rerender(element({ phase: "starting" }));
    fireEvent.click(button);
    expect(calls.end).toHaveBeenCalledWith("s1");
  });

  it("shows dictated words, sends them, and records again with the same button", () => {
    const { rerender } = bar({ can_mute: false, can_send: true, heard: "Clean up the login page" });
    expect(screen.getByTestId("thread-call-heard").textContent).toBe("Clean up the login page");
    const button = screen.getByTestId("thread-call-talk");
    button.focus();
    fireEvent.click(button);
    expect(calls.press).toHaveBeenCalledWith("s1", "send");
    rerender(element({ can_mute: false, phase: "working" }));
    fireEvent.click(button);
    expect(calls.start).not.toHaveBeenCalled();
    rerender(element({ can_mute: false, phase: "off" }));
    expect(screen.getByTestId("thread-call-talk")).toBe(button);
    // The box to type in is back and leaves the focus where it was.
    expect(screen.getByTestId("thread-call-input")).toBeTruthy();
    expect(document.activeElement).toBe(button);
    fireEvent.click(button);
    expect(calls.start).toHaveBeenCalledWith("s1");
  });

  it("keeps the words that were sent until they stand in the chat", () => {
    const { rerender } = bar({ can_mute: false, can_send: true, heard: "Clean up" });
    rerender(element({ can_mute: false, phase: "working" }));
    expect(screen.getByTestId("thread-call-heard").textContent).toBe("Clean up");
    hear("user_message", { text: "Clean up the page", spoken: true });
    expect(screen.queryByTestId("thread-call-heard")).toBeNull();
  });

  it("sends what is typed beside the talking, and gives it back when that fails", async () => {
    bar({});
    const box = screen.getByTestId("thread-call-input") as HTMLTextAreaElement;
    expect(document.activeElement).toBe(box);
    fireEvent.change(box, { target: { value: "And the footer" } });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(calls.say).toHaveBeenCalledWith("s1", "And the footer");
    expect(box.value).toBe("");
    calls.say.mockRejectedValue(new Error("busy"));
    fireEvent.change(box, { target: { value: "Again" } });
    fireEvent.click(screen.getByTestId("thread-call-send"));
    await waitFor(() => expect(box.value).toBe("Again"));
  });

  it("names the topic while the agent works, stops it, and lets its words go first", () => {
    const { rerender } = bar({});
    expect(screen.queryByTestId("thread-call-topic")).toBeNull();
    hear("user_message", { text: "Clean up", spoken: true });
    hear("turn_started", { turn_id: "call-1000" });
    expect(screen.getByTestId("thread-call-topic").textContent).toContain("Login page");
    expect(screen.getByTestId("thread-call-topic").textContent).toContain("you can ask for more");
    fireEvent.click(screen.getByTestId("thread-call-stop"));
    expect(calls.press).toHaveBeenCalledWith("s1", "stop");
    hear("text_delta", { turn_id: "call-1000", block_id: "b1", text: "I will look." });
    rerender(element({ phase: "speaking" }));
    expect(screen.queryByTestId("thread-call-topic")).toBeNull();
    expect(screen.getByTestId("thread-call-caption").textContent).toContain("I");
    expect(screen.getByTestId("thread-call-stop")).toBeTruthy();
  });

  it("opens the agent's terminal for what is answered there", () => {
    bar({ phase: "asking" });
    fireEvent.click(screen.getByTestId("thread-call-approve"));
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
