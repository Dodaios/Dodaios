// This starts only AFTER microphone permission is granted. A suspended audio
// device or stuck worklet must not leave the call connecting indefinitely.
export const LOCAL_AUDIO_READY_TIMEOUT_MS = 10_000;

/** Why a start failed on this device, for the surface to name. */
export type RealtimeStartFailure =
  | "audio_device_timeout"
  | "media_failed"
  | "start_timeout"
  | "webrtc_unsupported";

/**
 * A start failure the page can explain. The message stays the technical line
 * for the console; `reason` picks the sentence shown to the person, so a
 * blocked audio connection no longer reads as "test your provider".
 */
export class RealtimeStartError extends Error {
  constructor(readonly reason: RealtimeStartFailure, message: string, options?: ErrorOptions) {
    super(message, options);
    this.name = "RealtimeStartError";
  }
}

/** The classified reason behind a start failure, following `cause` links. */
export function realtimeStartFailure(error: unknown): RealtimeStartFailure | null {
  for (let current = error, depth = 0; current instanceof Error && depth < 8; depth += 1) {
    if (current instanceof RealtimeStartError) return current.reason;
    current = current.cause;
  }
  return null;
}

export function awaitLocalStartup<T>(operation: Promise<T>, signal: AbortSignal, timeoutMs?: number): Promise<T> {
  return new Promise((resolve, reject) => {
    let settled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const finish = (error?: unknown, value?: T) => {
      if (settled) return;
      settled = true;
      if (timer !== undefined) clearTimeout(timer);
      signal.removeEventListener("abort", cancel);
      if (error !== undefined) reject(error); else resolve(value as T);
    };
    const cancel = () => finish(new Error("Voice start cancelled"));
    signal.addEventListener("abort", cancel, { once: true });
    if (timeoutMs !== undefined) {
      timer = setTimeout(() => finish(new RealtimeStartError("audio_device_timeout", "Local voice audio device did not become ready within 10 seconds")), timeoutMs);
    }
    void operation.then(value => finish(undefined, value), error => finish(error));
    if (signal.aborted) cancel();
  });
}

export function awaitMicrophone(operation: Promise<MediaStream>, signal: AbortSignal): Promise<MediaStream> {
  const opened = awaitLocalStartup(operation, signal);
  if (typeof navigator.permissions?.query !== "function") return opened;
  try {
    // Read-only and off the critical path. When permission is already granted,
    // getUserMedia is waiting for hardware, not for a person to answer a prompt.
    const permission = navigator.permissions.query({ name: "microphone" as PermissionName }).then(
      status => status.state === "granted"
        ? awaitLocalStartup(opened, signal, LOCAL_AUDIO_READY_TIMEOUT_MS)
        : opened,
      () => opened, // Engines without microphone-query support retain normal permission behavior.
    );
    return Promise.race([opened, permission]);
  } catch {
    // Older permission implementations may reject this descriptor synchronously.
    return opened;
  }
}
