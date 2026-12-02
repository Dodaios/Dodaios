/**
 * What the assistant learns from its own work in one project.
 *
 * The goals it set itself: each one a sentence that can be counted, the numbers
 * it started from, how far it is ("2 of 5 runs so far"), and the result once
 * the runs are in. And what it knows about its work: per kind of work how its
 * runs ended, whether it is getting better there, and which sources of
 * proposals are rested. Every number is a count, "x of n"; no percentage is
 * ever shown, and with too few runs the page says so.
 */
import { fill, useT } from "@/i18n";
import { Badge } from "@/components/ui/badge";
import type { FolioCell, FolioGoal, FolioRecord, FolioSourceRecord } from "@/lib/folioApi";
import { cn } from "@/lib/utils";
import { CARD, Empty, Label, Section } from "./parts";
import { inkDay, word, type Translate } from "./words";

/** The ways a settled run is counted, in the order they are read out. */
const OUTCOMES = ["clean", "corrected", "closed", "failed", "declined"] as const;

/** One entry of a list card, and the quiet line of facts under it. */
const ENTRY = "flex flex-col gap-1 px-4 py-3";
const FACTS = "flex flex-wrap gap-x-3 gap-y-1 text-sm text-muted-foreground";
const LIST = cn(CARD, "divide-y divide-border");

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
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-base">
        <span className="font-medium text-foreground">{fill(t(`${key}.name`), now)}</span>
        <Badge
          variant={open ? "default" : goal.state === "met" ? "success" : "destructive"}
          data-testid="folio-goal-state"
        >
          {t(`folio.goals.state.${goal.state}`)}
        </Badge>
      </div>
      <p className="max-w-[100ch] text-base text-foreground-secondary">{fill(t(`${key}.text`), now)}</p>
      <p className="text-base text-foreground" data-testid="folio-goal-progress">
        {open ? fill(t(`${key}.${progressKey}`), now) : fill(t(`${key}.result`), now)}
      </p>
      <p className={FACTS}>
        <span data-testid="folio-goal-baseline">
          {goal.baseline.counted > 0 ? fill(t(`${key}.baseline`), start) : t("folio.goals.baseline_none")}
        </span>
        {goal.opened_ms > 0 && <span>{fill(t("folio.goals.set"), { when: inkDay(goal.opened_ms, locale) })}</span>}
        {!open && goal.settled_ms > 0 && (
          <span>{fill(t("folio.goals.judged"), { when: inkDay(goal.settled_ms, locale) })}</span>
        )}
      </p>
    </li>
  );
}

export function GoalsSection({ goals, locale }: { goals: FolioGoal[]; locale: string }) {
  const t = useT();
  // The open goals first, then the settled ones, the newest first.
  const ordered = [...goals].sort(
    (a, b) =>
      Number(a.state !== "open") - Number(b.state !== "open") ||
      (b.settled_ms || b.opened_ms) - (a.settled_ms || a.opened_ms),
  );
  return (
    <Section id="folio-goals-title" testid="folio-goals" title={t("folio.goals.title")}>
      {ordered.length === 0 ? (
        <Empty data-testid="folio-goals-empty">{t("folio.goals.empty")}</Empty>
      ) : (
        <>
          <p className="max-w-[100ch] text-sm text-muted-foreground">{t("folio.goals.about")}</p>
          <ul className={LIST}>
            {ordered.map((goal) => (
              <GoalEntry key={goal.id} goal={goal} locale={locale} />
            ))}
          </ul>
        </>
      )}
    </Section>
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
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-muted-foreground">
        <Badge>{word(t, "kind", cell.kind)}</Badge>
        <span>{fill(t("folio.proposal.level"), { level: cell.level })}</span>
        <span>{word(t, "source", cell.source)}</span>
        {cell.mastered && (
          <Badge variant="success" data-testid="folio-cell-mastered" title={t("folio.record.mastered_title")}>
            {t("folio.record.mastered")}
          </Badge>
        )}
      </div>
      <p className="text-base text-foreground" data-testid="folio-cell-counts">
        {cellCounts(t, cell)}
      </p>
      <p className={FACTS}>
        <span data-testid="folio-cell-progress" data-verdict={cell.progress.verdict}>
          {progressLine(t, cell)}
        </span>
        <span>{fill(t("folio.record.nudges"), { value: plain(cell.nudges, locale) })}</span>
      </p>
    </li>
  );
}

function SourceEntry({ source, locale }: { source: FolioSourceRecord; locale: string }) {
  const t = useT();
  const { rest } = source;
  return (
    <li className={ENTRY} data-testid="folio-source" data-source={source.source} data-rested={rest ? "true" : "false"}>
      <p className="text-base font-medium text-foreground">{word(t, "source", source.source)}</p>
      <p className={FACTS} data-testid="folio-source-counts">
        <span>{fill(t("folio.record.source.started"), { n: source.started })}</span>
        <span>{fill(t("folio.record.source.declined"), { n: source.declined })}</span>
        <span>{fill(t("folio.record.source.discarded"), { n: source.discarded })}</span>
        <span>{fill(t("folio.record.source.merged"), { n: source.merged })}</span>
      </p>
      {rest && (
        <p role="status" className="mt-1 rounded-md bg-warning/[0.1] px-3 py-2 text-sm text-foreground" data-testid="folio-rest">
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

export function KnowledgeSection({ record, locale }: { record: FolioRecord | undefined; locale: string }) {
  const t = useT();
  const cells = record?.cells ?? [];
  const sources = record?.sources ?? [];
  return (
    <Section id="folio-record-title" testid="folio-record" title={t("folio.record.title")}>
      <div className="grid gap-4 [@container_(min-width:900px)]:grid-cols-2">
        <div className="flex flex-col gap-2">
          <Label>{t("folio.record.cells")}</Label>
          {cells.length === 0 ? (
            <Empty data-testid="folio-record-empty">{t("folio.record.empty")}</Empty>
          ) : (
            <ul className={LIST}>
              {cells.map((cell) => (
                <CellEntry key={`${cell.source}:${cell.kind}:${cell.level}`} cell={cell} locale={locale} />
              ))}
            </ul>
          )}
        </div>
        <div className="flex flex-col gap-2">
          <Label>{t("folio.record.sources")}</Label>
          {sources.length === 0 ? (
            <Empty data-testid="folio-sources-empty">{t("folio.record.sources_empty")}</Empty>
          ) : (
            <ul className={LIST}>
              {sources.map((source) => (
                <SourceEntry key={source.source} source={source} locale={locale} />
              ))}
            </ul>
          )}
        </div>
      </div>
    </Section>
  );
}
