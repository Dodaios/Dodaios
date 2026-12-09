import { lazy, Suspense, useRef, useState } from "react";
import { ChevronDown, LayoutGrid, MessagesSquare } from "lucide-react";
import { AssistantRow } from "@/components/layout/AssistantRow";
import { startCodingChat } from "@/components/agentic/threads/startCodingChat";
import { NewThreadIcon, SearchThreadsIcon } from "@/components/agentic/threads/ThreadStartIcons";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useThreadSearchStore } from "@/store/threadSearch";

// The menu's parts are only needed once it is opened; prefetch on hover/focus
// so clicking the mode switcher never waits on a lazy chunk.
const loadSidebarMenu = () => import("@/components/layout/SidebarMenu");
const SidebarMenu = lazy(loadSidebarMenu);

const FOCUS_RING = "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

/**
 * The head of the sidebar's list. It does not scroll away with the chats.
 *
 * A quiet title with a menu behind it, search as one small icon at the right
 * end, and under them exactly two rows: a new chat and the assistant. They
 * are ordinary rows of the list, the same height and type as every chat.
 */
export function SidebarHead() {
  const t = useT();
  const title = useRef<HTMLButtonElement | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const layout = useIdeThreadsStore((state) => state.layout);
  const search = t("quick_switch.sidebar_search");
  const modeLabel = t(layout === "grid" ? "ide_threads.layout_grid_short" : "ide_threads.layout_chat_short");
  const ModeIcon = layout === "grid" ? LayoutGrid : MessagesSquare;

  return <div data-testid="sidebar-head" className="shrink-0 select-none px-2">
    <div className="flex h-[52px] items-center justify-between pr-0.5 pt-1.5">
      <button ref={title} type="button" data-testid="sidebar-title" aria-haspopup="menu" aria-expanded={menuOpen}
        aria-label={t("ide_threads.layout_aria")} onClick={() => setMenuOpen((open) => !open)}
        onPointerEnter={() => { void loadSidebarMenu(); }} onFocus={() => { void loadSidebarMenu(); }}
        className={cn(
          "group flex h-8 min-w-0 items-center gap-2 rounded-lg px-2 text-foreground-strong transition-colors",
          menuOpen ? "bg-secondary/70 ring-1 ring-inset ring-border" : "hover:bg-secondary/50",
          FOCUS_RING,
        )}>
        <ModeIcon aria-hidden strokeWidth={1.75} className="h-4 w-4 shrink-0 text-foreground" />
        <span className="truncate text-[17px] font-semibold tracking-tight">{modeLabel}</span>
        <ChevronDown aria-hidden strokeWidth={1.75} className="h-3.5 w-3.5 shrink-0 text-muted-foreground transition-colors group-hover:text-foreground" />
      </button>
      <button type="button" data-testid="sidebar-search" aria-haspopup="dialog" aria-label={search} title={search}
        onClick={() => useThreadSearchStore.getState().setOpen(true)}
        className={cn("flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground", FOCUS_RING)}>
        <SearchThreadsIcon className="h-4 w-4" />
      </button>
    </div>
    <div className="flex flex-col gap-px">
      <button type="button" data-testid="sidebar-new-chat" onClick={startCodingChat}
        className={cn("flex h-[30px] w-full min-w-0 items-center gap-2 rounded-lg px-2 text-left text-base text-foreground transition-colors hover:bg-secondary", FOCUS_RING)}>
        <NewThreadIcon className="h-4 w-4 shrink-0" />
        <span className="min-w-0 flex-1 truncate">{t("sidebar.new_chat")}</span>
      </button>
      <AssistantRow />
    </div>
    {menuOpen && <Suspense fallback={null}><SidebarMenu anchor={title} onClose={() => setMenuOpen(false)} /></Suspense>}
  </div>;
}
