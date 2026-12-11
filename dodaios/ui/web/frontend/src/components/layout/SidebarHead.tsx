import { Code2, MessagesSquare, Plus, Search } from "lucide-react";
import { AssistantRow } from "@/components/layout/AssistantRow";
import { startCodingChat } from "@/components/agentic/threads/startCodingChat";
import { ExtensionsIcon, NodesIcon, SpeechIcon } from "@/components/icons/sectionIcons";
import { useSectionPrefetch } from "@/hooks/useSectionPrefetch";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { SETTINGS_HUB_IDS } from "@/components/layout/navGroups";
import { useEventStore, type SectionId } from "@/store/events";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useThreadSearchStore } from "@/store/threadSearch";
import type { LucideIcon } from "lucide-react";

const FOCUS_RING = "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

const NAV_ROW =
  "flex h-[34px] w-full min-w-0 items-center gap-2.5 rounded-lg px-2.5 text-left text-[13.5px] font-normal text-foreground/90 transition-colors hover:bg-secondary/75 hover:text-foreground-strong";

const NAV_ROW_ACTIVE = "bg-secondary text-foreground-strong font-medium";

const PRIMARY_SECTIONS: readonly {
  id: SectionId;
  labelKey: string;
  fallback: string;
  Icon: LucideIcon;
  also: readonly SectionId[];
}[] = [
  {
    id: "dictation",
    labelKey: "nav.voice_short",
    fallback: "Voice",
    Icon: SpeechIcon,
    also: ["dictionary", "voice-language", "voice-api-keys"],
  },
  {
    id: "visualization",
    labelKey: "nav.visualization",
    fallback: "Nodes",
    Icon: NodesIcon,
    also: [],
  },
  {
    id: "plugins",
    labelKey: "nav.plugins",
    fallback: "Plugins",
    Icon: ExtensionsIcon,
    also: ["skills", "mcps"],
  },
];

function SidebarNavRow({
  item,
  active,
  onSelect,
}: {
  item: (typeof PRIMARY_SECTIONS)[number];
  active: SectionId;
  onSelect: (id: SectionId) => void;
}) {
  const t = useT();
  const prefetch = useSectionPrefetch(item.id);
  const raw = t(item.labelKey);
  const label = raw === item.labelKey ? item.fallback : raw;
  const isCurrent = active === item.id || item.also.includes(active);
  const Icon = item.Icon;

  return (
    <button
      type="button"
      {...prefetch}
      data-testid={`sidebar-shortcut-${item.id}`}
      data-tour={`nav-${item.id}`}
      onClick={() => onSelect(item.id)}
      aria-current={isCurrent ? "page" : undefined}
      className={cn(NAV_ROW, FOCUS_RING, isCurrent && NAV_ROW_ACTIVE)}
    >
      <Icon
        aria-hidden
        strokeWidth={1.75}
        className={cn(
          "h-4 w-4 shrink-0",
          isCurrent ? "text-foreground-strong" : "text-muted-foreground",
        )}
      />
      <span className="min-w-0 flex-1 truncate">{label}</span>
    </button>
  );
}

/**
 * Top section of the unified sidebar:
 *  1. Compact mode switch pill (Threads / Grid) aligned cleanly in the top header.
 *  2. Prominent "+ New" button to start a new coding-agent thread.
 *  3. Streamlined navigation: Search, Voice, Nodes, Plugins, Dodaios.
 */
export function SidebarHead() {
  const t = useT();
  const active = useEventStore((s) => s.activeSection);
  const setActive = useEventStore((s) => s.setActiveSection);
  const layout = useIdeThreadsStore((state) => state.layout);
  const setLayout = useIdeThreadsStore((state) => state.setLayout);
  const search = t("quick_switch.sidebar_search");

  const switchToMode = (next: "threads" | "grid") => {
    setLayout(next);
    if (active !== "agentic-ide") {
      setActive("agentic-ide");
    }
  };

  const settingsOverlayOpen = (SETTINGS_HUB_IDS as readonly string[]).includes(active);

  return (
    <div data-testid="sidebar-head" className="shrink-0 select-none px-2.5">
      {/* Compact mode switch pill aligned in the top caption row beside the back/forward buttons */}
      <div className={cn("relative mb-2.5 flex h-7 items-center justify-end", !settingsOverlayOpen && "z-[130]")}>
        <div
          role="group"
          aria-label={t("ide_threads.layout_aria")}
          data-testid="sidebar-mode-pill"
          className="inline-flex items-center rounded-lg border border-border/70 bg-background/60 p-0.5"
        >
          <button
            type="button"
            data-testid="sidebar-mode-threads"
            aria-pressed={layout === "threads"}
            title={t("ide_threads.layout_chat_short")}
            onClick={() => switchToMode("threads")}
            className={cn(
              "inline-flex h-6 w-7 items-center justify-center rounded-md transition-colors",
              FOCUS_RING,
              layout === "threads"
                ? "bg-secondary text-foreground-strong shadow-xs"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            <MessagesSquare className="h-3.5 w-3.5" aria-hidden />
          </button>
          <button
            type="button"
            data-testid="sidebar-mode-grid"
            aria-pressed={layout === "grid"}
            title={t("ide_threads.layout_grid_short")}
            onClick={() => switchToMode("grid")}
            className={cn(
              "inline-flex h-6 w-7 items-center justify-center rounded-md transition-colors",
              FOCUS_RING,
              layout === "grid"
                ? "bg-secondary text-foreground-strong shadow-xs"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            <Code2 className="h-3.5 w-3.5" aria-hidden />
          </button>
        </div>
      </div>

      {/* Prominent "+ New" button */}
      <button
        type="button"
        data-testid="sidebar-new-chat"
        onClick={startCodingChat}
        className={cn(
          "mb-2 flex h-9 w-full items-center gap-2.5 rounded-lg border border-border/65 bg-secondary/70 px-3 text-left text-[13.5px] font-medium text-foreground-strong transition-colors hover:bg-secondary",
          FOCUS_RING,
        )}
      >
        <Plus className="h-4 w-4 shrink-0 text-foreground-strong" strokeWidth={2} aria-hidden />
        <span className="min-w-0 flex-1 truncate">{t("sidebar.new_chat")}</span>
      </button>

      {/* Streamlined navigation list: Search, Voice, Nodes, Plugins, Dodaios */}
      <nav aria-label={t("sidebar.sections")} className="flex flex-col gap-0.5">
        <button
          type="button"
          data-testid="sidebar-search"
          aria-haspopup="dialog"
          aria-label={search}
          onClick={() => useThreadSearchStore.getState().setOpen(true)}
          className={cn(NAV_ROW, FOCUS_RING)}
        >
          <Search className="h-4 w-4 shrink-0 text-muted-foreground" strokeWidth={1.75} aria-hidden />
          <span className="min-w-0 flex-1 truncate">{search}</span>
        </button>

        {PRIMARY_SECTIONS.map((item) => (
          <SidebarNavRow key={item.id} item={item} active={active} onSelect={setActive} />
        ))}

        <AssistantRow />
      </nav>
    </div>
  );
}
