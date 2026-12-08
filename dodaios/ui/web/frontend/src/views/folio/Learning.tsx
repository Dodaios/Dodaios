/**
 * What the assistant learns from its own work in one project, in the reading
 * pane.
 *
 * The goals it set itself: each one a sentence that can be counted, the numbers
 * it started from, how far it is ("2 of 5 runs so far"), and the result once
 * the runs are in. And what it knows about its work: per kind of work how its
 * runs ended, whether it is getting better there, and which sources of
 * proposals are rested. Every number is a count, "x of n"; no percentage is
 * ever shown, and with too few runs the page says so.
 *
 * Entries are separated by space and a hairline, never boxed.
 */
import { fill, useT } from "@/i18n";
import { Badge } from "@/components/ui/badge";
import type { FolioCell, FolioGoal, FolioRecord, FolioSourceRecord } from "@/lib/folioApi";
import { Block, DetailHead, PANE, joinFacts } from "./parts";
import { inkDay, word, type Translate } from "./words";

/** The ways a settled run is counted, in the order they are read out. */
const OUTCOMES = ["clean", "corrected", "closed", "failed", "declined"] as const;

/** A list of entries: each one a few lines, a hairline between them. */
const LIST = "flex flex-col divide-y divide-border";
const ENTRY = "flex flex-col gap-1.5 py-4 first:pt-2";

/** A count or a median: whole numbers plain, a half with one decimal. */
function plain(value: number, locale: string): string {
  return Number.isInteger(value) ? String(value) : value.toLocaleString(locale, { maximumFractionDigits: 1 });
}

/** The values a goal's sentences are filled with. */
function goalValues(t: Translate, goal: FolioGoal, numbers: FolioGoal["progress"], locale: string) {
  const level = Number(goal.subject) || 1;
  return {
    level,
    next: level + 1,
    source: goal.kind === "source" ? word(t, "source", goal.subject) : "",
    target: goal.target,
    span: goal.span,
    counted: numbers.counted,
    value: plain(numbers.value, locale),
  };
}

/** The open goals first, then the settled ones, the newest first. */
export function orderedGoals(goals: FolioGoal[]): FolioGoal[] {
  return [...goals].sort(
    (a, b) =>
      Number(a.state !== "open") - Number(b.state !== "open") ||
      (b.settled_ms || b.opened_ms) - (a.settled_ms || a.opened_ms),
  );
}

function GoalEntry({ goal, locale }: { goal: FolioGoal; locale: string }) {
  const t = useT();
  const key = `folio.goals.${goal.kind}`;
  const now = goalValues(t, goal, goal.progress, locale);
  const start = goalValues(t, goal, goal.baseline, locale);
  const open = goal.state === "open";
  // A median over no run at all is not a number: say only how many runs are in.
  const progressKey = goal.kind === "nudges" && goal.progress.counted === 0 ? "progress_none" : "progress";
  return (
    <li className={ENTRY} data-testid="folio-goal" data-goal={goal.id} data-kind={goal.kind} data-state={goal.state}>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <h3 className="text-title font-semibold text-foreground-strong">{fill(t(`${key}.name`), now)}</h3>
        <Badge variant={open ? "default" : goal.state === "met" ? "success" : "destructive"} data-testid="folio-goal-state">
          {t(`folio.goals.state.${goal.state}`)}
        </Badge>
      </div>
      <p className="text-reading text-foreground-secondary">{fill(t(`${key}.text`), now)}</p>
      <p className="text-reading text-foreground" data-testid="folio-goal-progress">
        {open ? fill(t(`${key}.${progressKey}`), now) : fill(t(`${key}.result`), now)}
      </p>
      <p className="text-meta text-muted-foreground">
        <span data-testid="folio-goal-baseline">
          {goal.baseline.counted > 0 ? fill(t(`${key}.baseline`), start) : t("folio.goals.baseline_none")}
        </span>
        {goal.opened_ms > 0 && <> · {fill(t("folio.goals.set"), { when: inkDay(goal.opened_ms, locale) })}</>}
        {!open && goal.settled_ms > 0 && <> · {fill(t("folio.goals.judged"), { when: inkDay(goal.settled_ms, locale) })}</>}
      </p>
    </li>
  );
}

export function GoalsDetail({ goals, locale }: { goals: FolioGoal[]; locale: string }) {
  const t = useT();
  const ordered = orderedGoals(goals);
  return (
    <article className={PANE} data-testid="folio-goals">
      <DetailHead title={t("folio.goals.title")}>
        {ordered.length > 0 && <p className="text-reading text-muted-foreground">{t("folio.goals.about")}</p>}
      </DetailHead>
      {ordered.length === 0 ? (
        <p className="text-reading text-muted-foreground" data-testid="folio-goals-empty">
          {t("folio.goals.empty")}
        </p>
      ) : (
        <ul className={LIST}>
          {ordered.map((goal) => (
            <GoalEntry key={goal.id} goal={goal} locale={locale} />
          ))}
        </ul>
      )}
    </article>
  );
}

/** "3 runs: 2 merged unchanged, 1 declined". */
function cellCounts(t: Translate, cell: FolioCell): string {
  const runs = cell.settled === 1 ? t("folio.record.run_one") : fill(t("folio.record.runs"), { n: cell.settled });
  const parts = OUTCOMES.filter((name) => cell[name] > 0).map((name) => fill(t(`folio.record.outcome.${name}`), { n: cell[name] }));
  return `${runs}: ${parts.join(", ")}`;
}

/** The learning progress in counts, or that there are too few runs to say. */
function progressLine(t: Translate, cell: FolioCell): string {
  const { verdict, settled, needed, recent, before } = cell.progress;
  if (verdict === "too_few" || !recent || !before) {
    return fill(t("folio.record.progress.too_few"), { settled, needed });
  }
  return fill(t(`folio.record.progress.${verdict}`), { recent: recent.clean, before: before.clean, of: recent.of });
}

function CellEntry({ cell, locale }: { cell: FolioCell; locale: string }) {
  const t = useT();
  return (
    <li className={ENTRY} data-testid="folio-cell" data-kind={cell.kind} data-level={cell.level} data-source={cell.source}>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <h4 className="text-body font-semibold text-foreground">
          {joinFacts([word(t, "kind", cell.kind), fill(t("folio.proposal.level"), { level: cell.level }), word(t, "source", cell.source)])}
        </h4>
        {cell.mastered && (
          <Badge variant="success" data-testid="folio-cell-mastered" title={t("folio.record.mastered_title")}>
            {t("folio.record.mastered")}
          </Badge>
        )}
      </div>
      <p className="text-reading text-foreground" data-testid="folio-cell-counts">
        {cellCounts(t, cell)}
      </p>
      <p className="text-meta text-muted-foreground">
        <span data-testid="folio-cell-progress" data-verdict={cell.progress.verdict}>
          {progressLine(t, cell)}
        </span>{" "}
        · {fill(t("folio.record.nudges"), { value: plain(cell.nudges, locale) })}
      </p>
    </li>
  );
}

function SourceEntry({ source, locale }: { source: FolioSourceRecord; locale: string }) {
  const t = useT();
  const { rest } = source;
  return (
    <li className={ENTRY} data-testid="folio-source" data-source={source.source} data-rested={rest ? "true" : "false"}>
      <h4 className="text-body font-semibold text-foreground">{word(t, "source", source.source)}</h4>
      <p className="text-reading text-foreground-secondary" data-testid="folio-source-counts">
        {joinFacts([
          fill(t("folio.record.source.started"), { n: source.started }),
          fill(t("folio.record.source.declined"), { n: source.declined }),
          fill(t("folio.record.source.discarded"), { n: source.discarded }),
          fill(t("folio.record.source.merged"), { n: source.merged }),
        ])}
      </p>
      {rest && (
        <p role="status" className="border-l-2 border-warning pl-4 text-reading text-foreground" data-testid="folio-rest">
          {fill(t("folio.record.rest"), {
            since: inkDay(rest.since_ms, locale),
            until: inkDay(rest.until_ms, locale),
            n: rest.declined + rest.discarded,
            declined: rest.declined,
            discarded: rest.discarded,
          })}
        </p>
      )}
    </li>
  );
}

export function KnowledgeDetail({ record, locale }: { record: FolioRecord | undefined; locale: string }) {
  const t = useT();
  const cells = record?.cells ?? [];
  const sources = record?.sources ?? [];
  return (
    <article className={PANE} data-testid="folio-record">
      <DetailHead title={t("folio.record.title")} />
      <Block title={t("folio.record.cells")}>
        {cells.length === 0 ? (
          <p className="text-muted-foreground" data-testid="folio-record-empty">
            {t("folio.record.empty")}
          </p>
        ) : (
          <ul className={LIST}>
            {cells.map((cell) => (
              <CellEntry key={`${cell.source}:${cell.kind}:${cell.level}`} cell={cell} locale={locale} />
            ))}
          </ul>
        )}
      </Block>
      <Block title={t("folio.record.sources")}>
        {sources.length === 0 ? (
          <p className="text-muted-foreground" data-testid="folio-sources-empty">
            {t("folio.record.sources_empty")}
          </p>
        ) : (
          <ul className={LIST}>
            {sources.map((source) => (
              <SourceEntry key={source.source} source={source} locale={locale} />
            ))}
          </ul>
        )}
      </Block>
    </article>
  );
}
