import { useCallback, useEffect, useRef, useState } from "react";

import { SPEAKER_MUTE_EVENT } from "@/lib/speakerMute";
import { fetchSpeakerMute, toggleSpeakerMute } from "@/lib/voiceApi";
import { useEventStore } from "@/store/events";

/**
 * The running call's speaker mute switch (GET/POST /api/settings/speaker-mute).
 * Mirrors the authoritative backend state and stays in sync with speaker mute
 * changes made from any other surface via `SPEAKER_MUTE_EVENT`.
 */
export function useCallSpeaker(live: boolean): { muted: boolean; toggleSpeaker: () => void } {
  const pushToast = useEventStore((s) => s.pushToast);
  const [muted, setMuted] = useState(false);
  const revisionRef = useRef(0);
  const pendingRef = useRef<Promise<void>>(Promise.resolve());

  useEffect(() => {
    if (!live) return;
    let alive = true;
    fetchSpeakerMute()
      .then((state) => {
        if (!alive || typeof state?.muted !== "boolean") return;
        const rev = typeof state.revision === "number" ? state.revision : 0;
        if (rev < revisionRef.current) return;
        revisionRef.current = rev;
        setMuted(state.muted);
      })
      .catch(() => {
        // Unknown speaker state — keep audible; an explicit click surfaces real errors.
      });
    return () => {
      alive = false;
    };
  }, [live]);

  useEffect(() => {
    if (!live) return;
    const onMuteChanged = (event: Event) => {
      const detail = (event as CustomEvent<{ muted?: unknown; revision?: number }>).detail;
      if (typeof detail?.muted !== "boolean") return;
      if (typeof detail.revision === "number") {
        if (detail.revision < revisionRef.current) return;
        revisionRef.current = detail.revision;
      }
      setMuted(detail.muted);
    };
    window.addEventListener(SPEAKER_MUTE_EVENT, onMuteChanged);
    return () => window.removeEventListener(SPEAKER_MUTE_EVENT, onMuteChanged);
  }, [live]);

  const toggleSpeaker = useCallback(() => {
    pendingRef.current = pendingRef.current.then(async () => {
      try {
        const state = await toggleSpeakerMute();
        if (typeof state?.muted !== "boolean") return;
        const rev = typeof state.revision === "number" ? state.revision : 0;
        if (rev < revisionRef.current) return;
        revisionRef.current = rev;
        setMuted(state.muted);
      } catch (error) {
        pushToast("error", (error as Error).message);
      }
    });
  }, [pushToast]);

  return { muted, toggleSpeaker };
}
