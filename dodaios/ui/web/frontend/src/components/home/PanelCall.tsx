import { useEffect, useState, type ComponentProps } from "react";
import { ChevronDown, Mic, MicOff, Phone } from "lucide-react";

import { PetMark } from "@/components/pets/PetMark";
import { useT } from "@/i18n";
import { useEventStore } from "@/store/events";
import { useHomeStore } from "@/store/home";
import { useCallMute } from "./useCallMute";

import { callClock } from "@/lib/callClock";

const BUTTON = "inline-flex h-10 flex-1 items-center justify-center rounded-full transition-colors disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

export function PanelCall({ name, pet, call }: {
  name: string;
  pet: ComponentProps<typeof PetMark>["state"];
  call: { live: boolean; busy: boolean; exit: () => void };
}) {
  const t = useT();
  const state = useEventStore((s) => s.voiceState);
  const start = useHomeStore((s) => s.callStartedMs);
  const notice = useHomeStore((s) => s.callNotice);
  const { muted, toggleMute } = useCallMute(call.live);
  const [now, setNow] = useState(Date.now);
  const [details, setDetails] = useState(false);
  useEffect(() => {
    if (!start) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [start]);
  const connecting = !call.live || state === "connecting";
  return (
    <section className="panel-call rounded-xl bg-card px-1 py-1" data-details={details}
      aria-label={t("home.call.label").replace("{name}", name)}>
      <button type="button" onClick={() => setDetails(!details)} aria-expanded={details}
        aria-label={t("home.call.details")} title={t("home.call.details")}
        className="flex w-full items-center gap-3 rounded-lg text-left focus-visible:ring-2 focus-visible:ring-ring">
        <PetMark size={64} state={pet} className="shrink-0" />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-lg font-semibold text-foreground-strong">{name}</span>
          <span className="block text-sm tabular-nums text-muted-foreground" data-testid="panel-call-time">
            {connecting ? t("voice_state.connecting") : callClock(start ? (now - start) / 1000 : 0)}
          </span>
        </span>
        <ChevronDown aria-hidden className="h-4 w-4 text-muted-foreground" />
      </button>
      {notice && <p role="status" className="mt-2 text-xs text-muted-foreground">{notice.message}</p>}
      <div className="mt-3 flex gap-2">
        <button type="button" className={BUTTON + " bg-secondary text-foreground hover:bg-muted"}
          aria-label={t(muted ? "home.call.unmute" : "home.call.mute")} aria-pressed={muted}
          disabled={connecting} onClick={toggleMute}>
          {muted ? <MicOff size={18} aria-hidden /> : <Mic size={18} aria-hidden />}
        </button>
        <button type="button" data-testid="assistant-panel-call"
          className={BUTTON + " bg-destructive text-destructive-foreground hover:bg-destructive/85"}
          aria-label={t("agentic_grid.voice_bubble.hang_up")} disabled={connecting || call.busy} onClick={call.exit}>
          <Phone className="-rotate-[135deg] fill-current" size={18} aria-hidden />
        </button>
      </div>
    </section>
  );
}
