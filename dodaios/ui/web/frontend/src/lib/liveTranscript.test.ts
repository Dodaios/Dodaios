import { describe, expect, it } from "vitest";
import { reduceTranscript, type TranscriptLine } from "./homeTranscript";
import { useHomeStore } from "@/store/home";
import { useEventStore } from "@/store/events";

function caption(segment_id: string, role: "user" | "assistant", text: string, revision = 1) {
  return { session_id: "call", segment_id, role, text, start_ms: 0, end_ms: 500, revision };
}

describe("continuous voice conversation", () => {
  it("does not mark delegated work complete when the user interrupts speech", () => {
    let lines = reduceTranscript([], "VoiceTranscriptUpdated", caption("u", "user", "Read settings"), 1);
    lines = reduceTranscript(lines, "BrainTurnStarted", { model: "chosen" }, 2);
    lines = reduceTranscript(lines, "SystemStateChanged", { previous: "SPEAKING", new_state: "LISTENING" }, 3);
    const trace = lines.find(line => line.who === "steps");
    expect(trace?.who === "steps" && trace.live).toBe(true);
    expect(trace?.who === "steps" && trace.steps[0].status).toBe("active");
  });
  it("keeps user, trace and assistant rows while successive snapshots grow in place", () => {
    let lines: TranscriptLine[] = [];
    lines = reduceTranscript(lines, "VoiceTranscriptUpdated", caption("u1", "user", "Read settings"), 1);
    lines = reduceTranscript(lines, "BrainTurnStarted", { model: "chosen" }, 2);
    lines = reduceTranscript(lines, "ReasoningSummaryUpdated", { response_id: "r", text: "Checking the setting", done: true }, 3);
    lines = reduceTranscript(lines, "BrainTurnCompleted", { model: "chosen" }, 4);
    lines = reduceTranscript(lines, "VoiceTranscriptUpdated", caption("a1", "assistant", "It is"), 5);
    lines = reduceTranscript(lines, "VoiceTranscriptUpdated", caption("a1", "assistant", "It is enabled", 2), 6);
    lines = reduceTranscript(lines, "VoiceTranscriptUpdated", caption("u2", "user", "Read settings"), 7);
    lines = reduceTranscript(lines, "VoiceTranscriptUpdated", caption("a2", "assistant", "Still enabled"), 8);
    expect(lines.map(line => line.who)).toEqual(["user", "steps", "assistant", "user", "assistant"]);
    expect(lines[2].text).toBe("It is enabled");
    const duplicate = reduceTranscript(lines, "VoiceTranscriptUpdated", caption("a1", "assistant", "old", 1), 9);
    expect(duplicate).toBe(lines);
    const trace = lines[1];
    expect(trace.who === "steps" && trace.steps.some(step => step.detail === "Checking the setting")).toBe(true);
  });

  it("keeps a sent file on the caption and does not drop it when a later revision omits the field", () => {
    const chip = { name: "shot.png", kind: "image", described_by: "vision", size_bytes: 5, url: "/api/agent-chat/attachments/file?reference=shot.png" };
    const lines = reduceTranscript([], "VoiceTranscriptUpdated", { ...caption("u", "user", "Look"), attachments: [chip, { kind: "image" }] }, 1);
    const user = lines[0];
    expect(user.who === "user" && user.attachments).toEqual([
      { name: "shot.png", kind: "image", describedBy: "vision", sizeBytes: 5, url: "/api/agent-chat/attachments/file?reference=shot.png" },
    ]);
    const revised = reduceTranscript(lines, "VoiceTranscriptUpdated", caption("u", "user", "Look at this", 2), 2);
    expect(revised[0].who === "user" && revised[0].attachments).toEqual(user.who === "user" ? user.attachments : []);
  });

  it("ignores late captions and hangups from the previous session", () => {
    const home = useHomeStore.getState();
    home.resetTranscript();
    home.ingest("VoiceSessionStarted", { session_id: "call" }, 1);
    useEventStore.getState().setTranscription("legacy preview", false);
    home.ingest("VoiceTranscriptUpdated", caption("u", "user", "Hello"), 2);
    expect(useEventStore.getState().transcription).toBe("");
    home.ingest("VoiceTranscriptUpdated", { ...caption("old", "user", "Stale"), session_id: "old" }, 3);
    home.ingest("VoiceSessionEnded", { session_id: "old" }, 4);
    expect(useHomeStore.getState().transcript.map(line => line.text)).toEqual(["Hello"]);
    home.resetTranscript();
  });

  it("preserves optional translated display subtitles alongside the spoken caption", () => {
    let lines = reduceTranscript([], "VoiceTranscriptUpdated", caption("a1", "assistant", "Good morning!"), 1);
    lines = reduceTranscript(
      lines,
      "VoiceTranscriptUpdated",
      { ...caption("a1", "assistant", "Good morning!", 2), display_text: "Bom dia!", display_language: "pt" },
      2,
    );
    expect(lines).toHaveLength(1);
    const line = lines[0];
    expect(line.who === "assistant" && line.text).toBe("Good morning!");
    expect(line.who === "assistant" && line.displayText).toBe("Bom dia!");
    expect(line.who === "assistant" && line.displayLanguage).toBe("pt");
  });

  it("clears a translated display subtitle when a revision carries an explicit empty translation", () => {
    let lines = reduceTranscript([], "VoiceTranscriptUpdated", caption("a1", "assistant", "Good morning!"), 1);
    lines = reduceTranscript(
      lines,
      "VoiceTranscriptUpdated",
      { ...caption("a1", "assistant", "Good morning!", 2), display_text: "Bom dia!", display_language: "pt" },
      2,
    );
    lines = reduceTranscript(
      lines,
      "VoiceTranscriptUpdated",
      { ...caption("a1", "assistant", "Good morning! How are you?", 3), display_text: null, display_language: null },
      3,
    );
    const line = lines[0];
    expect(line.who === "assistant" && line.text).toBe("Good morning! How are you?");
    expect(line.who === "assistant" && line.displayText).toBeUndefined();
    expect(line.who === "assistant" && line.displayLanguage).toBeUndefined();
  });
});
