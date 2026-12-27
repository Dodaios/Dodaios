import { lazy, Suspense, type ComponentType, type ReactNode } from "react";
import { Activity, Bot, Bug, CreditCard, FileCode2, FileDiff, Files, FolderTree, GitBranch, GitPullRequest, Globe, MessageSquare, Network, Search, type LucideIcon } from "lucide-react";
import { useIdeSidePanelStore, type SidePanelTabId } from "@/store/ideSidePanel";
import { usePullRequestPanelStore } from "@/store/idePullRequest";
import { useThreadSubagentsStore } from "@/store/threadSubagents";
import { useT } from "@/i18n";
import { leaves } from "@/store/sidePanelLayout";
import type { ExplorerView } from "@/store/ideExplorer";

export function PanelLoading() {
  const t = useT();
  return (
    <div role="status" aria-busy="true" className="flex items-center gap-2 px-4 py-3 text-sm text-muted-foreground">
      <span className="h-3 w-3 rounded-full border-2 border-current border-r-transparent motion-safe:animate-spin" aria-hidden />
      {t("common.loading")}
    </div>
  );
}

/** Hover, restoration and a real open all share a single module request.
 * An unsuccessful speculative request can be retried on actual use. */
export function panelModule<P extends object = object>(read: () => Promise<{ default: ComponentType<P> }>) {
  let request: ReturnType<typeof read> | undefined;
  function load() {
    return request ??= read().catch((error: unknown) => {
      request = undefined;
      throw error;
    });
  }
  return Object.assign(lazy(load), {
    preload() {
      // Only a mounted surface should hand failures to its error boundary.
      void load().catch(() => undefined);
    },
  });
}

// Every side-panel surface loads lazily in its own chunk so opening one tab
// (or keeping the panel closed) never parses Explorer icons, Browser canvas,
// Skills markdown editor, Git overview, Search, SideChat, or charts upfront.
const BrowserTab = panelModule(async () => ({
  default: (await import("./browser/BrowserTab")).BrowserTab,
}));
const AgentsOverview = panelModule(async () => ({
  default: (await import("./AgentsOverview")).AgentsOverview,
}));
const SubagentsTab = panelModule(async () => ({
  default: (await import("./subagents/SubagentsTab")).SubagentsTab,
}));
const ChangesPanel = panelModule(async () => ({
  default: (await import("./explorer/ChangesPanel")).ChangesPanel,
}));
const ExplorerPanel = panelModule<{ view: ExplorerView }>(async () => ({
  default: (await import("./explorer/ExplorerPanel")).ExplorerPanel,
}));
const SearchPanel = panelModule(async () => ({
  default: (await import("./search/SearchPanel")).SearchPanel,
}));
const GitOverviewTab = panelModule(async () => ({
  default: (await import("./git/GitOverviewTab")).GitOverviewTab,
}));
const SkillsTab = panelModule(async () => ({
  default: (await import("./skills/SkillsTab")).SkillsTab,
}));
const SideChatTab = panelModule(async () => ({
  default: (await import("./chat/SideChatTab")).SideChatTab,
}));
const SubscriptionsTab = panelModule(async () => ({
  default: (await import("./subscriptions/SubscriptionsTab")).SubscriptionsTab,
}));
const ResourcesTab = panelModule(async () => ({
  default: (await import("./resources/ResourcesTab")).ResourcesTab,
}));
const DebugTab = panelModule(async () => ({
  default: (await import("./debug/DebugTab")).DebugTab,
}));
const FileTab = panelModule(async () => ({
  default: (await import("./file/FileTab")).FileTab,
}));
const PullRequestTab = panelModule(async () => ({
  default: (await import("./pullRequest/PullRequestTab")).PullRequestTab,
}));

/** The Pull request tab is named after the pull request it shows. */
function PullRequestTitle({ fallback }: { fallback: string }) {
  const current = usePullRequestPanelStore((state) => state.current);
  return <>{current ? `#${current.number}` : fallback}</>;
}

/** The Subagents tab shows the active thread's live spawned-agent count when non-zero. */
function SubagentsTitle({ fallback }: { fallback: string }) {
  const count = useThreadSubagentsStore((state) => state.entries.length || state.rows.length);
  return <>{count > 0 ? `${fallback} (${count})` : fallback}</>;
}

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
  preload: () => void;
  render: () => ReactNode;
  /**
   * Stay mounted while the tab is open but not in front, so switching away
   * keeps its state (a browser page would otherwise reload on every switch).
   */
  keepAlive?: boolean;
  /** A live name for the tab strip, in place of the label. */
  title?: ComponentType<{ fallback: string }>;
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
    preload: BrowserTab.preload,
    render: () => (
      <Suspense fallback={<PanelLoading />}>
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
    preload: AgentsOverview.preload,
    render: () => (
      <Suspense fallback={<PanelLoading />}>
        <AgentsOverview />
      </Suspense>
    ),
  },
  {
    id: "subagents",
    labelKey: "ide_side_panel.tabs.subagents",
    shortcut: "W",
    icon: Network,
    preload: SubagentsTab.preload,
    render: () => (
      <Suspense fallback={<PanelLoading />}>
        <SubagentsTab />
      </Suspense>
    ),
    title: SubagentsTitle,
  },
  {
    id: "changes",
    labelKey: "ide_side_panel.tabs.changes",
    shortcut: "C",
    icon: FileDiff,
    preload: ChangesPanel.preload,
    render: () => (
      <Suspense fallback={<PanelLoading />}>
        <ChangesPanel />
      </Suspense>
    ),
  },
  {
    id: "files",
    labelKey: "ide_side_panel.tabs.files",
    shortcut: "F",
    icon: FolderTree,
    preload: ExplorerPanel.preload,
    render: () => (
      <Suspense fallback={<PanelLoading />}>
        <ExplorerPanel view="files" />
      </Suspense>
    ),
  },
  {
    id: "search",
    labelKey: "ide_side_panel.tabs.search",
    shortcut: "S",
    icon: Search,
    preload: SearchPanel.preload,
    render: () => (
      <Suspense fallback={<PanelLoading />}>
        <SearchPanel />
      </Suspense>
    ),
  },
  {
    id: "git",
    labelKey: "ide_side_panel.tabs.git",
    shortcut: "G",
    icon: GitBranch,
    preload: GitOverviewTab.preload,
    render: () => (
      <Suspense fallback={<PanelLoading />}>
        <GitOverviewTab />
      </Suspense>
    ),
  },
  {
    id: "skills",
    labelKey: "ide_side_panel.tabs.skills",
    shortcut: "K",
    icon: Files,
    preload: SkillsTab.preload,
    render: () => (
      <Suspense fallback={<PanelLoading />}>
        <SkillsTab />
      </Suspense>
    ),
  },
  {
    id: "chat",
    labelKey: "ide_side_panel.tabs.chat",
    shortcut: "H",
    icon: MessageSquare,
    preload: SideChatTab.preload,
    render: () => (
      <Suspense fallback={<PanelLoading />}>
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
    preload: SubscriptionsTab.preload,
    render: () => (
      <Suspense fallback={<PanelLoading />}>
        <SubscriptionsTab />
      </Suspense>
    ),
  },
  {
    id: "resources",
    labelKey: "ide_side_panel.tabs.resources",
    shortcut: "R",
    icon: Activity,
    preload: ResourcesTab.preload,
    render: () => (
      <Suspense fallback={<PanelLoading />}>
        <ResourcesTab />
      </Suspense>
    ),
  },
  {
    id: "debug",
    labelKey: "ide_side_panel.tabs.debug",
    shortcut: "D",
    icon: Bug,
    preload: DebugTab.preload,
    render: () => (
      <Suspense fallback={<PanelLoading />}>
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
    preload: FileTab.preload,
    render: () => (
      <Suspense fallback={<PanelLoading />}>
        <FileTab />
      </Suspense>
    ),
    // Keep the long-lived Monaco instance and model cache alive across tab switches so reopening is < 1 ms.
    keepAlive: true,
  },
  {
    id: "pull-request",
    labelKey: "ide_side_panel.tabs.pull_request",
    shortcut: "P",
    icon: GitPullRequest,
    preload: PullRequestTab.preload,
    render: () => (
      <Suspense fallback={<PanelLoading />}>
        <PullRequestTab />
      </Suspense>
    ),
    title: PullRequestTitle,
  },
];

export function sidePanelTab(id: SidePanelTabId): SidePanelTabDef | undefined {
  return SIDE_PANEL_TABS.find((tab) => tab.id === id);
}

/** Only load tools the user will actually see. No background terminal starts. */
export function preloadVisibleTabs() {
  const { active, layout, tabs } = useIdeSidePanelStore.getState();
  const ids = layout ? leaves(layout).map((pane) => pane.tab) : [active];
  for (const id of ids) {
    if (tabs.includes(id)) sidePanelTab(id)?.preload();
  }
}
