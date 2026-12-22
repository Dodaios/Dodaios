/** Read-only providers for actual Dev shell components. No host capabilities. */
import { createContext, useContext, type ReactNode } from "react";
import { FolderOpen, FolderPlus } from "lucide-react";
import { AgentMark } from "@/components/agentic/AgentMark";
import {
  FOCUS_RING,
  ROW,
  SectionLabel,
  StatusMark,
} from "@/components/agentic/threads/threadTreeParts";
import { cn } from "@/lib/utils";
import { providerFor } from "canopy:thread-parts";
import { useDesk, useT } from "./i18n";

export const Surface = createContext<"center" | "thread" | "tools">("center");
const inert = () => undefined;
const none = () => null;
const inactive = () => false;
const empty = () => ({});
const state = (values: object) =>
  Object.assign((select: any) => select(values), { getState: () => values });
export const useEventStore = state({
  activeSection: "agentic-ide",
  solo: false,
  setActiveSection: inert,
  codingMode: { hasWorkspace: false, active: false },
});
export const useHomeStore = state({ agentChatId: null, setSurface: inert });
export const useAgentChatStore = state({});
export const useIdeThreadsStore = state({ layout: "threads" });
export const useThreadSearchStore = state({ setOpen: inert });
export const useIdeProjectsStore = state({ activeWorkspaceId: "local" });
export const useNavSidebarStore = Object.assign(
  (select: any) => {
    const view = useContext(Surface);
    const data = useDesk();
    return select({ collapsed: view === "tools" || (view === "thread" && !!data.live?.edit) });
  },
  { getState: () => ({ toggle: inert, toggleExtensions: inert }) },
);
export const useIdeSidePanelStore = Object.assign(
  (select: any) => select({ open: useContext(Surface) === "tools", maximized: false, setOpen: inert }),
  { getState: () => ({ tabs: [] }) },
);
export const preloadVisibleTabs = inert;
export const useThreadTerminalsStore = (select: any) => {
  const view = useContext(Surface);
  const folder = !useDesk().vacant;
  return select({ folder, visible: folder && view === "tools", toggle: inert });
};
export const drawerShown = (state: any) => state.visible;
export const useThemeValue = () => "dark";
export const useTheme = () => ({ theme: "dark" });
export const IDE_SECTIONS = ["agentic-ide"];
export const SETTINGS_HUB_IDS: string[] = [];
export const useAppInstance = () => ({ name: "dev", isDev: true });
export const useWorkspacePanes = () => [];
export const workspaceAgents = () => [];
export const dotKindFor = none;
export const useSectionHistory = () => ({ canGoBack: false, canGoForward: false });
export const useSectionHealth = () => ({ health: {} });
export const usePublishIdentity = empty;
export const useUserName = none;
export const usePluginAttention = () => ({ count: 0, names: [] });
export const useSectionPrefetch = empty;
// No voice session is exposed to the offline display.
export const useVoiceIndicator = () => ({ spinning: false, news: false, dot: "hidden" });
export const useAssistantActivity = () => "idle";
export const useAssistantOnStage = inactive;
export const getElectronDesktopBridge = empty;
export const hasEmbeddedDesktopBridge = inactive;
export const isMacClient = inactive;
export const windowIdentity = none;
export const isPluginSection = inactive;
export const useSectionCoversSidebar = inactive;
export const apiKeysHealthError = inactive;
export const useActiveReadAloud = () => ({ phase: "idle" });
export const goHome = inert;
export const pauseReadAloud = inert;
export const resumeReadAloud = inert;
export const stopReadAloud = inert;
export const openCodingThread = inert;
export const setThreadActionsHost = inert;
export const readLeadSessionId = none;
export const startCodingChat = inert;
export const focusChatComposer = inert;
export const startNewTextChat = inert;
export const showCodingGrid = inert;
export const showCodingThreads = inert;
export const AssistantPanelToggle = none;
export const CanopyDialog = none;
export const openCanopyWindow = async () => false;
export const UpdateButton = none;
export default none;

export function QuickTooltip({ children, className }: { children: ReactNode; className?: string }) {
  return <span className={className}>{children}</span>;
}

// The real profile pet comes from personal settings. The offline desktop
// has no account. Draw a small two-eye mark in its existing 20px slot.
export function PetMark({ size = 20 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden>
      <path
        d="M5 10c0-4 3-7 7-7s7 3 7 7v4c0 3-3 5-7 5s-7-2-7-5Z"
        fill="#b9bbbd"
        stroke="#131416"
        strokeWidth="1.5"
      />
      <path
        fill="#17181a"
        d="M5.2 12a5.9 5.9 0 0 1 5.9-5.8h1.8a5.9 5.9 0 0 1 5.9 5.8v.8c0 3-3.1 4.3-6.8 4.3s-6.8-1.3-6.8-4.3Z"
      />
      <path d="M9.6 10v2.9m4.8-2.9v2.9" stroke="#f3f5f7" strokeWidth="1.5" strokeLinecap="round" />
      <path
        d="M3.3 14.5c-1-3.8 0-5.2 1.5-5.2m16 5.2c1-3.8 0-5.2-1.5-5.2M6.5 22a5.8 5.8 0 0 1 11 0"
        stroke="#a8abaf"
        strokeWidth="1.3"
      />
    </svg>
  );
}

// Only an observed project and the selected turn enter this tree. Borrow
// the desktop's own row tokens and marks, with no machine or account actions.
export function LazyIdeProjectTree() {
  const data = useDesk();
  const t = useT();
  const mark = providerFor(data.runner);
  const title = data.label || mark?.label || data.project || t("sidebar.new_chat");
  return (
    <div data-testid="ide-thread-tree" className="flex-1 select-none pb-3 pl-2">
      <SectionLabel label={t("ide_threads.projects")}>
        <button className="flex h-6 w-6 items-center justify-center rounded-md text-muted-foreground">
          <FolderPlus className="h-3.5 w-3.5" strokeWidth={1.75} />
        </button>
      </SectionLabel>
      {data.project && (
        <div className="group relative flex min-h-[30px] items-center rounded-lg">
          <button className={cn(ROW, "flex-1 text-foreground-secondary", FOCUS_RING)}>
            <FolderOpen className="h-4 w-4 shrink-0 text-muted-foreground" strokeWidth={1.75} />
            <span className="min-w-0 flex-1 truncate">{data.project}</span>
          </button>
        </div>
      )}
      {data.runner && (
        <div className="group/thread relative mr-2 flex min-w-0 items-center rounded-lg bg-muted">
          <button aria-current="page" className={cn(ROW, "flex-1 text-foreground-strong", FOCUS_RING)}>
            <span className="relative flex h-4 w-4 shrink-0 items-center justify-center">
              {mark ? (
                <AgentMark agent={mark.agent} label={mark.label} size="sm" variant="plain" />
              ) : (
                <span className="h-1.5 w-1.5 rounded-full bg-muted-foreground/60" />
              )}
            </span>
            <span className="min-w-0 flex-1 truncate">{title}</span>
            {data.running && <StatusMark status="running" />}
          </button>
        </div>
      )}
    </div>
  );
}
