/**
 * The detail of one entry, over the list. Every loop's entry has the same four
 * parts here: what it is, where it comes from (a link into that loop's own
 * page), what it was expected to do, and what was seen so far. "Take back" and
 * "Lock" appear where the loop offers them and call the loop's own routes.
 */
import * as Dialog from "@radix-ui/react-dialog";
import { ArrowLeft, Loader2 } from "lucide-react";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import type { BookAction, BookEntry } from "@/lib/learningBookApi";
import { StateIcon, metaWords } from "./EntryRow";
import { endedByWords, evidenceWords, expectedWords, loopName, seenWords, stateWord, whatWords } from "./words";

const BUTTON =
  "inline-flex h-8 items-center gap-1.5 rounded-md border border-border-strong px-3 text-sm font-medium text-foreground transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50";

export function EntryDetail({
  entry,
  locale,
  now,
  busy,
  error,
  onClose,
  onOpenLoop,
  onAction,
}: {
  /** The entry to show; null closes the detail. */
  entry: BookEntry | null;
  locale: string;
  now: number;
  /** One of this entry's buttons is working. */
  busy: boolean;
  /** What the loop answered when it refused an action. */
  error: string | null;
  onClose: () => void;
  /** Open the entry in its loop's own page. */
  onOpenLoop: (entry: BookEntry) => void;
  onAction: (entry: BookEntry, action: BookAction) => void;
}) {
  const t = useT();
  return (
    <Dialog.Root open={entry !== null} onOpenChange={(open) => !open && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-scrim/60" />
        <Dialog.Content
          data-testid="lb-detail"
          data-entry-id={entry?.id}
          data-state-of-entry={entry?.state}
          aria-describedby={undefined}
          className="fixed left-1/2 top-1/2 z-50 max-h-[calc(100vh-2rem)] w-[min(560px,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-lg bg-popover p-5 text-popover-foreground shadow-float focus-visible:outline-none"
        >
          {entry && (
            <Body entry={entry} locale={locale} now={now} busy={busy} error={error} onOpenLoop={onOpenLoop} onAction={onAction} t={t} />
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

function Body({
  entry,
  locale,
  now,
  busy,
  error,
  onOpenLoop,
  onAction,
  t,
}: {
  entry: BookEntry;
  locale: string;
  now: number;
  busy: boolean;
  error: string | null;
  onOpenLoop: (entry: BookEntry) => void;
  onAction: (entry: BookEntry, action: BookAction) => void;
  t: (key: string) => string;
}) {
  const loop = loopName(t, entry.loop);
  const evidence = evidenceWords(t, entry);
  const endedBy = endedByWords(t, entry);
  const { take_back: takeBack, lock } = entry.actions;
  return (
    <>
      <Dialog.Close
        data-testid="lb-back"
        className="-ml-1.5 inline-flex h-7 items-center gap-1.5 rounded-md px-1.5 text-meta text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <ArrowLeft aria-hidden className="h-3.5 w-3.5" />
        {t("learning_book.back")}
      </Dialog.Close>

      <div className="mt-3 flex items-start gap-3">
        <StateIcon state={entry.state} className="mt-1" />
        <div className="min-w-0 flex-1">
          <Dialog.Title data-testid="lb-detail-what" className="whitespace-pre-line text-[17px] font-semibold leading-snug text-foreground-strong">
            {whatWords(t, entry, locale)}
          </Dialog.Title>
          <p data-testid="lb-detail-meta" className="mt-1 text-meta text-muted-foreground">
            {metaWords(t, entry, locale, now)}
          </p>
        </div>
      </div>

      <dl className="mt-5 grid grid-cols-[max-content_minmax(0,1fr)] gap-x-5 gap-y-2.5 text-body">
        <dt className="text-muted-foreground">{t("learning_book.field.from")}</dt>
        <dd className="min-w-0 text-foreground" data-testid="lb-from">
          <button
            type="button"
            data-testid="lb-open"
            onClick={() => onOpenLoop(entry)}
            className="rounded-sm text-accent hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {loop}
          </button>
          {evidence && <span className="text-muted-foreground"> · {evidence}</span>}
        </dd>
        <dt className="text-muted-foreground">{t("learning_book.field.expected")}</dt>
        <dd className="min-w-0 text-foreground" data-testid="lb-expected">
          {expectedWords(t, entry)}
        </dd>
        <dt className="text-muted-foreground">{t("learning_book.field.seen")}</dt>
        <dd
          className={cn("min-w-0 tabular-nums", entry.observed.measured ? "text-foreground" : "text-muted-foreground")}
          data-testid="lb-seen"
        >
          {seenWords(t, entry)}
        </dd>
        {endedBy && (
          <>
            <dt className="text-muted-foreground">{stateWord(t, entry.state)}</dt>
            <dd className="min-w-0 text-foreground" data-testid="lb-ended-by">
              {endedBy}
            </dd>
          </>
        )}
      </dl>

      {error && (
        <p role="alert" data-testid="lb-action-error" className="mt-4 text-body text-destructive">
          {error}
        </p>
      )}

      {(takeBack || lock) && (
        <div className="mt-6 flex flex-wrap items-center gap-2">
          {takeBack && (
            <button type="button" data-testid="lb-take-back" disabled={busy} onClick={() => onAction(entry, takeBack)} className={BUTTON}>
              {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />}
              {t("learning_book.action.take_back")}
            </button>
          )}
          {lock && (
            <button
              type="button"
              data-testid="lb-lock"
              disabled={busy}
              title={t("learning_book.action.lock_effect")}
              onClick={() => onAction(entry, lock)}
              className={BUTTON}
            >
              {t(lock.locked ? "learning_book.action.unlock" : "learning_book.action.lock")}
            </button>
          )}
        </div>
      )}
    </>
  );
}
