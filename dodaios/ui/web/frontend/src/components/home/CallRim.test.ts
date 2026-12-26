import { describe, expect, it } from "vitest";

import { callRimMode, meterDash, meterTips, rimPath, shapeCallLevel } from "@/components/home/CallRim";

describe("the call rim's arithmetic", () => {
  it("names the rim's mode for every call state", () => {
    expect(callRimMode("connecting", false)).toBe("connecting");
    expect(callRimMode("listening", false)).toBe("listening");
    expect(callRimMode("thinking", false)).toBe("thinking");
    expect(callRimMode("speaking", false)).toBe("speaking");
    expect(callRimMode("idle", false)).toBe("off");
    expect(callRimMode("paused", false)).toBe("off");
    expect(callRimMode("error", false)).toBe("off");
    // A closed microphone matters while it is the person's turn; otherwise the rim is about the assistant.
    expect(callRimMode("listening", true)).toBe("muted");
    expect(callRimMode("thinking", true)).toBe("thinking");
    expect(callRimMode("speaking", true)).toBe("speaking");
    expect(callRimMode("connecting", true)).toBe("connecting");
  });

  it("draws the level almost as it comes, so quiet and loud stay far apart", () => {
    expect(shapeCallLevel(0)).toBe(0);
    expect(shapeCallLevel(0.03)).toBe(0);
    expect(shapeCallLevel(Number.NaN)).toBe(0);
    expect(shapeCallLevel(1)).toBe(1);
    expect(shapeCallLevel(2)).toBe(1);
    const quiet = shapeCallLevel(0.3);
    const normal = shapeCallLevel(0.55);
    const loud = shapeCallLevel(0.85);
    // A quiet voice stays on the top edge of a wide card, a loud one comes round the sides.
    expect(quiet).toBeGreaterThan(0.15);
    expect(quiet).toBeLessThan(0.33);
    expect(normal).toBeGreaterThan(0.4);
    expect(normal).toBeLessThan(0.6);
    expect(loud).toBeGreaterThan(0.75);
  });

  it("starts the rim in the middle of the top edge and closes it round the card", () => {
    const d = rimPath(600, 240, 15, 1.25);
    expect(d.startsWith("M 300 1.25 H 585 A 13.75 13.75 0 0 1 598.75 15 V 225 ")).toBe(true);
    expect(d.endsWith(" A 13.75 13.75 0 0 1 15 1.25 Z")).toBe(true);
    // A card smaller than its corners still gets a path.
    expect(rimPath(10, 10, 15, 1.25)).not.toContain("NaN");
    expect(rimPath(0, 0, 15, 1.25)).not.toContain("NaN");
  });

  it("lights the same part of both halves of the rim, from the top", () => {
    expect(meterDash(0)).toBe("0 100 0 0");
    expect(meterDash(0.5)).toBe("25 50 25 0");
    expect(meterDash(1)).toBe("50 0 50 0");
    expect(meterDash(3)).toBe("50 0 50 0");
    expect(meterDash(-1)).toBe("0 100 0 0");
    // Every pattern is one round of the rim.
    for (const level of [0, 0.07, 0.31, 0.5, 0.92, 1]) {
      const sum = meterDash(level).split(" ").map(Number).reduce((a, b) => a + b, 0);
      expect(sum).toBeCloseTo(100, 5);
    }
  });

  it("puts the bright tips at the two ends of the meter", () => {
    // Half the rim's half lit: the ends stand at 25 and 75; a tip of 1 is the last unit before each.
    expect(meterTips(0.5, 1)).toEqual({ dash: "1 50 1 48", offset: "-24" });
    // A meter shorter than a tip is all tip.
    expect(meterTips(0.01, 1)).toEqual({ dash: "0.5 99 0.5 0", offset: "0" });
    for (const level of [0, 0.02, 0.4, 1]) {
      const sum = meterTips(level, 1).dash.split(" ").map(Number).reduce((a, b) => a + b, 0);
      expect(sum).toBeCloseTo(100, 5);
    }
  });
});
