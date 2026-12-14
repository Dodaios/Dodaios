import { lazy, Suspense, type ReactNode } from "react";
import { Activity, Bot, Bug, CreditCard, FileCode2, FileDiff, Files, FolderTree, GitBranch, Globe, MessageSquare, Search, type LucideIcon } from "lucide-react";
import type { SidePanelTabId } from "@/store/ideSidePanel";

// Every side-panel surface loads lazily in its own chunk so opening one tab
// (or keeping the panel closed) never parses Explorer icons, Browser canvas,
// Skills markdown editor, Git overview, Search, SideChat, or charts upfront.
const BrowserTab = lazy(() =>
  import("./browser/BrowserTab").then((module) => ({ default: module.BrowserTab })),
);
const AgentsOverview = lazy(() =>
  import("./AgentsOverview").then((module) => ({ default: module.AgentsOverview })),
);
const ExplorerPanel = lazy(() =>
  import("./explorer/ExplorerPanel").then((module) => ({ default: module.ExplorerPanel })),
);
const SearchPanel = lazy(() =>
  import("./search/SearchPanel").then((module) => ({ default: module.SearchPanel })),
);
const GitOverviewTab = lazy(() =>
  import("./git/GitOverviewTab").then((module) => ({ default: module.GitOverviewTab })),
);
const SkillsTab = lazy(() =>
  import("./skills/SkillsTab").then((module) => ({ default: module.SkillsTab })),
);
const SideChatTab = lazy(() =>
  import("./chat/SideChatTab").then((module) => ({ default: module.SideChatTab })),
);
const SubscriptionsTab = lazy(() =>
  import("./subscriptions/SubscriptionsTab").then((module) => ({ default: module.SubscriptionsTab })),
);
const ResourcesTab = lazy(() =>
  import("./resources/ResourcesTab").then((module) => ({ default: module.ResourcesTab })),
);
const DebugTab = lazy(() =>
  import("./debug/DebugTab").then((module) => ({ default: module.DebugTab })),
);
const FileTab = lazy(() =>
  import("./file/FileTab").then((module) => ({ default: module.FileTab })),
);

/** One function the side panel can show. */
export interface SidePanelTabDef {
  id: SidePanelTabId;
  /** i18n key of the tab's label. */
  labelKey: string;
  icon: LucideIcon;
  /**
   * Letter that opens the tab from the "Open a surface" launcher and the "+"
   * menu. Unique across the registry and "T" (reserved for a plain terminal).
   */
  shortcut: string;
  render: () => ReactNode;
  /**
   * Stay mounted while the tab is open but not in front, so switching away
   * keeps its state (a browser page would otherwise reload on every switch).
   */
  keepAlive?: boolean;
}

/**
 * Everything the side panel can hold, in launcher and "+" menu order.
 *
 * Adding a function is one entry here plus its id in `SIDE_PANEL_TAB_IDS`
 * (`store/ideSidePanel.ts`); the header, the "+" menu and persistence pick
 * it up from there.
 */
export const SIDE_PANEL_TABS: readonly SidePanelTabDef[] = [
  {
    id: "browser",
    labelKey: "ide_side_panel.tabs.browser",
    icon: Globe,
    shortcut: "B",
    render: () => (
      <Suspense fallback={null}>
        <BrowserTab />
      </Suspense>
    ),
    keepAlive: true,
  },
  {
    id: "agents",
    labelKey: "ide_side_panel.tabs.agents",
    shortcut: "A",
    icon: Bot,
    render: () => (
      <Suspense fallback={null}>
        <AgentsOverview />
      </Suspense>
    ),
  },
  {
    id: "changes",
    labelKey: "ide_side_panel.tabs.changes",
    shortcut: "C",
    icon: FileDiff,
    render: () => (
      <Suspense fallback={null}>
        <ExplorerPanel view="changes" />
      </Suspense>
    ),
  },
  {
    id: "files",
    labelKey: "ide_side_panel.tabs.files",
    shortcut: "F",
    icon: FolderTree,
    render: () => (
      <Suspense fallback={null}>
        <ExplorerPanel view="files" />
      </Suspense>
    ),
  },
  {
    id: "search",
    labelKey: "ide_side_panel.tabs.search",
    shortcut: "S",
    icon: Search,
    render: () => (
      <Suspense fallback={null}>
        <SearchPanel />
      </Suspense>
    ),
  },
  {
    id: "git",
    labelKey: "ide_side_panel.tabs.git",
    shortcut: "G",
    icon: GitBranch,
    render: () => (
      <Suspense fallback={null}>
        <GitOverviewTab />
      </Suspense>
    ),
  },
  {
    id: "skills",
    labelKey: "ide_side_panel.tabs.skills",
    shortcut: "K",
    icon: Files,
    render: () => (
      <Suspense fallback={null}>
        <SkillsTab />
      </Suspense>
    ),
  },
  {
    id: "chat",
    labelKey: "ide_side_panel.tabs.chat",
    shortcut: "H",
    icon: MessageSquare,
    render: () => (
      <Suspense fallback={null}>
        <SideChatTab />
      </Suspense>
    ),
    // The conversation, its socket and a streaming answer survive a tab switch.
    keepAlive: true,
  },
  {
    id: "subscriptions",
    labelKey: "ide_side_panel.tabs.subscriptions",
    shortcut: "U",
    icon: CreditCard,
    render: () => (
      <Suspense fallback={null}>
        <SubscriptionsTab />
      </Suspense>
    ),
  },
  {
    id: "resources",
    labelKey: "ide_side_panel.tabs.resources",
    shortcut: "R",
    icon: Activity,
    render: () => (
      <Suspense fallback={null}>
        <ResourcesTab />
      </Suspense>
    ),
  },
  {
    id: "debug",
    labelKey: "ide_side_panel.tabs.debug",
    shortcut: "D",
    icon: Bug,
    render: () => (
      <Suspense fallback={null}>
        <DebugTab />
      </Suspense>
    ),
    // A program under the debugger keeps its place (frame, typed expression) across a tab switch.
    keepAlive: true,
  },
  {
    id: "file",
    labelKey: "ide_side_panel.tabs.file",
    shortcut: "E",
    icon: FileCode2,
    render: () => (
      <Suspense fallback={null}>
        <FileTab />
      </Suspense>
    ),
    // Keep the long-lived Monaco instance and model cache alive across tab switches so reopening is < 1 ms.
    keepAlive: true,
  },
];

export function sidePanelTab(id: SidePanelTabId): SidePanelTabDef | undefined {
  return SIDE_PANEL_TABS.find((tab) => tab.id === id);
}
