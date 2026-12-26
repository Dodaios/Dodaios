export type BrowserRealtimeSupportIssue =
  | "secure_context"
  | "microphone_unavailable"
  | "audio_worklet_unavailable";

export class RealtimeAudioSupportError extends Error {
  constructor(readonly issue: BrowserRealtimeSupportIssue) {
    super(`Browser Realtime Voice is unavailable: ${issue}`);
    this.name = "RealtimeAudioSupportError";
  }
}

/** Return the first browser capability that prevents microphone streaming. */
export function browserRealtimeSupportIssue(): BrowserRealtimeSupportIssue | null {
  if (typeof window === "undefined" || window.isSecureContext === false) {
    return "secure_context";
  }
  if (
    typeof navigator === "undefined" ||
    typeof navigator.mediaDevices?.getUserMedia !== "function"
  ) {
    return "microphone_unavailable";
  }
  if (typeof AudioContext !== "function" || typeof AudioWorkletNode !== "function") {
    return "audio_worklet_unavailable";
  }
  return null;
}
