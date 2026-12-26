/**
 * The Settings hub's left navigation: focused groups holding only the
 * settings a user actually needs. Everything else uses
 * system defaults, and non-settings pages stay reachable from the main rail
 * and the quick switcher rather than duplicating inside Settings.
 *
 * An entry is one of two kinds:
 *
 *   tab   a section id the hub renders itself (Profile, Notifications, API Keys …).
 *         Recordings shares the Appshots section and its saved settings.
 *   page  a slice of the General settings page (e.g. "Voice & wake word" is
 *         its voice and wake-word groups). The section stays "settings"; the
 *         slice is the hub's own view state. Every rendered group belongs to
 *         exactly one slice, so no entry shows the whole page: a bare
 *         "settings" deep link opens the first slice, and a search hit, a jump
 *         from outside or the first-run guide opens the slice holding its
 *         group (`pageForTarget`).
 */
import type { LucideIcon } from "lucide-react";
import { AudioLines, Languages } from "lucide-react";
import { WikiIcon } from "@/components/icons/sectionIcons";
import type { SectionId } from "@/store/events";

/** Section ids the hub renders as its own tabs. */
export type HubTabId =
  | "settings"
  | "shortcuts"
  | "appshots"
  | "designs"
  | "notifications"
  | "trust"
  | "phone"
  | "profile"
  | "agent-instructions"
  | "socials"
  | "apikeys"
  | "computers"
  | "subscriptions"
  | "costs"
  | "feedback"
  | "plugins";

export type HubEntry =
  | { kind: "tab"; id: HubTabId | "recordings" }
  | { kind: "page"; key: HubPageKey; labelKey: string; icon: LucideIcon; sections: readonly string[] }
  | { kind: "link"; id: SectionId; labelKey: string; icon: LucideIcon };

export type HubPageKey = "language" | "voice";

/**
 * The General page's groups (SettingsView `SECTIONS` ids) behind each page
 * entry. Every rendered group appears in exactly one page (hubNav.test checks
 * it), so each setting has one place in the navigation.
 */
export const HUB_PAGES: Record<HubPageKey, readonly string[]> = {
  language: ["languages", "app"],
  voice: ["voice", "wake-word"],
};

/** The slice a bare "settings" link opens. */
export const DEFAULT_HUB_PAGE: HubPageKey = "language";

/**
 * Rows that carry their own `settings-<id>` anchor inside a group, by the
 * group that renders them. A search hit or a jump may name the row.
 */
const ROW_GROUPS: Record<string, string> = {
  volume: "voice",
  "audio-devices": "voice",
};

/** The slice that shows a group or row anchor; the first slice when unknown. */
export function pageForTarget(target: string): HubPageKey {
  const group = ROW_GROUPS[target] ?? target;
  const found = (Object.keys(HUB_PAGES) as HubPageKey[]).find((key) => HUB_PAGES[key].includes(group));
  return found ?? DEFAULT_HUB_PAGE;
}

const page = (key: HubPageKey, labelKey: string, icon: LucideIcon): HubEntry => ({
  kind: "page",
  key,
  labelKey,
  icon,
  sections: HUB_PAGES[key],
});

export const HUB_GROUPS: readonly { id: string; labelKey: string; entries: readonly HubEntry[] }[] = [
  {
    id: "you",
    labelKey: "design.settings.group_you",
    entries: [
      { kind: "tab", id: "profile" },
      page("language", "design.settings.language_app", Languages),
      { kind: "tab", id: "notifications" },
      { kind: "tab", id: "costs" },
    ],
  },
  {
    id: "voice",
    labelKey: "design.settings.group_voice",
    entries: [
      page("voice", "design.settings.voice_wake", AudioLines),
      { kind: "tab", id: "shortcuts" },
      { kind: "tab", id: "appshots" },
      { kind: "tab", id: "recordings" },
    ],
  },
  {
    id: "agents",
    labelKey: "design.settings.group_agents",
    entries: [
      { kind: "tab", id: "apikeys" },
      { kind: "tab", id: "subscriptions" },
      { kind: "tab", id: "computers" },
      { kind: "tab", id: "agent-instructions" },
      { kind: "link", id: "memory", labelKey: "design.settings.memory", icon: WikiIcon },
      { kind: "tab", id: "trust" },
    ],
  },
  {
    id: "extensions",
    labelKey: "nav.extensions",
    entries: [
      { kind: "tab", id: "plugins" },
    ],
  },
];

/** Each page slice's own nav entry, for its label as the page title. */
export const PAGE_ENTRIES = Object.fromEntries(
  HUB_GROUPS.flatMap((group) => group.entries)
    .filter((entry): entry is Extract<HubEntry, { kind: "page" }> => entry.kind === "page")
    .map((entry) => [entry.key, entry]),
) as Record<HubPageKey, Extract<HubEntry, { kind: "page" }>>;

/** A stable key per entry, for React and for the highlight. */
export function entryKey(entry: HubEntry): string {
  return entry.kind === "page" ? `page:${entry.key}` : entry.id;
}

/** The test id each entry renders with. Tabs keep the ids they always had. */
export function entryTestId(entry: HubEntry): string {
  if (entry.kind === "tab") return `settings-hub-nav-${entry.id}`;
  if (entry.kind === "page") return `settings-hub-nav-page-${entry.key}`;
  return `settings-hub-nav-link-${entry.id}`;
}

export type HubContent = HubTabId | "telephony-setup";

/**
 * Which tab content and which entry is highlighted for an active section id
 * and the page slice the person picked. Plain ids name their own tab; the
 * merged-in ids resolve to the tab hosting their content; anything else falls
 * back to the first slice of the General page. "languages" and "taskbar" open
 * the slice their groups live in, "voice-shortcuts" (the former Voice tab for
 * the dictation keys) opens Keyboard shortcuts. "socials" keeps its tab for
 * old links, but no entry lists it.
 */
export function resolveHubTab(
  active: string,
  pickedPage: HubPageKey | null,
): { content: HubContent; highlight: string; page: HubPageKey | null } {
  // `page` is null for every tab but the General page, which always shows one slice.
  switch (active) {
    case "profile":
    case "agent-instructions":
    case "socials":
    case "computers":
    case "subscriptions":
    case "appshots":
    case "shortcuts":
    case "designs":
    case "notifications":
    case "trust":
    case "phone":
    case "costs":
    case "feedback":
    case "apikeys":
    case "plugins":
      return { content: active, highlight: active, page: null };
    case "mcps":
    case "skills":
      return { content: "plugins", highlight: "plugins", page: null };
    case "voice-shortcuts":
      return { content: "shortcuts", highlight: "shortcuts", page: null };
    case "telephony":
      return { content: "apikeys", highlight: "apikeys", page: null };
    case "telephony-setup":
      return { content: "telephony-setup", highlight: "apikeys", page: null };
    case "languages":
    case "taskbar":
      return { content: "settings", highlight: "page:language", page: "language" };
    case "settings":
    default: {
      const page = active === "settings" && pickedPage ? pickedPage : DEFAULT_HUB_PAGE;
      return { content: "settings", highlight: `page:${page}`, page };
    }
  }
}
