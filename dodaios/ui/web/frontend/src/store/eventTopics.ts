/** Targeted topic-slot helpers for `useEventStore`.
 *
 * Subscribers select a single topic slot (`lastVoiceRuntimeEvent`, etc.)
 * instead of the 500-item `events` array so high-frequency events (terminal
 * output, streaming deltas) never re-render unrelated consumers.
 */

export interface EventItem {
  id: string;
  name: string;
  layer?: string;
  ts: number;
  trace_id?: string;
  payload?: unknown;
}

export interface EventTopicSlots {
  lastVoiceRuntimeEvent: EventItem | null;
  lastVoiceSessionEvent: EventItem | null;
  lastBrowserVoiceEvent: EventItem | null;
  lastAppshotTakenEvent: EventItem | null;
  lastSocietyTeamEvent: EventItem | null;
}

export const EMPTY_EVENT_TOPIC_SLOTS: EventTopicSlots = {
  lastVoiceRuntimeEvent: null,
  lastVoiceSessionEvent: null,
  lastBrowserVoiceEvent: null,
  lastAppshotTakenEvent: null,
  lastSocietyTeamEvent: null,
};

const VOICE_RUNTIME_EVENT_NAMES = new Set([
  "VoiceSessionStarted",
  "RealtimeSessionStarting",
  "RealtimeSessionReady",
  "VoiceSessionEnded",
]);

const VOICE_SESSION_EVENT_NAMES = new Set([
  "VoiceSessionStarted",
  "VoiceSessionEnded",
]);

/** Apply O(1) targeted topic-slot updates for one incoming event. */
export function applyEventTopicPatch<T extends Partial<EventTopicSlots>>(
  patch: T,
  event: EventItem,
): T {
  const name = event.name;
  if (VOICE_RUNTIME_EVENT_NAMES.has(name)) {
    patch.lastVoiceRuntimeEvent = event;
    if (VOICE_SESSION_EVENT_NAMES.has(name)) {
      patch.lastVoiceSessionEvent = event;
    }
  } else if (name === "BrowserVoiceRequested") {
    patch.lastBrowserVoiceEvent = event;
  } else if (name === "AppshotTaken") {
    patch.lastAppshotTakenEvent = event;
  } else if (name === "SocietyTeamChanged") {
    patch.lastSocietyTeamEvent = event;
  }
  return patch;
}

/** Derive all targeted topic slots from a full `events` array (newest-first). */
export function deriveEventTopicSlots(events: readonly EventItem[]): EventTopicSlots {
  return {
    lastVoiceRuntimeEvent: events.find((e) => VOICE_RUNTIME_EVENT_NAMES.has(e.name)) ?? null,
    lastVoiceSessionEvent: events.find((e) => VOICE_SESSION_EVENT_NAMES.has(e.name)) ?? null,
    lastBrowserVoiceEvent: events.find((e) => e.name === "BrowserVoiceRequested") ?? null,
    lastAppshotTakenEvent: events.find((e) => e.name === "AppshotTaken") ?? null,
    lastSocietyTeamEvent: events.find((e) => e.name === "SocietyTeamChanged") ?? null,
  };
}

/** True when a partial state update replaces `events` without specifying topic slots. */
export function needsTopicSlotSync(
  partial: unknown,
): partial is Partial<EventTopicSlots> & { events: EventItem[] } {
  if (!partial || typeof partial !== "object") return false;
  const obj = partial as Record<string, unknown>;
  return (
    Array.isArray(obj.events) &&
    !("lastVoiceRuntimeEvent" in obj) &&
    !("lastVoiceSessionEvent" in obj) &&
    !("lastBrowserVoiceEvent" in obj) &&
    !("lastAppshotTakenEvent" in obj) &&
    !("lastSocietyTeamEvent" in obj)
  );
}
