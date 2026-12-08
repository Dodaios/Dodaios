import { beginSpeechPlayback, spokenWordEnd, updateSpeechPlayback } from "./speechPlayback";

export type BrowserSpeechOutcome = "ended" | "error" | "unavailable" | "cancelled";

type BrowserSpeechHandlers = {
  onPlayback?: (active: boolean) => void;
  onStart?: () => void;
  onFinish: (outcome: BrowserSpeechOutcome) => void;
};

type SpeechSynthesisSurface = Pick<SpeechSynthesis, "cancel" | "speak">;

/** Keyless speech output for the headless/browser surface.
 *
 * The controller owns exactly one utterance. A new turn or barge-in invalidates
 * callbacks from the previous one, preventing a stale `onend` event from
 * acknowledging the wrong server turn.
 */
export class BrowserSpeechFallback {
  private generation = 0;
  private active = false;
  private finishCancelled: (() => void) | null = null;
  private observePlayback?: (active: boolean) => void;
  private playbackId: number | null = null;

  constructor(
    private readonly synthesis: SpeechSynthesisSurface | null =
      typeof window !== "undefined" && "speechSynthesis" in window
        ? window.speechSynthesis
        : null,
    private readonly createUtterance: ((text: string) => SpeechSynthesisUtterance) | null =
      typeof SpeechSynthesisUtterance === "function"
        ? (text) => new SpeechSynthesisUtterance(text)
        : null,
  ) {}

  /**
   * @param language BCP-47 tag resolved by the BACKEND's single turn-language
   *   resolver. Empty means "the backend did not say", and the engine's own
   *   default is then used — this layer must never invent one, because a
   *   second language decision here is exactly the per-layer re-derivation the
   *   output-language doctrine forbids.
   */
  speak(
    text: string,
    language: string,
    volume: number,
    handlers: BrowserSpeechHandlers,
  ): boolean {
    this.cancel();
    if (!this.synthesis || !this.createUtterance || !text.trim()) {
      handlers.onFinish("unavailable");
      return false;
    }

    const generation = ++this.generation;
    const utterance = this.createUtterance(text);
    const playbackId = beginSpeechPlayback(text);
    this.playbackId = playbackId;
    this.observePlayback = handlers.onPlayback;
    let settled = false;
    let playing = false;
    const finish = (outcome: BrowserSpeechOutcome) => {
      if (settled || generation !== this.generation) return;
      settled = true;
      this.active = false;
      this.observePlayback?.(false);
      this.observePlayback = undefined;
      this.finishCancelled = null;
      if (outcome === "ended" && utterance.volume > 0) {
        updateSpeechPlayback(playbackId, "ended", text.length);
      } else {
        updateSpeechPlayback(playbackId, "cancelled");
      }
      handlers.onFinish(outcome);
    };
    this.finishCancelled = () => finish("cancelled");
    if (language) utterance.lang = language;
    utterance.volume = Math.max(0, Math.min(1, Number.isFinite(volume) ? volume : 1));
    utterance.onstart = () => {
      if (settled || generation !== this.generation) return;
      playing = true;
      this.observePlayback?.(utterance.volume > 0);
      updateSpeechPlayback(playbackId, "playing");
      handlers.onStart?.();
    };
    // These boundaries come from the speech engine's playback, so changing
    // rate, pausing or waiting in its queue needs no timer or tempo estimate.
    utterance.onboundary = (event) => {
      if (!playing || settled || generation !== this.generation || utterance.volume <= 0) return;
      if (event.name !== "word") return;
      updateSpeechPlayback(playbackId, "playing", spokenWordEnd(text, event.charIndex));
    };
    utterance.onpause = () => {
      if (settled || generation !== this.generation) return;
      playing = false;
      this.observePlayback?.(false);
      updateSpeechPlayback(playbackId, "paused");
    };
    utterance.onresume = () => {
      if (settled || generation !== this.generation) return;
      playing = true;
      this.observePlayback?.(utterance.volume > 0);
      updateSpeechPlayback(playbackId, "playing");
    };
    utterance.onend = () => finish("ended");
    utterance.onerror = () => finish("error");
    try {
      this.active = true;
      this.synthesis.speak(utterance);
      return true;
    } catch {
      finish("error");
      return false;
    }
  }

  cancel(notify = false): void {
    const wasActive = this.active;
    if (notify) this.finishCancelled?.();
    this.observePlayback?.(false);
    this.observePlayback = undefined;
    this.finishCancelled = null;
    this.generation += 1;
    if (this.playbackId !== null) updateSpeechPlayback(this.playbackId, "cancelled");
    this.playbackId = null;
    if (!wasActive) return;
    this.active = false;
    try {
      this.synthesis?.cancel();
    } catch {
      // A browser may tear down its speech service during page navigation.
    }
  }
}
