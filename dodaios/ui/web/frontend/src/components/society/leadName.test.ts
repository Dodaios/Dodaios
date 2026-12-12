import { describe, expect, it } from "vitest";
import { withLeadName, type RosterData, type SocietyAgent } from "./data";

const roster = (): RosterData => ({
  sample: false,
  agents: [
    { agentId: "jarvis", name: "Jarvis", tier: "lead" } as SocietyAgent,
    { agentId: "gmail", name: "Mailer", tier: "specialist" } as SocietyAgent,
  ],
});

describe("withLeadName", () => {
  it("uses the supplied lead label and leaves others alone", () => {
    const names = withLeadName(roster(), "George").agents.map((a) => a.name);
    expect(names).toEqual(["George", "Mailer"]);
  });

  it("replaces legacy names with Dodaios before the first response", () => {
    const data = roster();
    expect(withLeadName(data, "Assistant").agents[0].name).toBe("Dodaios");
    expect(withLeadName(data, "  ").agents[0].name).toBe("Dodaios");
  });
});
