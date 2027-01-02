import { useEffect, useMemo, useRef } from "react";

import { activityOf } from "@/components/agentchat/activity/activityModel";
import { usePacedActivity } from "@/components/agentchat/activity/usePacedActivity";
import type { TimelineItem, TurnStatus } from "@/components/agentchat/reduce";
import { isVoiceActive } from "@/components/agentic/useVoiceCall";
import { assistantNow, type AssistantNow } from "@/components/home/assistantNow";
import { useLeadConversation } from "@/components/home/leadConversation";
import { useVoiceReadiness } from "@/hooks/useVoiceReadiness";
import { usePets } from "@/hooks/usePets";
import { asksQuestion, fidgetRange, isExpressiveness, isNight } from "@/lib/presence";
import { useAgentChatStore } from "@/store/agentChat";
import { useEventStore } from "@/store/events";
import { usePresenceStore } from "@/store/presence";

const IDLE: AssistantNow = { kind: "idle" };

/** Typing counts as typing until this long after the last keystroke (FR-05). */
export const TYPING_HOLD_MS = 1500;
/** No input for this long, with the window hidden or unfocused, is away (FR-14). */
export const AWAY_MS = 10 * 60_000;
/** Late at night, no input for this long lets the face doze (FR-15). */
export const DROWSY_MS = 5 * 60_000;
/** A return after at least this long away is greeted. */
export const GREET_AFTER_MS = 2 * 60 * 60_000;
/** How often the away and night checks run. */
const REST_CHECK_MS = 30_000;

/** The newest turn of the chat on stage, as far as its outcome goes. */
function latestTurn(items: readonly TimelineItem[]): { id: string; status: TurnStatus } | null {
  for (let i = items.length - 1; i >= 0; i--) {
    const item = items[i];
    if (item.type === "turn") return { id: item.id, status: item.status };
  }
  return null;
}

/** The newest message the person wrote in the chat on stage. */
function latestUserMessage(items: readonly TimelineItem[]): { id: string; text: string } | null {
  for (let i = items.length - 1; i >= 0; i--) {
    const item = items[i];
    if (item.type === "user") return item.origin ? null : { id: item.id, text: item.text };
  }
  return null;
}

function windowHidden(): boolean {
  return typeof document !== "undefined" && document.visibilityState === "hidden";
}

/**
 * Feeds the presence store from everything the window knows: the voice, the
 * assistant's own conversation, the person typing, coming and going. Mounted
 * once at the app's root; every reactive face reads the store
 * (docs/features/assistant-presence/spec.md).
 */
export function usePresenceDriver(): void {
  const lead = useLeadConversation();
  const leadId = lead.id;
  const { connected, bootWarming } = useVoiceReadiness();
  const voice = useEventStore((s) => s.voiceState) ?? "idle";
  const onStage = useAgentChatStore((s) => leadId === null || s.activeSessionId === leadId);
  const items = useAgentChatStore((s) => s.timeline.items);
  const listedRunning = useAgentChatStore(
    (s) => leadId !== null && s.sessions.some((row) => row.session_id === leadId && row.running === true),
  );
  const now = useMemo(() => (onStage ? assistantNow(items) : IDLE), [onStage, items]);
  const step = usePacedActivity(useMemo(() => (now.kind === "working" ? activityOf(now.turn) : null), [now]));
  const store = usePresenceStore;

  // The lasting signals: one write per change, nothing when they hold.
  const onCall = isVoiceActive(voice) || voice === "connecting";
  const activity = now.kind === "working" ? (step ? step.family : "pending") : null;
  const background = now.kind === "background" || (!onStage && listedRunning);
  useEffect(() => {
    store.getState().setSignals({
      connected,
      booting: bootWarming,
      voice,
      onCall,
      needsPerson: now.kind === "waiting",
      activity,
      background,
    });
  }, [store, connected, bootWarming, voice, onCall, now.kind, activity, background]);
  useEffect(() => {
    store.getState().setStep(step, now.kind === "background" ? now.count : 0);
  }, [store, step, now]);

  // A turn the person watched end plays its outcome once; one that ended
  // while the window was hidden owes a single nod for the return (FR-10, FR-11).
  const latest = onStage ? latestTurn(items) : null;
  const seenTurn = useRef<{ id: string; status: TurnStatus | null }>({ id: latest?.id ?? "", status: latest?.status ?? null });
  useEffect(() => {
    const before = seenTurn.current;
    const id = latest?.id ?? "";
    const status = latest?.status ?? null;
    seenTurn.current = { id, status };
    if (!id || before.id !== id || before.status !== "running") return;
    const outcome = status === "done" ? "success" : status === "error" ? "error" : null;
    if (!outcome) return;
    if (windowHidden()) {
      if (outcome === "success") store.getState().oweNod();
      return;
    }
    store.getState().outcome(outcome);
  }, [store, latest?.id, latest?.status]);

  // A question from the person makes the face curious, once per message.
  const asked = onStage ? latestUserMessage(items) : null;
  const seenAsk = useRef(asked?.id ?? "");
  useEffect(() => {
    const id = asked?.id ?? "";
    if (!id || id === seenAsk.current) return;
    seenAsk.current = id;
    if (asked && asksQuestion(asked.text)) store.getState().play("curious");
  }, [store, asked?.id, asked?.text, asked]);

  usePersonSignals();
  useFidgets();
  useExpressiveness();
}

/** The saved `[ui] pet_expressiveness` becomes the store's level (FR-16). */
function useExpressiveness(): void {
  const { data } = usePets();
  const level = data?.expressiveness;
  useEffect(() => {
    if (isExpressiveness(level)) usePresenceStore.getState().setLevel(level);
  }, [level]);
}

/** Typing, coming back, being away, and the late hours (FR-05, FR-14, FR-15). */
function usePersonSignals(): void {
  const connected = useEventStore((s) => s.connected);
  useEffect(() => {
    if (typeof window === "undefined") return;
    const store = usePresenceStore;
    let lastInput = Date.now();
    let typingTimer: ReturnType<typeof setTimeout> | null = null;

    const evaluate = () => {
      const now = Date.now();
      const idleFor = now - lastInput;
      const unattended = windowHidden() || !document.hasFocus();
      store.getState().setSignals({
        away: unattended && idleFor >= AWAY_MS,
        drowsy: isNight(new Date(now)) && idleFor >= DROWSY_MS,
      });
    };

    const returned = () => {
      const now = Date.now();
      const absent = now - lastInput;
      lastInput = now;
      const wasResting = store.getState().signals.away;
      evaluate();
      if (wasResting && absent >= GREET_AFTER_MS) store.getState().play("greet", now);
      store.getState().settleNod(now);
    };

    const onActivity = () => {
      const now = Date.now();
      if (store.getState().signals.away || store.getState().signals.drowsy) {
        returned();
        return;
      }
      lastInput = now;
    };

    const onInput = (event: Event) => {
      onActivity();
      const target = event.target;
      if (!(target instanceof Element) || !target.closest('[data-testid="agent-composer"]')) return;
      const value = (target as HTMLTextAreaElement).value;
      store.getState().setSignals({ typing: typeof value === "string" ? value.trim().length > 0 : true });
      if (typingTimer) clearTimeout(typingTimer);
      typingTimer = setTimeout(() => {
        typingTimer = null;
        store.getState().setSignals({ typing: false });
      }, TYPING_HOLD_MS);
    };

    const onVisibility = () => {
      if (!windowHidden()) returned();
      else evaluate();
    };

    window.addEventListener("pointerdown", onActivity, { passive: true });
    window.addEventListener("keydown", onActivity, { passive: true });
    window.addEventListener("wheel", onActivity, { passive: true });
    window.addEventListener("focus", onVisibility);
    document.addEventListener("input", onInput, true);
    document.addEventListener("visibilitychange", onVisibility);
    const timer = window.setInterval(evaluate, REST_CHECK_MS);
    return () => {
      window.removeEventListener("pointerdown", onActivity);
      window.removeEventListener("keydown", onActivity);
      window.removeEventListener("wheel", onActivity);
      window.removeEventListener("focus", onVisibility);
      document.removeEventListener("input", onInput, true);
      document.removeEventListener("visibilitychange", onVisibility);
      window.clearInterval(timer);
      if (typingTimer) clearTimeout(typingTimer);
    };
  }, []);

  // Opening the app greets the person once per greeting cooldown (FR-09) —
  // only when the window is actually in front of them.
  useEffect(() => {
    if (connected && !windowHidden() && document.hasFocus()) usePresenceStore.getState().play("greet");
  }, [connected]);
}

/**
 * Now and then an idle face plays one of the pet's idle variants (FR-13);
 * never while anything else shows, while the window is hidden, or at `calm`.
 */
function useFidgets(): void {
  const level = usePresenceStore((s) => s.level);
  useEffect(() => {
    const range = fidgetRange(level);
    if (!range || typeof window === "undefined") return;
    let timer: ReturnType<typeof setTimeout>;
    const schedule = () => {
      const [low, high] = range;
      const delay = (low + Math.random() * (high - low)) * 1000;
      timer = setTimeout(() => {
        const state = usePresenceStore.getState();
        if (!windowHidden() && state.transient === null) state.play("fidget");
        schedule();
      }, delay);
    };
    schedule();
    return () => clearTimeout(timer);
  }, [level]);
}
