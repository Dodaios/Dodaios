import { describe, expect, it } from "vitest";

import {
  classifyVoiceActionKind,
  deriveVoiceCallActivity,
  EMPTY_VOICE_CALL_ACTIVITY,
  redactActivityText,
  redactActivityValue,
  reduceVoiceCallActivity,
  type VoiceCallActivityState,
} from "@/lib/voiceCallActivity";

function fold(
  events: Array<[string, unknown, number, string?]>,
  initial: VoiceCallActivityState = EMPTY_VOICE_CALL_ACTIVITY,
): VoiceCallActivityState {
  return events.reduce(
    (state, [name, payload, ts, traceId]) =>
      reduceVoiceCallActivity(state, name, payload, ts, traceId ?? ""),
    initial,
  );
}

describe("voiceCallActivity", () => {
  it("distinguishes listening, thinking, searching, running_command, speaking, and settled outcomes", () => {
    // 1. Listening with no events
    let derived = deriveVoiceCallActivity({
      voiceState: "listening",
      activity: EMPTY_VOICE_CALL_ACTIVITY,
      live: true,
      pending: false,
      ended: false,
      muted: false,
    });
    expect(derived.phase).toBe("listening");

    // 2. Real BrainTurnStarted -> thinking
    let state = fold([["BrainTurnStarted", { provider: "openai", model: "gpt" }, 1000]]);
    derived = deriveVoiceCallActivity({
      voiceState: "listening",
      activity: state,
      live: true,
      pending: false,
      ended: false,
      muted: false,
    });
    expect(derived.phase).toBe("thinking");

    // 3. Real search tool -> searching (even while voiceState stays listening)
    state = fold(
      [["ActionProposed", { call_id: "c1", tool_name: "search_web", args: { query: "Dodaios CI status" } }, 1500]],
      state,
    );
    derived = deriveVoiceCallActivity({
      voiceState: "listening",
      activity: state,
      live: true,
      pending: false,
      ended: false,
      muted: false,
    });
    expect(derived.phase).toBe("searching");
    expect(derived.activeAction?.kind).toBe("search");
    expect(derived.activeAction?.target).toBe("Dodaios CI status");

    // 4. Real shell command running in parallel -> running_command takes priority
    state = fold(
      [
        [
          "ActionProposed",
          {
            call_id: "c2",
            tool_name: "run_shell",
            args: { command: "git status --short", cwd: "C:/repo" },
            impact: { level: "read", commands: "git" },
          },
          2000,
        ],
      ],
      state,
    );
    derived = deriveVoiceCallActivity({
      voiceState: "speaking",
      activity: state,
      live: true,
      pending: false,
      ended: false,
      muted: false,
    });
    expect(derived.phase).toBe("running_command");
    expect(derived.activeAction?.command).toBe("git status --short");
    expect(derived.activeAction?.impact).toBe("read");
    expect(derived.counts.running).toBe(2);

    // 5. Command succeeds; search still running -> back to searching
    state = fold(
      [["ActionExecuted", { call_id: "c2", tool_name: "run_shell", success: true, duration_ms: 410, output_preview: "clean" }, 2410]],
      state,
    );
    derived = deriveVoiceCallActivity({
      voiceState: "listening",
      activity: state,
      live: true,
      pending: false,
      ended: false,
      muted: false,
    });
    expect(derived.phase).toBe("searching");
    expect(derived.counts.succeeded).toBe(1);
    expect(derived.counts.running).toBe(1);

    // 6. Search succeeds & BrainTurnCompleted -> speaking when voiceState=speaking
    state = fold(
      [
        ["ActionExecuted", { call_id: "c1", tool_name: "search_web", success: true, duration_ms: 950 }, 2950],
        ["BrainTurnCompleted", {}, 3000],
      ],
      state,
    );
    derived = deriveVoiceCallActivity({
      voiceState: "speaking",
      activity: state,
      live: true,
      pending: false,
      ended: false,
      muted: false,
    });
    expect(derived.phase).toBe("speaking");
    expect(derived.counts.total).toBe(2);
    expect(derived.counts.succeeded).toBe(2);
    expect(derived.counts.commands).toBe(1);
    expect(derived.counts.searches).toBe(1);
  });

  it("never infers searching or command execution from spoken narration or transcript events", () => {
    const state = fold([
      [
        "VoiceTranscriptUpdated",
        { session_id: "s1", segment_id: "a1", role: "assistant", text: "I am searching the web and running pytest right now!", revision: 1 },
        1000,
      ],
      ["SpeechSpoken", { text: "Let me run git status and search your docs.", spoken_kind: "preamble" }, 1100],
      ["AssistantTextDelta", { channel: "realtime", text: "Running command npm run build..." }, 1200],
      ["AnnouncementRequested", { kind: "preamble", text: "I will check the wiki and run a script." }, 1300],
      ["MessageSent", { role: "assistant", text: "Searching for the file now." }, 1400],
    ]);

    expect(state).toBe(EMPTY_VOICE_CALL_ACTIVITY);
    expect(state.actions).toHaveLength(0);
    expect(state.processing).toBe(false);

    const derived = deriveVoiceCallActivity({
      voiceState: "speaking",
      activity: state,
      live: true,
      pending: false,
      ended: false,
      muted: false,
    });
    expect(derived.phase).toBe("speaking");
  });

  it("never stores hidden reasoning text or tool rationale while still tracking real thinking phase", () => {
    const hiddenThought = "INTERNAL_CHAIN_OF_THOUGHT_DO_NOT_SHOW";
    const rationale = "PRIVATE_RATIONALE_DO_NOT_EXPOSE";
    const state = fold([
      ["ReasoningSummaryUpdated", { response_id: "r1", text: hiddenThought, done: false }, 1000],
      [
        "ActionProposed",
        {
          call_id: "c1",
          tool_name: "run_shell",
          args: { command: "python scripts/check.py" },
          rationale,
        },
        1200,
      ],
    ]);

    expect(state.processing).toBe(true);
    const serialized = JSON.stringify(state);
    expect(serialized).not.toContain(hiddenThought);
    expect(serialized).not.toContain(rationale);
  });

  it("separates failed and cancelled actions accurately across ActionDenied, ActionExecuted, and TaskCancelled", () => {
    const state = fold([
      ["ActionProposed", { call_id: "c-fail", tool_name: "run_shell", args: { command: "pytest failing_test.py" } }, 1000],
      ["ActionExecuted", { call_id: "c-fail", tool_name: "run_shell", success: false, duration_ms: 820, error: "exit code 1" }, 1820],
      ["ActionProposed", { call_id: "c-cancel", tool_name: "run_shell", args: { command: "python scripts/long_job.py" } }, 2000],
      ["ActionDenied", { call_id: "c-cancel", tool_name: "run_shell", reason: "cancelled: user_cancelled" }, 2400],
      ["ActionProposed", { call_id: "c-deny", tool_name: "run_shell", args: { command: "rm -rf /" } }, 2500],
      ["ActionDenied", { call_id: "c-deny", tool_name: "run_shell", reason: "blacklist: rm -rf" }, 2510],
      ["JarvisAgentTaskStarted", { task_id: "w-1", utterance: "Run full audit" }, 3000],
      ["TaskCancelled", { task_id: "w-1", reason: "user requested stop" }, 3500],
    ]);

    expect(state.actions.map((a) => [a.id, a.status])).toEqual([
      ["c-fail", "failed"],
      ["c-cancel", "cancelled"],
      ["c-deny", "failed"],
      ["w-1", "cancelled"],
    ]);

    const derived = deriveVoiceCallActivity({
      voiceState: "listening",
      activity: state,
      live: true,
      pending: false,
      ended: false,
      muted: false,
    });
    expect(derived.counts.failed).toBe(2);
    expect(derived.counts.cancelled).toBe(2);
    expect(derived.counts.succeeded).toBe(0);
  });

  it("settles still-running actions as cancelled when the session transitions to idle or ends", () => {
    let state = fold([
      ["ActionProposed", { call_id: "c-hang", tool_name: "run_shell", args: { command: "python scripts/build.py" } }, 1000],
    ]);
    expect(state.actions[0].status).toBe("running");

    state = fold([["SystemStateChanged", { new_state: "IDLE", previous: "THINKING" }, 4000]], state);
    expect(state.actions[0].status).toBe("cancelled");
    expect(state.actions[0].durationMs).toBe(3000);
  });

  it("redacts secrets in commands, arguments, output previews, and errors defensively", () => {
    const openaiKey = "sk-proj-" + "AbCdEf0123456789ghijKLmnopQRstuv";
    const ghToken = "ghp_" + "0123456789abcdefghijklmnopqrstuvwxyz";
    const jwt = ["eyJhbGciOiJIUzI1NiJ9", "eyJzdWIiOiIxMjMifQ", "abcdef123456"].join(".");

    expect(redactActivityText(`OPENAI_API_KEY=${openaiKey} curl -H "Bearer ${jwt}"`)).not.toContain(openaiKey);
    expect(redactActivityText(`OPENAI_API_KEY=${openaiKey} curl -H "Bearer ${jwt}"`)).not.toContain(jwt);

    const redactedObj = redactActivityValue({
      command: `GITHUB_TOKEN=${ghToken} --password=topsecret python deploy.py`,
      api_key: "plain-secret-key",
      nested: { authorization: "Bearer abcdefghijklmnopqrstuvwxyz" },
    }) as Record<string, unknown>;
    expect(String(redactedObj.command)).not.toContain(ghToken);
    expect(String(redactedObj.command)).not.toContain("topsecret");
    expect(redactedObj.api_key).toBe("<redacted:sensitive_field>");
    expect((redactedObj.nested as Record<string, unknown>).authorization).toBe("<redacted:sensitive_field>");

    const state = fold([
      [
        "ActionProposed",
        {
          call_id: "c-sec",
          tool_name: "run_shell",
          args: { command: `curl -H "Authorization: Bearer ${openaiKey}" https://api.test?token=1234567890` },
        },
        1000,
      ],
      [
        "ActionExecuted",
        {
          call_id: "c-sec",
          tool_name: "run_shell",
          success: false,
          error: `rejected ${ghToken}`,
          output_preview: `leaked ${openaiKey}`,
        },
        1500,
      ],
    ]);

    const serialized = JSON.stringify(state);
    expect(serialized).not.toContain(openaiKey);
    expect(serialized).not.toContain(ghToken);
    expect(serialized).not.toContain("1234567890");
    expect(state.actions[0].command).toContain("<redacted:");
  });

  it("classifies search, command, and general tools accurately including call_tool wrappers", () => {
    expect(classifyVoiceActionKind("run_shell", { command: "git diff" })).toBe("command");
    expect(classifyVoiceActionKind("run-skill", { skill: "lint" })).toBe("command");
    expect(classifyVoiceActionKind("search_web", { query: "vite" })).toBe("search");
    expect(classifyVoiceActionKind("wiki-recall", { query: "deploy" })).toBe("search");
    expect(classifyVoiceActionKind("workspace-orchestrate", { action: "observe" })).toBe("search");
    expect(classifyVoiceActionKind("workspace-orchestrate", { action: "send" })).toBe("tool");

    const wrapped = fold([
      [
        "ActionProposed",
        {
          call_id: "wrap-1",
          tool_name: "call_tool",
          args: {
            name: "run_shell",
            arguments_json: JSON.stringify({ command: "npm test" }),
          },
        },
        1000,
      ],
    ]);
    expect(wrapped.actions[0].kind).toBe("command");
    expect(wrapped.actions[0].toolName).toBe("run_shell");
    expect(wrapped.actions[0].command).toBe("npm test");
  });
});
