import { useCallback, useEffect, useId, useRef, useState } from "react";

import { getWSClient } from "@/hooks/useWebSocket";
import { translate } from "@/i18n";
import { robustCopy } from "@/lib/clipboard";
import { clearDictationLevel } from "@/lib/dictationLevel";
import { useEventStore } from "@/store/events";

/**
 * Live streaming microphone dictation into a composer's text box.
 *
 * ## Instant streaming & clean rollback
 *
 * Pressing the microphone makes this composer the owner and enters `recording`
 * immediately. The pre-dictation text in the box is snapshotted once so that:
 *
 * - As the user speaks, live `DictationTranscript(is_final=false)` updates
 *   stream committed + interim words straight into the input field without
 *   waiting for Stop.
 * - Pressing Cancel (`×` or Escape) sends `mode: "cancel"` to discard the
 *   backend recording (closing the Dodaios Bar in sync) and restores the exact
 *   pre-dictation text.
 * - Pressing Stop commits the final polished transcript over the live span
 *   (never duplicating words) while preserving any text that existed before
 *   dictation started.
 * - Pressing Send while recording or finishing queues a send (`stopAndSend`)
 *   that waits for the final transcript before dispatching.
 */

type Setter = (next: string | ((current: string) => string)) => void;

/** `text` after what the box holds, with a space between the two when one is needed. */
function appended(current: string, text: string): string {
  if (!text) return current;
  return current + (current && !/\s$/.test(current) ? " " : "") + text;
}

function joinLive(committed: string, interim: string): string {
  const c = committed.trim();
  const i = interim.trim();
  if (c && i) return `${c} ${i}`;
  return c || i;
}

/** Ask the backend to start, stop, or cancel the one dictation. */
export function sendDictate(mode: "start" | "stop" | "cancel"): boolean {
  const client = getWSClient();
  return !!client && client.send({ type: "command", action: "stt_dictate", payload: { mode } }) !== false;
}

export function useComposerDictation(setValue: Setter, onSend?: () => void) {
  const id = useId();
  const dictating = useEventStore(
    (s) => s.dictationOwner === id && s.dictationPhase === "recording",
  );
  const finishing = useEventStore(
    (s) => s.dictationOwner === id && s.dictationPhase === "transcribing",
  );
  const heldElsewhere = useEventStore(
    (s) => s.dictationOwner !== id &&
      ((s.dictationPhase ?? "idle") !== "idle" || (s.dictationCapture ?? "idle") !== "idle"),
  );
  const liveCommitted = useEventStore((s) =>
    s.dictationOwner === id && s.dictationPhase === "recording"
      ? (s.dictationLive?.committed ?? "")
      : "",
  );
  const liveInterim = useEventStore((s) =>
    s.dictationOwner === id && s.dictationPhase === "recording"
      ? (s.dictationLive?.interim ?? "")
      : "",
  );
  // Read with care for a store that carries no dictation state at all: a
  // composer is also mounted where the store is a stand-in.
  const resultSeq = useEventStore((s) => s.dictationResult?.seq ?? 0);
  const [sendQueued, setSendQueued] = useState(false);
  const sendQueuedRef = useRef(false);
  const lastResultSeqRef = useRef(resultSeq);
  const setValueRef = useRef(setValue);
  setValueRef.current = setValue;
  const onSendRef = useRef(onSend);
  onSendRef.current = onSend;

  // Snapshot of the composer text before this dictation started, plus whether
  // live streaming has already written into the box so final delivery replaces
  // the live span instead of appending a second copy.
  const baseTextRef = useRef<string | null>(null);
  const liveWrittenRef = useRef(false);
  const shownWordsRef = useRef<string[]>([]);
  const revealTimerRef = useRef<number | null>(null);

  const clearRevealTimer = useCallback(() => {
    if (revealTimerRef.current !== null) {
      window.clearInterval(revealTimerRef.current);
      revealTimerRef.current = null;
    }
  }, []);

  const landedRef = useRef(false);
  const holdsTextRef = useRef(false);
  const [settle, setSettle] = useState<{
    seq: number;
    text: string;
    send: "landed" | "holds_text" | null;
  } | null>(null);

  // Stream live words smoothly into the composer as the user speaks, revealing
  // newly arrived words on a steady 32ms cadence so chunks glide in instead of
  // jumping abruptly.
  useEffect(() => {
    if (!dictating) {
      clearRevealTimer();
      shownWordsRef.current = [];
      return;
    }
    const liveFull = joinLive(liveCommitted, liveInterim);
    if (!liveFull) return;
    const targetWords = liveFull.split(/\s+/).filter(Boolean);
    const applyWords = (words: string[]) => {
      const text = words.join(" ");
      setValueRef.current((current) => {
        if (baseTextRef.current === null) {
          baseTextRef.current = current;
        }
        liveWrittenRef.current = true;
        return appended(baseTextRef.current, text);
      });
    };

    clearRevealTimer();
    const currentShown = shownWordsRef.current;
    // Find common prefix length with already-shown words so we never jump back.
    let same = 0;
    while (
      same < currentShown.length &&
      same < targetWords.length &&
      currentShown[same] === targetWords[same]
    ) {
      same += 1;
    }

    // If only 0-1 new words (or first word), paint immediately for zero latency.
    if (targetWords.length - same <= 1) {
      shownWordsRef.current = targetWords;
      applyWords(targetWords);
      return;
    }

    // Paint the next word immediately, then glide the remaining words in at 32ms/word.
    let cursor = Math.min(targetWords.length, same + 1);
    shownWordsRef.current = targetWords.slice(0, cursor);
    applyWords(shownWordsRef.current);

    revealTimerRef.current = window.setInterval(() => {
      cursor += 1;
      if (cursor >= targetWords.length) {
        shownWordsRef.current = targetWords;
        applyWords(targetWords);
        clearRevealTimer();
        return;
      }
      shownWordsRef.current = targetWords.slice(0, cursor);
      applyWords(shownWordsRef.current);
    }, 32);

    return clearRevealTimer;
  }, [dictating, liveCommitted, liveInterim, clearRevealTimer]);

  useEffect(() => {
    if (resultSeq === lastResultSeqRef.current) return;
    lastResultSeqRef.current = resultSeq;
    const result = useEventStore.getState().dictationResult;
    if (result.owner !== null && result.owner !== id) return; // another composer's dictation

    landedRef.current = false;
    holdsTextRef.current = false;
    const hadBase = baseTextRef.current;
    const hadLive = liveWrittenRef.current;
    baseTextRef.current = null;
    liveWrittenRef.current = false;

    if (result.text) {
      setValueRef.current((current) => {
        landedRef.current = true;
        const base = hadLive && hadBase !== null ? hadBase : current;
        return appended(base, result.text);
      });
    } else if (
      result.owner === id &&
      hadLive &&
      hadBase !== null &&
      (result.outcome === "cancelled" || result.outcome === "empty")
    ) {
      // Cancelled (e.g. via Dodaios Bar X) or nothing heard: roll back any
      // provisional words and restore the exact pre-dictation text.
      setValueRef.current(hadBase);
    }

    const queued = result.owner === id && sendQueuedRef.current;
    if (queued) {
      sendQueuedRef.current = false;
      setSendQueued(false);
    }
    if (queued && result.outcome !== "text" && result.outcome !== "empty") {
      useEventStore
        .getState()
        .pushToast("error", translate("chats_view.dictation_failed_not_sent"));
      return;
    }
    if (queued && result.outcome === "empty") {
      setValueRef.current((current) => {
        holdsTextRef.current = current.trim().length > 0;
        return current;
      });
    }
    if (!queued && !(result.owner === id && result.text)) return;
    setSettle({
      seq: result.seq,
      text: result.owner === id ? result.text : "",
      send: !queued ? null : result.outcome === "text" ? "landed" : "holds_text",
    });
  }, [resultSeq, id]);

  useEffect(() => {
    if (settle === null) return;
    setSettle(null);
    if (settle.text && !landedRef.current) {
      void robustCopy(settle.text);
      useEventStore
        .getState()
        .pushToast("info", translate("chats_view.dictation_copied_not_inserted"));
      return;
    }
    if (settle.send === "landed" && landedRef.current) onSendRef.current?.();
    else if (settle.send === "holds_text" && holdsTextRef.current) onSendRef.current?.();
  }, [settle]);

  const awaitingText = dictating || finishing;
  useEffect(() => {
    if (awaitingText || !sendQueuedRef.current) return;
    sendQueuedRef.current = false;
    setSendQueued(false);
  }, [awaitingText]);

  // A composer that unmounts while recording closes the microphone cleanly.
  const startedRef = useRef(false);
  useEffect(
    () => () => {
      if (!startedRef.current) return;
      const store = useEventStore.getState();
      if (store.dictationOwner === id && store.dictationPhase === "recording") {
        sendDictate("stop");
        store.resetDictation();
      }
    },
    [id],
  );

  const start = useCallback(() => {
    const store = useEventStore.getState();
    if (store.dictationPhase !== "idle" || (store.dictationCapture ?? "idle") !== "idle") return;
    if (!sendDictate("start")) {
      store.pushToast("error", translate("dictation.failure.unavailable"));
      return;
    }
    startedRef.current = true;
    liveWrittenRef.current = false;
    baseTextRef.current = null;
    clearDictationLevel();
    store.beginDictation(id);
  }, [id]);

  const stop = useCallback(() => {
    const store = useEventStore.getState();
    if (store.dictationOwner !== id || store.dictationPhase !== "recording") return;
    sendDictate("stop");
    store.markDictationTranscribing();
  }, [id]);

  const cancel = useCallback(() => {
    const store = useEventStore.getState();
    if (store.dictationOwner !== id || store.dictationPhase === "idle") return;
    const restore = baseTextRef.current;
    const hadLive = liveWrittenRef.current;
    baseTextRef.current = null;
    liveWrittenRef.current = false;
    sendQueuedRef.current = false;
    setSendQueued(false);
    clearDictationLevel();
    sendDictate("cancel");
    store.resetDictation();
    if (hadLive && restore !== null) {
      setValueRef.current(restore);
    }
  }, [id]);

  const toggle = useCallback(() => {
    const store = useEventStore.getState();
    if (store.dictationPhase === "idle") start();
    else if (store.dictationOwner === id && store.dictationPhase === "recording") stop();
  }, [id, start, stop]);

  const stopAndSend = useCallback(() => {
    if (sendQueuedRef.current) return;
    const store = useEventStore.getState();
    if (store.dictationOwner !== id || store.dictationPhase === "idle") return;
    sendQueuedRef.current = true;
    setSendQueued(true);
    if (store.dictationPhase === "recording") stop();
  }, [id, stop]);

  return {
    /** This composer's microphone is recording. */
    dictating,
    /** This composer's recording is being transcribed. */
    finishing,
    /** Recording or transcribing: Send waits for the result. */
    awaitingText,
    /** The microphone button cannot start a dictation right now. */
    micHeld: heldElsewhere || finishing,
    /** Send was pressed while the text was on its way; it goes out with the result. */
    sendQueued,
    /** Stable words already agreed upon while speaking. */
    liveCommitted,
    /** Provisional trailing words currently being spoken. */
    liveInterim,
    start,
    stop,
    cancel,
    toggle,
    stopAndSend,
  };
}
