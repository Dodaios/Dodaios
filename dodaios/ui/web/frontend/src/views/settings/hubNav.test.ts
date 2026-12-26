import { describe, expect, it } from "vitest";

import { SETTINGS_HUB_IDS } from "@/components/layout/navGroups";
import { HUB_GROUPS, HUB_PAGES, PAGE_ENTRIES, entryKey, pageForTarget, resolveHubTab } from "@/views/settings/hubNav";

/**
 * The tabs the hub lists in its simplified sidebar: only the essential
 * user-facing settings stay visible; everything else falls back to system
 * defaults while keeping deep links intact.
 */
const LISTED_TABS = [
  "profile",
  "notifications",
  "costs",
  "shortcuts",
  "appshots",
  "recordings",
  "apikeys",
  "subscriptions",
  "computers",
  "agent-instructions",
  "trust",
  "plugins",
];

/** Hub ids that still answer deep links or voice commands without crowding the sidebar. */
const UNLISTED_IDS = [
  "socials",
  "designs",
  "phone",
  "feedback",
];

/** The General page's rendered groups (SettingsView SECTIONS). */
const GENERAL_SECTIONS = [
  "languages",
  "app",
  "voice",
  "wake-word",
];

const entries = HUB_GROUPS.flatMap((group) => group.entries);

describe("the Settings hub's four groups", () => {
  it("are You, Voice, Assistant, and Extensions — in that order", () => {
    expect(HUB_GROUPS.map((group) => group.id)).toEqual(["you", "voice", "agents", "extensions"]);
  });

  it("list only the essential tabs, no whole General page, and Memory right under Nova", () => {
    const tabs = entries.flatMap((entry) => (entry.kind === "tab" ? [entry.id] : []));
    const links = entries.flatMap((entry) => (entry.kind === "link" ? [entry.id] : []));
    expect([...tabs].sort()).toEqual([...LISTED_TABS].sort());
    expect(links).toEqual(["memory"]);
    const agents = HUB_GROUPS.find((group) => group.id === "agents")!.entries.map(entryKey);
    expect(agents.indexOf("memory")).toBe(agents.indexOf("agent-instructions") + 1);
  });

  it("give every entry a unique key", () => {
    const keys = entries.map(entryKey);
    expect(new Set(keys).size).toBe(keys.length);
  });

  it("put every rendered General group in exactly one page, so no setting is listed twice", () => {
    const named = Object.values(HUB_PAGES).flat();
    expect([...named].sort()).toEqual([...GENERAL_SECTIONS].sort());
    expect(new Set(named).size).toBe(named.length);
    expect(Object.keys(PAGE_ENTRIES).sort()).toEqual(Object.keys(HUB_PAGES).sort());
  });
});

describe("resolveHubTab keeps every deep link working", () => {
  it.each(SETTINGS_HUB_IDS.filter((id) => !UNLISTED_IDS.includes(id)).map((id) => [id]))("%s resolves to a listed entry", (id) => {
    const { content, highlight } = resolveHubTab(id, null);
    expect(content).toBeTruthy();
    expect(entries.map(entryKey)).toContain(highlight);
  });

  it.each(UNLISTED_IDS.map((id) => [id]))("%s still resolves for deep links without a sidebar entry", (id) => {
    const { content, page } = resolveHubTab(id, null);
    expect(content).toBe(id);
    expect(page).toBeNull();
  });

  it("lands the merged-in ids where their content lives", () => {
    expect(resolveHubTab("telephony", null)).toMatchObject({ content: "apikeys", highlight: "apikeys" });
    expect(resolveHubTab("telephony-setup", null)).toMatchObject({ content: "telephony-setup", highlight: "apikeys" });
    expect(resolveHubTab("taskbar", null)).toMatchObject({ content: "settings", page: "language", highlight: "page:language" });
    expect(resolveHubTab("socials", null)).toMatchObject({ content: "socials", page: null });
    // The former Voice tab for the dictation keys.
    expect(resolveHubTab("voice-shortcuts", null)).toMatchObject({ content: "shortcuts", highlight: "shortcuts" });
    expect(resolveHubTab("languages", null)).toMatchObject({ content: "settings", page: "language", highlight: "page:language" });
  });

  it("shows the first slice for a bare settings link, the picked one after that", () => {
    expect(resolveHubTab("settings", null)).toMatchObject({ content: "settings", highlight: "page:language", page: "language" });
    expect(resolveHubTab("settings", "voice")).toMatchObject({ content: "settings", highlight: "page:voice", page: "voice" });
  });

  it("ignores a picked slice once another tab is active", () => {
    expect(resolveHubTab("trust", "voice")).toMatchObject({ content: "trust", page: null });
  });

  it("falls back to the first slice for an unknown id", () => {
    expect(resolveHubTab("chats", null)).toMatchObject({ content: "settings", highlight: "page:language" });
    expect(resolveHubTab("chats", "voice")).toMatchObject({ page: "language" });
  });
});

describe("pageForTarget finds the slice that shows a search hit", () => {
  it.each([
    ["languages", "language"],
    ["app", "language"],
    ["voice", "voice"],
    ["volume", "voice"],
    ["audio-devices", "voice"],
    ["wake-word", "voice"],
  ])("%s is on the %s page", (target, page) => {
    expect(pageForTarget(target)).toBe(page);
  });

  it("opens the first slice for a group that no longer exists", () => {
    expect(pageForTarget("realtime-voice")).toBe("language");
    expect(pageForTarget("self-build")).toBe("language");
    expect(pageForTarget("overlay-taskbar")).toBe("language");
  });
});
