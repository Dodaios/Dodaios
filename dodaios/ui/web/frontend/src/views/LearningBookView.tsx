/**
 * The learning book: one page for everything the assistant learned and changed
 * by itself, across its four learning loops (its memory, "Built for you",
 * Self-improvement, Ideas & Implementation). The four pages stay the detail
 * views; every entry here links into its own.
 *
 * One calm column: a title with one line of words under it, a row of pills that
 * filters by loop, then two lists that are never mixed, Changed and Learned,
 * newest first. A row opens the entry's detail over the list; the detail holds
 * the common shape (where from, expected, seen so far) and the loop's buttons.
 * The loops' states and their one button sit in a quiet menu beside the title.
 *
 * Data: `GET /api/learning-book` (dodaios/learning_book/). The page adds no
 * store and no control of its own: "Take back", "Lock" and each loop's button
 * call that loop's own route. Nothing is announced: no toast, no sound, no
 * count on the navigation row. docs/learning-book.md.
 */
import { useEffect, useState } from "react";
import { Blocks, Layers, Lightbulb, Loader2, NotebookPen, TrendingUp, type LucideIcon } from "lucide-react";
import { fill, useLocaleChunk, useT } from "@/i18n";
import { useRunLocale } from "@/components/runs/format";
import { cn } from "@/lib/utils";
import { noteLook, readLastLook, useBookAction, useFreshEntry, useLearningBook, useTrackPages } from "@/hooks/useLearningBook";
import { LOOPS, joinPages, type BookAction, type BookEntry, type LearningBook, type Track } from "@/lib/learningBookApi";
import { isSectionId, useEventStore } from "@/store/events";
import { openBuild } from "@/store/selfBuildFocus";
import { relativeTime } from "./selfBuild/shared";
import { EntryDetail } from "./learningBook/EntryDetail";
import { EntryRow } from "./learningBook/EntryRow";
import { LoopsMenu } from "./learningBook/LoopsMenu";
import { loopName, loopShort } from "./learningBook/words";

/** Changed first: what went through a record and can be taken back. */
const SECTIONS: Track[] = ["changed", "learned"];

/** Rows a section shows before "View all": a screen holds both sections at once. */
const ROWS_SHOWN = 6;

const ALL = "all";

const LOOP_ICONS: Record<string, LucideIcon> = {
  memory: NotebookPen,
  self_build: Blocks,
  self_improvement: TrendingUp,
  folio: Lightbulb,
};

/** The pills after "All", in the order the person meets the loops in the sidebar. */
const PILLS = ["memory", "self_build", "self_improvement", "folio"].filter((loop) => (LOOPS as readonly string[]).includes(loop));

const QUIET_BUTTON =
  "inline-flex h-8 items-center gap-1.5 rounded-md border border-border-strong px-3 text-sm font-medium text-foreground transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60";
const LINK =
  "rounded-sm text-meta text-accent hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";
const COLUMN = "mx-auto w-full max-w-[800px] px-4 pb-16 pt-10 sm:px-8 sm:pt-12";

/** Open a section of the app, when the id is one this window knows. */
function openSection(section: string): void {
  if (isSectionId(section)) useEventStore.getState().setActiveSection(section);
}

/** Open an entry where its loop shows it in full: a build opens as its own case file. */
function openEntry(entry: BookEntry): void {
  if (entry.loop === "self_build" && entry.source.ref) openBuild(entry.source.ref);
  else openSection(entry.source.section);
}

export function LearningBookView() {
  const ownReady = useLocaleChunk("learning_book");
  // A change of the Self-improvement loop is worded with that page's own strings.
  const wordsReady = useLocaleChunk("self_improvement");
  const t = useT();
  const locale = useRunLocale();
  // Read once per visit: the head keeps saying what was new when the page opened.
  const [lastLook] = useState<number | null>(readLastLook);
  useEffect(() => noteLook(), []);
  const query = useLearningBook(lastLook);
  const action = useBookAction();
  const [loop, setLoop] = useState<string>(ALL);
  const [opened, setOpened] = useState<BookEntry | null>(null);
  const [error, setError] = useState<string | null>(null);
  const detail = useFreshEntry(opened);

  const run = (id: string, what: BookAction) => {
    setError(null);
    action.mutate(
      { id, action: what },
      { onError: (err) => setError(fill(t("learning_book.error.action"), { detail: err.message })) },
    );
  };
  const busyId = action.isPending ? action.variables?.id ?? null : null;

  if (!ownReady || !wordsReady) return <PageSkeleton />;

  const data = query.data;

  return (
    <div data-testid="learning-book-view" className="flex h-full min-h-0 flex-col overflow-y-auto">
      <div className={COLUMN}>
        <header className="flex items-start justify-between gap-4">
          <div className="min-w-0">
            <h1 className="font-display text-[26px] font-semibold leading-tight tracking-[-0.02em] text-foreground-strong">
              {t("learning_book.title")}
            </h1>
            {data && <HeadLine data={data} lastLook={lastLook} locale={locale} />}
          </div>
          {data && (
            <LoopsMenu loops={data.loops} busyId={busyId} onOpen={(head) => openSection(head.section)} onAction={run} />
          )}
        </header>

        {query.isPending ? (
          <BodySkeleton label={t("learning_book.loading")} />
        ) : query.error || !data ? (
          <div role="alert" className="mt-8" data-testid="lb-error">
            <p className="text-body text-destructive">
              {fill(t("learning_book.error.load"), { detail: query.error?.message ?? "" })}
            </p>
            <button type="button" onClick={() => void query.refetch()} disabled={query.isFetching} className={cn(QUIET_BUTTON, "mt-3")}>
              {query.isFetching && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />}
              {t("learning_book.error.retry")}
            </button>
          </div>
        ) : (
          <>
            {error && !detail && (
              <p role="alert" data-testid="lb-action-error" className="mt-3 text-body text-destructive">
                {error}
              </p>
            )}

            <div role="group" aria-label={t("learning_book.filter.label")} className="mt-6 flex flex-wrap gap-2" data-testid="lb-filter">
              {[ALL, ...PILLS].map((name) => {
                const on = name === loop;
                const Icon = name === ALL ? Layers : LOOP_ICONS[name];
                return (
                  <button
                    key={name}
                    type="button"
                    data-testid="lb-pill"
                    data-loop={name}
                    aria-pressed={on}
                    onClick={() => setLoop(name)}
                    className={cn(
                      "inline-flex h-8 items-center gap-2 rounded-full border px-3 text-sm font-medium transition-colors",
                      "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                      on
                        ? "border-accent text-accent"
                        : "border-border text-foreground hover:border-border-strong hover:bg-secondary",
                    )}
                  >
                    <Icon aria-hidden className="h-4 w-4" strokeWidth={1.75} />
                    {name === ALL ? t("learning_book.filter.all") : loopShort(t, name)}
                  </button>
                );
              })}
            </div>

            {SECTIONS.map((track) => (
              <TrackSection
                key={track}
                track={track}
                loop={loop}
                head={data}
                now={data.now_ms}
                lastLook={lastLook}
                locale={locale}
                onOpen={(entry) => {
                  setError(null);
                  setOpened(entry);
                }}
              />
            ))}

            <EntryDetail
              entry={detail}
              locale={locale}
              now={data.now_ms}
              busy={detail !== null && busyId === detail.id}
              error={error}
              onClose={() => {
                setOpened(null);
                setError(null);
              }}
              onOpenLoop={(entry) => {
                setOpened(null);
                openEntry(entry);
              }}
              onAction={(entry, what) => run(entry.id, what)}
            />
          </>
        )}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ head

/**
 * The one line under the title: how much is new since the person's last look,
 * and, in a few words, a loop that is paused, stopped or could not be read.
 */
function HeadLine({ data, lastLook, locale }: { data: LearningBook; lastLook: number | null; locale: string }) {
  const t = useT();
  const totals = { learned: data.learned?.total ?? 0, changed: data.changed?.total ?? 0 };
  let since: string;
  if (!data.since || lastLook === null) since = fill(t("learning_book.since.first"), totals);
  else {
    const when = relativeTime(lastLook, locale, data.now_ms);
    const { learned, changed } = data.since;
    since = learned + changed ? fill(t("learning_book.since.new"), { when, learned, changed }) : fill(t("learning_book.since.none"), { when });
  }
  const names = (loops: string[]) => loops.map((name) => loopName(t, name)).join(", ");
  // A loop that waits for its first start says so in the menu, not here.
  const held = (state: string) => data.loops.filter((head) => head.readable && head.state === state && !head.reason).map((head) => head.loop);
  const paused = held("paused");
  const stopped = held("stopped");
  return (
    <p className="mt-1.5 text-[15px] leading-relaxed text-muted-foreground">
      <span data-testid="lb-since">{since}</span>
      {paused.length > 0 && (
        <span data-testid="lb-held"> · {fill(t("learning_book.head.paused"), { loops: names(paused) })}</span>
      )}
      {stopped.length > 0 && (
        <span data-testid="lb-held"> · {fill(t("learning_book.head.stopped"), { loops: names(stopped) })}</span>
      )}
      {data.unreadable.length > 0 && (
        <span role="status" data-testid="lb-unreadable">
          {" · "}
          {data.unreadable.length > 1
            ? fill(t("learning_book.head.unreadable_many"), { n: data.unreadable.length, of: data.loops.length })
            : fill(t("learning_book.head.unreadable"), { loops: names(data.unreadable) })}
        </span>
      )}
    </p>
  );
}

// ------------------------------------------------------------------ a section

function TrackSection({
  track,
  loop,
  head,
  now,
  lastLook,
  locale,
  onOpen,
}: {
  track: Track;
  /** The pill that is selected: a loop, or all of them. */
  loop: string;
  /** The head's answer: the newest page of both tracks over every loop. */
  head: LearningBook;
  now: number;
  lastLook: number | null;
  locale: string;
  onOpen: (entry: BookEntry) => void;
}) {
  const t = useT();
  const [all, setAll] = useState(false);
  // Under "All" a folded section shows the head's newest page. Opened in full, or
  // under one loop's pill, it reads its own pages: the backend filters by loop,
  // so a loop's rows are there however far back they are.
  const own = loop !== ALL || all;
  const pages = useTrackPages(track, loop === ALL ? null : loop, {
    enabled: own,
    seed: loop === ALL ? head : null,
  });
  const listed = own ? (pages.data?.pages ?? []).map((answer) => answer[track]) : [head[track]];
  const entries = joinPages(listed);
  const hasMore = own ? pages.hasNextPage : (head[track]?.next_before_ms ?? null) !== null;
  const more = entries.length > ROWS_SHOWN || hasMore;
  const shown = all ? entries : entries.slice(0, ROWS_SHOWN);
  const titleId = `lb-title-${track}`;
  // The first read of a pill's own pages: nothing of this loop is in hand yet.
  const loading = own && pages.isPending;
  const loadFailed = own && !pages.data && pages.error ? pages.error.message : null;
  const earlierFailed = own && pages.isFetchNextPageError && pages.error ? pages.error.message : null;

  return (
    <section aria-labelledby={titleId} data-testid="lb-track" data-track={track} className="mt-8">
      <div className="mb-2.5 flex items-baseline justify-between gap-4 px-1">
        <h2 id={titleId} className="text-body font-medium text-muted-foreground">
          {t(`learning_book.track.${track}.title`)}
        </h2>
        {more && (
          <button type="button" data-testid="lb-view-all" aria-expanded={all} onClick={() => setAll((was) => !was)} className={LINK}>
            {t(all ? "learning_book.show_less" : "learning_book.view_all")}
          </button>
        )}
      </div>

      {loadFailed ? (
        <div role="alert" className="flex items-center gap-3 px-1" data-testid="lb-track-error">
          <span className="text-body text-destructive">{fill(t("learning_book.error.action"), { detail: loadFailed })}</span>
          <button type="button" onClick={() => void pages.refetch()} disabled={pages.isFetching} className={LINK}>
            {t("learning_book.error.retry")}
          </button>
        </div>
      ) : loading ? (
        <div role="status" aria-label={t("learning_book.loading")} data-testid="lb-track-loading">
          <Bar className="h-40 w-full" />
        </div>
      ) : shown.length === 0 ? (
        <p className="px-1 text-body text-muted-foreground" data-testid="lb-empty">
          {loop === ALL
            ? t(`learning_book.track.${track}.empty`)
            : fill(t("learning_book.empty_from"), { loop: loopName(t, loop) })}
        </p>
      ) : (
        <ul className="divide-y divide-border overflow-hidden rounded-lg border border-border bg-card">
          {shown.map((entry) => (
            <EntryRow
              key={entry.id}
              entry={entry}
              locale={locale}
              now={now}
              isNew={lastLook !== null && entry.at_ms > lastLook}
              onOpen={() => onOpen(entry)}
            />
          ))}
        </ul>
      )}

      {all && !loading && !loadFailed && (hasMore || pages.isFetchingNextPage || earlierFailed) && (
        <div className="mt-3 flex items-center gap-3 px-1">
          <button
            type="button"
            data-testid="lb-earlier"
            // One read at a time: a page asked for during a refetch would anchor at a page about to change.
            disabled={pages.isFetching}
            onClick={() => void pages.fetchNextPage()}
            className={LINK}
          >
            {pages.isFetchingNextPage && <Loader2 className="mr-1.5 inline h-3.5 w-3.5 animate-spin" aria-hidden />}
            {t("learning_book.earlier")}
          </button>
          {earlierFailed && (
            <span role="alert" className="text-meta text-destructive">
              {fill(t("learning_book.error.action"), { detail: earlierFailed })}
            </span>
          )}
        </div>
      )}
    </section>
  );
}

// ------------------------------------------------------------------ loading

function Bar({ className }: { className: string }) {
  return <div aria-hidden className={cn("animate-pulse rounded-md bg-secondary motion-reduce:animate-none", className)} />;
}

function BodySkeleton({ label }: { label?: string }) {
  return (
    <div role="status" aria-label={label} data-testid="lb-skeleton" className="mt-3">
      <Bar className="h-4 w-64 max-w-full" />
      <Bar className="mt-6 h-8 w-80 max-w-full" />
      <Bar className="mt-8 h-4 w-24" />
      <Bar className="mt-3 h-40 w-full" />
      <Bar className="mt-8 h-4 w-24" />
      <Bar className="mt-3 h-40 w-full" />
    </div>
  );
}

function PageSkeleton() {
  return (
    <div className="flex h-full min-h-0 flex-col overflow-y-auto">
      <div className={COLUMN}>
        <Bar className="h-7 w-56" />
        <BodySkeleton />
      </div>
    </div>
  );
}

export default LearningBookView;
