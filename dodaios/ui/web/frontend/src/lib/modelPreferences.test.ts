import { describe, expect, it } from "vitest";

import { applyOrder, moveBeside, reorderShown } from "./modelPreferences";

describe("model order", () => {
  it("keeps the person's order and the ranking when they never changed it", () => {
    expect(applyOrder(["carbon", "neon", "opus"], undefined)).toEqual(["carbon", "neon", "opus"]);
    expect(applyOrder(["carbon", "neon", "opus"], ["opus", "carbon", "neon"])).toEqual(["opus", "carbon", "neon"]);
  });

  it("puts a new model beside its ranked neighbour, not at the end", () => {
    // A new top model comes first; one released behind Neon goes behind Neon.
    expect(applyOrder(["xenon", "carbon", "neon", "krypton", "opus"], ["opus", "neon", "carbon"]))
      .toEqual(["xenon", "opus", "neon", "krypton", "carbon"]);
  });

  it("forgets a model that is no longer offered", () => {
    expect(applyOrder(["neon", "opus"], ["gone", "opus", "neon"])).toEqual(["opus", "neon"]);
  });

  it("drops a model before or after another", () => {
    expect(moveBeside(["a", "b", "c"], "c", "a", "before")).toEqual(["c", "a", "b"]);
    expect(moveBeside(["a", "b", "c"], "a", "b", "after")).toEqual(["b", "a", "c"]);
    expect(moveBeside(["a", "b", "c"], "a", "a", "after")).toEqual(["a", "b", "c"]);
    expect(moveBeside(["a", "b"], "elsewhere", "a", "before")).toEqual(["a", "b"]);
  });

  it("moves starred models among themselves and leaves the filtered ones in place", () => {
    expect(reorderShown(["a", "b", "c", "d"], ["d", "b"])).toEqual(["a", "d", "c", "b"]);
    expect(reorderShown(["a", "b"], ["b", "unknown", "a"])).toEqual(["b", "a"]);
  });
});
