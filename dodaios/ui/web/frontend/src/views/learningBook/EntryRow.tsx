/**
 * One row of the learning book: a state icon, a title on one line, one quiet
 * line of facts ending in the time, and a dot when it is new since the last
 * look. The whole row opens the entry's detail; a row has no button of its own.
 */
import { Archive, CircleCheck, FlaskConical, Lock, Undo2, type LucideIcon } from "lucide-react";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import type { BookEntry } from "@/lib/learningBookApi";
import { relativeTime } from "../selfBuild/shared";
import { kindWord, loopName, stateWord, whatWords } from "./words";

/** Glyph and tone together: a state is never told by colour alone. */
const STATE: Record<string, { icon: LucideIcon; tone: string }> = {
  on_trial: { icon: FlaskConical, tone: "text-warning" },
  in_effect: { icon: CircleCheck, tone: "text-success" },
  locked: { icon: Lock, tone: "text-foreground" },
  taken_back: { icon: Undo2, tone: "text-muted-foreground" },
  archived: { icon: Archive, tone: "text-muted-foreground" },
};

export function StateIcon({ state, className }: { state: string; className?: string }) {
  const { icon: Icon, tone } = STATE[state] ?? STATE.in_effect;
  return <Icon aria-hidden strokeWidth={1.75} className={cn("h-4 w-4 shrink-0", tone, className)} />;
}

/**
 * The facts under a title, joined by " · " and ending in the time of the state
 * they name: when it was learned or went into effect, or, for an entry that
 * ended, when it ended. The row keeps its place in the list either way.
 */
export function metaWords(t: (key: string) => string, entry: BookEntry, locale: string, now: number): string {
  const facts = [loopName(t, entry.loop), kindWord(t, entry.kind), stateWord(t, entry.state)];
  const when = entry.ended_ms ?? entry.at_ms;
  if (when > 0) facts.push(relativeTime(when, locale, now));
  return facts.join(" · ");
}

export function EntryRow({
  entry,
  locale,
  now,
  isNew,
  onOpen,
}: {
  entry: BookEntry;
  locale: string;
  now: number;
  /** Newer than the person's last look. */
  isNew: boolean;
  /** Open the entry's detail. */
  onOpen: () => void;
}) {
  const t = useT();
  const over = entry.state === "taken_back" || entry.state === "archived";
  return (
    <li
      data-testid="lb-entry"
      data-entry-id={entry.id}
      data-loop={entry.loop}
      data-track={entry.track}
      data-state={entry.state}
    >
      <button
        type="button"
        data-testid="lb-row"
        aria-haspopup="dialog"
        onClick={onOpen}
        className="flex w-full items-start gap-3 px-4 py-3 text-left transition-colors hover:bg-secondary focus-visible:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
      >
        <StateIcon state={entry.state} className="mt-[3px]" />
        <span className="min-w-0 flex-1">
          <span
            data-testid="lb-what"
            className={cn(
              "block truncate text-[15px] font-semibold leading-snug",
              over ? "text-muted-foreground" : "text-foreground-strong",
            )}
          >
            {whatWords(t, entry, locale)}
          </span>
          <span data-testid="lb-meta" className="mt-0.5 block truncate text-meta text-muted-foreground">
            {metaWords(t, entry, locale, now)}
          </span>
        </span>
        {isNew && (
          <span data-testid="lb-new" className="mt-2 flex shrink-0 items-center">
            <span aria-hidden className="h-2 w-2 rounded-full bg-accent" />
            <span className="sr-only">{t("learning_book.entry.new")}</span>
          </span>
        )}
      </button>
    </li>
  );
}
