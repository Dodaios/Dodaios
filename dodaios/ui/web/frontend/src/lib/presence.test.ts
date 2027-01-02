import { describe, expect, it } from "vitest";

import {
  DEFAULT_EXPRESSIVENESS,
  EXPRESSIVENESS,
  GESTURE_FALLBACK,
  GESTURE_MS,
  GESTURES,
  MIN_GESTURE_GAP_MS,
  RESTING,
  asksQuestion,
  fidgetRange,
  gestureAllowed,
  isExpressiveness,
  isNight,
  resolveBase,
  rowForActivity,
  rowForVoice,
  shownFor,
  type PresenceSignals,
  type Transient,
} from "@/lib/presence";
import { PET_STATES } from "@/lib/petStates";

const NOW = 1_800_000_000_000;

function signals(patch: Partial<PresenceSignals> = {}): PresenceSignals {
  return { ...RESTING, ...patch };
}

function transient(patch: Partial<Transient> = {}): Transient {
  return { row: "success", gesture: "celebrate", key: 1, until: NOW + 1000, ...patch };
}

describe("rowForVoice", () => {
  it("mirrors the voice states the pet can show", () => {
    expect(rowForVoice("listening")).toBe("listening");
    expect(rowForVoice("thinking")).toBe("thinking");
    expect(rowForVoice("connecting")).toBe("working");
    expect(rowForVoice("speaking")).toBe("talking");
    expect(rowForVoice("error")).toBe("error");
    expect(rowForVoice("paused")).toBe("sleeping");
    expect(rowForVoice("idle")).toBe("idle");
  });
});

describe("rowForActivity", () => {
  it("thinks while thinking, talks while composing, searches while looking things up", () => {
    expect(rowForActivity(null)).toBe("idle");
    expect(rowForActivity("pending")).toBe("thinking");
    expect(rowForActivity("thinking")).toBe("thinking");
    expect(rowForActivity("composing")).toBe("talking");
    expect(rowForActivity("searching")).toBe("searching");
    expect(rowForActivity("reading")).toBe("searching");
    expect(rowForActivity("browsing")).toBe("searching");
    expect(rowForActivity("recalling")).toBe("searching");
    expect(rowForActivity("waiting")).toBe("listening");
  });

  it("works for every other family", () => {
    for (const family of ["writing", "running", "noting", "messaging", "delegating", "connecting", "setting_up", "working"] as const) {
      expect(rowForActivity(family)).toBe("working");
    }
  });
});

describe("resolveBase", () => {
  it("rests when nothing is happening", () => {
    expect(resolveBase(RESTING)).toEqual({ row: "idle", reason: "idle" });
  });

  it("sleeps while the backend is away, idles while it boots", () => {
    expect(resolveBase(signals({ connected: false }))).toEqual({ row: "sleeping", reason: "offline" });
    expect(resolveBase(signals({ connected: false, booting: true }))).toEqual({ row: "idle", reason: "starting" });
  });

  it("puts a call first, then a card waiting on the person", () => {
    const busy = signals({ onCall: true, voice: "speaking", needsPerson: true, activity: "searching", typing: true });
    expect(resolveBase(busy)).toEqual({ row: "talking", reason: "call" });
    const waiting = signals({ needsPerson: true, activity: "searching", typing: true, background: true });
    expect(resolveBase(waiting)).toEqual({ row: "listening", reason: "waiting" });
  });

  it("shows the running turn's step ahead of typing (AC-05)", () => {
    const working = signals({ activity: "searching", typing: true });
    expect(resolveBase(working)).toEqual({ row: "searching", reason: "working" });
    expect(resolveBase(signals({ activity: "pending", typing: true }))).toEqual({ row: "thinking", reason: "working" });
  });

  it("mirrors a voice state outside a call (the wake word perked up)", () => {
    expect(resolveBase(signals({ voice: "listening" }))).toEqual({ row: "listening", reason: "call" });
  });

  it("listens while the person types, then works in the background", () => {
    expect(resolveBase(signals({ typing: true }))).toEqual({ row: "listening", reason: "typing" });
    expect(resolveBase(signals({ background: true }))).toEqual({ row: "working", reason: "background" });
  });

  it("sleeps when the person is away or it is late, in that order", () => {
    expect(resolveBase(signals({ away: true, drowsy: true }))).toEqual({ row: "sleeping", reason: "away" });
    expect(resolveBase(signals({ drowsy: true }))).toEqual({ row: "sleeping", reason: "drowsy" });
    // Work still outranks rest.
    expect(resolveBase(signals({ drowsy: true, activity: "working" })).reason).toBe("working");
  });
});

describe("shownFor", () => {
  const base = { row: "idle" as const, reason: "idle" as const };

  it("shows a live transient over the base row", () => {
    expect(shownFor(base, transient(), NOW)).toEqual({ state: "success", gesture: "celebrate", key: 1 });
  });

  it("hands back to the base row once the transient expires", () => {
    expect(shownFor(base, transient({ until: NOW - 1 }), NOW)).toEqual({ state: "idle", gesture: null, key: 0 });
    expect(shownFor(base, null, NOW)).toEqual({ state: "idle", gesture: null, key: 0 });
  });

  it("never covers a call or a card waiting on the person", () => {
    for (const reason of ["call", "waiting"] as const) {
      expect(shownFor({ row: "talking", reason }, transient(), NOW).gesture).toBeNull();
    }
  });

  it("an idle variant only replaces an idle face", () => {
    const fidget = transient({ row: "idle", gesture: "fidget" });
    expect(shownFor({ row: "idle", reason: "idle" }, fidget, NOW).gesture).toBe("fidget");
    expect(shownFor({ row: "working", reason: "working" }, fidget, NOW).gesture).toBeNull();
  });
});

describe("expressiveness", () => {
  it("recognises only the three levels", () => {
    for (const level of EXPRESSIVENESS) expect(isExpressiveness(level)).toBe(true);
    expect(isExpressiveness("hyper")).toBe(false);
    expect(isExpressiveness(undefined)).toBe(false);
    expect(DEFAULT_EXPRESSIVENESS).toBe("normal");
  });

  it("calm keeps outcomes but drops the face's own initiative", () => {
    expect(gestureAllowed("celebrate", "calm")).toBe(true);
    expect(gestureAllowed("nod", "calm")).toBe(true);
    expect(gestureAllowed("concern", "calm")).toBe(true);
    for (const gesture of ["greet", "curious", "perk", "fidget"] as const) {
      expect(gestureAllowed(gesture, "calm")).toBe(false);
      expect(gestureAllowed(gesture, "normal")).toBe(true);
      expect(gestureAllowed(gesture, "lively")).toBe(true);
    }
  });

  it("paces idle variants by level, never at calm", () => {
    expect(fidgetRange("calm")).toBeNull();
    expect(fidgetRange("normal")).toEqual([25, 60]);
    expect(fidgetRange("lively")).toEqual([12, 30]);
  });
});

describe("gestures", () => {
  it("every gesture has a fallback row the pet can always play", () => {
    for (const gesture of GESTURES) {
      expect(PET_STATES).toContain(GESTURE_FALLBACK[gesture]);
      expect(GESTURE_MS[gesture]).toBeGreaterThan(0);
    }
  });

  it("keeps a minimum gap between any two gestures", () => {
    expect(MIN_GESTURE_GAP_MS).toBeGreaterThanOrEqual(1000);
  });
});

describe("small cues", () => {
  it("knows the late hours", () => {
    expect(isNight(new Date(2026, 0, 1, 23, 30))).toBe(true);
    expect(isNight(new Date(2026, 0, 1, 3, 0))).toBe(true);
    expect(isNight(new Date(2026, 0, 1, 12, 0))).toBe(false);
  });

  it("spots a question only at the end of the message", () => {
    expect(asksQuestion("can you check this?")).toBe(true);
    expect(asksQuestion("真的嗎？")).toBe(true);
    expect(asksQuestion("what time is it")).toBe(false);
    expect(asksQuestion("is it? really not")).toBe(false);
    expect(asksQuestion("   ")).toBe(false);
  });
});
