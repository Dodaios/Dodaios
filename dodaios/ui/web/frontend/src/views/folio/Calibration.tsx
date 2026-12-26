/**
 * Is the assistant getting better at setting goals? One section of the
 * project's page answers it with counts (`dodaios/folio/calibration.py`):
 *
 * - a row whose title is the one sentence ("Dodaios expects too much of goals
 *   to reach the next level and is right about goals to propose better
 *   work."), its line the first twenty goals against the latest twenty;
 * - a row per kind of goal: what its predictions expected against what came,
 *   summed over its goals ("Expected 14 of 25 · reached 11 of 25"), or that
 *   there are too few goals to say, with the number;
 * - a row for the line of goals over time, whose detail lists every goal.
 *
 * The rows stand the newest first by the time each shows. A row's detail
 * opens over the list. The line of goals is rows too
 * (`GoalLine.tsx`): no chart, no lane, no percentage. The section stands only
 * once the project has a goal.
 */
import { useEffect, useRef, type ReactNode } from "react";
import { CircleArrowDown, CircleArrowUp, CircleCheck, CircleDot, Hourglass, ListTree, TrendingDown, TrendingUp } from "lucide-react";
import { fill, useT } from "@/i18n";
import type { FolioCalibration, FolioCalibrationKind } from "@/lib/folioCalibration";
import { Block, DetailHead, PANE, joinFacts, tone } from "./parts";
import {
  LineGoalDetail,
  RowSection,
  goalCount,
  lineGoalRow,
  lineKey,
  newestFirst,
  plain,
  rowTime,
  type LineLinks,
  type LineRowLook,
} from "./GoalLine";
import { word, type Translate } from "./words";

/** The keys the section's rows open under. */
export const CALIBRATION_ALL = "calibration:all";
export const CALIBRATION_LINE = "calibration:line";
export const calibrationKind = (kind: string) => `calibration:kind:${kind}`;

/** Does this key open something the project's calibration holds? */
export function calibrationHolds(part: FolioCalibration | undefined, key: string): boolean {
  if (!part || part.line.length === 0) return false;
  if (key === CALIBRATION_ALL || key === CALIBRATION_LINE) return true;
  if (key.startsWith("calibration:kind:")) return part.kinds.some((row) => calibrationKind(row.kind) === key);
  return part.line.some((goal) => lineKey(goal.id) === key);
}

// ------------------------------------------------------------------ words

/** A kind of goal as a title ("Goals to reach the next level"). */
function kindTitle(t: Translate, kind: string): string {
  return word(t, "calibration.kind", kind);
}

/** The order the clauses of the sentence are said in. */
const CLAUSES = ["too_much", "too_little", "right"] as const;

/** Words joined the way the language joins them: "A and B", "A, B and C". */
function joined(items: string[], locale: string): string {
  try {
    return new Intl.ListFormat(locale, { style: "long", type: "conjunction" }).format(items);
  } catch (error) {
    // A locale tag the runtime does not know: the default locale joins them instead.
    console.warn("folio: Intl.ListFormat refused the locale", locale, error);
    return new Intl.ListFormat(undefined, { style: "long", type: "conjunction" }).format(items);
  }
}

/**
 * The one sentence over every kind with enough goals: "Dodaios expects too
 * much of X and is right about Y." With no such kind: too few goals to say.
 */
export function calibrationSentence(t: Translate, kinds: FolioCalibrationKind[], locale: string): string {
  const clauses = CLAUSES.map((verdict) => {
    const names = kinds.filter((row) => row.verdict === verdict).map((row) => word(t, "calibration.of", row.kind));
    return names.length ? fill(t(`folio.calibration.verdict.${verdict}`), { what: joined(names, locale) }) : "";
  }).filter(Boolean);
  if (clauses.length === 0) return t("folio.calibration.sentence_none");
  return fill(t("folio.calibration.sentence"), { what: joined(clauses, locale) });
}

/** "Expected 14 of 25", or for follow-up orders "Expected 14 follow-up orders". */
function expectedSum(t: Translate, row: FolioCalibrationKind, locale: string): string {
  const expected = plain(row.predicted, locale);
  if (row.metric === "median_nudges") return fill(t("folio.calibration.expected_median"), { expected });
  return fill(t("folio.calibration.expected"), { expected, span: row.span });
}

function reachedSum(t: Translate, row: FolioCalibrationKind, locale: string): string {
  const reached = plain(row.reached, locale);
  if (row.metric === "median_nudges") return fill(t("folio.calibration.reached_median"), { reached });
  return fill(t("folio.calibration.reached"), { reached, span: row.span });
}

/** A kind's verdict as its icon: each its own shape and colour. */
function verdictIcon(verdict: FolioCalibrationKind["verdict"]): ReactNode {
  if (verdict === "right") return tone(<CircleCheck aria-hidden="true" />, "text-success");
  if (verdict === "too_much") return tone(<CircleArrowUp aria-hidden="true" />, "text-warning");
  if (verdict === "too_little") return tone(<CircleArrowDown aria-hidden="true" />, "text-warning");
  return tone(<Hourglass aria-hidden="true" />, "text-muted-foreground");
}

/** Whether the latest predictions sit closer to their results, as an icon. */
function trendIcon(verdict: FolioCalibration["over_time"]["verdict"]): ReactNode {
  if (verdict === "closer") return tone(<TrendingUp aria-hidden="true" />, "text-success");
  if (verdict === "further") return tone(<TrendingDown aria-hidden="true" />, "text-warning");
  if (verdict === "same") return tone(<CircleDot aria-hidden="true" />, "text-muted-foreground");
  return tone(<Hourglass aria-hidden="true" />, "text-muted-foreground");
}

/** The first and the latest goals in counts, or that there are too few to compare. */
function overTimeFacts(t: Translate, part: FolioCalibration): string {
  const { over_time: span } = part;
  if (!span.first || !span.latest) {
    return joinFacts([
      t("folio.calibration.time.verdict.too_few"),
      fill(t("folio.calibration.time.too_few"), { goals: span.goals, needed: span.needed }),
    ]);
  }
  return joinFacts([
    fill(t("folio.calibration.time.first"), { half: span.first.goals, right: span.first.right }),
    fill(t("folio.calibration.time.latest"), { half: span.latest.goals, right: span.latest.right }),
  ]);
}

function kindRow(t: Translate, row: FolioCalibrationKind, part: FolioCalibration, locale: string, onOpen: (key: string) => void): LineRowLook {
  const state = t(`folio.calibration.state.${row.verdict}`);
  return {
    key: calibrationKind(row.kind),
    icon: verdictIcon(row.verdict),
    state,
    title: kindTitle(t, row.kind),
    meta: row.too_few
      ? joinFacts([state, fill(t("folio.calibration.too_few"), { goals: row.goals, needed: part.needed })])
      : joinFacts([expectedSum(t, row, locale), reachedSum(t, row, locale), goalCount(t, row.goals)]),
    when: rowTime(t, row.at_ms, locale),
    onOpen: () => onOpen(calibrationKind(row.kind)),
  };
}

// ------------------------------------------------------------------ the section

export function CalibrationSection({
  part,
  locale,
  onOpen,
  focusKey,
}: {
  part: FolioCalibration | undefined;
  locale: string;
  onOpen: (key: string) => void;
  /** The row the person came back from: it takes the focus again. */
  focusKey?: string | null;
}) {
  const t = useT();
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!focusKey) return;
    const rows = ref.current?.querySelectorAll<HTMLElement>("[data-testid='folio-calibration-row']") ?? [];
    [...rows].find((row) => row.dataset.key === focusKey)?.focus();
  }, [focusKey]);
  // No goal yet: nothing to measure, and the page says nothing about it.
  if (!part || part.line.length === 0) return null;
  const newest = Math.max(...part.line.map((goal) => goal.at_ms));
  const sentence: LineRowLook = {
    key: CALIBRATION_ALL,
    icon: trendIcon(part.over_time.verdict),
    state: t(`folio.calibration.time.verdict.${part.over_time.verdict}`),
    title: calibrationSentence(t, part.kinds, locale),
    meta: overTimeFacts(t, part),
    when: rowTime(t, part.over_time.at_ms, locale),
    onOpen: () => onOpen(CALIBRATION_ALL),
  };
  const goalsOverTime: LineRowLook = {
    key: CALIBRATION_LINE,
    icon: tone(<ListTree aria-hidden="true" />, "text-muted-foreground"),
    state: "",
    title: t("folio.calibration.line.title"),
    meta: goalCount(t, part.line.length),
    when: rowTime(t, newest, locale),
    onOpen: () => onOpen(CALIBRATION_LINE),
  };
  // The newest first by the time each row shows. A tie keeps this order (the sentence
  // first), and a row without a time stands after the others.
  const timed: [LineRowLook, number][] = [
    [sentence, part.over_time.at_ms],
    ...part.kinds.map((row): [LineRowLook, number] => [kindRow(t, row, part, locale, onOpen), row.at_ms]),
    [goalsOverTime, newest],
  ];
  const rows = timed.sort((a, b) => b[1] - a[1]).map(([row]) => row);
  return (
    <div ref={ref} className="mt-2" data-testid="folio-calibration">
      <RowSection
        id="folio-group-calibration"
        label={t("folio.calibration.title")}
        rows={rows}
        testid="folio-group-calibration"
        rowTestid="folio-calibration-row"
        focusKey={focusKey}
      />
    </div>
  );
}

// ------------------------------------------------------------------ the details

/** What a key of the section opens, over the list. */
export function CalibrationDetail({
  part,
  openKey,
  locale,
  links,
}: {
  part: FolioCalibration;
  openKey: string;
  locale: string;
  links: Omit<LineLinks, "goals">;
}) {
  const goals = new Map(part.line.map((goal) => [goal.id, goal]));
  const all = { ...links, goals };
  if (openKey === CALIBRATION_ALL) return <SentenceDetail part={part} locale={locale} />;
  if (openKey === CALIBRATION_LINE) return <LineDetail part={part} locale={locale} onOpen={links.onOpenKey} />;
  const kind = part.kinds.find((row) => calibrationKind(row.kind) === openKey);
  if (kind) return <KindDetail part={part} row={kind} locale={locale} onOpen={links.onOpenKey} />;
  const goal = part.line.find((known) => lineKey(known.id) === openKey);
  return goal ? <LineGoalDetail key={goal.id} goal={goal} locale={locale} links={all} /> : null;
}

/** The sentence, and the first goals against the latest in counts. */
function SentenceDetail({ part, locale }: { part: FolioCalibration; locale: string }) {
  const t = useT();
  const { over_time: span } = part;
  return (
    <article className={PANE} data-testid="folio-calibration-all" data-verdict={span.verdict}>
      <DetailHead facts={t("folio.calibration.title")} title={calibrationSentence(t, part.kinds, locale)}>
        <p className="flex items-center gap-2 text-body font-medium text-foreground" data-testid="folio-calibration-trend">
          {trendIcon(span.verdict)}
          {t(`folio.calibration.time.verdict.${span.verdict}`)}
        </p>
      </DetailHead>
      <Block title={fill(t("folio.calibration.time.title"), { half: span.half })}>
        {span.first && span.latest ? (
          <div className="flex flex-col gap-1.5" data-testid="folio-calibration-halves">
            <p className="text-foreground">{fill(t("folio.calibration.time.first_detail"), { half: span.first.goals, right: span.first.right })}</p>
            <p className="text-foreground">{fill(t("folio.calibration.time.latest_detail"), { half: span.latest.goals, right: span.latest.right })}</p>
          </div>
        ) : (
          <p data-testid="folio-calibration-halves">{fill(t("folio.calibration.time.too_few_detail"), { goals: span.goals, needed: span.needed })}</p>
        )}
      </Block>
    </article>
  );
}

/** One kind of goal: its sums, how many predictions were right, and its goals. */
function KindDetail({ part, row, locale, onOpen }: { part: FolioCalibration; row: FolioCalibrationKind; locale: string; onOpen: (key: string) => void }) {
  const t = useT();
  const sum = t(`folio.calibration.sum.${row.metric}`);
  const values = { expected: plain(row.predicted, locale), reached: plain(row.reached, locale), span: row.span };
  const goals = newestFirst(part.line.filter((goal) => goal.kind === row.kind)).map((goal) => lineGoalRow(t, goal, locale, onOpen));
  return (
    <article className={PANE} data-testid="folio-calibration-kind" data-kind={row.kind} data-verdict={row.verdict}>
      <DetailHead
        facts={joinFacts([t("folio.calibration.title"), goalCount(t, row.goals)])}
        title={kindTitle(t, row.kind)}
      >
        <p className="flex items-center gap-2 text-body font-medium text-foreground" data-testid="folio-calibration-verdict">
          {verdictIcon(row.verdict)}
          {row.too_few ? t("folio.calibration.state.too_few") : calibrationSentence(t, [row], locale)}
        </p>
      </DetailHead>
      <Block>
        <div className="flex flex-col gap-1.5" data-testid="folio-calibration-sums">
          {row.too_few && <p className="text-foreground">{fill(t("folio.calibration.too_few_detail"), { goals: row.goals, needed: part.needed })}</p>}
          <p className={row.too_few ? "" : "text-foreground"}>
            {fill(sum === `folio.calibration.sum.${row.metric}` ? t("folio.calibration.sum.other") : sum, values)}
          </p>
          <p>{fill(t("folio.calibration.right"), { right: row.right, goals: row.goals })}</p>
        </div>
      </Block>
      <RowSection
        id={`folio-calibration-goals-${row.kind}`}
        label={t("folio.calibration.its_goals")}
        rows={goals}
        testid="folio-calibration-goals"
        rowTestid="folio-line-link"
      />
    </article>
  );
}

/** Every goal of the project, the newest first by the time its row shows. */
function LineDetail({ part, locale, onOpen }: { part: FolioCalibration; locale: string; onOpen: (key: string) => void }) {
  const t = useT();
  return (
    <article className={PANE} data-testid="folio-calibration-line">
      <DetailHead
        facts={joinFacts([t("folio.calibration.title"), goalCount(t, part.line.length)])}
        title={t("folio.calibration.line.title")}
      />
      <RowSection
        id="folio-calibration-line-goals"
        label={t("folio.goals.title")}
        rows={newestFirst(part.line).map((goal) => lineGoalRow(t, goal, locale, onOpen))}
        testid="folio-calibration-line-goals"
        rowTestid="folio-line-link"
      />
    </article>
  );
}
