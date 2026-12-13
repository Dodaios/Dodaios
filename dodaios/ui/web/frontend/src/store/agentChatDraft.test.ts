import { describe, expect, it } from "vitest";

import { foldBuildMode, foldDraftPermissions, foldPermissionMode, type PermissionLadderSource } from "./agentChatDraft";

/** Devin's ladder as the catalog serves it: ask / plan / code / smart / bypass — never "full-access". */
const DEVIN: PermissionLadderSource = {
  permission_modes: [
    { id: "ask" },
    { id: "plan" },
    { id: "accept-edits" },
    { id: "smart" },
    { id: "bypass" },
  ],
  default_permission_mode: "ask",
};

const CODEX: PermissionLadderSource = {
  permission_modes: [
    { id: "approve-for-me" },
    { id: "auto" },
    { id: "plan" },
    { id: "full-access" },
  ],
  default_permission_mode: "full-access",
};

describe("foldPermissionMode", () => {
  it("keeps a mode the provider's ladder offers", () => {
    expect(foldPermissionMode("bypass", DEVIN)).toBe("bypass");
    expect(foldPermissionMode("full-access", CODEX)).toBe("full-access");
  });

  it("snaps a foreign mode to the provider's default — a Devin thread never wears Codex's full-access", () => {
    expect(foldPermissionMode("full-access", DEVIN)).toBe("ask");
    expect(foldPermissionMode("auto", DEVIN)).toBe("ask");
    expect(foldPermissionMode("bypassPermissions", DEVIN)).toBe("ask");
  });

  it("passes Plan through: it is the composer's own switch, not a ladder rung", () => {
    expect(foldPermissionMode("plan", DEVIN)).toBe("plan");
  });

  it("changes nothing when the provider is unknown or lists no ladder", () => {
    expect(foldPermissionMode("full-access", null)).toBe("full-access");
    expect(foldPermissionMode("full-access", { permission_modes: [] })).toBe("full-access");
  });
});

describe("foldBuildMode", () => {
  it("keeps an offered mode and drops a foreign one to none", () => {
    expect(foldBuildMode("smart", DEVIN)).toBe("smart");
    expect(foldBuildMode("full-access", DEVIN)).toBe("");
    expect(foldBuildMode("", DEVIN)).toBe("");
  });
});

describe("foldDraftPermissions", () => {
  it("folds both permission fields of a seat onto its provider's ladder", () => {
    const draft = { permissionMode: "full-access", buildMode: "full-access" };
    expect(foldDraftPermissions(draft, DEVIN)).toEqual({ permissionMode: "ask", buildMode: "" });
    expect(foldDraftPermissions(draft, CODEX)).toEqual(draft);
  });
});
