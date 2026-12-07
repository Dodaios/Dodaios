/**
 * One entry of the learning book. Every loop's entry has the same four parts:
 * what it is, where it comes from (a link into that loop's own page), what it
 * was expected to do, and what was seen so far. "Take back" and "Lock" appear
 * where the loop offers them and call the loop's own routes.
 */
import { Loader2, Lock } from "lucide-react";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import type { BookAction, BookEntry } from "@/lib/learningBookApi";
import { relativeTime } from "../selfBuild/shared";
import { evidenceWords, expectedWords, kindWord, loopName, seenWords, stateWord, whatWords } from "./words";

const BUTTON =
  "inline-flex h-7 items-center gap-1.5 rounded-md border border-border-strong px-2.5 text-sm font-medium text-foreground transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50";

/** The mark before a state: live is green, a trial is still open, the rest is over. */
function StateMark({ state }: { state: string }) {
  if (state === "locked") return <Lock aria-hidden className="h-3 w-3 shrink-0 text-muted-foreground" />;
  return (
    <span
      aria-hidden
      className={cn(
        "inline-block h-2 w-2 shrink-0 rounded-[1px]",
        state === "in_effect"
          ? "bg-success"
          : state === "on_trial"
            ? "bg-warning"
            : "border border-border-strong bg-transparent",
      )}
    />
  );
}

export function EntryRow({
  entry,
  locale,
  now,
  isNew,
  busy,
  onOpen,
  onAction,
}: {
  entry: BookEntry;
  locale: string;
  now: number;
  /** Newer than the person's last look. */
  isNew: boolean;
  /** One of this entry's buttons is working. */
  busy: boolean;
  /** Open the entry in its loop's own page. */
  onOpen: () => void;
  onAction: (action: BookAction) => void;
}) {
  const t = useT();
  const what = whatWords(t, entry, locale);
  const loop = loopName(t, entry.loop);
  const evidence = evidenceWords(t, entry);
  const { take_back: takeBack, lock } = entry.actions;
  const over = entry.state === "taken_back" || entry.state === "archived";
  return (
    <li
      data-testid="lb-entry"
      data-entry-id={entry.id}
      data-loop={entry.loop}
      data-track={entry.track}
      data-state={entry.state}
      className="flex flex-col gap-3 px-4 py-4 sm:flex-row sm:items-start sm:gap-5"
    >
      <div className="min-w-0 flex-1">
        <p
          data-testid="lb-what"
          className={cn(
            "whitespace-pre-line text-[15px] font-medium leading-snug",
            over ? "text-muted-foreground" : "text-foreground-strong",
          )}
        >
          {what}
        </p>
        <p className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-meta text-muted-foreground">
          <span className="inline-flex items-center gap-1.5" data-testid="lb-state">
            <StateMark state={entry.state} />
            <span className={cn(!over && "text-foreground")}>{stateWord(t, entry.state)}</span>
          </span>
          <span aria-hidden>·</span>
          <span>{kindWord(t, entry.kind)}</span>
          {entry.at_ms > 0 && (
            <>
              <span aria-hidden>·</span>
              <time dateTime={new Date(entry.at_ms).toISOString()}>{relativeTime(entry.at_ms, locale, now)}</time>
            </>
          )}
          {isNew && (
            <span
              data-testid="lb-new"
              className="rounded-full border border-info px-1.5 text-[11px] font-medium leading-[1.4] text-info"
            >
              {t("learning_book.entry.new")}
            </span>
          )}
        </p>
        <dl className="mt-2.5 grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1 text-body">
          <dt className="text-muted-foreground">{t("learning_book.field.from")}</dt>
          <dd className="min-w-0 text-foreground" data-testid="lb-from">
            <button
              type="button"
              data-testid="lb-open"
              onClick={onOpen}
              aria-label={fill(t("learning_book.entry.open"), { loop })}
              className="rounded-sm text-accent hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              {loop}
            </button>
            {evidence && <span className="text-muted-foreground"> · {evidence}</span>}
          </dd>
          <dt className="text-muted-foreground">{t("learning_book.field.expected")}</dt>
          <dd className="min-w-0 text-foreground" data-testid="lb-expected">
            {expectedWords(t, entry, locale)}
          </dd>
          <dt className="text-muted-foreground">{t("learning_book.field.seen")}</dt>
          <dd
            className={cn("min-w-0 tabular-nums", entry.observed.measured ? "text-foreground" : "text-muted-foreground")}
            data-testid="lb-seen"
          >
            {seenWords(t, entry)}
          </dd>
        </dl>
      </div>
      {(takeBack || lock) && (
        <div className="flex shrink-0 items-center gap-2">
          {lock && (
            <button
              type="button"
              data-testid="lb-lock"
              disabled={busy}
              title={t("learning_book.action.lock_effect")}
              aria-label={fill(t("learning_book.action.named"), {
                action: t(lock.locked ? "learning_book.action.unlock" : "learning_book.action.lock"),
                what,
              })}
              onClick={() => onAction(lock)}
              className={BUTTON}
            >
              {t(lock.locked ? "learning_book.action.unlock" : "learning_book.action.lock")}
            </button>
          )}
          {takeBack && (
            <button
              type="button"
              data-testid="lb-take-back"
              disabled={busy}
              aria-label={fill(t("learning_book.action.named"), { action: t("learning_book.action.take_back"), what })}
              onClick={() => onAction(takeBack)}
              className={BUTTON}
            >
              {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />}
              {t("learning_book.action.take_back")}
            </button>
          )}
        </div>
      )}
    </li>
  );
}
