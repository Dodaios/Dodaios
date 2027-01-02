import { LayoutGrid, Menu, MessagesSquare } from "lucide-react";
import { useEventStore } from "@/store/events";
import { CodingModeBadge } from "@/components/layout/CodingModeBadge";
import { EmergencyStopButton } from "@/components/layout/EmergencyStopButton";
import { ReadAloudBadge } from "@/components/layout/ReadAloudBadge";
import { LayoutMenuButton } from "@/components/layout/tiling/LayoutMenuButton";
import { SectionNavButtons } from "@/components/layout/SectionNavButtons";
import { AssistantPanelToggle } from "@/components/home/AssistantPanelToggle";
import { IDE_SECTIONS } from "@/lib/ideSections";
import { IdeSidePanelToggle } from "@/components/agentic/sidePanel/IdeSidePanelToggle";
import { setProjectChatHost, setThreadActionsHost } from "@/store/threadActionsHost";
import { ThreadTerminalToggle } from "@/components/agentic/threads/ThreadTerminalToggle";
import { showCodingGrid, showCodingThreads } from "@/components/agentic/threads/openCodingThread";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useHomeStore } from "@/store/home";
import { useDesktopChrome, WindowControls } from "@/components/layout/WindowControls";

/**
 * The window's title strip, on every screen.
 *
 * One thin row at the top of the window: back/forward and the Chat/Grid mode
 * switch at the left, the empty middle to drag the window, and minimize,
 * maximize and close at the right. Beside the window buttons stand the toggles
 * of what the main area shows: the IDE's chat, terminal drawer and side
 * panel, or the assistant's panel beside its conversation.
 */
export function TopBar({ onOpenNavigation }: { onOpenNavigation?: () => void } = {}) {
  const t = useT();
  const chrome = useDesktopChrome();
  const solo = useEventStore((s) => s.solo);
  const preview = document.querySelector<HTMLMetaElement>("meta#preview-identity")?.content;
  const controls = chrome.frameless ? chrome.controls : "none";

  return (
    <div
      data-testid="window-caption"
      className="pointer-events-auto fixed inset-x-0 top-0 z-[120] flex h-8 items-stretch bg-transparent"
    >
      {controls === "leading" && (
        <WindowControls controls={controls} maximized={chrome.maximized} onCommand={chrome.command} />
      )}
      {onOpenNavigation && (
        <button
          type="button"
          data-testid="topbar-mobile-menu"
          className="inline-flex w-10 shrink-0 items-center justify-center text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring md:hidden"
          aria-label={t("topbar.sidebar_show")}
          aria-haspopup="dialog"
          onClick={onOpenNavigation}
        >
          <Menu className="h-5 w-5" aria-hidden />
        </button>
      )}
      <div className={onOpenNavigation ? "hidden md:flex" : "flex"}><SectionNavButtons /></div>
      <IdeModeToggle />
      {/* Arrange sections side by side; tool windows show one view only. */}
      {!solo && <LayoutMenuButton />}
      <div
        className="pywebview-drag-region flex min-w-0 flex-1 items-center justify-center"
        onDoubleClick={() => {
          if (chrome.frameless) chrome.command("maximize");
        }}
      >
        {preview && (
          <span className="pointer-events-none flex min-w-0 items-center gap-2 px-3">
            <span className="rounded-sm bg-accent/20 px-1.5 py-0.5 text-[10px] font-semibold tracking-wider text-accent">DEV</span>
            <span data-testid="preview-caption" className="truncate text-xs text-muted-foreground">
              {preview}
            </span>
          </span>
        )}
      </div>
      <div className="flex shrink-0 items-center gap-1">
        <ReadAloudBadge />
        <EmergencyStopButton />
        <CodingModeBadge />
        <CaptionPanelToggles />
        {controls === "trailing" && (
          <WindowControls controls={controls} maximized={chrome.maximized} onCommand={chrome.command} />
        )}
      </div>
    </div>
  );
}

/**
 * Segmented Chat / Grid workspace switch in the top caption bar.
 *
 * Sits beside the navigation buttons (outside `.pywebview-drag-region`) so
 * clicks are never swallowed by the Electron/pywebview window drag region and
 * remain reachable even when the sidebar is collapsed.
 */
function IdeModeToggle() {
  const t = useT();
  const solo = useEventStore((s) => s.solo);
  const layout = useIdeThreadsStore((s) => s.layout);
  if (solo) return null;

  const chatLabel = t("ide_threads.layout_chat_short");
  const gridLabel = t("ide_threads.layout_grid_short");

  return (
    <div className="flex shrink-0 items-center pl-1.5">
      <div
        role="group"
        aria-label={t("ide_threads.layout_aria")}
        data-testid="topbar-mode-switch"
        className="inline-flex h-6 items-center rounded-lg border border-border/70 bg-background/60 p-0.5"
      >
        <button
          type="button"
          data-testid="topbar-mode-chat"
          aria-pressed={layout === "threads"}
          title={chatLabel}
          onClick={() => showCodingThreads()}
          className={cn(
            "inline-flex h-5 items-center gap-1 rounded-md px-2 text-[11.5px] font-medium leading-none transition-colors",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            layout === "threads"
              ? "bg-secondary text-foreground-strong shadow-xs"
              : "text-muted-foreground hover:text-foreground",
          )}
        >
          <MessagesSquare className="h-3.5 w-3.5 shrink-0" aria-hidden />
          <span>{chatLabel}</span>
        </button>
        <button
          type="button"
          data-testid="topbar-mode-grid"
          aria-pressed={layout === "grid"}
          title={gridLabel}
          onClick={() => showCodingGrid()}
          className={cn(
            "inline-flex h-5 items-center gap-1 rounded-md px-2 text-[11.5px] font-medium leading-none transition-colors",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            layout === "grid"
              ? "bg-secondary text-foreground-strong shadow-xs"
              : "text-muted-foreground hover:text-foreground",
          )}
        >
          <LayoutGrid className="h-3.5 w-3.5 shrink-0" aria-hidden />
          <span>{gridLabel}</span>
        </button>
      </div>
    </div>
  );
}

/**
 * The toggles that belong to what the main area shows, always at the same
 * place. In every IDE layout: chat, terminal drawer, then the side panel.
 * The project actions belong only to the visible thread. Over the assistant's
 * conversation: its panel. A page with no panel of its own shows none.
 */
function CaptionPanelToggles() {
  const onIde = useEventStore((s) => IDE_SECTIONS.includes(s.activeSection));
  // An agent's own chat on the front page has no panel beside it.
  const onChats = useEventStore((s) => s.activeSection === "chats");
  const ownChat = useHomeStore((s) => s.agentChatId === null);
  const onAssistant = onChats && ownChat;
  const threads = useIdeThreadsStore((s) => s.layout === "threads");
  const panelCovers = useIdeSidePanelStore((s) => s.open && s.maximized);
  if (onAssistant) return <AssistantPanelToggle />;
  if (!onIde) return null;
  return (
    <div className="flex items-center gap-0.5">
      {threads && !panelCovers && <div ref={setThreadActionsHost} />}
      <div ref={setProjectChatHost} className="contents" />
      <ThreadTerminalToggle />
      <IdeSidePanelToggle />
    </div>
  );
}
