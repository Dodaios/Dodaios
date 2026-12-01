import type { DragEvent, ReactNode } from "react";
import { Loader2, MessageCircleQuestion, ShieldQuestion } from "lucide-react";
import { cn } from "@/lib/utils";
import { useT } from "@/i18n";
import type { ThreadStatus } from "./threadModel";

/** The small parts every list of the thread tree is drawn from. */

export const FOCUS_RING = "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";
/** One row of the list: the same height, inset and type for actions, projects and threads. */
export const ROW = "flex min-h-8 min-w-0 items-center gap-2.5 rounded-md px-2 text-left text-base";
/** Where a thread's title starts: the row inset, the leading mark and the gap after it. */
export const TITLE_INSET = "pl-[34px]";
/** A small action that only shows while its row is hovered or focused. */
export const HOVER_ACTION = cn(
  "flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-[opacity,color,background-color] hover:bg-background/70 hover:text-foreground",
  "opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 [@media(hover:none)]:opacity-100",
  FOCUS_RING,
);
/**
 * A start row at the top of the list, drawn like the app's main navigation:
 * a bright label after an 18px mark of its own (ThreadStartIcons), no frame.
 * The mark sits a step quieter than the label and brightens with the row.
 * Inset, icon and gap still add up to TITLE_INSET, so the labels line up
 * with the projects' names.
 */
export const ACTION_ROW = cn(
  "group/action flex min-h-8 w-full min-w-0 items-center gap-2 rounded-lg px-2 text-left text-base text-foreground transition-colors hover:bg-secondary",
  FOCUS_RING,
);
export const ACTION_ICON = "h-[18px] w-[18px] shrink-0 text-foreground-secondary transition-colors group-hover/action:text-foreground";
/**
 * A thread row's actions sit in the row, folded to no width until the row is
 * hovered or focused; they never cover the row's pull request mark.
 */
export const ROW_HOVER_SHOWN = cn(
  "w-0 opacity-0 group-hover/thread:w-auto group-hover/thread:pr-1 group-hover/thread:opacity-100",
  "group-focus-within/thread:w-auto group-focus-within/thread:pr-1 group-focus-within/thread:opacity-100",
  "[@media(hover:none)]:w-auto [@media(hover:none)]:pr-1 [@media(hover:none)]:opacity-100",
);
/** A project row's actions, likewise folded away until its row is hovered or focused. */
export const PROJECT_ACTIONS_SHOWN = "w-0 group-hover:w-auto group-focus-within:w-auto [@media(hover:none)]:w-auto";
/** The status mark gives its place to the actions. */
export const ROW_HOVER_HIDDEN = "group-hover/thread:hidden group-focus-within/thread:hidden [@media(hover:none)]:hidden";

/**
 * The mark at a row's end: what the thread is doing. A thread whose agent
 * needs the person (a question, an approval) shows the same icon as the card
 * waiting in its chat, in the warning colour, so it stands out in the list.
 */
export function StatusMark({ status }: { status: ThreadStatus }) {
  const t = useT();
  if (status === "question" || status === "approval") {
    const Icon = status === "question" ? MessageCircleQuestion : ShieldQuestion;
    const label = t(status === "question" ? "ide_threads.waiting_answer" : "ide_threads.waiting_approval");
    return <span role="img" aria-label={label} title={label} data-status={status} className="flex shrink-0 items-center">
      <Icon aria-hidden className="h-3.5 w-3.5 text-warning" strokeWidth={2} />
    </span>;
  }
  if (status === "running") {
    return <Loader2 role="img" aria-label={t("ide_threads.sub_status_running")} data-status="running" className="h-3.5 w-3.5 shrink-0 animate-spin text-muted-foreground" />;
  }
  if (status === "unseen") {
    return <span role="img" aria-label={t("ide_threads.new_activity")} title={t("ide_threads.new_activity")} data-status="unseen" className="h-2 w-2 shrink-0 rounded-full bg-accent" />;
  }
  return null;
}

/** A quiet heading over a group of rows, with its own small actions on the right. */
export function SectionLabel({ label, children }: { label: string; children?: ReactNode }) {
  return <div className="flex min-h-8 items-end justify-between gap-2 pb-1 pl-2 pr-1 pt-3 text-sm text-muted-foreground">
    <span className="truncate">{label}</span>
    {children && <div className="flex items-center gap-0.5">{children}</div>}
  </div>;
}

/**
 * Where a project's threads cross into an earlier day: the day's name at the
 * titles' inset and a hairline to the row's end. Quieter than a section label,
 * so the list still reads as one.
 */
export function DayLine({ label }: { label: string }) {
  return <div role="separator" aria-label={label} data-testid="thread-day-line"
    className={cn("flex h-6 select-none items-center gap-2 pr-2 pt-1", TITLE_INSET)}>
    <span className="shrink-0 text-micro text-muted-foreground/70">{label}</span>
    <span aria-hidden className="h-px min-w-0 flex-1 bg-border/70" />
  </div>;
}

/** Whether a drag is over the upper half of the row it hovers. */
export function dropAbove(event: DragEvent<HTMLElement>): boolean {
  const rect = event.currentTarget.getBoundingClientRect();
  return event.clientY - rect.top < rect.height / 2;
}
