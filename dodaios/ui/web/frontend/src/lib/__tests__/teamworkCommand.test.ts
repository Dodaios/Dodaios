import { describe, expect, it } from "vitest";
import { parseTeamworkCommand } from "@/lib/teamworkCommand";
import { visibleTeamMembers, type SidebarTeamMember } from "@/components/agentic/threads/ThreadTreeTeamMembers";

describe("parseTeamworkCommand", () => {
  it("opens team setup when called with no task", () => {
    expect(parseTeamworkCommand("/teamwork")).toEqual({ mode: "peers", task: "" });
    expect(parseTeamworkCommand("  /team  ")).toEqual({ mode: "peers", task: "" });
  });

  it("parses default peers mode and planner_builder flags", () => {
    expect(parseTeamworkCommand("/teamwork Refactor router")).toEqual({
      mode: "peers",
      task: "Refactor router",
    });
    expect(parseTeamworkCommand("/teamwork --mode planner_builder Add OAuth")).toEqual({
      mode: "planner_builder",
      task: "Add OAuth",
    });
    expect(parseTeamworkCommand("/team --planned Fix flaky tests")).toEqual({
      mode: "planner_builder",
      task: "Fix flaky tests",
    });
  });

  it("ignores non-teamwork messages", () => {
    expect(parseTeamworkCommand("hello world")).toBeNull();
    expect(parseTeamworkCommand("/clear")).toBeNull();
    expect(parseTeamworkCommand("/teamworkforce something")).toBeNull();
  });
});

describe("visibleTeamMembers", () => {
  const mk = (i: number, overrides: Partial<SidebarTeamMember> = {}): SidebarTeamMember => ({
    member_id: `m${i}`,
    name: `Member ${i}`,
    provider: "codex-cli",
    model: "gpt-5",
    family: "openai",
    session_id: `s${i}`,
    state: "active",
    working: false,
    waiting: false,
    role: "",
    ...overrides,
  });

  it("folds overflow members while keeping working, waiting, and selected ones visible", () => {
    const members = [
      mk(1), mk(2), mk(3), mk(4), mk(5), mk(6),
      mk(7, { working: true }),
      mk(8, { waiting: true }),
      mk(9),
      mk(10),
    ];
    const shown = visibleTeamMembers(members, "s10", false);
    expect(shown.map((m) => m.member_id)).toEqual(["m1", "m2", "m3", "m4", "m5", "m6", "m7", "m8", "m10"]);
    expect(visibleTeamMembers(members, null, true)).toHaveLength(10);
  });
});
