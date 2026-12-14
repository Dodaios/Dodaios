import { isDictationStartFailure } from "@/lib/dictationRefusal";
import { STT_FAILURE_REASONS } from "@/hooks/useDictation";
import { clearVoiceInputLevel } from "@/lib/voiceInputLevel";
import { clearDictationLevel, setDictationLevel } from "@/lib/dictationLevel";
import { useEventStore } from "@/store/events";
import { translate } from "@/i18n";

let legacyDictation = false;

export function handleDictationLevel(input: number, history?: unknown): void {
  // A settings view can rejoin an existing recording after reconnect.
  setDictationLevel(input, performance.now(), history);
  // Older desktops lack the first-frame event. Only an actual input
  // sample (or a transcript below) can confirm capture on those hosts.
  // The meter travels independently from the event bus. Its first native
  // dictation window is also evidence of capture if Ready is still queued.
  const measured = Array.isArray(history) && history.length > 0;
  if ((measured || (legacyDictation && input > 0)) &&
      useEventStore.getState().dictationCapture === "starting") {
    useEventStore.setState({ dictationCapture: "recording" });
  }
}

export function handleDictationLifecycle(env: { event_name: string; payload: unknown }): void {
  if (env.event_name === "DictationStarted") {
    legacyDictation = (env.payload as { capture_pending?: boolean }).capture_pending !== true;
    if (useEventStore.getState().dictationCapture === "recording") return;
    clearDictationLevel();
    useEventStore.setState({ dictationCapture: "starting" });
  }
  if (env.event_name === "DictationCaptureReady") {
    if (useEventStore.getState().dictationCapture !== "recording") clearDictationLevel();
    useEventStore.setState({ dictationCapture: "recording" });
  }

  // A dictation that could not start, or one the backend gave up on.
  // The composer shows its recording pill from the moment the person
  // presses the mic, so without this the pill stays with a waveform.
  // Only a window with a dictation of its own reacts.
  if (
    (env.event_name === "DictationRefused" &&
      isDictationStartFailure((env.payload as { reason?: unknown }).reason)) ||
    (env.event_name === "ErrorOccurred" &&
      (env.payload as { layer?: unknown }).layer === "ui.web.dictation")
  ) {
    failOpenDictation();
  }

  // The microphone closed and the recording is being transcribed. The
  // composer's own Stop already said so; this covers a recording that
  // ended another way (the length limit, the keyboard shortcut).
  if (env.event_name === "DictationTranscribing") {
    clearDictationLevel();
    useEventStore.setState({ dictationCapture: "transcribing" });
    clearVoiceInputLevel("native");
    useEventStore.getState().markDictationTranscribing();
  }

  // Always the last event of a dictation. A composer still waiting at
  // this point got no text, and the outcome says why.
  if (env.event_name === "DictationCompleted") {
    legacyDictation = false;
    clearDictationLevel();
    useEventStore.setState({ dictationCapture: "idle" });
    clearVoiceInputLevel("native");
    const store = useEventStore.getState();
    if (store.dictationPhase !== "idle") {
      const { outcome, error } = env.payload as { outcome?: unknown; error?: unknown };
      const ended =
        outcome === "empty" ? "empty" : outcome === "cancelled" ? "cancelled" : "failed";
      store.finishDictation("", ended);
      // The pill is gone and the box is unchanged; without a word the
      // person cannot tell a muted microphone from a refused key.
      if (ended === "empty") {
        store.pushToast("info", translate("chats_view.dictation_nothing_heard"));
      } else if (ended === "failed") {
        store.pushToast("error", translate(dictationFailureKey(error)));
      }
    }
  }
}

/**
 * The text key for why a transcription failed. A reason this build does not
 * know gets the general sentence, never the reported value itself.
 */
function dictationFailureKey(reason: unknown): string {
  const known = (STT_FAILURE_REASONS as readonly string[]).includes(String(reason));
  return `dictation.failure.${known ? String(reason) : "unknown"}`;
}

/** End a dictation of this window whose result can no longer be trusted to arrive. */
export function failOpenDictation(): void {
  legacyDictation = false;
  clearDictationLevel();
  useEventStore.setState({ dictationCapture: "idle" });
  const store = useEventStore.getState();
  if (store.dictationPhase !== "idle") store.finishDictation("", "failed");
}
