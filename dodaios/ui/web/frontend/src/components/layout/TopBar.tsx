import { useEventStore } from "@/store/events";
import { CodingModeBadge } from "@/components/layout/CodingModeBadge";
import { SectionNavButtons } from "@/components/layout/SectionNavButtons";
import { LayoutMenuButton } from "@/components/layout/tiling/LayoutMenuButton";
import { AssistantPanelToggle } from "@/components/home/AssistantPanelToggle";
import { IDE_SECTIONS } from "@/lib/ideSections";
import { IdeSidePanelToggle } from "@/components/agentic/sidePanel/IdeSidePanelToggle";
import { ThreadTerminalToggle } from "@/components/agentic/threads/ThreadTerminalToggle";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useHomeStore } from "@/store/home";
import { useDesktopChrome, WindowControls } from "@/components/layout/WindowControls";

// Extracted to `./UpdateButton` so sidebar lazy-loading never pulls the updater
// into the startup entry chunk; re-exported here for tests and existing callers.
export { UpdateButton } from "./UpdateButton";

/**
 * The window's title strip, on every screen.
 *
 * One thin row at the top of the window: back/forward at the left, the empty
 * middle to drag the window, and minimize, maximize and close at the right.
 * Beside the window buttons stand the toggles of what the main area shows: a
 * coding thread's terminal drawer and side panel, or the assistant's panel
 * beside its conversation.
 */
export function TopBar() {
  const chrome = useDesktopChrome();
  const solo = useEventStore((s) => s.solo);
  const controls = chrome.frameless ? chrome.controls : "none";

  return (
    <div
      data-testid="window-caption"
      className="pointer-events-auto fixed inset-x-0 top-0 z-[120] flex h-8 items-stretch bg-transparent"
    >
      {controls === "leading" && (
        <WindowControls controls={controls} maximized={chrome.maximized} onCommand={chrome.command} />
      )}
      <SectionNavButtons />
      {/* Arrange sections side by side; tool windows show one view only. */}
      {!solo && <LayoutMenuButton />}
      <div
        className="pywebview-drag-region min-w-0 flex-1"
        onDoubleClick={() => {
          if (chrome.frameless) chrome.command("maximize");
        }}
      />
      <div className="flex shrink-0 items-center">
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
 * The toggles that belong to what the main area shows, always at the same
 * place. Over a coding thread: the terminal drawer in the thread layout (the
 * grid is all terminals already, and a maximized side panel covers the
 * thread), then the side panel in every layout. Over the assistant's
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
      {threads && !panelCovers && <ThreadTerminalToggle />}
      <IdeSidePanelToggle />
    </div>
  );
}
