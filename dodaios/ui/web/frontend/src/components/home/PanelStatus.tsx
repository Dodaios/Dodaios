import { activityPhrase } from "@/components/agentchat/activity/activityModel";
import { fill, useT } from "@/i18n";
import type { PetState } from "@/lib/petStates";
import type { Gesture } from "@/lib/presence";
import { cn } from "@/lib/utils";
import { useEventStore } from "@/store/events";
import { usePresenceBase, usePresenceShown, usePresenceStore } from "@/store/presence";

type Tone = "life" | "attention" | "quiet";

const DOT: Record<Tone, string> = {
  life: "bg-success",
  attention: "bg-warning",
  quiet: "",
};

/** What the panel's header shows: the line under the name and the pet's row beside it. */
export interface PanelNow {
  /** `data-state` of the line: idle, working, waiting, background, call, starting, offline. */
  state: string;
  tone: Tone;
  text: string;
  /** The animation row of the pet beside the name, read off the same state as the line. */
  pet: PetState;
  /** A gesture playing over that row, if any. */
  gesture: Gesture | null;
}

/**
 * What the assistant is doing right now: the line under its name and the
 * row its pet plays, from one reading so they never disagree.
 *
 * Both come from the presence store (fed once at the app's root by
 * `usePresenceDriver`): while its conversation is on stage the line follows
 * the running turn step by step, in the activity line's own words
 * ("Thinking", "Searching the project"), paced so it reads instead of
 * flickering, and the pet plays the matching row. A call and a card that
 * waits for the person come before both. When nothing happens the pet rests;
 * it sleeps while the app is offline, and a turn that ends plays success or
 * error once. Gestures (a greeting, a nod) play over the rest.
 */
export function usePanelNow(onCall: boolean): PanelNow {
  const t = useT();
  const voiceState = useEventStore((s) => s.voiceState);
  const step = usePresenceStore((s) => s.step);
  const backgroundCount = usePresenceStore((s) => s.backgroundCount);
  const base = usePresenceBase();
  const shown = usePresenceShown();
  const pet = shown.state;
  const gesture = shown.gesture;

  if (base.reason === "starting") return { state: "starting", tone: "quiet", text: t("sidebar.status_starting"), pet, gesture };
  if (base.reason === "offline") return { state: "offline", tone: "quiet", text: t("sidebar.status_offline"), pet, gesture };
  if (onCall) {
    const callLabel =
      voiceState === "connecting" ? t("voice_state.connecting")
      : voiceState === "listening" ? t("agentic_grid.voice_bubble.listening")
      : voiceState === "thinking" ? t("agentic_grid.voice_bubble.thinking")
      : voiceState === "speaking" ? t("agentic_grid.voice_bubble.speaking")
      : voiceState === "paused" ? t("agentic_grid.voice_bubble.paused")
      : t("sidebar.status_call");
    return { state: "call", tone: "life", text: callLabel, pet, gesture };
  }
  if (base.reason === "waiting") return { state: "waiting", tone: "attention", text: t("sidebar.status_waiting"), pet, gesture };
  if (base.reason === "working") {
    // Before the first step arrives the turn is thinking about its answer.
    return { state: "working", tone: "life", text: step ? activityPhrase(step, t) : t("sidebar.status_working"), pet, gesture };
  }
  if (base.reason === "background") {
    if (backgroundCount === 0) return { state: "working", tone: "life", text: t("sidebar.status_working"), pet, gesture };
    const text = backgroundCount === 1 ? t("sidebar.status_background_one") : fill(t("sidebar.status_background_many"), { count: backgroundCount });
    return { state: "background", tone: "life", text, pet, gesture };
  }
  return { state: "idle", tone: "quiet", text: t("sidebar.status_idle"), pet, gesture };
}

/** The line under the assistant's name; `usePanelNow` says what it reads. */
export function PanelStatus({ now }: { now: PanelNow }) {
  return (
    <span data-testid="assistant-panel-status" data-state={now.state} className="flex min-w-0 items-center gap-1.5 text-sm text-muted-foreground">
      {now.tone !== "quiet" && (
        <span aria-hidden className={cn("h-1.5 w-1.5 shrink-0 rounded-full", DOT[now.tone], now.tone === "life" && "motion-safe:animate-pulse")} />
      )}
      <span className="min-w-0 truncate">{now.text}</span>
    </span>
  );
}
