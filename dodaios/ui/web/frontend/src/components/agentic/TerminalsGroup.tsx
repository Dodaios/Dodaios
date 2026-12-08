import { lazy, Suspense, useEffect, useState } from "react";
import { ChevronDown, ChevronRight, MoreHorizontal } from "lucide-react";
import { useT } from "@/i18n";
import { IDE_SECTIONS } from "@/lib/ideSections";
import { cn } from "@/lib/utils";
import { useEventStore } from "@/store/events";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { showCodingGrid } from "./threads/openCodingThread";

// The workspace tree with its menus is fetched when the group is first opened.
const IdeProjectTree = lazy(() => import("./IdeProjectTree").then((module) => ({ default: module.IdeProjectTree })));

const OPEN_KEY = "jarvis.sidebar.terminals.v1";

function readOpen(): boolean {
  try { return localStorage.getItem(OPEN_KEY) === "true"; }
  catch { return false; /* an optional preference: the group starts folded */ }
}

function saveOpen(open: boolean): void {
  try { localStorage.setItem(OPEN_KEY, String(open)); }
  catch { /* storage blocked — the choice holds for this session only */ }
}

/**
 * The sidebar's Terminals group: the terminal grid's workspaces, project by
 * project, at the foot of the list.
 *
 * The grid is the wall of terminals, as against one thread read as a chat. It
 * used to be the other half of a switch atop the sidebar, which changed the
 * whole column with it. Now its workspaces are one more group of the same
 * list: a click on one shows the grid in the main area, and everything a
 * workspace row could do before it still does (`IdeProjectTree`).
 *
 * The heading's button opens the options of the workspace on screen (add an
 * agent, balance, rename, appearance, close); it stood on the rail of the old
 * sidebar. Folded, the heading says how many workspaces are open. It opens by itself
 * when the grid comes on screen some other way (a voice command, the quick
 * switcher, a jump to a pane), so the workspace on screen is always in view.
 */
export function TerminalsGroup() {
  const t = useT();
  const onCoding = useEventStore((state) => IDE_SECTIONS.includes(state.activeSection));
  const grid = useIdeThreadsStore((state) => state.layout === "grid");
  const onStage = onCoding && grid;
  const openWorkspaces = useIdeProjectsStore((state) =>
    state.projects.reduce((total, project) => total + project.workspaces.filter((workspace) => workspace.status === "open").length, 0));
  const activeWorkspaceId = useIdeProjectsStore((state) => state.activeWorkspaceId);
  const [open, setOpen] = useState(readOpen);
  useEffect(() => {
    if (onStage) setOpen(true);
  }, [onStage]);
  const toggle = () => setOpen((current) => {
    saveOpen(!current);
    return !current;
  });
  const label = t("sidebar.terminals");
  const Chevron = open ? ChevronDown : ChevronRight;

  return <div data-testid="sidebar-terminals">
    <div className="flex h-12 items-end gap-1 pb-2 pr-1">
      <button type="button" aria-expanded={open} data-testid="sidebar-terminals-toggle" onClick={toggle}
        className={cn(
          "flex min-w-0 flex-1 items-center justify-between gap-2 rounded-md pl-2 pr-1 text-left text-base font-medium text-muted-foreground/75 transition-colors hover:text-foreground",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        )}>
        <span className="flex min-w-0 items-center gap-1">
          <span className="truncate">{label}</span>
          <Chevron aria-hidden className="h-3.5 w-3.5 shrink-0" />
        </span>
        {!open && openWorkspaces > 0 && <span data-testid="sidebar-terminals-count" className="shrink-0 text-micro tabular-nums">{openWorkspaces}</span>}
      </button>
      {open && activeWorkspaceId && <button type="button" data-testid="sidebar-terminals-options"
        aria-label={t("sidebar.workspace_options")} title={t("sidebar.workspace_options")}
        onClick={() => { showCodingGrid(); useIdeProjectsStore.getState().openWorkspaceOptions(activeWorkspaceId); }}
        className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
        <MoreHorizontal aria-hidden className="h-3.5 w-3.5" />
      </button>}
    </div>
    {open && <Suspense fallback={<p role="status" aria-busy="true" className="px-2 py-1.5 text-sm text-muted-foreground">{t("common.loading")}</p>}>
      <IdeProjectTree onStage={onStage} />
    </Suspense>}
  </div>;
}
