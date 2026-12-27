/**
 * The app's section list — the ONE source of truth for what sections exist.
 *
 * Extracted from `Sidebar.tsx` so the mission deck can show every section at
 * once without pulling the sidebar's own dependency tree (voice hooks, the
 * realtime control, provider health) into the entry chunk with it. The deck
 * ships in that chunk, and `MainView` keeps it deliberately small.
 *
 * A second hand-written list anywhere would be the classic drift trap (AP-4):
 * a section added here would silently never appear on the deck.
 */
import { Bell, Gauge, GitPullRequest, History, KeyRound, Palette, ShieldCheck, Smartphone, type LucideIcon } from "lucide-react";
import {
  AgentsIcon,
  NodesIcon,
  BoardIcon,
  BuiltIcon,
  CaptureIcon,
  ChatIcon,
  CodeIcon,
  ComputersIcon,
  DocsIcon,
  ExtensionsIcon,
  FeedbackIcon,
  FolioIcon,
  LearningBookIcon,
  AssistantIcon,
  MarketplaceIcon,
  FactoryIcon,
  MeasureIcon,
  MicrophoneIcon,
  PetsIcon,
  ProfileIcon,
  SettingsIcon,
  ShortcutsIcon,
  SocialsIcon,
  SpeechIcon,
  SpendIcon,
  TerminalIcon,
  WikiIcon,
} from "@/components/icons/sectionIcons";
import type { SectionId } from "@/store/events";
import type { HomeSurface } from "@/lib/homeSurface";

// Resolve a nav row's label, preferring the active-locale translation and
// falling back to the English `fallbackLabel` when the key is not yet present
// (the i18n resolver returns the key itself on a miss).
export function resolveNavLabel(t: (key: string) => string, item: NavItem): string {
  const resolved = t(item.labelKey);
  return resolved === item.labelKey && item.fallbackLabel ? item.fallbackLabel : resolved;
}

/**
 * The front page is ONE section ("chats"): a chat with a voice mode inside it
 * (2026-10-01; before that, a `Voice | Chat` switch picked between two faces
 * and this row was renamed after the face). The row is "Chat" whatever mode
 * the chat is in — voice mode is a state of the chat, not another place.
 * Every other row passes through unchanged. Pure, so the sidebar and the
 * rail present the row identically; the surface argument stays so callers
 * need not change.
 */
export function presentNavItem(item: NavItem, _surface?: HomeSurface): NavItem {
  if (item.id !== "chats") return item;
  return { ...item, labelKey: "sidebar.surface_chat", icon: ChatIcon, fallbackLabel: "Chat" };
}

export interface NavItem {
  id: SectionId;
  labelKey: string;
  icon: LucideIcon;
  // When set, the row is highlighted while the active section is any of these
  // ids — used by the merged section entries ("Skills & Tools" fronting
  // skills/plugins/mcps, "CLIs" fronting clis/cli-test-hub); the active id
  // doubles as the tab state.
  matchIds?: SectionId[];
  // English fallback shown when `labelKey` has no translation yet in the active
  // locale (the i18n resolver returns the key itself on a miss).
  fallbackLabel?: string;
  // Draws a small "Beta" pill after the label — the Agentic IDE runs real
  // coding-agent CLIs against the user's own filesystem, which is a step
  // riskier than the rest of the app, so the row says so up front.
  beta?: boolean;
  // The section still answers to its id (deep links, voice commands), but
  // no list offers it any more: not the deck, the quick switcher or a tile.
  retired?: boolean;
}


/**
 * The sidebar's group labels, one per entry of `NAV_GROUPS`, by position.
 *
 * The first group (the front page) carries no label and is never collapsed.
 * Every other group is collapsible; `defaultOpen` is what a fresh install
 * shows, and the user's choice is remembered per group in localStorage.
 * "Tools" and "You" start folded so the column fits 1080 px without a
 * scrollbar with the defaults.
 */
export interface NavGroupMeta {
  id: string;
  labelKey?: string;
  fallbackLabel?: string;
  defaultOpen: boolean;
}

export const NAV_GROUP_META: readonly NavGroupMeta[] = [
  { id: "home", defaultOpen: true },
  {
    id: "workspace",
    labelKey: "nav.group_workspace",
    fallbackLabel: "Workspace",
    defaultOpen: true,
  },
  { id: "tools", labelKey: "nav.group_tools", fallbackLabel: "Tools", defaultOpen: false },
  { id: "you", labelKey: "nav.group_you", fallbackLabel: "You", defaultOpen: false },
  { id: "system", labelKey: "nav.group_system", fallbackLabel: "System", defaultOpen: true },
];

// Sidebar nav in four labelled groups (v4, 2026-09-02):
//   Workspace · Tools · You · System — preceded by the front page's own row.
// The render walks the groups in order, so the order below IS the on-screen
// order. Every section id is unchanged, so routing, deep links and the
// navigate parity tests do not move.
//
// Exported because the mission deck shows every section at once and jumps to
// them. A second hand-written list there would be the classic drift trap
// (AP-4): a section added here would silently never appear on the deck.
export const NAV_GROUPS: NavItem[][] = [
  // 0) The front page — Voice or Chat, named after the face the switch picked.
  [{ id: "chats", labelKey: "nav.chats", icon: ChatIcon }],
  // 1) Workspace — what the user builds with and reads back.
  [
    // Named agents are no longer part of the product (2026-11-11): the
    // assistant and the Agentic IDE are. The id stays until its page goes.
    { id: "agents", labelKey: "nav.agents", icon: AgentsIcon, retired: true },
    // The learning book — everything the assistant learned and changed by
    // itself, on one page. It stands before the three pages it summarises
    // (docs/learning-book.md).
    {
      id: "learning-book",
      labelKey: "nav.learning_book",
      icon: LearningBookIcon,
      fallbackLabel: "Learning book",
    },
    // Built for you — what the self-building loop made on its own, why, and
    // the one place to undo it or pause the loop (docs/self-build.md).
    {
      id: "self-build",
      labelKey: "nav.self_build",
      icon: BuiltIcon,
      fallbackLabel: "Built for you",
    },
    // Self-improvement — is the assistant getting better, what it changed in
    // itself and what proved it, with stop and undo (docs/self-improvement.md).
    {
      id: "self-improvement",
      labelKey: "nav.self_improvement",
      icon: MeasureIcon,
      fallbackLabel: "Self-improvement",
    },
    // Folio — the work the assistant proposes and builds in the person's own
    // coding projects: seal a proposal, review a run, set the mode per project.
    { id: "folio", labelKey: "nav.folio", icon: FolioIcon, fallbackLabel: "Ideas & Implementation" },
    // Factory — a walkable works where each coding thread's order is a piece
    // on a production line (docs/factory.md).
    {
      id: "factory",
      labelKey: "nav.factory",
      icon: FactoryIcon,
      fallbackLabel: "Factory",
    },
    // Work summary — every front left open, grouped by what needs the person
    // (docs/features/work-resume/spec.md).
    {
      id: "work-resume",
      labelKey: "nav.work_resume",
      icon: History,
      fallbackLabel: "Work summary",
    },
    // Command Center — the work ledger briefing, idea-to-project intake and
    // the memory notes waiting for a person's yes or no.
    {
      id: "command-center",
      labelKey: "nav.command_center",
      icon: Gauge,
      fallbackLabel: "Command Center",
    },
    { id: "code-review", labelKey: "nav.code_review", icon: GitPullRequest, fallbackLabel: "Code Review" },
    // The compact catalog opens on Plugins; direct section navigation selects
    // its corresponding tab and keeps this shared row highlighted.
    {
      id: "plugins",
      labelKey: "nav.extensions",
      icon: ExtensionsIcon,
      matchIds: ["skills", "plugins", "mcps"],
    },
    // The marketplace fills those lists: a plugin or a skill published there
    // ends up in one of them once installed.
    {
      id: "marketplace",
      labelKey: "nav.marketplace",
      icon: MarketplaceIcon,
      fallbackLabel: "Marketplace",
    },
    // Nodes — what the assistant made for the person, and everything a run
    // produced. The id stays "visualization" because it crosses the navigate
    // parity test, the detachable-view registry and deep links.
    {
      id: "visualization",
      labelKey: "nav.visualization",
      icon: NodesIcon,
      fallbackLabel: "Nodes",
    },
    { id: "board", labelKey: "nav.board", icon: BoardIcon },
    { id: "memory", labelKey: "nav.memory", icon: WikiIcon },
    { id: "docs", labelKey: "nav.docs", icon: DocsIcon },
  ],
  // 2) Tools — the instruments: transcription, the run inspector, the CLIs
  // and the Agentic IDE (which puts real coding agents to work in a folder,
  // so its row says "Beta" up front).
  [
    { id: "sessions", labelKey: "nav.sessions", icon: MicrophoneIcon },
    // CLIs — the CLIs list + the CLI Test Hub behind one tab switch (CLIs first).
    { id: "clis", labelKey: "nav.clis_hub", icon: TerminalIcon, matchIds: ["clis", "cli-test-hub"] },
    {
      id: "agentic-ide",
      labelKey: "nav.agentic_ide",
      icon: CodeIcon,
      fallbackLabel: "Agentic IDE",
      // The classic grid is the same destination as far as the row is
      // concerned: someone who stepped back into it should still see where
      // they are in the navigation.
      matchIds: ["agentic-ide", "chat-workspace", "agentic-ide-classic"],
    },
  ],
  // 3) You — what the assistant knows about the user, and the user's own
  // ledgers.
  [
    { id: "profile", labelKey: "nav.profile", icon: ProfileIcon },
    {
      id: "agent-instructions",
      labelKey: "nav.agent_instructions",
      icon: AssistantIcon,
      fallbackLabel: "Assistant",
    },
    // Spend & Tokens — every token the app spent, priced per provider, model
    // and role. It reports, it does not configure.
    { id: "costs", labelKey: "nav.costs", icon: SpendIcon, fallbackLabel: "Spend" },
    // The project's community links. No list offers the page any more
    // (2026-11-13: it holds no setting); the id still answers old links.
    { id: "socials", labelKey: "nav.socials", icon: SocialsIcon, retired: true },
  ],
  // 4) System. API Keys also fronts the former "Telephony" screen — the
  // telephony status/credentials/scripts/calls live as a section inside the
  // API-Keys view, so matchIds keeps this row highlighted when a "geh zur
  // Telefonie" voice command lands on the "telephony" id. Settings likewise
  // fronts the former "Taskbar" + "Languages" sections.
  [
    // Computers: the servers and virtual machines the assistant and its agents
    // can work on besides this one (a rented VPS, a hosting-account import, a
    // local VM). A Settings-hub entry, first under System.
    {
      id: "computers",
      labelKey: "nav.computers",
      icon: ComputersIcon,
      fallbackLabel: "Computers",
    },
    {
      id: "apikeys",
      labelKey: "nav.apikeys",
      icon: KeyRound,
      matchIds: ["apikeys", "telephony", "telephony-setup"],
    },
    {
      id: "settings",
      labelKey: "nav.settings",
      icon: SettingsIcon,
      matchIds: ["settings", "taskbar", "languages"],
    },
    // The voice section — dictation, the custom vocabulary, the dictation
    // language and the speech-to-text providers — behind one tab switch.
    // "dictation" is the default landing. The keys that start dictation are
    // edited with every other key, on Settings → Keyboard shortcuts.
    {
      id: "dictation",
      labelKey: "nav.voice",
      icon: SpeechIcon,
      matchIds: [
        "dictation",
        "dictionary",
        "voice-language",
        "voice-api-keys",
      ],
      // Name-FREE on purpose: the fallback is rendered verbatim when the key is
      // missing from a locale, and it is NOT interpolated.
      fallbackLabel: "Voice",
    },
  ],
];

/** The sections a list may offer: `NAV_GROUPS` without the retired ones. */
export const LISTED_NAV_GROUPS: NavItem[][] = NAV_GROUPS
  .map((group) => group.filter((item) => !item.retired))
  .filter((group) => group.length > 0);

/**
 * Feedback lives in the sidebar's footer beside the brain card, not in a
 * group: it is a door out of the product, not a section of it. Kept as a
 * `NavItem` so the deck and the rail can still list it from one definition.
 */
export const NAV_FOOTER_ITEMS: NavItem[] = [
  { id: "feedback", labelKey: "nav.feedback", icon: FeedbackIcon },
];

/**
 * Rows that exist only inside the Settings hub's own navigation, not in the
 * app sidebar: settings for one feature, reached through Settings the way the
 * Appshots page is.
 */
export const SETTINGS_HUB_ONLY_ITEMS: NavItem[] = [
  {
    id: "shortcuts",
    labelKey: "nav.shortcuts",
    icon: ShortcutsIcon,
    fallbackLabel: "Keyboard shortcuts",
    // The former Voice tab for the dictation keys opens this page.
    matchIds: ["shortcuts", "voice-shortcuts"],
  },
  { id: "appshots", labelKey: "nav.appshots", icon: CaptureIcon, fallbackLabel: "Appshots" },
  { id: "pets", labelKey: "nav.pets", icon: PetsIcon, fallbackLabel: "My Pets" },
  // Designs: own colours and moving backgrounds, and the standard look.
  { id: "designs", labelKey: "nav.designs", icon: Palette, fallbackLabel: "Designs" },
  // Phone: pair the companion app, see paired phones, the WhatsApp switch.
  { id: "phone", labelKey: "nav.phone", icon: Smartphone, fallbackLabel: "Phone" },
  { id: "notifications", labelKey: "nav.notifications", icon: Bell, fallbackLabel: "Notifications" },
  { id: "trust", labelKey: "trust.nav", icon: ShieldCheck, fallbackLabel: "Trust and privacy" },
];

/**
 * Every section id rendered inside the Settings hub (`SettingsHubView`).
 *
 * The ids keep their meaning — deep links, voice commands, the deck and the
 * detached-window registry all still name them — only the STAGE changed: the
 * router mounts the hub for any of them and the hub selects the matching tab.
 * Imported by the sidebar (which highlights its profile entry while one of
 * these is active and keeps them out of "Show more") and by the hub itself,
 * so the set is named exactly once.
 */
export const SETTINGS_HUB_IDS: readonly SectionId[] = [
  "settings",
  "taskbar",
  "languages",
  "profile",
  "agent-instructions",
  "socials",
  "apikeys",
  "telephony",
  "telephony-setup",
  "computers",
  "appshots",
  "shortcuts",
  "voice-shortcuts",
  "pets",
  "designs",
  "phone",
  "notifications",
  "trust",
  "costs",
  "feedback",
];
