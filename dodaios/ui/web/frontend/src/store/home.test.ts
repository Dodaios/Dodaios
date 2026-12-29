import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { reduceLiveReply, useHomeStore } from "@/store/home";
import { useEventStore } from "@/store/events";
import { useAgentChatStore } from "@/store/agentChat";

describe("why a call ended (the call window's note)", () => {
  beforeEach(() => {
    useHomeStore.getState().resetTranscript();
    useHomeStore.setState({ callPending: false, callProblem: null, voiceSwitchStopping: false });
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ providers: [], sessions: [] }))));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("keeps the call visible between capture and the supervisor's connecting event", () => {
    useEventStore.setState({ voiceState: "idle" });
    useHomeStore.setState({ callPending: true });
    const gaps: boolean[] = [];
    const observe = () => gaps.push(!useHomeStore.getState().callPending && useEventStore.getState().voiceState === "idle");
    const stopHome = useHomeStore.subscribe(observe);
    const stopEvents = useEventStore.subscribe(observe);
    try {
      const start = { session_id: "outgoing", connecting: true };
      useHomeStore.getState().ingest("VoiceSessionStarted", start, 1000);
      expect(useHomeStore.getState().callPending).toBe(false);
      expect(useEventStore.getState().voiceState).toBe("connecting");
      expect(gaps).not.toContain(true);
      useEventStore.getState().setVoice("listening");
      useHomeStore.getState().ingest("VoiceSessionStarted", start, 2000);
      expect(useEventStore.getState().voiceState).toBe("listening");
    } finally {
      stopHome();
      stopEvents();
      useEventStore.setState({ voiceState: "idle" });
    }
  });

  it("notes a call that ended on an error, and keeps a named reason over an unnamed one", () => {
    const home = useHomeStore.getState();
    home.ingest("VoiceSessionStarted", { session_id: "call" }, 1);
    home.setCallProblem({ message: "The account is not offered voice." });
    home.ingest("VoiceSessionEnded", { session_id: "call", hangup_reason: "error" }, 2);
    expect(useHomeStore.getState().callProblem).toMatchObject({ message: "The account is not offered voice." });
  });

  it("notes an error end even when nothing named the reason", () => {
    const home = useHomeStore.getState();
    home.ingest("VoiceSessionStarted", { session_id: "call" }, 1);
    home.ingest("VoiceSessionEnded", { session_id: "call", hangup_reason: "error" }, 2);
    expect(useHomeStore.getState().callProblem).toMatchObject({ message: "" });
  });

  it("names the refusal when the provider said no and the call ends", () => {
    const home = useHomeStore.getState();
    home.ingest("VoiceSessionStarted", { session_id: "call" }, 1);
    home.ingest("VoiceProviderRefused", {
      session_id: "call", provider: "openai-live", kind: "plan",
      message: "Your account does not offer this voice connection on its current plan. This call cannot continue right now.",
      continued_on: "",
    }, 2);
    home.ingest("VoiceSessionEnded", { session_id: "call", hangup_reason: "error" }, 3);
    expect(useHomeStore.getState().callProblem?.message).toContain("current plan");
    expect(useHomeStore.getState().callNotice).toBeNull();
  });

  it("notes a change of voice path while the call goes on, and drops it when the call ends", () => {
    const home = useHomeStore.getState();
    home.ingest("VoiceSessionStarted", { session_id: "call" }, 1);
    home.ingest("VoiceProviderRefused", {
      session_id: "call", provider: "openai-live", kind: "plan",
      message: "No plan. I am continuing this call with the classic voice path.",
      continued_on: "pipeline",
    }, 2);
    expect(useHomeStore.getState().callNotice).toEqual({ message: "No plan. I am continuing this call with the classic voice path." });
    expect(useHomeStore.getState().callProblem).toBeNull();
    home.ingest("VoiceSessionEnded", { session_id: "call", hangup_reason: "hotkey" }, 3);
    expect(useHomeStore.getState().callNotice).toBeNull();
  });

  it("ignores a refusal without words", () => {
    useHomeStore.getState().ingest("VoiceProviderRefused", { continued_on: "", message: "" }, 1);
    expect(useHomeStore.getState().callProblem).toBeNull();
  });

  it("leaves no note after an ordinary hang-up", () => {
    const home = useHomeStore.getState();
    home.ingest("VoiceSessionStarted", { session_id: "call" }, 1);
    home.ingest("VoiceSessionEnded", { session_id: "call", hangup_reason: "hotkey" }, 2);
    expect(useHomeStore.getState().callProblem).toBeNull();
  });

  it("clears the note and the pending mark when the next call starts", () => {
    useHomeStore.setState({ callPending: true, callProblem: { message: "old", at: Date.now() } });
    useHomeStore.getState().ingest("VoiceSessionStarted", { session_id: "next" }, 1);
    expect(useHomeStore.getState().callProblem).toBeNull();
    expect(useHomeStore.getState().callPending).toBe(false);
  });

  it("stops waiting once a problem is known", () => {
    useHomeStore.setState({ callPending: true });
    useHomeStore.getState().setCallProblem({ message: "refused" });
    expect(useHomeStore.getState().callPending).toBe(false);
  });
});

describe("voice conversation boundaries", () => {
  beforeEach(() => {
    useHomeStore.getState().resetTranscript();
    useHomeStore.setState({ continuedVoiceId: null, freshVoicePending: false, voiceSwitchStopping: false, voiceSelectionPending: false });
    useEventStore.setState({ activeKind: "voice", activeThreadId: null });
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ providers: [], sessions: [] }))));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("keeps the running call's history row independent of later selections", () => {
    useHomeStore.setState({ continuedVoiceId: "archive" });
    useEventStore.setState({ activeKind: "voice", activeThreadId: "archive" });
    useHomeStore.getState().ingest("VoiceSessionStarted", { session_id: "call" }, 1);
    useHomeStore.getState().setContinuedVoiceId("another-archive");
    expect(useHomeStore.getState().liveConversationId).toBe("archive");
  });

  it("keeps the desk's call in the window while a phone call runs beside it", () => {
    const { ingest } = useHomeStore.getState();
    const said = (session_id: string, segment_id: string, text: string) => ({
      session_id, segment_id, role: "user", text, revision: 1, start_ms: 0, end_ms: 0,
    });
    ingest("VoiceSessionStarted", { session_id: "desk-1" }, 1);
    ingest("VoiceTranscriptUpdated", said("desk-1", "a", "desk one"), 2);
    ingest("VoiceSessionStarted", { session_id: "phone-CA9" }, 3);
    ingest("VoiceTranscriptUpdated", said("phone-CA9", "b", "caller words"), 4);
    ingest("VoiceTranscriptUpdated", said("desk-1", "c", "desk two"), 5);
    ingest("VoiceSessionEnded", { session_id: "phone-CA9", hangup_reason: "client_stop" }, 6);
    ingest("VoiceTranscriptUpdated", said("desk-1", "d", "desk three"), 7);
    const { liveSessionId, transcript } = useHomeStore.getState();
    expect(liveSessionId).toBe("desk-1");
    expect(transcript.map((line) => ("text" in line ? line.text : "")))
      .toEqual(["desk one", "desk two", "desk three"]);
  });

  it("does not attach a fresh call to a stale archive selection", () => {
    useHomeStore.setState({ continuedVoiceId: "old-archive" });
    useEventStore.setState({ activeKind: "voice", activeThreadId: null });
    useHomeStore.getState().ingest("VoiceSessionStarted", { session_id: "fresh-call" }, 1);
    expect(useHomeStore.getState().liveConversationId).toBe("fresh-call");
  });

  it.each(["hotkey", "voice_pattern", "client_stop", "idle_timeout"])("starts a fresh lane after %s", (hangup_reason) => {
    const home = useHomeStore.getState();
    home.setJarvisCardMode("chat");
    useEventStore.setState({ activeKind: "voice", activeThreadId: "first", transcription: "stale preview", transcriptionFinal: false });
    home.ingest("TranscriptFinal", { transcript: { text: "Old conversation" } }, 1);
    home.ingest("AssistantTextDelta", { channel: "voice", text: "Partial reply" }, 2);
    expect(useHomeStore.getState().transcript.length).toBeGreaterThan(0);
    home.ingest("VoiceSessionEnded", { session_id: "first", hangup_reason }, 3);
    expect(useHomeStore.getState().transcript).toEqual([]);
    expect(useHomeStore.getState().liveReply).toBe("");
    // The call is over: the lead's card is back on the conversation.
    expect(useHomeStore.getState().jarvisCardMode).toBe("chat");
    expect(useHomeStore.getState().freshVoicePending).toBe(true);
    expect(useEventStore.getState().activeThreadId).toBeNull();
    expect(useEventStore.getState().transcription).toBe("");
    home.ingest("VoiceSessionStarted", { session_id: "second" }, 4);
    expect(useHomeStore.getState().freshVoicePending).toBe(false);
    // A call however it started (wake word, hotkey) shows on the lead's card.
    expect(useHomeStore.getState().jarvisCardMode).toBe("voice");
    home.ingest("TranscriptFinal", { transcript: { text: "New conversation" } }, 5);
    expect(useHomeStore.getState().transcript.map((line) => line.text)).toEqual(["New conversation"]);
  });

  it("keeps the conversation between turns and during provider fallback", () => {
    const home = useHomeStore.getState();
    home.ingest("TranscriptFinal", { transcript: { text: "Keep this turn" } }, 1);
    home.ingest("VoiceTurnCompleted", {}, 2);
    home.ingest("SystemStateChanged", { new_state: "LISTENING" }, 3);
    home.ingest("VoiceSessionEnded", { hangup_reason: "realtime_fallback" }, 4);
    home.ingest("VoiceSessionEnded", { hangup_reason: "desktop_fallback" }, 5);
    expect(useHomeStore.getState().transcript.map((line) => line.text)).toEqual(["Keep this turn"]);
    expect(fetch).not.toHaveBeenCalled();
  });

  it.each(["hotkey", "voice_pattern", "client_stop", "idle_timeout"])("leaves a continued archive after %s and unbinds the next wake", (hangup_reason) => {
    const home = useHomeStore.getState();
    home.setContinuedVoiceId("archive");
    useEventStore.setState({ activeKind: "voice", activeThreadId: "archive" });
    home.seedTranscript([{ id: "old", who: "user", text: "Saved conversation", ts: 1 }]);
    home.ingest("VoiceSessionStarted", { session_id: "call" }, 2);
    home.ingest("VoiceSessionEnded", { session_id: "call", hangup_reason }, 3);
    expect(useHomeStore.getState().continuedVoiceId).toBeNull();
    expect(useHomeStore.getState().freshVoicePending).toBe(true);
    expect(useEventStore.getState().activeThreadId).toBeNull();
    expect(useHomeStore.getState().transcript).toEqual([]);
    expect(fetch).toHaveBeenCalledWith("/api/agent-chat/voice-chat", expect.objectContaining({
      method: "PUT", body: JSON.stringify({ session_id: null, voice_session_id: null }),
    }));
    expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).endsWith("/resume"))).toBe(false);
    home.ingest("VoiceTranscriptUpdated", { session_id: "call", segment_id: "late", role: "assistant", text: "Late final", revision: 2 }, 4);
    home.ingest("SpeechSpoken", { text: "Late spoken reply", spoken_kind: "reply" }, 4);
    home.ingest("AssistantTextDelta", { channel: "voice", text: "Late snapshot" }, 4);
    expect(useHomeStore.getState().transcript).toEqual([]);
    expect(useHomeStore.getState().liveReply).toBe("");
    home.ingest("VoiceSessionStarted", { session_id: "next-call" }, 5);
    home.ingest("TranscriptFinal", { transcript: { text: "Fresh question" } }, 6);
    expect(useHomeStore.getState().transcript.map(line => line.text)).toEqual(["Fresh question"]);
  });

  it("keeps the conversation on screen when its call ends, without deleting history", () => {
    const session = { session_id: "typed" };
    useAgentChatStore.setState({ activeSessionId: session.session_id });
    useEventStore.setState({ activeKind: "text", activeThreadId: "typed" });
    useHomeStore.getState().ingest("VoiceSessionEnded", { hangup_reason: "hotkey" }, 1);
    expect(useAgentChatStore.getState().activeSessionId).toBe("typed");
    expect(useHomeStore.getState().transcript).toEqual([]);
    expect(vi.mocked(fetch).mock.calls.some(([, init]) => init?.method === "DELETE")).toBe(false);
  });

  it("preserves an explicit archive switch while the previous call is stopping", () => {
    useEventStore.setState({ activeKind: "voice", activeThreadId: "chosen" });
    useHomeStore.setState({ continuedVoiceId: "chosen", voiceSwitchStopping: true, voiceSelectionPending: true });
    useHomeStore.getState().ingest("VoiceSessionEnded", { hangup_reason: "hotkey" }, 1);
    expect(useEventStore.getState().activeThreadId).toBe("chosen");
    expect(useHomeStore.getState().continuedVoiceId).toBe("chosen");
    expect(useHomeStore.getState().freshVoicePending).toBe(false);
    expect(useHomeStore.getState().voiceSelectionPending).toBe(true);
    expect(fetch).not.toHaveBeenCalled();
  });
});

describe("reduceLiveReply — the voice lane's answer as it forms", () => {
  it("grows with voice/realtime snapshots and ignores the typed chat's", () => {
    let live = reduceLiveReply("", "AssistantTextDelta", { channel: "realtime", text: "Ich" });
    expect(live).toBe("Ich");
    live = reduceLiveReply(live, "AssistantTextDelta", { channel: "voice", text: "Ich schaue" });
    expect(live).toBe("Ich schaue");
    expect(reduceLiveReply(live, "AssistantTextDelta", { channel: "chat", text: "typed" })).toBe(
      "Ich schaue",
    );
  });

  it("goes away once the spoken line, the turn's end or idle replaces it", () => {
    expect(reduceLiveReply("x", "SpeechSpoken", { text: "x", spoken_kind: "reply" })).toBe("");
    expect(reduceLiveReply("x", "SpeechSpoken", { text: "moment", spoken_kind: "preamble" })).toBe(
      "x",
    );
    expect(reduceLiveReply("x", "MessageSent", { role: "assistant", text: "x" })).toBe("");
    expect(reduceLiveReply("x", "MessageSent", { role: "user", text: "y" })).toBe("x");
    expect(reduceLiveReply("x", "VoiceTurnCompleted", {})).toBe("");
    expect(reduceLiveReply("x", "SystemStateChanged", { new_state: "IDLE" })).toBe("");
    expect(reduceLiveReply("x", "SystemStateChanged", { new_state: "SPEAKING" })).toBe("x");
    expect(reduceLiveReply("x", "HotkeyPressed", {})).toBe("x");
  });
});
