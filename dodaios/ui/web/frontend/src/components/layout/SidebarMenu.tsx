import type { RefObject } from "react";
import { Check, LayoutGrid, MessagesSquare } from "lucide-react";
import { showCodingGrid, showCodingThreads } from "@/components/agentic/threads/openCodingThread";
import { ThreadPopover } from "@/components/agentic/threads/ThreadPopover";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { useIdeThreadsStore, type IdeLayout } from "@/store/ideThreads";

const CHOICES: { choice: IdeLayout; titleKey: string; descKey: string; Icon: typeof LayoutGrid }[] = [
  { choice: "threads", titleKey: "ide_threads.layout_chat_short", descKey: "ide_threads.layout_chat_desc", Icon: MessagesSquare },
  { choice: "grid", titleKey: "ide_threads.layout_grid_short", descKey: "ide_threads.layout_grid_desc", Icon: LayoutGrid },
];

/**
 * The mode switcher behind the sidebar's top-left title (`Chat v` / `Grid v`).
 * Lets the person pick between Chat threads and the Terminal Grid with an icon,
 * a short description, and a checkmark on the active mode.
 */
export default function SidebarMenu({ anchor, onClose }: { anchor: RefObject<HTMLElement | null>; onClose: () => void }) {
  const t = useT();
  const layout = useIdeThreadsStore((state) => state.layout);

  const select = (choice: IdeLayout) => {
    onClose();
    if (choice === "grid") showCodingGrid();
    else showCodingThreads();
  };

  return <ThreadPopover anchor={anchor} open onClose={onClose} label={t("ide_threads.layout_aria")} width={236}>
    <div role="menu" data-testid="sidebar-menu" className="flex flex-col gap-0.5">
      {CHOICES.map(({ choice, titleKey, descKey, Icon }) => {
        const active = layout === choice;
        return (
          <button
            key={choice}
            type="button"
            role="menuitemradio"
            aria-checked={active}
            data-testid={`sidebar-mode-${choice}`}
            onClick={() => select(choice)}
            className={cn(
              "flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left transition-colors",
              "hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            )}
          >
            <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-secondary/70 text-foreground">
              <Icon aria-hidden strokeWidth={1.75} className="h-3.5 w-3.5" />
            </span>
            <span className="min-w-0 flex-1">
              <span className="block text-[13px] font-semibold leading-tight text-foreground-strong">
                {t(titleKey)}
              </span>
              <span className="mt-0.5 block text-[11.5px] leading-tight text-muted-foreground">
                {t(descKey)}
              </span>
            </span>
            {active && <Check aria-hidden strokeWidth={1.75} className="h-3.5 w-3.5 shrink-0 text-foreground" />}
          </button>
        );
      })}
    </div>
  </ThreadPopover>;
}
