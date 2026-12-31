/**
 * Self-improvement: is the assistant getting better, what did it change in
 * itself, what proved each change, what did the last learning rounds do (the
 * code and the API call a round a "night"; the page never does) — and the three
 * controls the person has: stop (or resume), take one change back, and lock one
 * so the assistant leaves it alone.
 *
 * A measuring instrument, not a celebration: one headline number per measured
 * area with the scores and the range behind it, a curve with a table of the
 * same numbers, plain lists after that. A number whose range includes zero is
 * said to be not certain yet. Until there are tasks from the person's own work
 * nothing is measured, and the page says so instead of drawing anything.
 *
 * Data: `GET /api/self-improvement` (dodaios/rsi/overview.py). Live through
 * `SelfChangeChanged` (hooks/useWebSocket.ts) plus a slow safety poll. It
 * never interrupts: no toast, no sound. docs/self-improvement.md.
 */
import { useMemo, useState, type ReactNode } from "react";
import { Loader2 } from "lucide-react";
import { fill, useLocaleChunk, useT } from "@/i18n";
import { useRunLocale } from "@/components/runs/format";
import { cn } from "@/lib/utils";
import {
  useSelfImprovement,
  useSelfImprovementLock,
  useSelfImprovementPause,
  useSelfImprovementUndo,
} from "@/hooks/useSelfImprovement";
import {
  NOTE_SURFACE,
  SelfImprovementApiError,
  type AdvantagePoint,
  type DomainSummary,
  type LastRound,
  type LearnedChange,
  type Night,
  type RestingValue,
  type SelfImprovementLimits,
  type SelfImprovementOverview,
  type SelfImprovementStatus,
} from "@/lib/selfImprovementApi";
import { DetailSheet } from "./selfBuild/DetailSheet";
import { Row, Section } from "./selfBuild/List";
import { relativeTime } from "./selfBuild/shared";
import { AdvantageCurve } from "./selfImprovement/AdvantageCurve";
import { ChangeDetail } from "./selfImprovement/ChangeDetail";
import { DailyUseSection } from "./selfImprovement/DailyUse";
import { FOLIO_RULES_ID, FolioRulesDetail, FolioRulesSection, showsFolioRules } from "./selfImprovement/FolioRulesSection";
import { folioProof, folioTitle, folioValues, isFolioRule } from "./selfImprovement/folioRules";
import { LockButton, LockMark, LockedRow, type LockHandle } from "./selfImprovement/LockControl";
import { NightsSection } from "./selfImprovement/Nights";
import { claimWords, isPolicy, policyProof, policySentence } from "./selfImprovement/policy";
import { PolicyLines } from "./selfImprovement/PolicyLines";
import { trackPhrase } from "./selfImprovement/noteTrack";
import {
  DECIDE_MIN_TASKS,
  MODEL_FREE_DOMAINS,
  SAVING_HEADLINE_SHARE,
  areaAbout,
  areaName,
  areaText,
  certainty,
  effectWords,
  fmtPercent,
  fmtPoints,
  fmtShare,
  fmtTokens,
  fmtValue,
  fmtWindowShare,
  lineSentence,
  paramTitle,
  promptSaving,
  wordFor,
} from "./selfImprovement/words";

const LIST = "divide-y divide-border overflow-hidden rounded-md border border-border bg-card";

function nightDidSomething(night: Night): boolean {
  const made = night.made ?? {};
  return Boolean(
    night.paused ||
      night.updated_from ||
      made.questions ||
      made.messages ||
      made.forgotten ||
      made.deferred ||
      night.settled?.length ||
      night.proposed?.length ||
      night.decided?.length ||
      night.measured?.length,
  );
}

/**
 * Nothing to measure yet: no own tasks anywhere and nothing learned. The nights
 * may still have tried to build tasks; they are listed under the empty card.
 */
export function isEmpty(data: SelfImprovementOverview): boolean {
  return (
    data.domains.every((d) => d.tasks_total === 0 && !d.measured) &&
    ownChanges(data, data.stack).length === 0 &&
    ownChanges(data, data.candidates).length === 0 &&
    data.resting.length === 0 &&
    (data.locks?.length ?? 0) === 0
  );
}

/**
 * The changes the page lists in its own sections. Folio's values have a section of their
 * own, which opens the same case file: they are listed there only, never again here, also
 * while Folio is not running. While Folio's rules could not be read at all (no
 * `folio_policy`), its values are listed here like any other, never hidden.
 */
export function ownChanges(data: SelfImprovementOverview, changes: LearnedChange[]): LearnedChange[] {
  if (!data.folio_policy) return changes;
  return changes.filter((change) => !isFolioRule(change));
}

/** The loss "as good" may hide: `NOT_WORSE` of the gate (dodaios/rsi/gate/rules.py). */
const NOT_WORSE = 0.05;

/** Parts of an area the page has words for (``run.parts`` in dodaios/rsi/bench/run.py). */
const PARTS = ["needs_memory", "needs_none"];

export function SelfImprovementView() {
  const ready = useLocaleChunk("self_improvement");
  const t = useT();
  const locale = useRunLocale();
  const query = useSelfImprovement();
  const pause = useSelfImprovementPause();
  const undo = useSelfImprovementUndo();
  const lockRequest = useSelfImprovementLock();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const data = query.data;
  const selected = useMemo(
    () => data?.stack.find((c) => c.id === selectedId) ?? data?.candidates.find((c) => c.id === selectedId) ?? null,
    [data, selectedId],
  );
  const inStack = Boolean(selected && data?.stack.some((c) => c.id === selected.id));
  // Folio's values are listed in their own section; the rest where they always were.
  const stackShown = data ? ownChanges(data, data.stack) : [];
  const candidatesShown = data ? ownChanges(data, data.candidates) : [];
  const folioRules = data?.folio_policy ?? null;
  const rests = selected && folioRules ? (folioRules.changes.find((c) => c.id === selected.id)?.rests ?? null) : null;
  // A value of Folio's rules in effect: "every value is as it was shipped" would be untrue.
  const folioInEffect = Boolean(folioRules?.changes.some((c) => c.state === "trial" || c.state === "live"));

  const takeBack = (change: LearnedChange) => {
    setError(null);
    undo.mutate(change.id, {
      onError: (err) => setError(fill(t("self_improvement.error.action"), { detail: err.message })),
    });
  };
  const setLock = (surface: string, target: string, lock: boolean) => {
    setError(null);
    lockRequest.mutate(
      { surface, target, lock },
      { onError: (err) => setError(fill(t("self_improvement.error.action"), { detail: err.message })) },
    );
  };
  /** The lock control of a change; none for what cannot be locked (a note it wrote for itself). */
  const lockOf = (change: LearnedChange, name: string): LockHandle | undefined =>
    // While the record of locks cannot be read nothing can be locked: no control is offered.
    change.lockable && data?.status.locks_readable !== false
      ? {
          locked: Boolean(change.locked),
          busy: lockRequest.isPending,
          name,
          onToggle: () => setLock(change.surface, change.target, !change.locked),
        }
      : undefined;
  const setPaused = (paused: boolean) => {
    setError(null);
    pause.mutate(paused, {
      onError: (err) => setError(fill(t("self_improvement.error.action"), { detail: err.message })),
    });
  };
  const busyId = undo.isPending ? undo.variables ?? null : null;

  if (!ready) return <PageSkeleton />;

  const unavailable = query.error instanceof SelfImprovementApiError && query.error.status === 503;
  const status = data?.status;
  const paused = Boolean(status?.paused);

  return (
    <div data-testid="self-improvement-view" className="flex h-full min-h-0 flex-col overflow-y-auto">
      <div className="mx-auto w-full max-w-[760px] px-6 pb-16 pt-12 sm:px-8">
        <header className="flex items-start gap-6">
          <div className="min-w-0 flex-1">
            <h1 className="font-display text-[26px] font-semibold leading-tight tracking-[-0.02em] text-foreground-strong">
              {t("self_improvement.title")}
            </h1>
            <p className="mt-1.5 max-w-[60ch] text-[15px] leading-relaxed text-muted-foreground">{t("self_improvement.subtitle")}</p>
          </div>
          {status && !status.readonly && (
            <button
              type="button"
              data-testid={paused ? "si-resume" : "si-stop"}
              disabled={pause.isPending}
              onClick={() => setPaused(!paused)}
              className={cn(
                "inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md px-3 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60",
                paused
                  ? "bg-primary text-primary-foreground hover:bg-primary/90"
                  : "border border-border-strong text-foreground hover:bg-secondary",
              )}
            >
              {pause.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />}
              {paused ? t("self_improvement.resume") : t("self_improvement.stop")}
            </button>
          )}
        </header>

        {query.isPending ? (
          <BodySkeleton label={t("self_improvement.loading")} />
        ) : unavailable ? (
          <ErrorNote text={t("self_improvement.error.unavailable")} />
        ) : query.error || !data ? (
          <ErrorNote
            text={fill(t("self_improvement.error.load"), { detail: query.error?.message ?? "" })}
            retry={{ label: t("self_improvement.error.retry"), onClick: () => void query.refetch(), busy: query.isFetching }}
          />
        ) : (
          <>
            <StateLine status={data.status} limits={data.limits} now={data.now_ms} locale={locale} />
            {error && (
              <p role="alert" className="mt-4 rounded-md border border-destructive/40 px-3 py-2 text-sm text-destructive">
                {error}
              </p>
            )}

            {data.status.locks_readable === false && (
              <p
                role="alert"
                data-testid="si-locks-unreadable"
                className="mt-4 rounded-md border border-border px-3 py-2 text-sm text-muted-foreground"
              >
                {t("self_improvement.locks.unreadable")}
              </p>
            )}

            {isEmpty(data) ? (
              <>
                <EmptyCard />
                {/* Daily use comes from the chat record, not from the benchmark, so it can exist already. */}
                <DailyUseSection daily={data.daily_use} locale={locale} />
                {showsFolioRules(data.folio_policy) && (
                  <FolioRulesSection
                    rules={data.folio_policy}
                    locale={locale}
                    now={data.now_ms}
                    selectedId={selectedId}
                    onSelect={(id) => setSelectedId(id === selectedId ? null : id)}
                  />
                )}
                {/* A round that tried to build tasks says what came of it, even before anything exists. */}
                {data.nights.some(nightDidSomething) && <NightsSection nights={data.nights} locale={locale} />}
              </>
            ) : (
              <>
                {data.domains.map((domain) => (
                  <Area
                    key={domain.domain}
                    domain={domain}
                    points={data.series.filter((p) => p.domain === domain.domain)}
                    locale={locale}
                  />
                ))}

                <DailyUseSection daily={data.daily_use} locale={locale} />

                <Section id="si-stack" title={t("self_improvement.stack.title")} count={stackShown.length || undefined}>
                  {stackShown.length ? (
                    <>
                      <p className="mb-2.5 px-1 text-sm leading-relaxed text-muted-foreground" data-testid="si-stack-kinds">
                        {t(stackShown.some(isFolioRule) ? "self_improvement.stack.kinds_folio" : "self_improvement.stack.kinds")}
                      </p>
                      <ul className={LIST}>
                        {stackShown.map((change) => (
                          <ChangeRow
                            key={change.id}
                            change={change}
                            locale={locale}
                            selected={change.id === selectedId}
                            onSelect={() => setSelectedId(change.id === selectedId ? null : change.id)}
                            busy={busyId === change.id}
                            onUndo={() => takeBack(change)}
                            lock={lockOf(change, changeName(t, change))}
                          />
                        ))}
                      </ul>
                    </>
                  ) : (
                    <p className="px-1 text-sm text-muted-foreground" data-testid="si-stack-none">
                      {t(folioInEffect ? "self_improvement.stack.folio_only" : "self_improvement.stack.none")}
                    </p>
                  )}
                </Section>

                {(data.locks?.length ?? 0) > 0 && (
                  <Section id="si-locks" title={t("self_improvement.locks.title")} count={data.locks?.length}>
                    <p className="mb-2.5 px-1 text-sm leading-relaxed text-muted-foreground" data-testid="si-locks-effect">
                      {t("self_improvement.locks.effect")}
                    </p>
                    <ul className={LIST}>
                      {data.locks?.map((entry) => (
                        <LockedRow
                          key={`${entry.surface}:${entry.target}`}
                          lock={entry}
                          busy={lockRequest.isPending}
                          locale={locale}
                          onUnlock={() => setLock(entry.surface, entry.target, false)}
                        />
                      ))}
                    </ul>
                  </Section>
                )}

                <NightsSection nights={data.nights} locale={locale} />

                {/* Folio's own rules: the learned values against the fixed rule, in counts. */}
                {showsFolioRules(data.folio_policy) && (
                  <FolioRulesSection
                    rules={data.folio_policy}
                    locale={locale}
                    now={data.now_ms}
                    selectedId={selectedId}
                    onSelect={(id) => setSelectedId(id === selectedId ? null : id)}
                  />
                )}

                {candidatesShown.length > 0 && (
                  <Section id="si-candidates" title={t("self_improvement.candidates.title")} count={candidatesShown.length}>
                    <ul className={LIST}>
                      {candidatesShown.map((change) => (
                        <ChangeRow
                          key={change.id}
                          change={change}
                          locale={locale}
                          selected={change.id === selectedId}
                          onSelect={() => setSelectedId(change.id === selectedId ? null : change.id)}
                          candidate
                        />
                      ))}
                    </ul>
                  </Section>
                )}

                {data.resting.length > 0 && (
                  <Section id="si-resting" title={t("self_improvement.resting.title")} count={data.resting.length}>
                    <ul className={LIST}>
                      {data.resting.map((entry) => (
                        <RestingRow key={entry.stored_as} entry={entry} locale={locale} />
                      ))}
                    </ul>
                  </Section>
                )}
              </>
            )}

            <Foot limits={data.limits} domains={data.domains} lastRound={data.status.last_round ?? null} locale={locale} />
          </>
        )}
      </div>

      {selectedId === FOLIO_RULES_ID && folioRules && data && (
        <DetailSheet onClose={() => setSelectedId(null)} testId="si-sheet">
          <FolioRulesDetail rules={folioRules} locale={locale} now={data.now_ms} onClose={() => setSelectedId(null)} />
        </DetailSheet>
      )}
      {selected && (
        <DetailSheet onClose={() => setSelectedId(null)} testId="si-sheet">
          <ChangeDetail
            key={selected.id}
            change={selected}
            rests={rests}
            locale={locale}
            busy={busyId === selected.id}
            onUndo={inStack ? () => takeBack(selected) : undefined}
            lock={lockOf(selected, changeName(t, selected))}
            onClose={() => setSelectedId(null)}
          />
        </DetailSheet>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ head

function StateLine({
  status,
  limits,
  now,
  locale,
}: {
  status: SelfImprovementStatus;
  limits: SelfImprovementLimits;
  now: number;
  locale: string;
}) {
  const t = useT();
  const minutes = Math.round(limits.idle_after_s / 60);
  const state = status.readonly ? "readonly" : status.paused ? "stopped" : "running";
  let body: string;
  if (state === "readonly") body = t("self_improvement.state.readonly_body");
  else if (state === "stopped") body = t("self_improvement.state.stopped_body");
  else if (!status.last_night_ms) body = fill(t("self_improvement.state.running_first"), { minutes });
  else if (status.next_night_ms > now) {
    body = fill(t("self_improvement.state.running_body"), {
      when: relativeTime(status.last_night_ms, locale, now),
      next: new Date(status.next_night_ms).toLocaleString(locale, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }),
      minutes,
    });
  } else {
    body = fill(t("self_improvement.state.running_due"), { when: relativeTime(status.last_night_ms, locale, now), minutes });
  }
  return (
    <p className="mt-6 flex items-baseline gap-2.5 text-sm leading-relaxed" data-testid="si-state" data-state={state}>
      <span
        aria-hidden
        className={cn(
          "inline-block h-2 w-2 shrink-0 translate-y-[-1px] rounded-[1px]",
          state === "running" ? "bg-success" : state === "stopped" ? "bg-warning" : "bg-muted-foreground",
        )}
      />
      <span>
        <span className="font-medium text-foreground-strong">{t(`self_improvement.state.${state}`)}.</span>{" "}
        <span className="text-muted-foreground">{body}</span>
      </span>
    </p>
  );
}

// ------------------------------------------------------------------ areas

function Area({ domain, points, locale }: { domain: DomainSummary; points: AdvantagePoint[]; locale: string }) {
  const t = useT();
  const point = domain.point;
  return (
    <section data-testid="si-area" data-domain={domain.domain} aria-labelledby={`si-area-${domain.domain}`} className="mt-10">
      <div className="mb-2.5 px-1">
        <h2 id={`si-area-${domain.domain}`} className="text-sm font-medium text-foreground">
          {areaName(t, domain.domain)}
        </h2>
        {areaAbout(t, domain.domain) && <p className="text-sm text-muted-foreground">{areaAbout(t, domain.domain)}</p>}
      </div>
      {domain.measured && point ? (
        <>
          <Headline point={point} locale={locale} />
          <AdvantageCurve points={points} locale={locale} />
        </>
      ) : (
        <p className="rounded-md border border-border bg-card px-5 py-4 text-sm text-muted-foreground" data-testid="si-area-waiting">
          {domain.tasks_total === 0
            ? areaText(t, domain.domain, "no_tasks")
            : (domain.tasks.select ?? 0) < DECIDE_MIN_TASKS
              ? fill(areaText(t, domain.domain, "building"), {
                  n: domain.tasks_total,
                  need: DECIDE_MIN_TASKS,
                  have: domain.tasks.select ?? 0,
                })
              : fill(t("self_improvement.area.waiting"), { n: domain.tasks_total })}
        </p>
      )}
      {domain.held && domain.held.params.length > 0 && (
        <p className="mt-3 px-1 text-sm leading-relaxed text-muted-foreground" data-testid="si-held">
          {fill(t("self_improvement.area.held"), {
            names: new Intl.ListFormat(locale).format(
              domain.held.params.map((name) => fill(t("self_improvement.area.quoted"), { title: paramTitle(t, name) })),
            ),
            have: domain.held.have,
            need: domain.held.need,
          })}
        </p>
      )}
    </section>
  );
}

function Headline({ point, locale }: { point: AdvantagePoint; locale: string }) {
  const t = useT();
  const where = certainty(point.low, point.high);
  const range = { low: fmtPoints(point.low, locale), high: fmtPoints(point.high, locale) };
  const costChanged = Math.round(point.now_tokens) !== Math.round(point.factory_tokens);
  const tokens = { before: fmtTokens(point.factory_tokens, locale), after: fmtTokens(point.now_tokens, locale) };
  const saving = promptSaving(point.now_tokens, point.factory_tokens);
  // A shorter prompt is a result of its own, so it stands beside the points in
  // the same weight. "As good as shipped" needs more: no loss beyond the gate's margin.
  const savingHeadline = saving >= SAVING_HEADLINE_SHARE;
  const cheaperKey = point.low > -NOT_WORSE ? "range_unclear_cheaper" : "range_open_cheaper";
  const rangeKey = where === "unclear" && savingHeadline ? cheaperKey : `range_${where}`;
  return (
    <div className="rounded-md border border-border bg-card px-5 py-4" data-testid="si-headline" data-certainty={where}>
      <div className="grid gap-x-10 gap-y-4 sm:grid-cols-[auto_auto] sm:justify-start">
        <Figure
          label={t("self_improvement.area.quality_label")}
          value={fmtPoints(point.diff, locale)}
          unit={t("self_improvement.area.unit")}
          // An uncertain number is not a result yet, so it is set in the quieter ink.
          quiet={where === "unclear"}
          testId="si-advantage"
          note={
            <span className={cn("font-medium", where === "worse" ? "text-destructive" : "text-muted-foreground")} data-testid="si-certainty">
              {t(`self_improvement.area.badge_${where}`)}
            </span>
          }
        />
        {savingHeadline && (
          <Figure
            label={areaText(t, point.domain, "cost_label")}
            value={fmtPercent(saving, locale)}
            unit={t("self_improvement.area.shorter")}
            testId="si-saving"
            note={<span className="tabular-nums text-muted-foreground">{fill(t("self_improvement.area.cost"), tokens)}</span>}
          />
        )}
      </div>
      <p className="mt-4 text-sm leading-relaxed text-foreground">{t("self_improvement.area.meaning")}</p>
      <p className="mt-1 text-sm leading-relaxed text-foreground" data-testid="si-range">
        {fill(areaText(t, point.domain, rangeKey), { ...range, pct: fmtPercent(saving, locale) })}
      </p>
      <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 border-t border-border pt-3 text-sm">
        <div className="contents">
          <dt className="text-muted-foreground">{t("self_improvement.area.scores_label")}</dt>
          <dd className="tabular-nums text-foreground" data-testid="si-scores">
            {fill(t("self_improvement.area.scores"), {
              now: fmtShare(point.now_score, locale),
              shipped: fmtShare(point.factory_score, locale),
              n: point.n,
            })}
          </dd>
        </div>
        {Object.entries(point.parts ?? {})
          .filter(([part]) => PARTS.includes(part))
          .map(([part, row]) => (
            <div className="contents" key={part}>
              <dt className="text-muted-foreground">{t(`self_improvement.area.part_${part}`)}</dt>
              <dd className="tabular-nums text-foreground" data-testid={`si-part-${part}`}>
                {fill(t("self_improvement.area.part_scores"), {
                  now: fmtShare(row.now_score, locale),
                  shipped: fmtShare(row.factory_score, locale),
                  n: row.n,
                })}
              </dd>
            </div>
          ))}
        {!savingHeadline && (
          <div className="contents">
            <dt className="text-muted-foreground">{areaText(t, point.domain, "cost_label")}</dt>
            <dd className="tabular-nums text-foreground" data-testid="si-cost">
              {fill(t(costChanged ? "self_improvement.area.cost" : "self_improvement.area.cost_same"), tokens)}
            </dd>
          </div>
        )}
      </dl>
    </div>
  );
}

/** One headline figure: what it measures, the number in the display face, one quiet line under it. */
function Figure({
  label,
  value,
  unit,
  note,
  quiet = false,
  testId,
}: {
  label: string;
  value: string;
  unit: string;
  note: ReactNode;
  quiet?: boolean;
  testId: string;
}) {
  return (
    <div className="min-w-0">
      <p className="text-sm text-muted-foreground">{label}</p>
      <p
        className={cn(
          "mt-1 font-display text-[34px] font-semibold leading-none tabular-nums tracking-[-0.02em]",
          quiet ? "text-muted-foreground" : "text-foreground-strong",
        )}
        data-testid={testId}
      >
        {value}
        <span className="ml-1.5 text-lg font-medium tracking-normal">{unit}</span>
      </p>
      <p className="mt-1.5 text-sm">{note}</p>
    </div>
  );
}

// ------------------------------------------------------------------ rows

/** What a change is called in plain words (a setting's title, or the sentence of a coding policy). */
function changeName(t: (key: string) => string, change: LearnedChange): string {
  if (isPolicy(change)) return policySentence(t, change);
  if (isFolioRule(change)) return folioTitle(t, change.target, change.doc);
  return lineSentence(t, change.target, change.after) || paramTitle(t, change.target, change.doc);
}

/** A how-to note the assistant wrote for itself, rather than a tuned value. */
function isNote(change: LearnedChange): boolean {
  return change.surface === NOTE_SURFACE;
}

/** The note's words in full, as the person can read them; or that the note is gone from the memory. */
function NoteWords({ text }: { text: string }) {
  const t = useT();
  return text.trim() ? (
    <span className="mb-1 block whitespace-pre-line text-[15px] leading-snug text-foreground" data-testid="si-note-text">
      {text}
    </span>
  ) : (
    <span className="mb-1 block whitespace-normal italic text-muted-foreground" data-testid="si-note-gone">
      {t("self_improvement.stack.note_gone")}
    </span>
  );
}

function ChangeRow({
  change,
  locale,
  selected,
  onSelect,
  busy = false,
  onUndo,
  lock,
  candidate = false,
}: {
  change: LearnedChange;
  locale: string;
  selected: boolean;
  onSelect: () => void;
  busy?: boolean;
  onUndo?: () => void;
  /** The lock control; absent for what cannot be locked. */
  lock?: LockHandle;
  candidate?: boolean;
}) {
  const t = useT();
  const note = isNote(change);
  // How coding agents are steered: a sentence instead of a value, proved on requests.
  const policy = isPolicy(change) ? change : null;
  // A line beside the lead's messages that was switched reads as one sentence, not a value.
  const sentence = note ? "" : lineSentence(t, change.target, change.after);
  const before = change.before ?? change.default;
  // A value of Folio's rules is listed here only while its own section could not be read:
  // an order in its names, measured on decisions drawn by lot, in counts.
  const folio = isFolioRule(change);
  const values =
    note || policy || sentence
      ? ""
      : folio
        ? folioValues(t, before, change.after, locale)
        : fill(t("self_improvement.stack.values"), { before: fmtValue(before, locale), after: fmtValue(change.after, locale) });
  const when = relativeTime(change.since_ms, locale);
  // Two lines: where the change stands, then what proved it. The proof is the
  // line a person reads for, so it never shares its width with anything else.
  const standing = candidate
    ? [fill(t(policy ? "self_improvement.policy.on_trial" : "self_improvement.candidates.row"), { when })]
    : [wordFor(t, "state_word", change.state), fill(t("self_improvement.stack.since"), { when })];
  if (!candidate && change.last_check && change.last_check.verdict === "accept") {
    standing.push(fill(t(folio ? "self_improvement.folio.held" : "self_improvement.stack.held"), { n: change.last_check.n }));
  }
  // A note it wrote for itself has no measurement: it says so instead of a proof.
  // A policy on trial says what it has to show; one in effect, what showed it.
  const proof = policy
    ? candidate
      ? claimWords(t, policy.policy)
      : policyProof(t, change.admitted, locale)
    : candidate
      ? ""
      : note
        ? [t("self_improvement.stack.not_measured"), trackPhrase(t, change.track, locale)].filter(Boolean).join(" · ")
        : folio
          ? folioProof(t, change.admitted)
          : effectWords(t, change.admitted, locale);
  return (
    <Row
      testId="si-change-row"
      data={{
        "change-id": change.id,
        state: change.state,
        surface: change.surface,
        locked: change.locked ? "true" : undefined,
      }}
      selected={selected}
      onClick={onSelect}
      title={
        note ? (
          t("self_improvement.stack.note_title")
        ) : policy ? (
          <span className="whitespace-normal" data-testid="si-policy-sentence">
            {policySentence(t, policy)}
          </span>
        ) : sentence ? (
          <span className="whitespace-normal" data-testid="si-line-sentence">
            {sentence}
          </span>
        ) : (
          <>
            {folio ? folioTitle(t, change.target, change.doc) : paramTitle(t, change.target, change.doc)}
            <span className="ml-2 tabular-nums text-muted-foreground">{values}</span>
          </>
        )
      }
      sub={
        <>
          {note && <NoteWords text={change.text ?? ""} />}
          {policy && policy.policy.lines.length > 0 && <PolicyLines lines={policy.policy.lines} />}
          <span className="block truncate">
            {standing.join(" · ")}
            {change.locked && <LockMark />}
          </span>
          {proof && (
            <span
              className={cn("mt-0.5 block truncate tabular-nums", note ? "text-muted-foreground" : "text-foreground")}
              data-testid="si-change-proof"
              title={proof}
            >
              {proof}
            </span>
          )}
        </>
      }
      right={
        onUndo || lock ? (
          <>
            {lock && <LockButton lock={lock} testId="si-lock" />}
            {onUndo && (
              <button
                type="button"
                data-testid="si-undo"
                disabled={busy}
                onClick={(event) => {
                  event.stopPropagation();
                  onUndo();
                }}
                className="inline-flex h-7 items-center gap-1.5 rounded-md border border-border-strong px-2.5 text-sm font-medium text-foreground transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50"
              >
                {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />}
                {t("self_improvement.stack.take_back")}
              </button>
            )}
          </>
        ) : undefined
      }
    />
  );
}

function RestingRow({ entry, locale }: { entry: RestingValue; locale: string }) {
  const t = useT();
  return (
    <Row
      testId="si-resting-row"
      data={{ name: entry.name, status: entry.status }}
      muted
      title={
        <>
          {paramTitle(t, entry.name)}
          <span className="ml-2 tabular-nums text-muted-foreground">{fmtValue(entry.value, locale)}</span>
        </>
      }
      sub={wordFor(t, "resting", entry.status === "restale" ? "restale" : "dormant")}
    />
  );
}

// ------------------------------------------------------------------ empty, foot, states

function EmptyCard() {
  const t = useT();
  return (
    <section data-testid="si-empty" className="mt-10 rounded-md border border-border bg-card px-6 py-8">
      <p className="text-base font-medium text-foreground-strong">{t("self_improvement.empty.title")}</p>
      <p className="mt-1.5 max-w-[60ch] text-sm leading-relaxed text-muted-foreground">{t("self_improvement.empty.body")}</p>
    </section>
  );
}

const STEPS = ["practise", "decide", "check"] as const;

function Foot({
  limits,
  domains,
  lastRound,
  locale,
}: {
  limits: SelfImprovementLimits;
  domains: DomainSummary[];
  lastRound: LastRound | null;
  locale: string;
}) {
  const t = useT();
  const minutes = Math.round(limits.idle_after_s / 60);
  const hours = Math.round(limits.every_s / 3600);
  const modelFree = domains.every((d) => MODEL_FREE_DOMAINS.has(d.domain));
  // The first move and the briefs replay lead turns on one shared budget per round.
  const replays = domains.some((d) => d.domain === "first_move" || d.domain === "brief");
  const calls = limits.max_model_calls ?? 8;
  return (
    <section data-testid="si-foot" aria-labelledby="si-foot-title" className="mt-12 border-t border-border px-1 pt-6">
      <h2 id="si-foot-title" className="text-sm font-medium text-foreground">{t("self_improvement.how.title")}</h2>
      <ol className="mt-3 grid gap-4 sm:grid-cols-3">
        {STEPS.map((key, index) => (
          <li key={key} className="text-sm leading-relaxed">
            <p className="font-medium text-foreground">
              <span className="mr-1.5 tabular-nums text-muted-foreground">{index + 1}</span>
              {t(`self_improvement.how.${key}_title`)}
            </p>
            <p className="mt-0.5 text-muted-foreground">{t(`self_improvement.how.${key}_body`)}</p>
          </li>
        ))}
      </ol>
      <div className="mt-5 space-y-2 text-sm leading-relaxed text-muted-foreground">
        <p data-testid="si-limits">
          {fill(t("self_improvement.how.limits"), { minutes, hours })} {t("self_improvement.how.models")}
          {modelFree ? ` ${t("self_improvement.how.measure_no_model")}` : ""}
          {replays ? ` ${t("self_improvement.how.measure_first_move")}` : ""}
        </p>
        <p data-testid="si-budget">
          {fill(t("self_improvement.how.budget"), {
            full: limits.full_percent ?? 80,
            share: Math.round(limits.budget_share * 100),
          })}{" "}
          {fill(t("self_improvement.how.fallback"), {
            calls,
            ramp: Math.max(calls, limits.ramp_model_calls ?? calls),
            replays: limits.first_move_calls ?? 40,
            ceiling: limits.ceiling_calls ?? 200,
          })}
          {lastRound && lastRound.calls > 0
            ? ` ${
                lastRound.share === null
                  ? fill(t("self_improvement.how.last_round_unread"), { calls: lastRound.calls })
                  : fill(t("self_improvement.how.last_round"), {
                      calls: lastRound.calls,
                      share: fmtWindowShare(lastRound.share, locale),
                    })
              }`
            : ""}
        </p>
        <p data-testid="si-privacy">{t("self_improvement.how.privacy")}</p>
      </div>
    </section>
  );
}

function ErrorNote({ text, retry }: { text: string; retry?: { label: string; onClick: () => void; busy: boolean } }) {
  return (
    <div role="alert" className="mt-10 rounded-md border border-border bg-card px-5 py-4" data-testid="si-error">
      <p className="text-sm leading-relaxed text-destructive">{text}</p>
      {retry && (
        <button
          type="button"
          onClick={retry.onClick}
          disabled={retry.busy}
          className="mt-3 inline-flex h-8 items-center gap-1.5 rounded-md border border-border-strong px-3 text-sm font-medium text-foreground hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
        >
          {retry.busy && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />}
          {retry.label}
        </button>
      )}
    </div>
  );
}

function Bar({ className }: { className: string }) {
  return <div aria-hidden className={cn("animate-pulse rounded-md bg-secondary motion-reduce:animate-none", className)} />;
}

function BodySkeleton({ label }: { label?: string }) {
  return (
    <div role="status" aria-label={label} data-testid="si-skeleton" className="mt-6">
      <Bar className="h-4 w-80 max-w-full" />
      <Bar className="mt-10 h-4 w-24" />
      <Bar className="mt-3 h-40 w-full" />
      <Bar className="mt-5 h-52 w-full" />
      <Bar className="mt-10 h-4 w-40" />
      <Bar className="mt-3 h-24 w-full" />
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

export default SelfImprovementView;
