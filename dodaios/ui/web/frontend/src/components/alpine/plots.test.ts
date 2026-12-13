import { afterEach, describe, expect, it } from "vitest";
import { commissionSite, placeProject, readPlacements } from "./plots";

afterEach(() => localStorage.removeItem("dodaios.alpine.placements.v1"));

describe("alpine project sites", () => {
  const first = { plotId: "summit-0", projectId: "project-a", name: "First", builtAt: 123 };
  it("restores the same site, and a repeated action cannot displace another project", async () => {
    await placeProject(first);
    await placeProject({ ...first, projectId: "project-b" });
    await placeProject({ ...first, plotId: "harbor-0" });
    expect(readPlacements()).toEqual([first]);
  });
  it("drops malformed saved sites before opening the world", () => {
    localStorage.setItem("dodaios.alpine.placements.v1", JSON.stringify([null, first, first, { ...first, plotId: "lake" }]));
    expect(readPlacements()).toEqual([first]);
  });
  it("keeps the original deliverable tied to its placed project across later orders and reopen", async () => {
    await placeProject(first);
    const milestone = { sessionId: "thread-a", outputId: "revision-1" };
    await commissionSite(first.plotId, "another-project", milestone);
    expect(readPlacements()).toEqual([first]);
    await commissionSite(first.plotId, first.projectId, milestone);
    await commissionSite(first.plotId, first.projectId, { ...milestone, outputId: "revision-2" });
    expect(readPlacements()).toEqual([{ ...first, milestone }]);
  });
  it("only replaces the rejected legacy milestone that was actually inspected", async () => {
    const legacy = { sessionId: "thread-a", outputId: "opaque" };
    const readable = { sessionId: "thread-a", outputId: "diff", readable: true as const };
    await placeProject({ ...first, milestone: legacy });
    await commissionSite(first.plotId, first.projectId, readable, "stale-id");
    expect(readPlacements()[0].milestone).toEqual(legacy);
    await commissionSite(first.plotId, first.projectId, readable, legacy.outputId);
    await commissionSite(first.plotId, first.projectId, { ...readable, outputId: "different" }, legacy.outputId);
    expect(readPlacements()[0].milestone).toEqual(readable);
  });
});
