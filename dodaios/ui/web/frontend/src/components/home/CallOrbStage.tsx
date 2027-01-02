import { useEffect } from "react";
import { createPortal } from "react-dom";
import { Mic, MicOff, PhoneOff } from "lucide-react";

import { VoiceGlow } from "@/components/home/VoiceGlow";
import { LookSlot } from "@/components/looks/LookSlot";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import type { VoiceState } from "@/store/events";

/**
 * A running call shown as the assistant's look alone (opt-in orb-only mode).
 *
 * The window goes dark around the active look: no transcript, pet, or header.
 * Call state stays available to screen readers. Microphone mute and hang-up
 * appear on bottom-edge hover or keyboard focus, and Escape hangs up.
 */
export function CallOrbStage({
  state,
  status,
  label,
  active,
  busy,
  muted,
  live,
  onHangUp,
  onToggleMute,
}: {
  state: VoiceState;
  status: string;
  label: string;
  active: boolean;
  busy: boolean;
  muted: boolean;
  live: boolean;
  onHangUp: () => void;
  onToggleMute: () => void;
}) {
  const t = useT();
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && active && !busy) onHangUp();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active, busy, onHangUp]);

  return createPortal(
    <section
      data-testid="call-orb-stage"
      data-state={state}
      role="region"
      aria-label={label}
      className="fixed inset-0 z-[60] flex items-center justify-center bg-black"
    >
      <p className="sr-only" data-testid="call-status" aria-live="polite">
        {status}
      </p>
      <LookSlot state={state} className="h-[min(82vh,82vw)] w-[min(82vh,82vw)]">
        <VoiceGlow active={active} thinking={state === "thinking" || state === "connecting"} />
      </LookSlot>
      <div className="absolute inset-x-0 bottom-0 flex justify-center pb-8 pt-16 opacity-0 transition-opacity duration-200 hover:opacity-100 focus-within:opacity-100">
        <div className="flex items-center gap-3 rounded-full bg-zinc-900/80 px-3 py-2 backdrop-blur">
          <button
            type="button"
            onClick={onToggleMute}
            disabled={!live}
            aria-pressed={muted}
            data-testid="call-mute"
            aria-label={muted ? t("home.call.unmute") : t("home.call.mute")}
            className={cn(
              "inline-flex h-10 w-10 items-center justify-center rounded-full text-zinc-200 transition-colors hover:bg-white/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/60 disabled:opacity-40",
              muted && "bg-destructive/30 text-red-200 hover:bg-destructive/40",
            )}
          >
            {muted ? <MicOff className="h-4 w-4" aria-hidden /> : <Mic className="h-4 w-4" aria-hidden />}
          </button>
          <button
            type="button"
            onClick={onHangUp}
            disabled={busy || !live}
            data-testid="call-hang-up"
            aria-label={t("agentic_grid.voice_bubble.hang_up_title")}
            className="inline-flex h-10 w-10 items-center justify-center rounded-full bg-destructive/80 text-white transition-colors hover:bg-destructive focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/60 disabled:opacity-45"
          >
            <PhoneOff className="h-4 w-4" aria-hidden />
          </button>
        </div>
      </div>
    </section>,
    document.body,
  );
}
