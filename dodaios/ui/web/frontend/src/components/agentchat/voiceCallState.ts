import type { VoiceCall } from "@/lib/cliVoiceApi";

/** The part of a thread's timeline that holds its voice call with the coding agent. */
export interface VoiceCallState {
  /** null once the call ended; absent while nothing was said about one. */
  voiceCall?: VoiceCall | null;
}

/** Fold a `voice_call` event: never stored, so it only tells an open thread. */
export function foldVoiceCall<T extends VoiceCallState>(tl: T, kind: string, payload: Record<string, unknown>): T {
  if (kind !== "voice_call") return tl;
  const call = payload.phase ? payload as unknown as VoiceCall : null;
  // Said again every other second for a window that just reconnected: no news, no redraw.
  if (JSON.stringify(call) === JSON.stringify(tl.voiceCall)) return tl;
  return { ...tl, voiceCall: call };
}
