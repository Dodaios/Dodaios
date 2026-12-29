/**
 * The voice mode a coding CLI ships itself. Dodaios only presses its button:
 * the CLI listens, transcribes and speaks in its own terminal.
 */
import { invalidateAgentChatSessions, json } from "@/lib/agentChatApi";
import type { OpenPane } from "@/store/ideThreads";

export interface CliVoice {
  /** `conversation`: it answers aloud. `dictation`: speech becomes text in its prompt. */
  mode: "conversation" | "dictation";
  can_stop: boolean;
  min_version: string;
}

/** What a thread's voice call does now, as the agent's own terminal shows it. */
export interface VoiceCall {
  phase: "starting" | "listening" | "speaking" | "working" | "muted" | "asking" | "off";
  /** Dictation: the words taken down so far. */
  heard: string;
  /** How loud the microphone is, 0 to 1, where the agent's terminal shows a meter; 0 without one. */
  level: number;
  can_mute: boolean;
  can_send: boolean;
}

interface VoicePane { workspace_id: string; name: string; history_id: string }

/** Open the thread's conversation in the CLI's terminal with its voice mode on. */
export async function startThreadVoice(sessionId: string): Promise<OpenPane> {
  const { pane } = await json<{ pane: VoicePane }>(
    await fetch(`/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/cli-voice`, { method: "POST" }),
    "voice-failed",
  );
  return { workspaceId: pane.workspace_id, name: pane.name, historyId: pane.history_id };
}

/** Mute the call's microphone or turn it on again; send what was dictated; stop the agent's work. */
export async function pressThreadVoice(sessionId: string, button: "mute" | "send" | "stop"): Promise<void> {
  await json(
    await fetch(`/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/cli-voice/${button}`, { method: "POST" }),
    "voice-failed",
  );
}

/** Type a message into the running call. */
export async function sayInThreadVoice(sessionId: string, text: string): Promise<void> {
  await json(
    await fetch(`/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/cli-voice-message`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }),
    }),
    "voice-failed",
  );
}

/** End it: the terminal closes and what was said joins the thread. */
export async function endThreadVoice(sessionId: string): Promise<void> {
  await json(
    await fetch(`/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/cli-voice`, { method: "DELETE" }),
    "voice-failed",
  );
  invalidateAgentChatSessions();
}

/** Start the voice mode of the CLI running in a pane, or end it while it is on. */
export async function togglePaneVoice(name: string, workspaceId: string): Promise<void> {
  await json(
    await fetch(`/api/agentic-ide/terminals/${encodeURIComponent(name)}/cli-voice?workspace=${encodeURIComponent(workspaceId)}`, { method: "POST" }),
    "voice-failed",
  );
}

/** Hand the thread's conversation to the coding agent's desktop app, through the CLI's own command. */
export async function openThreadInApp(sessionId: string): Promise<void> {
  await json(await fetch(`/api/agent-chat/sessions/${encodeURIComponent(sessionId)}/open-in-app`, { method: "POST" }), "open-failed");
}
