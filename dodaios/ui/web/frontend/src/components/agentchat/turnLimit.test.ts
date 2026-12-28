import { describe, expect, it } from "vitest";
import { afterLimit, limitOfTurn, resumeOfTurn } from "./turnLimit";

describe("limitOfTurn", () => {
  it("converts reset seconds to epoch milliseconds", () => {
    expect(limitOfTurn({ usage_limit: { resets_at: 1700000000 } })).toEqual({ limitResetsAt: 1700000000000 });
  });

  it("ignores absent limits and invalid reset times", () => {
    expect(limitOfTurn({})).toStrictEqual({});
    for (const resets_at of [0, -5, "1700000000", null]) {
      expect(limitOfTurn({ usage_limit: { resets_at } })).toStrictEqual({});
    }
  });
});

describe("resumeOfTurn", () => {
  const at_ms = 1700000030000;

  it("keeps the scheduled time in milliseconds only while waiting", () => {
    expect(resumeOfTurn({ state: "scheduled", at_ms })).toStrictEqual({ resumesAt: at_ms, resumed: false });
    expect(resumeOfTurn({ state: "started", at_ms })).toStrictEqual({ resumesAt: undefined, resumed: true });
    expect(resumeOfTurn({ state: "cancelled", at_ms })).toStrictEqual({ resumesAt: undefined, resumed: false });
  });

  it("does not schedule a wait for an invalid timestamp", () => {
    for (const at_ms of [0, -1, "1700000030000", undefined]) {
      expect(resumeOfTurn({ state: "scheduled", at_ms })).toStrictEqual({ resumesAt: undefined, resumed: false });
    }
  });
});

describe("afterLimit", () => {
  const resumed = { type: "turn", resumed: true };
  const user = { type: "user" };

  it("ignores status updates between a resumed turn and its continuation", () => {
    expect(afterLimit([user, resumed])).toEqual({ afterLimit: true });
    expect(afterLimit([resumed, { type: "status" }])).toEqual({ afterLimit: true });
  });

  it("does not label unrelated background work after a user message or a newer turn", () => {
    expect(afterLimit([])).toStrictEqual({});
    expect(afterLimit([resumed, user])).toStrictEqual({});
    expect(afterLimit([resumed, { type: "turn", resumed: false }])).toStrictEqual({});
  });
});
