/**
 * The learning book: one page for everything the assistant learned and changed
 * by itself, across its four learning loops (its memory, "Built for you",
 * Self-improvement, Ideas & Implementation). The four pages stay the detail
 * views; every entry here links into its own.
 *
 * Top to bottom: in words, how much is new since the person's last look; the
 * four loops with their state and their own one button; then two tracks that
 * are never mixed, Learned (notes, lessons, checks, memories) and Changed
 * (settings, rules, skills, routines, policies), each paged back in time.
 *
 * Data: `GET /api/learning-book` (dodaios/learning_book/). The page adds no
 * store and no control of its own: "Take back", "Lock" and each loop's button
 * call that loop's own route. Nothing is announced: no toast, no sound, no
 * count on the navigation row. docs/learning-book.md.
 */
import { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { fill, useLocaleChunk, useT } from "@/i18n";
import { useRunLocale } from "@/components/runs/format";
import { cn } from "@/lib/utils";
import { noteLook, readLastLook, useBookAction, useLearningBook, useOlderEntries } from "@/hooks/useLearningBook";
import { TRACKS, type BookAction, type BookEntry, type LearningBook, type Track, type TrackPage } from "@/lib/learningBookApi";
import { isSectionId, useEventStore } from "@/store/events";
import { openBuild } from "@/store/selfBuildFocus";
import { relativeTime } from "./selfBuild/shared";
import { EntryRow } from "./learningBook/EntryRow";
import { LoopsList } from "./learningBook/LoopsList";
import { loopName } from "./learningBook/words";

const LIST = "divide-y divide-border overflow-hidden rounded-md border border-border bg-card";
const QUIET_BUTTON =
  "inline-flex h-8 items-center gap-1.5 rounded-md border border-border-strong px-3 text-sm font-medium text-foreground transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60";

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
  const [picked, setPicked] = useState<Track | null>(null);
  const [error, setError] = useState<string | null>(null);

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
  // The track with something new opens first; without news, what was learned.
  const track: Track = picked ?? (data?.since && !data.since.learned && data.since.changed ? "changed" : "learned");

  return (
    <div data-testid="learning-book-view" className="flex h-full min-h-0 flex-col overflow-y-auto">
      <div className="mx-auto w-full max-w-[760px] px-6 pb-16 pt-12 sm:px-8">
        <header>
          <h1 className="font-display text-[26px] font-semibold leading-tight tracking-[-0.02em] text-foreground-strong">
            {t("learning_book.title")}
          </h1>
          <p className="mt-1.5 max-w-[62ch] text-[15px] leading-relaxed text-muted-foreground">
            {t("learning_book.subtitle")}
          </p>
        </header>

        {query.isPending ? (
          <BodySkeleton label={t("learning_book.loading")} />
        ) : query.error || !data ? (
          <div role="alert" className="mt-10 rounded-md border border-border bg-card px-5 py-4" data-testid="lb-error">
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
            <SinceLine data={data} lastLook={lastLook} locale={locale} />

            <LoopsList
              loops={data.loops}
              busyId={busyId}
              onOpen={(head) => openSection(head.section)}
              onAction={run}
            />

            {data.unreadable.length > 0 && (
              <p
                role="status"
                data-testid="lb-unreadable"
                className="mt-4 rounded-md border border-border bg-card px-3 py-2 text-body text-foreground"
              >
                {fill(t("learning_book.unreadable"), {
                  loops: data.unreadable.map((name) => loopName(t, name)).join(", "),
                })}
              </p>
            )}

            {error && (
              <p role="alert" data-testid="lb-action-error" className="mt-4 rounded-md border border-destructive/40 px-3 py-2 text-body text-destructive">
                {error}
              </p>
            )}

            <div role="tablist" aria-label={t("learning_book.tracks")} className="mt-10 flex items-end gap-x-6 border-b border-border">
              {TRACKS.map((name) => {
                const on = name === track;
                return (
                  <button
                    key={name}
                    type="button"
                    role="tab"
                    id={`lb-tab-${name}`}
                    aria-selected={on}
                    aria-controls={`lb-panel-${name}`}
                    data-testid="lb-tab"
                    data-track={name}
                    onClick={() => setPicked(name)}
                    className={cn(
                      "relative -mb-px flex h-10 items-center gap-2 border-b-2 text-body font-medium transition-colors",
                      "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background",
                      on ? "border-accent text-foreground-strong" : "border-transparent text-muted-foreground hover:text-foreground",
                    )}
                  >
                    <span>{t(`learning_book.track.${name}.tab`)}</span>
                    <span className="tabular-nums text-muted-foreground">{data[name]?.total ?? 0}</span>
                  </button>
                );
              })}
            </div>

            <section
              role="tabpanel"
              id={`lb-panel-${track}`}
              aria-labelledby={`lb-tab-${track}`}
              data-testid="lb-track"
              data-track={track}
              className="mt-4"
            >
              <p className="mb-3 px-1 text-body text-muted-foreground">{t(`learning_book.track.${track}.about`)}</p>
              <TrackList
                key={track}
                track={track}
                page={data[track] ?? { entries: [], total: 0, next_before_ms: null }}
                now={data.now_ms}
                lastLook={lastLook}
                locale={locale}
                busyId={busyId}
                onAction={run}
              />
            </section>
          </>
        )}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ head

/** In words: how much is new since the person's last look at this page. */
function SinceLine({ data, lastLook, locale }: { data: LearningBook; lastLook: number | null; locale: string }) {
  const t = useT();
  const totals = { learned: data.learned?.total ?? 0, changed: data.changed?.total ?? 0 };
  let text: string;
  if (!data.since || lastLook === null) text = fill(t("learning_book.since.first"), totals);
  else {
    const when = relativeTime(lastLook, locale, data.now_ms);
    const { learned, changed } = data.since;
    text = learned + changed ? fill(t("learning_book.since.new"), { when, learned, changed }) : fill(t("learning_book.since.none"), { when });
  }
  return (
    <p className="mt-6 text-[15px] leading-relaxed text-foreground" data-testid="lb-since">
      {text}
    </p>
  );
}

// ------------------------------------------------------------------ a track

interface ListProps {
  track: Track;
  now: number;
  lastLook: number | null;
  locale: string;
  busyId: string | null;
  onAction: (id: string, action: BookAction) => void;
}

function Entries({ entries, now, lastLook, locale, busyId, onAction }: ListProps & { entries: BookEntry[] }) {
  return (
    <ul className={LIST}>
      {entries.map((entry) => (
        <EntryRow
          key={entry.id}
          entry={entry}
          locale={locale}
          now={now}
          isNew={lastLook !== null && entry.at_ms > lastLook}
          busy={busyId === entry.id}
          onOpen={() => openEntry(entry)}
          onAction={(what) => onAction(entry.id, what)}
        />
      ))}
    </ul>
  );
}

function TrackList({ page, ...list }: ListProps & { page: TrackPage }) {
  const t = useT();
  if (page.entries.length === 0) {
    return (
      <p className="rounded-md border border-border bg-card px-5 py-4 text-body text-muted-foreground" data-testid="lb-empty">
        {t(`learning_book.track.${list.track}.empty`)}
      </p>
    );
  }
  return (
    <>
      <Entries entries={page.entries} {...list} />
      {page.next_before_ms !== null && <OlderPage before={page.next_before_ms} {...list} />}
    </>
  );
}

/** One page further back: a button until it is asked for, then its entries and the next button. */
function OlderPage({ before, ...list }: ListProps & { before: number }) {
  const t = useT();
  const [asked, setAsked] = useState(false);
  const query = useOlderEntries(list.track, before, asked);
  const page = query.data?.[list.track];
  if (asked && page) {
    return (
      <div className="mt-3" data-testid="lb-older">
        <Entries entries={page.entries} {...list} />
        {page.next_before_ms !== null && <OlderPage before={page.next_before_ms} {...list} />}
      </div>
    );
  }
  return (
    <div className="mt-3 flex items-center gap-3">
      <button
        type="button"
        data-testid="lb-earlier"
        disabled={asked && query.isFetching}
        onClick={() => (asked ? void query.refetch() : setAsked(true))}
        className={QUIET_BUTTON}
      >
        {asked && query.isFetching && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />}
        {t("learning_book.earlier")}
      </button>
      {asked && query.error && (
        <span role="alert" className="text-body text-destructive">
          {fill(t("learning_book.error.action"), { detail: query.error.message })}
        </span>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ loading

function Bar({ className }: { className: string }) {
  return <div aria-hidden className={cn("animate-pulse rounded-md bg-secondary motion-reduce:animate-none", className)} />;
}

function BodySkeleton({ label }: { label?: string }) {
  return (
    <div role="status" aria-label={label} data-testid="lb-skeleton" className="mt-6">
      <Bar className="h-4 w-80 max-w-full" />
      <Bar className="mt-8 h-4 w-48" />
      <Bar className="mt-3 h-52 w-full" />
      <Bar className="mt-10 h-8 w-56" />
      <Bar className="mt-4 h-36 w-full" />
      <Bar className="mt-3 h-36 w-full" />
    </div>
  );
}

function PageSkeleton() {
  return (
    <div className="flex h-full min-h-0 flex-col overflow-y-auto">
      <div className="mx-auto w-full max-w-[760px] px-6 pb-16 pt-12 sm:px-8">
        <Bar className="h-7 w-56" />
        <Bar className="mt-3 h-4 w-full max-w-[60ch]" />
        <BodySkeleton />
      </div>
    </div>
  );
}

export default LearningBookView;
