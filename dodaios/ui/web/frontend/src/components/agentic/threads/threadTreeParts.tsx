import type { DragEvent, ReactNode } from "react";
import { badgeVariants } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import { useT } from "@/i18n";
import type { ThreadAsk, ThreadRowState } from "./threadModel";

/** The small parts every list of the thread tree is drawn from. */

export const FOCUS_RING = "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";
/** One row of the list: the same height, inset and type for actions, projects and threads. */
export const ROW = "flex min-h-[30px] min-w-0 items-center gap-2 rounded-lg px-2 text-left text-base";
/** Where a thread's title starts: the row inset, the leading mark and the gap after it. */
export const TITLE_INSET = "pl-8";
/** A small action that only shows while its row is hovered or focused. */
export const HOVER_ACTION = cn(
  "flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-[opacity,color,background-color] hover:bg-background/70 hover:text-foreground",
  "opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 [@media(hover:none)]:opacity-100",
  FOCUS_RING,
);
/**
 * A thread row's actions sit in the row, folded to no width until the row is
 * hovered or one of the actions itself is focused; they never cover the row's
 * pull request mark, and clicking the row to open it keeps the status mark visible.
 */
export const ROW_HOVER_SHOWN = cn(
  "w-0 opacity-0 group-hover/thread:w-auto group-hover/thread:pr-1 group-hover/thread:opacity-100",
  "focus-within:w-auto focus-within:pr-1 focus-within:opacity-100",
  "[@media(hover:none)]:w-auto [@media(hover:none)]:pr-1 [@media(hover:none)]:opacity-100",
);
/** A project row's actions, likewise folded away until its row is hovered or one of them is focused. */
export const PROJECT_ACTIONS_SHOWN = "w-0 group-hover:w-auto focus-within:w-auto [@media(hover:none)]:w-auto";
/**
 * A shut folder says what its threads need in a word. While the folder's
 * actions show, the word gives them its place and a dot of its colour stays,
 * so the folder's name is never squeezed out of its own row.
 */
export const FOLDER_LABEL = "group-hover:hidden [@media(hover:none)]:hidden";
export const FOLDER_DOT = "hidden group-hover:block [@media(hover:none)]:block";
/** The status mark gives its place to the actions while the row is hovered. */
export const ROW_HOVER_HIDDEN = "group-hover/thread:hidden [@media(hover:none)]:hidden";

/** What a status label's colour says: the agent asks the person, or it has something ready for them to decide. */
export type StatusTone = "ask" | "ready";

/** The app's own badge washes, so a state reads here as it does on every other surface. */
const STATUS_TONE = { ask: "warning", ready: "success" } as const;
/** A badge cut down to a list row: lower, rounder, and never squeezed by a long title. */
export const STATUS_LABEL = "h-[18px] shrink-0 rounded-full px-1.5";

/**
 * A state written out at a row's end. It keeps its width, so a long title
 * gives way to it; `title` is the full sentence behind the short word.
 */
export function StatusLabel({ tone, text, title, status, className }: {
  tone: StatusTone; text: string; title?: string; status?: string; className?: string;
}) {
  return <span data-status={status} data-tone={tone} title={title ?? text}
    className={cn(badgeVariants({ variant: STATUS_TONE[tone] }), STATUS_LABEL, className)}>
    {text}
  </span>;
}

/** Each written state of a row: its colour, its word, and the sentence shown on hover. */
const ROW_STATE: Record<ThreadAsk, { tone: StatusTone; text: string; title: string }> = {
  question: { tone: "ask", text: "ide_threads.row_state.question", title: "ide_threads.waiting_answer" },
  approval: { tone: "ask", text: "ide_threads.row_state.approval", title: "ide_threads.waiting_approval" },
  plan: { tone: "ready", text: "ide_threads.row_state.plan", title: "ide_threads.row_state.plan_hint" },
  access: { tone: "ask", text: "ide_threads.row_state.access", title: "ide_threads.row_state.access_hint" },
};

export function ThreadSpinner({ label, status }: { label?: string; status?: "running" }) {
  return (
    <svg viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.38" strokeLinecap="round"
      role={label ? "img" : undefined} aria-label={label} aria-hidden={label ? undefined : true} data-status={status}
      className="thread-spinner h-3.5 w-3.5 shrink-0 animate-spin text-muted-foreground"
      strokeDasharray="60 100" strokeDashoffset="-20">
      <circle cx="7" cy="7" r="5.18" pathLength="100" transform="rotate(90 7 7)" />
    </svg>
  );
}

/**
 * What stands at a row's end. A word only where the thread waits for the
 * person: a question, an approval or a sign-in in the warning colour, a plan
 * to decide on in the colour of something ready. A thread that works keeps
 * its spinner, whatever it is busy with; news since the last look is a dot;
 * a thread at rest shows nothing.
 */
export function StatusMark({ status, className }: { status: ThreadRowState; className?: string }) {
  const t = useT();
  if (status === "idle") return null;
  if (status === "running") {
    return <ThreadSpinner label={t("ide_threads.sub_status_running")} status={status} />;
  }
  if (status === "unseen") {
    return <span role="img" aria-label={t("ide_threads.new_activity")} title={t("ide_threads.new_activity")} data-status="unseen" className="h-2 w-2 shrink-0 rounded-full bg-accent" />;
  }
  const look = ROW_STATE[status];
  return <StatusLabel tone={look.tone} text={t(look.text)} title={t(look.title)} status={status} className={className} />;
}

const DOT_TONE: Record<StatusTone, string> = { ask: "bg-warning", ready: "bg-success" };

/** The same state as a dot of its colour, for a place too narrow for the word; the word is its name. */
export function StatusDot({ status, className }: { status: ThreadAsk; className?: string }) {
  const t = useT();
  const look = ROW_STATE[status];
  return <span role="img" aria-label={t(look.text)} title={t(look.title)} data-status-dot={status}
    className={cn("h-2 w-2 shrink-0 rounded-full", DOT_TONE[look.tone], className)} />;
}

/** A quiet heading over a group of rows, with its own small actions on the right. The space above it is what sets the group apart. */
export function SectionLabel({ label, children }: { label: string; children?: ReactNode }) {
  return <div className="flex h-12 items-end justify-between gap-2 pb-2 pl-2 pr-1 text-base font-medium text-muted-foreground/75">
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
