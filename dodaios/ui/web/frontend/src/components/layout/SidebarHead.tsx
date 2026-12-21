import { lazy, Suspense, useState } from "react";
import { GitPullRequest, Plus, Search, Trees } from "lucide-react";
import { AssistantRow } from "@/components/layout/AssistantRow";
import { NewChatProjectPicker, useNewChatPicker } from "@/components/agentic/threads/NewChatProjectPicker";
import { ExtensionsIcon, NodesIcon, SpeechIcon } from "@/components/icons/sectionIcons";
import { QuickTooltip } from "@/components/ui/tooltip";
import { useSectionPrefetch } from "@/hooks/useSectionPrefetch";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { openCanopyWindow } from "@/lib/canopyWindow";
import { useEventStore, type SectionId } from "@/store/events";
import { useThreadSearchStore } from "@/store/threadSearch";
import type { LucideIcon } from "lucide-react";

const CanopyDialog = lazy(() => import("@/views/CanopyDialog"));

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
    id: "code-review",
    labelKey: "nav.code_review",
    fallback: "Code Review",
    Icon: GitPullRequest,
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
 *  1. Top caption clearance row (matches TopBar's nav & Chat/Grid controls).
 *  2. Prominent "+ New" button to start a new coding-agent thread.
 *  3. Streamlined navigation: Search, Voice, Nodes, Code Review, Plugins.
 */
export function SidebarHead() {
  const t = useT();
  const [canopyOpen, setCanopyOpen] = useState(false);
  const newChat = useNewChatPicker();
  const active = useEventStore((s) => s.activeSection);
  const setActive = useEventStore((s) => s.setActiveSection);
  const search = t("quick_switch.sidebar_search");

  return (
    <div data-testid="sidebar-head" className="shrink-0 select-none px-2.5">
      {/* Clearance for the fixed TopBar caption controls (sidebar/nav + Chat/Grid toggle) */}
      <div className="mb-2.5 h-7" aria-hidden />

      <div className="flex items-start gap-1.5">
        <AssistantRow prominent />
        <QuickTooltip content={t("sidebar.canopy.tip")} className="flex shrink-0">
          <button
            type="button"
            data-testid="sidebar-canopy"
            aria-label={t("sidebar.canopy.title")}
            aria-description={t("sidebar.canopy.window")}
            aria-expanded={canopyOpen}
            onClick={() => {
              void openCanopyWindow().then((opened) => {
                if (!opened) setCanopyOpen(true);
              });
            }}
            className={cn(
              "grid h-9 w-9 place-items-center rounded-lg border border-border/65 bg-secondary/70 text-foreground/90 transition-colors hover:bg-secondary hover:text-foreground-strong",
              FOCUS_RING,
            )}
          >
            <Trees aria-hidden className="h-[18px] w-[18px]" strokeWidth={1.75} />
          </button>
        </QuickTooltip>
      </div>
      {canopyOpen && (
        <Suspense fallback={null}>
          <CanopyDialog onClose={() => setCanopyOpen(false)} />
        </Suspense>
      )}

      {/* Streamlined navigation list: + New coding chat, Search, Voice, Nodes, Code Review, Plugins */}
      <nav aria-label={t("sidebar.sections")} className="flex flex-col gap-0.5">
        <button
          ref={newChat.anchor}
          type="button"
          data-testid="sidebar-new-chat"
          aria-haspopup="dialog"
          aria-expanded={newChat.open}
          onClick={newChat.start}
          className={cn(NAV_ROW, FOCUS_RING)}
        >
          <Plus className="h-4 w-4 shrink-0 text-muted-foreground" strokeWidth={1.75} aria-hidden />
          <span className="min-w-0 flex-1 truncate">{t("sidebar.new_chat")}</span>
        </button>
        <NewChatProjectPicker anchor={newChat.anchor} open={newChat.open} onClose={newChat.close} />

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
      </nav>
    </div>
  );
}
