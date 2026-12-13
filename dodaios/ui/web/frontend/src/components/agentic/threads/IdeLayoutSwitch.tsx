import { LayoutGrid, MessagesSquare } from "lucide-react";
import { cn } from "@/lib/utils";
import { useT } from "@/i18n";
import { useIdeThreadsStore, type IdeLayout } from "@/store/ideThreads";
import { showCodingGrid, showCodingThreads } from "./openCodingThread";

/**
 * Chat first: it is the default face the IDE opens on. `labelKey` is the short
 * word shown in the switch, `titleKey` the full name for tooltips and screen
 * readers; both are locale keys translated where rendered.
 */
const CHOICES: { choice: IdeLayout; labelKey: string; titleKey: string; Icon: typeof LayoutGrid }[] = [
  { choice: "threads", labelKey: "ide_threads.layout_chat_short", titleKey: "ide_threads.layout_threads", Icon: MessagesSquare },
  { choice: "grid", labelKey: "ide_threads.layout_grid_short", titleKey: "ide_threads.layout_grid", Icon: LayoutGrid },
];

const SEGMENT =
  "flex h-5.5 min-w-0 items-center justify-center gap-1.5 rounded-full px-2.5 text-xs font-medium transition-colors " +
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";
const SEGMENT_ON = "bg-background text-foreground-strong shadow-rim";
const SEGMENT_OFF = "text-muted-foreground hover:text-foreground";

/**
 * Chat or Grid — the two faces of the Agentic IDE, centred in the window
 * caption whenever the IDE is on screen so switching stays one click away even
 * when the sidebar is folded shut.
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
        "inline-flex h-7 items-center gap-0.5 rounded-full border border-border bg-secondary/70 p-[2px] shadow-rim dark:bg-card",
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
            <Icon aria-hidden strokeWidth={1.75} className="h-3.5 w-3.5 shrink-0" />
            <span className="truncate">{t(labelKey)}</span>
          </button>
        );
      })}
    </div>
  );
}
