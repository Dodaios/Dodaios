import { LayoutGrid, MessagesSquare } from "lucide-react";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { useIdeThreadsStore, type IdeLayout } from "@/store/ideThreads";
import { showCodingGrid, showCodingThreads } from "./openCodingThread";

/**
 * Each layout's short segment label and full tooltip/aria name for screen
 * readers; both are locale keys translated where rendered.
 */
const CHOICES: { choice: IdeLayout; labelKey: string; titleKey: string; Icon: typeof LayoutGrid }[] = [
  { choice: "threads", labelKey: "ide_threads.layout_chat_short", titleKey: "ide_threads.layout_threads", Icon: MessagesSquare },
  { choice: "grid", labelKey: "ide_threads.layout_grid_short", titleKey: "ide_threads.layout_grid", Icon: LayoutGrid },
];

const SEGMENT =
  "flex h-5 min-w-0 items-center justify-center gap-1 rounded-[4px] px-1.5 text-[11px] font-medium leading-none transition-colors " +
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";
const SEGMENT_ON = "bg-background text-foreground shadow-sm";
const SEGMENT_OFF = "text-muted-foreground hover:text-foreground";

/**
 * Chat or Grid — the two faces of the Agentic IDE, seated in the sidebar's
 * Projects header row so switching stays one click away while keeping the
 * shared project and thread list intact.
 */
export function IdeLayoutSwitch({ className }: { className?: string }) {
  const t = useT();
  const layout = useIdeThreadsStore((state) => state.layout);

  const select = (choice: IdeLayout) => {
    if (choice === "grid") showCodingGrid();
    else showCodingThreads();
  };

  return (
    <div
      role="radiogroup"
      aria-label={t("ide_threads.layout_aria")}
      data-testid="ide-layout-switch"
      className={cn(
        "inline-flex h-6 shrink-0 items-center gap-0.5 rounded-md border border-border/80 bg-secondary/70 p-[2px]",
        className,
      )}
    >
      {CHOICES.map(({ choice, labelKey, titleKey, Icon }) => {
        const title = t(titleKey);
        const on = layout === choice;
        return (
          <button
            key={choice}
            type="button"
            role="radio"
            data-testid={`ide-layout-${choice}`}
            aria-checked={on}
            aria-label={title}
            title={title}
            onClick={() => select(choice)}
            className={cn(SEGMENT, on ? SEGMENT_ON : SEGMENT_OFF)}
          >
            <Icon aria-hidden strokeWidth={1.75} className="h-3 w-3 shrink-0" />
            <span className="truncate">{t(labelKey)}</span>
          </button>
        );
      })}
    </div>
  );
}
