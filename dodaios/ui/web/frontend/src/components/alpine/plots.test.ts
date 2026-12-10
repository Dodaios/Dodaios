import { afterEach, describe, expect, it } from "vitest";
import { placeProject, readPlacements } from "./plots";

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
});
